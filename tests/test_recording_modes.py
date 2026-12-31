"""Offline recording mode checks. No devices, app sessions, or network access."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import minutes
import online
import report
import transcribe
import vision

RATE = transcribe.RATE


def track(*segments):
    return SimpleNamespace(segments=list(segments), speaker_warning="", duration=4*RATE, peak=0)


class RecordingModes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path(__file__).parent, prefix="模式测试 ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.doc = dict(title="上线时间", overview="周五上线。", decisions=[dict(text="周五上线。", refs=[1])],
                        actions=[], topics=[], questions=[])

    def mode(self, audio, mic):
        for key, value in (("audio", audio), ("mic", mic)):
            (self.folder / f"{key}-mode.txt").write_text(value + "\n", encoding="utf-8-sig")

    def read(self, name):
        return (self.folder / name).read_text(encoding="utf-8")

    def test_app_sync_manual_and_continuous(self):
        tracks = {"out": track(transcribe.Segment(0, RATE, "out", "决定周五上线。", speaker=1)),
                  "mic": track()}
        for mode, app in (("zoom", "Zoom"), ("teams", "Teams"), ("tencent", "腾讯会议"), ("feishu", "飞书会议")):
            for mic in (mode + "-sync", "manual", "continuous"):
                with self.subTest(mode=mode, mic=mic):
                    self.mode(mode, mic)
                    transcribe.publish(self.folder, tracks, [])
                    header, rows = minutes.read_transcript(self.folder)
                    self.assertEqual([r.speaker for r in rows], ["发言人1"])
                    for text in (self.read("transcript.md"), self.read("draft.md"), minutes.render(header, [], True),
                                 online.markdown(self.doc, "test", rows, header),
                                 report.render(self.folder, self.doc, "codex").read_text(encoding="utf-8")):
                        self.assertIn(f"所选 {app} 进程及其子进程", text)
                        self.assertNotIn("所选播放设备", text)
                        self.assertEqual("Zoom" in text, mode == "zoom")
                        self.assertEqual(f"确认 {app} 已取消静音" in text, mic.endswith("-sync"))
                        self.assertEqual("状态不明时" in text, mic.endswith("-sync"))
                        self.assertEqual("不自动跟随会议静音" in text, mic == "manual")
                        self.assertEqual("麦克风仍会录音" in text, mic == "continuous")
            self.mode(mode, mode + "-sync")
            transcribe.publish(self.folder, {"out": track(), "mic": track()}, [])
            self.assertIn(f"核对 {app} 静音状态", self.read("transcript.md"))

    def test_room_fallback_is_never_assigned_to_recorder(self):
        self.mode("room", "room")
        mic = track(transcribe.Segment(0, RATE, "room", "决定周五上线。"))
        transcribe.publish(self.folder, {"mic": mic}, [])
        header, records = minutes.read_transcript(self.folder)
        self.assertEqual([r.speaker for r in records], ["现场发言"])
        with patch.object(minutes, "infer", return_value="结论|周五上线。|1") as model:
            self.assertEqual(minutes.run(self.folder), 0)
            minutes.extract(self.folder, records, merging=True)
            for call in model.call_args_list:
                self.assertIn("现场讨论", call.args[1])
                self.assertNotRegex(call.args[1], r"麦克风本人|本人|会议声|远端")
        (self.folder / "会议录像.mp4").write_bytes(b"stale")
        (self.folder / "会议录音.m4a").write_bytes(b"test")
        for kind, doc in (("local", None), ("extract", None), ("codex", self.doc)):
            if kind == "extract":
                (self.folder / "会议纪要.md").unlink()
            html = report.render(self.folder, doc, kind).read_text(encoding="utf-8")
            self.assertIn("<option>现场发言</option>", html)
            self.assertIn("会议录音.m4a", html)
            self.assertNotIn("会议录像.mp4", html)
            self.assertNotRegex(html, r"<option>我</option>|会议声|远端|播放设备|\*\*现场发言\*\*")
        self.assertIn("现场讨论 1 段", "\n".join(header))
        self.assertNotIn("或录屏", online.markdown(self.doc, "test", records, header))

    def test_room_silence_and_warning(self):
        self.mode("room", "room")
        warning = "测试麦克风连接提示。"
        transcribe.write(self.folder / "mic-warning.txt", warning)
        transcribe.publish(self.folder, {"mic": track()}, [])
        html = report.render(self.folder, None, "extract").read_text(encoding="utf-8")
        for text in (html, self.read("transcript.md"), self.read("draft.md")):
            self.assertIn("未识别出现场发言", text)
            self.assertNotRegex(text, r"两路|会议声|远端|播放设备")
            self.assertEqual(text.count(warning), 1)

    def test_room_online_prompt_and_merge_exclude_other_sources(self):
        self.mode("room", "room")
        mic = track(*[transcribe.Segment(i*RATE, (i+1)*RATE, "room", "决定周五上线。" * 20, speaker=i+1)
                      for i in range(3)])
        transcribe.publish(self.folder, {"mic": mic}, [])
        prompts = []

        def fake(args, **opts):
            self.assertNotIn("--image", args)
            text = opts["input"].decode("utf-8")
            prompts.append(text)
            self.assertIn("本次为现场讨论", text)
            self.assertNotRegex(text, r"麦克风本人|远端|会议声|截图")
            result = self.doc.copy()
            if "每行是一个发言数组" in text:
                result["decisions"] = [dict(text="周五上线。", refs=[json.loads(text.splitlines()[-1])[0]])]
            else:
                result["decisions"] = json.loads(text.splitlines()[-1])["decisions"]
            return SimpleNamespace(returncode=0, stdout=json.dumps(result).encode(), stderr=b"model: test\n")

        with patch.object(online, "find_codex", return_value="stub"), patch.object(subprocess, "run", fake), \
             patch.object(online, "MAX_INPUT", 365):
            with self.assertRaises(ValueError):
                vision.summarize(self.folder, [], ["stale image"])
            online.generate(self.folder, frames=["stale image"])
        self.assertEqual(len(prompts), 3)
        self.assertIn("请合并去重", prompts[-1])
        self.assertIn("现场讨论", self.read("会议纪要.md"))


if __name__ == "__main__":
    unittest.main()
