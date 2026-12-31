"""Synthetic room microphone, single-window recording and illustrated minutes."""
from array import array
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import learning
import library_index
import media
import online
import pipeline
import report
import session_layout as layout
import summary_agents
import vision
from transcribe import write


class RoomVideoMediaTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir=Path(__file__).resolve().parent)))
        self.public = self.root / "录音记录" / "2026-12-25_10-00-00"
        self.folder = self.public / layout.DATA
        self.folder.mkdir(parents=True)
        (self.folder / layout.MARKER).write_bytes(layout.VERSION)
        transcript = "- [00:00:01] **发言人1**　交付日改到周五。"
        for name, text in {
            "session.txt": "synthetic", "STOP": "", "audio-mode.txt": "room", "mic-mode.txt": "room",
            "video-mode.txt": "zoom", "room-video.txt": "zoom", "summary-mode.txt": "visual",
            "transcript.md": transcript, "transcript.raw.md": transcript,
            "asr-review.json": '{"version":1,"status":"ok","agreed":[1],"items":[]}',
        }.items():
            write(layout.file_at(self.folder, name), text)
        self.doc = dict(title="排期", overview="确定交付日期。", topics=[], actions=[], questions=[],
                        decisions=[dict(text="周五交付", refs=[1], frames=[1])],
                        visuals=[dict(id=1, title="排期表", caption="周五", discussion="确认交付。", refs=[1])])

    def ffmpeg(self, *args):
        return subprocess.run([media.FFMPEG, "-nostdin", "-hide_banner", *args], cwd=self.folder,
                              creationflags=media.FLAGS, capture_output=True, check=True, timeout=30)

    def test_export_is_mic_only_with_playable_window_and_extractable_slide(self):
        audio = self.folder / "audio"
        audio.mkdir()
        # A stale output track and an audio stream in the input container must both be ignored.
        for source, hz in (("mic", 810), ("out", 440)):
            self.ffmpeg("-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=16000:duration=4.25",
                        f"audio/000000.{source}.wav")
        (audio / "000000.ready").touch()
        slide = "color=white:size=640x360:rate=10:duration=4,drawbox=50:20:240:16:navy:fill"
        slide += "".join(f",drawbox=100:{80+i*35}:{120+40*i}:15:teal:fill" for i in range(7))
        self.ffmpeg("-f", "lavfi", "-i", slide, "-f", "lavfi", "-i", "sine=frequency=330:duration=4",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "screen.mkv")
        write(self.folder / "screen-offset.txt", ".25")
        self.assertEqual(media.assemble(self.folder), [])
        for name in (media.AUDIO, media.VIDEO):
            pcm = array("h", self.ffmpeg("-i", self.public/name, "-map", "0:a", "-f", "s16le", "-").stdout)
            self.assertAlmostEqual(len(pcm)/media.RATE, 4.25, delta=.07)
            span = pcm[media.RATE:2*media.RATE]
            self.assertAlmostEqual(sum(a < 0 <= b for a, b in zip(span, span[1:])), 810, delta=5)
        frames, warning = pipeline.prepare_frames(self.folder)
        self.assertEqual(warning, "")
        self.assertEqual(len(frames), 1)
        self.assertGreaterEqual(frames[0]["sec"], .24)
        self.assertTrue(frames[0]["path"].read_bytes().startswith(b"\xff\xd8"))
        page = report.render(self.folder, None, "local").read_text(encoding="utf-8")
        for item in ("现场讨论", "Zoom 窗口录屏", 'src="会议录像.mp4"', 'src="会议录音.m4a"'):
            self.assertIn(item, page)
        self.doc["visuals"][0]["sec"] = frames[0]["sec"]
        data = dict(self.doc, figures=[], audio_evidence=[
            dict(clock="00:00:01", speaker="发言人1", text="交付日改到周五。")])
        illustrated = report.render(self.folder, data, "audio").read_text(encoding="utf-8")
        for item in ("Codex 原音图文整理", "排期表", "data:image/jpeg;base64,", 'src="会议录像.mp4"'):
            self.assertIn(item, illustrated)
        index = library_index.build(self.public.parent).read_text(encoding="utf-8")
        self.assertIn("Zoom 窗口录屏", index)
        self.assertEqual(library_index._entry(self.public)["source"], "现场讨论")

    def frame(self):
        path = self.folder / "frames" / "frame-0001.jpg"
        path.parent.mkdir()
        path.write_bytes(b"\xff\xd8\xffsynthetic\xff\xd9")
        return [dict(id=1, sec=1, path=path)]

    def test_matching_room_window_all_agents_and_local_learning(self):
        frames = self.frame()
        for app in ("zoom", "teams", "tencent", "feishu"):
            write(self.folder / "room-video.txt", app)
            write(self.folder / "video-mode.txt", app)
            for mode in ("visual", "workbuddy-visual", "claude-visual", "codex", "workbuddy", "claude"):
                write(self.folder / "summary-mode.txt", mode)
                self.assertEqual(pipeline.visual_requested(self.folder), mode.endswith("visual"), (app, mode))
        for agent in ("workbuddy", "claude"):
            write(self.folder / "summary-mode.txt", f"{agent}-visual")
            with patch.object(summary_agents, "locate", return_value=["synthetic"]), \
                 patch.object(summary_agents.Client, "_run", autospec=True,
                              side_effect=[({"ready": True}, "probe"), (self.doc, "demo")]) as rpc:
                doc = online.generate(self.folder, frames, agent=agent)
                prompt = rpc.call_args.args[1]
                self.assertIn(online.ROOM_RULES, prompt)
                self.assertNotIn("“我”是麦克风本人", prompt)
                self.assertEqual(rpc.call_args.args[2], [frames[0]["path"].read_bytes()])
            page = report.render(self.folder, doc, agent).read_text(encoding="utf-8")
            self.assertIn("data:image/jpeg;base64,", page)
            self.assertIn("排期表", page)
        with patch("framewords.read_frames", return_value=[]) as ocr:
            learning.finish(self.folder, frames, self.root)
            ocr.assert_called_once_with(self.folder, frames)

    def test_codex_text_only_interval_and_visual_merge_keep_shared_microphone(self):
        chunks = [([], {1}, "发言人1"), ([1], {1}, "发言人1")]
        with patch.object(online, "find_codex", return_value="stub"), \
             patch.object(vision, "partition", return_value=chunks), \
             patch.object(online, "invoke", return_value=(self.doc, "demo")) as rpc:
            online.generate(self.folder, self.frame())
        self.assertEqual(rpc.call_count, 3)
        self.assertTrue(rpc.call_args_list[0].kwargs["room"])
        for call in rpc.call_args_list[1:]:
            self.assertIn(online.ROOM_RULES, call.kwargs["instructions"])
        self.assertTrue(rpc.call_args.args[2])

    def test_old_or_mismatched_room_never_uses_stale_media(self):
        frames = self.frame()
        (self.public / media.VIDEO).write_bytes(b"stale")
        (self.folder / "screen.mkv").write_bytes(b"stale")
        self.doc["visuals"][0]["sec"] = 1
        write(self.folder / "summary.json", json.dumps(self.doc))
        for marker, window in ((None, "zoom"), ("teams", "zoom"), ("device", "device"), ("zoom", "off")):
            if marker:
                write(self.folder / "room-video.txt", marker)
            else:
                (self.folder / "room-video.txt").unlink()
            write(self.folder / "video-mode.txt", window)
            with patch.object(media, "_audio", return_value=1), patch.object(media, "_video") as video:
                self.assertEqual(media.assemble(self.folder), [])
                video.assert_not_called()
            for mode in ("workbuddy-visual", "claude-visual", "visual"):
                write(self.folder / "summary-mode.txt", mode)
                self.assertFalse(pipeline.visual_requested(self.folder))
            with self.assertRaises(ValueError):
                vision.summarize(self.folder, [], frames)
            with patch("framewords.read_frames") as ocr:
                learning.finish(self.folder, frames, self.root)
                ocr.assert_not_called()
            page = report.render(self.folder, self.doc, "codex").read_text(encoding="utf-8")
            self.assertNotIn('src="会议录像.mp4"', page)
            self.assertNotIn("data:image/jpeg;base64,", page)
            entry = library_index._entry(self.public)
            self.assertFalse(entry["video"])
            self.assertNotIn(("关键画面", 1), entry["counts"])


if __name__ == "__main__":
    unittest.main()
