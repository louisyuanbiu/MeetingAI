"""Synthetic room microphone + meeting-window capture. No recorder or network."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import audio_vision
import live_frames
import live_meeting
from minutes import Record
import relisten
import relisten_publish


class RoomWindowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = f = self.root/"录音记录"/"2026-12-28_10-00-00"
        synthetic = Path(__file__).parent/"combined-fixture"/"录音记录"/f.name
        shutil.copytree(synthetic, f, ignore=shutil.ignore_patterns("frames", "STOP", "*.m4a", "*.out.wav"))
        for key, value in {"audio-mode": "room", "room-video": "zoom", "mic-mode": "room",
                           "summary-mode": "combined", "live-mode": "combined", "live-visual": "on"}.items():
            (f/(key+".txt")).write_text(value)
        self.marker = f/"room-video.txt"
        self.live = live_meeting.LiveSession(f, self.root)
        self.live.owner = os.getpid()
        self.live.exe = "mock"
        self.record = Record("00:00:12", "", "补充边界测试。", "原音", "补充边界测试。")
        shot = dict(id=2, title="发布检查", caption="核对延迟和错误数。", discussion="补充边界测试。", refs=[1])
        brief = dict(title="测试", summary=self.record.text, decisions=[], actions=[], pictures=[shot])
        self.edition = dict(title="发布检查", overview="补充边界测试。", figures=[], visuals=[shot],
                            topics=[dict(title="测试", summary=self.record.text, refs=[1], frames=[2])],
                            decisions=[], actions=[], questions=[])
        clip = dict(index=1, kind="speech", notes=[dict(at=12, detail=self.record.text)])
        self.ask = self.enterContext(patch("codex_audio.ask", return_value=(dict(clips=[clip], brief=brief), "mock")))
        self.invoke = self.enterContext(patch("online.invoke", return_value=(self.edition, "mock")))
        self.enterContext(patch("online.find_codex", return_value="mock"))

    def test_live_room_reuses_microphone_and_picture_evidence(self):
        f = self.folder
        self.live.next_batch()
        self.assertEqual(len(self.ask.call_args.kwargs["images"]), 3)
        self.assertIn("共用麦克风", self.ask.call_args.args[1])
        self.assertEqual(self.ask.call_args.args[3], [(f/"audio"/"000000.mic.wav").read_bytes()])
        self.assertEqual(self.live.notes[0]["pictures"][0]["id"], 2)
        self.assertTrue((f/"live-frames"/"frame-0002.jpg").is_file())
        (f/"STOP").touch()
        # Only the middle page was selected. It now becomes final frame 1.
        self.edition["topics"][0]["frames"] = [1]
        self.edition["visuals"] = []
        learned = []
        relisten.generate_locked(f, lambda _: None, combined=True, live=self.live, learning_frames=learned)
        self.ask.assert_called_once()
        self.invoke.assert_called_once()
        self.assertEqual(self.invoke.call_args.kwargs["attachments"], [])
        self.assertIn("已核对画面表", self.invoke.call_args.args[1])
        self.assertEqual([row["id"] for row in learned], [1])
        self.assertIn("data:image/jpeg;base64,", (f/"会议纪要.html").read_text(encoding="utf-8"))

    def test_manual_relisten_extracts_window_and_embeds_in_report(self):
        f = self.folder
        (f/"STOP").touch()
        self.assertEqual(relisten.run(f, "--send-combined", self.root), 0)
        self.ask.assert_called_once()
        self.assertEqual(self.ask.call_args.args[3], [(f/"audio"/"000000.mic.wav").read_bytes()])
        self.assertIn("共用麦克风", self.invoke.call_args.kwargs["instructions"])
        self.assertEqual(len(self.invoke.call_args.kwargs["attachments"]), 3)
        doc = json.loads((f/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual([v["id"] for v in doc["visuals"]], [2])
        html = (f/"会议纪要.html").read_text(encoding="utf-8")
        for item in ("现场讨论", "Zoom", "data:image/jpeg;base64,", "核对延迟和错误数"):
            self.assertIn(item, html)

    def test_only_matching_client_window_is_allowed(self):
        f = self.folder
        for client in ("zoom", "teams", "tencent", "feishu"):
            self.marker.write_text(client)
            (f/"video-mode.txt").write_text(client)
            self.assertEqual(live_frames._scope(f)[:2], ("room", client))
            self.assertTrue(live_meeting.LiveSession(f, self.root).pictures.allowed())
        for video, marker in (("zoom", None), ("zoom", "teams"), ("off", "off"),
                              (r"\\.\DISPLAY1", r"\\.\DISPLAY2"), ("other", "other")):
            with self.subTest(video=video, marker=marker):
                (f/"video-mode.txt").write_text(video)
                if marker is None:
                    self.marker.unlink()
                else:
                    self.marker.write_text(marker)
                self.assertIsNone(live_frames._scope(f))
                self.assertFalse(live_meeting.LiveSession(f, self.root).pictures.active)
                self.assertEqual(relisten.screen_candidates(f, lambda _: None), (None, ""))

    def test_changed_marker_blocks_live_and_final_screens(self):
        f, pics = self.folder, self.live.pictures
        batch = pics.sample(0, 30)
        self.assertTrue(batch)
        self.marker.unlink()
        self.assertEqual(pics.submit(batch), [])
        (f/"STOP").touch()
        self.assertFalse(pics.final_frames(lambda _: None)[0])
        self.marker.write_text("zoom")
        frames, _ = relisten.screen_candidates(f, lambda _: None)
        self.assertTrue(frames)
        with self.assertRaises(ValueError):
            audio_vision.summarize("mock", f, [self.record], {"mock"}, frames, lambda _: self.marker.unlink())
        self.invoke.assert_not_called()
        with self.assertRaises(ValueError):
            relisten_publish.publish(f, self.edition, "mock", [self.record], frames=frames)
        self.assertFalse((f/"会议纪要.html").exists())
