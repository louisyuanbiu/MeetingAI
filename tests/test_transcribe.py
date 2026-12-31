"""Run with runtime\\python.exe -I tests\\test_transcribe.py. No live devices."""

from pathlib import Path
import subprocess
import sys
import re
import tempfile
import time
from types import SimpleNamespace
import unittest
import wave

import numpy as np

TESTS = Path(__file__).resolve().parent
SCRIPT = TESTS.parent / "src" / "transcribe.py"
RATE = 16_000


def fixture(name):
    with wave.open(str(TESTS / (name + ".wav")), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")


class TranscribeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="转写 ", dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / "audio"
        self.audio.mkdir()
        self.cmd = [sys.executable, "-I", str(SCRIPT), str(self.root)]

    def save(self, number, out, mic):
        for source, samples in (("out", out), ("mic", mic)):
            path = self.audio / f"{number:06d}.{source}.wav"
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                f.writeframes(samples.astype("<i2").tobytes())
        (self.audio / f"{number:06d}.ready").touch()

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def test_audio_scope_follows_recorded_mode_across_reports(self):
        # Synthetic in-memory turns only. No ASR, sound devices or model invocation.
        import minutes
        import online
        import report
        import transcribe

        tracks = {
            "out": SimpleNamespace(duration=RATE*4, speaker_warning="", peak=0,
                                    segments=[transcribe.Segment(0, RATE, "out", "讨论方案。", speaker=1)]),
            "mic": SimpleNamespace(segments=[transcribe.Segment(RATE*2, RATE*3, "mic", "稍后汇总。")]),
        }
        doc = dict(title="演示", overview="讨论方案。", decisions=[], actions=[], topics=[], questions=[])
        for mode, mic_mode in ((None, None), ("device", None), ("zoom", None), ("zoom", "unknown"),
                               ("device", "zoom-sync"), ("zoom", "zoom-sync")):
            if mode is not None:
                (self.root / "audio-mode.txt").write_text(mode+"\n", encoding="utf-8-sig")
            if mic_mode is not None:
                (self.root / "mic-mode.txt").write_text(mic_mode+"\n", encoding="utf-8-sig")
            synced = mic_mode == "zoom-sync"
            transcribe.publish(self.root, tracks, [])
            header, records = minutes.read_transcript(self.root)
            self.assertEqual(len(records), 2)
            local = minutes.render(header, [], True)
            remote = online.markdown(doc, "test", records, header)
            outputs = [self.read("transcript.md"), self.read("draft.md"), local, remote]
            for kind, md in (("local", local), ("codex", remote)):
                (self.root / "会议纪要.md").write_text(md, encoding="utf-8")
                outputs.append(report.render(self.root, doc if kind=="codex" else None, kind).read_text(encoding="utf-8"))
            for result in outputs:
                self.assertEqual("所选播放设备" in result, mode != "zoom")
                self.assertEqual("所选 Zoom 进程及其子进程" in result, mode == "zoom")
                self.assertEqual("麦克风仍会录音" in result, mode == "zoom" and not synced)
                self.assertEqual("确认 Zoom 已取消静音" in result, synced)
                self.assertEqual("静音或状态不明时，麦克风音轨保持无声" in result, synced)
                if mode == "zoom":
                    self.assertIn("Zoom 自身的提示音", result)
                    self.assertIn("扬声器播放的声音", result)
        tracks["out"].segments.clear()
        transcribe.publish(self.root, tracks, [])
        self.assertIn("请检查 Zoom 是否已连接会议音频", self.read("transcript.md"))

    def test_zoom_sync_silence_and_mic_warning(self):
        import minutes
        import online
        import report
        import transcribe

        tracks = {
            "out": SimpleNamespace(duration=RATE*4, speaker_warning="", peak=0,
                                   segments=[transcribe.Segment(0, RATE, "out", "讨论方案。", speaker=1)]),
            "mic": SimpleNamespace(segments=[], peak=0),
        }
        (self.root / "audio-mode.txt").write_text("zoom", encoding="utf-8")
        (self.root / "mic-mode.txt").write_text("zoom-sync", encoding="utf-8")
        transcribe.publish(self.root, tracks, [])
        self.assertIn("本场没有麦克风发言", self.read("transcript.md"))
        self.assertNotIn("请核对该路设备和音量", self.read("transcript.md"))
        self.assertNotIn('class="notice"', report.render(self.root, None, "local").read_text(encoding="utf-8"))

        warning = "部分时段无法确认 Zoom 静音状态，已暂停保留麦克风声音。"
        (self.root / "mic-warning.txt").write_text(warning+"\n", encoding="utf-8-sig")
        transcribe.publish(self.root, tracks, [])
        header, records = minutes.read_transcript(self.root)
        doc = dict(title="演示", overview="讨论方案。", decisions=[], actions=[], topics=[], questions=[])
        self.assertEqual([r.speaker for r in records], ["发言人1"])
        self.assertIn(warning, self.read("transcript.md"))
        for mode, md in (("local", minutes.render(header, [], True)),
                         ("codex", online.markdown(doc, "test", records, header))):
            self.assertIn(warning, md)
            (self.root / "会议纪要.md").write_text(md, encoding="utf-8")
            html = report.render(self.root, doc if mode=="codex" else None, mode).read_text(encoding="utf-8")
            self.assertIn('<div class="notice"><p>'+warning+'</p>', html)
            self.assertEqual(html.count(warning), 1)
        tracks["out"].segments.clear()
        transcribe.publish(self.root, tracks, [])
        self.assertIn("核对 Zoom 静音状态", self.read("transcript.md"))

    def test_follows_stop_across_cut_and_replays(self):
        # Long silence, a turn on the mic, and a Chinese sentence bisected
        # at the 30 second cut. Reproduce a quiet echo with 200 ms latency.
        zh, en = fixture("zh"), fixture("en")
        out = np.zeros(RATE * 40, dtype=np.int16)
        mic = np.zeros_like(out)
        out[28 * RATE:28 * RATE + len(zh)] = zh
        mic[3 * RATE:3 * RATE + len(en)] = en
        shift = int(28.2 * RATE)
        mic[shift:shift + len(zh)] = zh * 0.4
        cut = RATE * 30
        self.save(0, out[:cut], mic[:cut])
        with subprocess.Popen(self.cmd + ["--follow"]) as child:
            try:
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline and child.poll() is None:
                    if (self.root / "asr.txt").exists() and "00:00:30" in self.read("asr.txt"):
                        break
                    time.sleep(0.1)
                else:
                    self.fail("Worker did not acknowledge the first chunk")
                self.save(1, out[cut:], mic[cut:])
                (self.root / "STOP").touch()
                self.assertEqual(child.wait(timeout=45), 0)
            finally:
                if child.poll() is None:
                    child.kill()
        result = self.read("transcript.md")
        self.assertIn("00:00:40", result)
        self.assertIn("**我**", result)
        self.assertIn("发言人1　", result)
        self.assertIn("早上", result)
        self.assertIn("chieftain", result.lower())
        self.assertIn("回声", result)
        self.assertEqual(result.count("\n- ["), 2)
        self.assertIn("[00:00:28]", self.read("draft.md"))
        self.assertTrue(self.read("asr.txt").startswith("转写完成"))
        subprocess.run(self.cmd, check=True, timeout=45)
        self.assertEqual(result, self.read("transcript.md"))

    def test_silence(self):
        silence = np.zeros(RATE * 3 + 37)
        self.save(0, silence, silence)
        subprocess.run(self.cmd, check=True, timeout=45)
        self.assertNotIn("- [", self.read("transcript.md"))
        self.assertIn("未识别出发言", self.read("draft.md"))
        self.assertIn("未识别出发言", self.read("asr.txt"))

    def test_remote_handoffs_and_returns(self):
        # Four speakers, with several changes within a single VAD utterance.
        # The fourth speaker's first turn also crosses a 30 s file boundary.
        out = fixture("0-four-speakers-zh")
        mic = np.zeros_like(out)
        local = fixture("zh")
        mic[38*RATE:38*RATE+len(local)] = local
        self.save(0, out[:30*RATE], mic[:30*RATE])
        self.save(1, out[30*RATE:], mic[30*RATE:])
        subprocess.run(self.cmd, check=True, timeout=75)
        result = self.read("transcript.md")
        tags = re.findall(r"^- \[.*?\] (发言人\d+|\*\*我\*\*|\*\*会议声\*\*)　", result, re.M)
        self.assertEqual(tags, ["发言人1", "发言人2", "发言人3", "发言人1", "发言人4",
                                "发言人4", "**我**", "发言人3", "发言人1"], result)
        self.assertIn("约 4 位发言人", result)
        self.assertRegex(self.read("draft.md"), r"发言人\d+　")
        self.assertFalse(list(self.root.rglob("*.npy")))

    def test_room_speakers_across_file_boundary(self):
        speech = fixture("0-four-speakers-zh")
        for n, mic in enumerate((speech[:30*RATE], speech[30*RATE:])):
            self.save(n, np.zeros_like(mic), mic)
            # A mic-only first chunk and a stale output file on the second.
            output = self.audio / f"{n:06d}.out.wav"
            if n == 0:
                output.unlink()
            else:
                output.write_bytes(b"not an input")
        for name in ("audio-mode", "mic-mode"):
            (self.root / f"{name}.txt").write_text("room", encoding="utf-8-sig")
        (self.root / "STOP").touch()
        subprocess.run(self.cmd + ["--follow"], check=True, timeout=75)
        result = self.read("transcript.md")
        self.assertEqual(re.findall(r"^- \[.*?\] 发言人(\d+)　", result, re.M), list("12314431"), result)
        self.assertIn("现场讨论 8 段（约 4 位发言人）", result)
        self.assertIn("4 位现场发言人", self.read("asr.txt"))
        for name in ("transcript.md", "draft.md", "asr.txt"):
            self.assertNotRegex(self.read(name), r"会议声|远端|\*\*我\*\*|播放设备")
        self.assertFalse(list(self.root.rglob("*.npy")))

    def test_incomplete_pair(self):
        self.save(0, np.zeros(RATE), np.zeros(RATE - 1))
        process = subprocess.run(self.cmd, capture_output=True, timeout=45)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("时长不一致", self.read("asr.txt"))


if __name__ == "__main__":
    unittest.main()
