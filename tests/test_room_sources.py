"""Room microphone and explicit application, desktop or monitor selection.

Use only pre-generated slides and sound under tests/. No real windows or model calls.
"""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import library_index
import live_frames
from live_meeting import LiveSession
import media
import online
import pipeline
import relisten_audio
import report
import session_layout as layout
import transcribe


SOURCES = {"window": "指定应用窗口", "desktop": "整个桌面", r"\\.\DISPLAY12": "所选显示器"}


class RoomSourceTest(unittest.TestCase):
    def setUp(self):
        tests = Path(__file__).resolve().parent
        self.root = Path(self.enterContext(TemporaryDirectory(dir=tests)))
        self.folder = f = self.root / "录音记录" / "2026-12-28_10-00-00"
        shutil.copytree(tests/"combined-fixture"/"录音记录"/f.name, f,
                        ignore=shutil.ignore_patterns("frames", "STOP", "*.mp4", "*.m4a", "*.out.wav"))
        for key, value in {"audio-mode": "room", "mic-mode": "room", "summary-mode": "combined",
                           "live-mode": "combined", "live-visual": "on", "session": "DO_NOT_COPY_WINDOW_TITLE"}.items():
            self.save(key, value)

    def save(self, key, value):
        transcribe.write(self.folder/(key+".txt"), value)

    def select(self, mode):
        self.save("room-video", mode)
        self.save("video-mode", mode)

    def test_pair_required_and_no_freeform_window_title(self):
        f = self.folder
        for mode in ("", "off", "device", "display", "Desktop", "window:123", "Zoom - Notes",
                     "desktop\nwindow", r"\\.\DISPLAY", r"\\.\DISPLAY-1", r"\\.\DISPLAY1\x",
                     r"\\.\display1", r"\\.\DISPLAY１", r"\\.\DISPLAY" + "1"*40):
            with self.subTest(invalid=mode):
                self.select(mode)
                self.assertEqual(layout.room_video(f), "")
                self.assertIsNone(live_frames._scope(f))
                self.assertIsNone(relisten_audio.screen_scope(f))
        for mode in SOURCES:
            self.select(mode)
            self.save("audio-mode", "device")
            self.assertEqual(layout.room_video(f), "")
            self.assertIsNone(relisten_audio.screen_scope(f))
            self.assertIsNone(live_frames._scope(f))
            self.assertFalse(layout.video_allowed(f, legacy=True))
            (f/"room-video.txt").unlink()
            # A display is an existing online mode. The other two are room-only.
            self.assertEqual(layout.video_allowed(f, legacy=True), mode.startswith(r"\\.\DISPLAY"))
            self.save("audio-mode", "room")
            self.save("room-video", "zoom")
            self.assertIsNone(relisten_audio.screen_scope(f))
            (f/"room-video.txt").unlink()
            self.assertIsNone(relisten_audio.screen_scope(f))
            self.assertIsNone(live_frames._scope(f))

    def test_live_capture_refuses_changed_selection(self):
        f = self.folder
        for mode in SOURCES:
            with self.subTest(mode=mode):
                self.select(mode)
                self.assertEqual(live_frames._scope(f)[:2], ("room", mode))
                pics = LiveSession(f, self.root).pictures
                self.assertTrue(pics.allowed())
                batch = pics.sample(0, 30)
                self.assertTrue(batch)
                self.select("window" if mode == "desktop" else "desktop")
                self.assertFalse(pics.allowed())
                self.assertEqual(pics.submit(batch), [])

    def test_mic_video_export_replay_and_local_scope_labels(self):
        f = self.folder
        (f/"STOP").touch()
        tracks = {"mic": SimpleNamespace(duration=30*transcribe.RATE, speaker_warning="", peak=.25, segments=[
            transcribe.Segment(0, transcribe.RATE, "room", "演示计划。", speaker=1)])}
        self.assertFalse(list((f/"audio").glob("*.out.wav")))
        screen = (f/"screen.mkv").read_bytes()
        for mode, label in SOURCES.items():
            with self.subTest(mode=mode):
                self.select(mode)
                self.assertEqual(relisten_audio.screen_scope(f), ("room", mode))
                for summary in ("visual", "workbuddy-visual", "claude-visual", "local", "audio"):
                    self.save("summary-mode", summary)
                    self.assertEqual(pipeline.visual_requested(f), summary.endswith("visual"))
                transcribe.publish(f, tracks, [])
                (f/media.VIDEO).unlink(missing_ok=True)
                (f/"screen.mkv").write_bytes(screen)  # Consumed after muxing.
                self.assertEqual(media.assemble(f), [])
                self.assertGreater((f/media.VIDEO).stat().st_size, 1000)
                page = report.render(f, None, "local").read_text(encoding="utf-8")
                index = library_index.build(f.parent).read_text(encoding="utf-8")
                for output in (page, index, (f/"transcript.md").read_text(encoding="utf-8")):
                    self.assertIn(label, output)
                    self.assertNotIn("DO_NOT_COPY_WINDOW_TITLE", output)
                    self.assertNotIn(r"\\.\DISPLAY", output)
                self.assertIn('src="会议录像.mp4"', page)
                self.assertIn('src="会议录音.m4a"', page)
                self.save("audio-mode", "device")
                self.save("summary-mode", "visual")
                self.assertFalse(pipeline.visual_requested(f))
                self.assertFalse(library_index._entry(f)["video"])
                self.assertNotIn('src="会议录像.mp4"', report.render(f, None, "local").read_text(encoding="utf-8"))
                self.save("audio-mode", "room")
                self.save("room-video", "off")
                self.assertNotIn('src="会议录像.mp4"', report.render(f, None, "local").read_text(encoding="utf-8"))
                self.assertFalse(library_index._entry(f)["video"])

    def test_transcript_visual_agent_receives_only_safe_scope_label(self):
        f = self.folder
        (f/"STOP").touch()
        self.save("summary-mode", "visual")
        self.select("desktop")
        self.assertEqual(media.assemble(f), [])
        frames, warning = pipeline.prepare_frames(f)
        self.assertEqual(warning, "")
        self.assertTrue(frames)
        transcribe.write(f/"transcript.md", "- [00:00:01] **发言人1**　演示计划。")
        doc = dict(title="计划", overview="核对计划。", topics=[], actions=[], questions=[],
                   decisions=[dict(text="演示计划", refs=[1], frames=[1])],
                   visuals=[dict(id=1, title="计划", caption="安排", discussion="核对计划。", refs=[1])])
        for mode, label in SOURCES.items():
            self.select(mode)
            with patch.object(online, "find_codex", return_value="stub"), \
                 patch.object(online, "invoke", return_value=(doc, "stub")) as rpc:
                online.generate(f, frames)
                self.assertIn(label, rpc.call_args.args[1] + rpc.call_args.kwargs["instructions"])
                self.assertNotIn("DO_NOT_COPY_WINDOW_TITLE", repr(rpc.call_args))
                self.assertNotIn("DISPLAY12", repr(rpc.call_args))


if __name__ == "__main__":
    unittest.main()
