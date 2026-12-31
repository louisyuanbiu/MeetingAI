"""Synthetic local recordings and mocked online calls only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

import minutes
import online
import pipeline
import report
import session_layout as layout
from transcribe import write


class RecordOnlyTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory(prefix="无模型 回放 ", dir=Path(__file__).resolve().parent))
        self.root = Path(tmp)
        self.public = self.root / "录音记录" / "2026-12-29_11-30-00"
        self.folder = f = self.public / layout.DATA
        (f / "audio").mkdir(parents=True)
        (f / layout.MARKER).write_bytes(layout.VERSION)
        for name, value in {"session.txt": "test", "audio-mode.txt": "room",
                            "video-mode.txt": "off", "summary-mode.txt": "local", "STOP": ""}.items():
            write(f / name, value)
        with wave.open(str(f / "audio/000000.mic.wav"), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(b"\x34\x00" * 16000)
        (f / "audio/000000.ready").touch()
        self.enterContext(patch.object(pipeline, "ROOT", self.root))
        for obj, name in ((online, "generate"), (online, "find_codex"), (pipeline, "show_report")):
            forbidden = self.enterContext(patch.object(obj, name, side_effect=AssertionError))
            self.addCleanup(forbidden.assert_not_called)

    def test_wait_for_stop_export_and_retry_after_install(self):
        f = self.folder
        (f / "STOP").unlink()

        def stop(seconds):
            self.assertFalse((self.public / "会议录音.m4a").exists())
            (f / "STOP").touch()

        with patch.object(pipeline.time, "sleep", side_effect=stop) as tick:
            self.assertEqual(pipeline.process(self.public, True), 0)
            tick.assert_called()
        self.assertEqual(pipeline.read(f, "state.txt"), "recorded")
        self.assertEqual(pipeline.read(f, "summary-source.txt"), "recorded")
        self.assertFalse((self.root / "models").exists())
        self.assertFalse((self.public / "逐字稿.md").exists())
        self.assertTrue((f / "audio/000000.mic.wav").is_file())
        self.assertIn(b"ftyp", (self.public / "会议录音.m4a").read_bytes()[:32])
        html = pipeline.read(self.public, "会议纪要.html")
        self.assertIn('src="会议录音.m4a"', html)
        self.assertIn("playback-rate", html)
        self.assertIn("模型下载管理器.exe", html)
        self.assertNotIn("未识别出发言", html)
        self.assertIn("查看会议回放", pipeline.read(self.public.parent, "会议纪要总览.html"))

        # On retry the ASR worker produces a fresh transcript and draft. Local
        # minutes are still optional, so the playback page must allow excerpts.
        (self.root / "models").mkdir()
        def worker(name, folder):
            if name == "transcribe.py":
                write(self.public / "逐字稿.md", "- [00:00:00] 现场发言　周五提交。")
                write(f / "draft.md", "## 讨论摘录\n- [00:00:00] 现场发言　周五提交。")
                return 0
            self.assertEqual(name, "minutes.py")
            return minutes.run(folder)
        with patch.object(pipeline, "run_worker", side_effect=worker), \
             patch.object(minutes, "MODEL", self.root / "absent.gguf"):
            self.assertEqual(pipeline.process(self.public, False), 2)
        self.assertEqual(pipeline.read(f, "state.txt"), "fallback")
        self.assertEqual(pipeline.read(f, "summary-source.txt"), "extract")
        self.assertIn("周五提交", pipeline.read(self.public, "会议纪要.html"))

    def test_no_transcript_upload_or_replacement_without_asr(self):
        f = self.folder
        (self.root / "models").mkdir()
        (self.root / "models/tokens.txt").touch()
        write(f / "summary-source.txt", "local")
        write(self.public / "逐字稿.md", "previous transcript")
        write(self.public / "会议纪要.html", "previous report")
        write(f / "会议纪要.md", "previous notes")
        for mode in ("codex", "visual", "workbuddy", "claude-visual"):
            with self.subTest(mode=mode), patch.object(pipeline, "export_media") as export:
                write(f / "summary-mode.txt", mode)
                write(f / "AUTO_AGENT", mode)
                write(f / "AUTO_AUDIO", "combined")
                self.assertEqual(pipeline.process(f, True, True, True), 0)
                export.assert_called_once()
                self.assertEqual(pipeline.read(f, "state.txt"), "recorded")
                self.assertFalse((f / "AUTO_AGENT").exists())
                self.assertFalse((f / "AUTO_AUDIO").exists())
                self.assertEqual(pipeline.read(f, "summary-mode.txt"), "local")
                self.assertEqual(pipeline.read(f, "summary-source.txt"), "local")
                self.assertEqual(pipeline.read(self.public, "逐字稿.md"), "previous transcript")
                self.assertEqual(pipeline.read(self.public, "会议纪要.html"), "previous report")
                self.assertEqual(pipeline.read(f, "会议纪要.md"), "previous notes")

    def test_only_explicit_voice_modes_can_enter_original_audio_flow(self):
        for mode in pipeline.VOICE_MODES:
            write(self.folder / "summary-mode.txt", mode)
            with patch.object(pipeline, "finish_audio", return_value=0) as finish:
                self.assertEqual(pipeline.process(self.folder, True), 0)
                finish.assert_called_once_with(self.folder, False, False, None)
                finish.reset_mock()
                with patch.object(pipeline, "export_media"):
                    self.assertEqual(pipeline.process(self.folder, False), 0)
                finish.assert_not_called()

    def test_player_ignores_old_text_and_unselected_screen(self):
        write(self.public / "逐字稿.md", "private transcript")
        write(self.folder / "draft.md", "private draft")
        write(self.folder / "summary-warning.txt", "private summary")
        write(self.folder / "media-warning.txt", "录屏提前结束")
        (self.public / "会议录像.mp4").write_bytes(b"fixture")
        (self.public / "会议录音.m4a").write_bytes(b"fixture")
        html = report.render_recording(self.folder).read_text(encoding="utf-8")
        self.assertIn("会议录音.m4a", html)
        self.assertIn("录屏提前结束", html)
        self.assertNotIn("会议录像.mp4", html)
        self.assertNotIn("private", html)
        for name in ("video-mode.txt", "room-video.txt"):
            write(self.folder / name, "window")
        html = report.render_recording(self.folder).read_text(encoding="utf-8")
        self.assertIn('src="会议录像.mp4"', html)
        self.assertIn('data-media="audio"', html)


if __name__ == "__main__":
    unittest.main()
