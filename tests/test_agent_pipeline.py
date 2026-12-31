"""Synthetic end-of-meeting publishing tests. No recorder, real CLI or network."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import keyframes
import learning
import online
import pipeline
import relisten_publish
import report
import session_layout as layout
import summary_agents
from transcribe import write


class AgentPipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.public = self.root / "录音记录" / "2026-11-20_13-22-33"
        self.folder = self.public / layout.DATA
        self.folder.mkdir(parents=True)
        (self.folder / layout.MARKER).write_bytes(layout.VERSION)
        for name, value in {
            "session.txt": "synthetic", "audio-mode.txt": "zoom",
            "video-mode.txt": "zoom", "STOP": "", "state.txt": "starting",
            "transcript.md": "- [00:00:08] **我**　交付日改到周五。",
        }.items():
            write(layout.file_at(self.folder, name), value)
        self.request("workbuddy")
        self.enterContext(patch.object(pipeline, "ROOT", self.root))
        self.asr = self.enterContext(patch.object(pipeline, "run_worker", return_value=0))
        self.export = self.enterContext(patch.object(pipeline, "export_media"))
        self.open = self.enterContext(patch.object(pipeline, "show_report"))
        self.learn = self.enterContext(patch.object(learning, "finish", return_value=None))
        self.images = self.enterContext(patch.object(keyframes, "extract", return_value=[]))
        self.generate_online = online.generate
        self.send = self.enterContext(patch.object(online, "generate", side_effect=self.generate))
        self.codex = self.enterContext(patch.object(online, "find_codex", side_effect=AssertionError))
        self.addCleanup(self.codex.assert_not_called)

    def request(self, mode):
        write(self.folder / "summary-mode.txt", mode)
        write(self.folder / "AUTO_AGENT", mode)

    def read(self, name):
        return layout.file_at(self.folder, name).read_text(encoding="utf-8")

    def generate(self, folder, frames, *, output_dir, agent):
        self.assertEqual(folder, self.folder)
        self.assertFalse((folder / "AUTO_AGENT").exists())
        self.assertEqual(output_dir.parent, folder)
        self.assertEqual(agent, self.read("summary-mode.txt").removesuffix("-visual"))
        data = dict(title="发布节奏", overview="交付日调整。", topics=[], actions=[], questions=[],
                    decisions=[dict(text="周五交付", refs=[1])])
        write(output_dir / "会议纪要.md", "# 发布节奏")
        write(output_dir / "summary-model.txt", "synthetic-engine")
        write(output_dir / "summary.json", json.dumps(data, ensure_ascii=False))
        return data

    def process(self, follow=True, launch=True):
        return pipeline.process(self.public, follow, open_final=launch, live_requested=True)

    def test_automatic_summary_opens_only_after_publication(self):
        def opened(folder):
            self.assertEqual(self.read("state.txt"), "done")
            self.assertEqual(self.read("summary-source.txt"), "workbuddy")
            self.assertIn("WorkBuddy", self.read("会议纪要.html"))
        self.open.side_effect = opened
        self.assertEqual(self.process(), 0)
        self.asr.assert_called_once_with("transcribe.py", self.folder, "--follow")
        self.open.assert_called_once_with(self.folder)
        self.images.assert_not_called()
        self.assertIsNone(self.send.call_args.args[1])
        html = self.read("会议纪要.html")
        for term in ("发布节奏", "周五交付", "WorkBuddy", "synthetic-engine"):
            self.assertIn(term, html)
        self.assertNotIn("Codex", html)
        index = (self.public.parent / "会议纪要总览.html").read_text(encoding="utf-8")
        for term in ("发布节奏", "交付日调整。", "WorkBuddy"):
            self.assertIn(term, index)
        self.assertFalse((self.folder / "AUTO_AGENT").exists())
        self.assertEqual(self.process(), 0)
        self.send.assert_called_once()
        self.open.assert_called_once()

    def test_transcript_to_final_report_through_real_validation(self):
        self.send.side_effect = self.generate_online
        transcript = "交付日改到周五。"
        doc = dict(title="交付调整", overview="周五交付。", questions=[], actions=[], topics=[],
                   decisions=[dict(text="修改交付日期", refs=[1])])
        with patch.object(summary_agents, "locate", return_value=["synthetic"]) as locate, \
             patch.object(summary_agents.Client, "_run", autospec=True,
                          side_effect=[({"ready": True}, "probe"), (doc, "demo")]) as rpc:
            self.assertEqual(self.process(), 0)
            locate.assert_called_once_with("workbuddy")
            self.assertEqual(rpc.call_count, 2)
            self.assertNotIn(transcript, rpc.call_args_list[0].args[1])
            self.assertIn(transcript, rpc.call_args.args[1])
            self.assertNotIn(str(self.root), rpc.call_args.args[1])
        self.assertIn("WorkBuddy", self.read("会议纪要.md"))
        self.assertIn("修改交付日期", self.read("会议纪要.html"))
        self.assertEqual(self.read("summary-model.txt"), "demo")
        previous = self.read("会议纪要.html")
        self.request("claude")
        doc["decisions"][0]["refs"] = [888]
        with patch.object(summary_agents, "locate", return_value=["synthetic"]) as locate, \
             patch.object(summary_agents.Client, "_run", autospec=True,
                          side_effect=[({"ready": True}, "probe"), (doc, "demo")]):
            self.assertEqual(self.process(False), 1)
            locate.assert_called_once_with("claude")
        self.assertIn("核对", self.read("minutes.txt"))
        self.assertEqual(self.read("state.txt"), "agent_waiting")
        self.assertEqual(self.read("会议纪要.html"), previous)
        self.open.assert_called_once()

    def test_manual_visual_uses_only_this_runs_frames(self):
        self.request("claude-visual")
        write(self.folder / "warning.txt", "录音曾中断")
        write(self.folder / "visual-warning.txt", "上一次的警告")
        write(self.folder / "summary-warning.txt", "上一次的警告")
        (self.public / "会议录像.mp4").write_bytes(b"synthetic")
        (self.folder / "frames").mkdir()
        frames = []
        for key in (1, 2):
            path = self.folder / "frames" / f"frame-{key:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff" + bytes([key]) + b"\xff\xd9")
            frames.append(dict(id=key, sec=4*key, path=path))
        self.images.return_value = frames
        self.send.side_effect = self.generate_online
        doc = dict(title="交付排期", overview="确认交付。", topics=[], actions=[], questions=[],
                   decisions=[dict(text="周五交付", refs=[1], frames=[2])],
                   visuals=[dict(id=2, title="排期表", caption="周五", discussion="确认交付。", refs=[1])])
        with patch.object(summary_agents, "locate", return_value=["synthetic"]) as locate, \
             patch.object(summary_agents.Client, "_run", autospec=True,
                          side_effect=[({"ready": True}, "probe"), (doc, "demo")]) as rpc:
            self.assertEqual(self.process(False, False), 0)
            locate.assert_called_once_with("claude")
            self.assertEqual(rpc.call_args.args[2], [f["path"].read_bytes() for f in frames])
        self.open.assert_not_called()
        self.images.assert_called_once_with(self.folder)
        self.assertEqual(self.send.call_args.args[1], frames)
        self.learn.assert_called_once_with(self.folder, frames[1:], root=self.root)
        self.assertEqual(self.read("summary-source.txt"), "claude")
        self.assertEqual(self.read("visual-count.txt"), "1")
        html = self.read("会议纪要.html")
        for text in ("Claude Code", "排期表", "录音曾中断", 'src="data:image/jpeg;base64,'):
            self.assertIn(text, html)
        self.assertNotIn("上一次的警告", html)
        self.assertNotIn("Codex", html)

    def test_room_and_unavailable_video_send_only_text(self):
        for audio, video in (("room", "teams"), ("zoom", "off"), ("zoom", ""), ("zoom", "zoom")):
            with self.subTest(audio=audio, video=video):
                self.request("workbuddy-visual")
                write(self.folder / "audio-mode.txt", audio)
                write(self.folder / "video-mode.txt", video)
                self.send.reset_mock()
                self.assertEqual(self.process(), 0)
                self.send.assert_called_once()
                self.assertIsNone(self.send.call_args.args[1])
                self.images.assert_not_called()
        self.assertIn("没有可用的录屏", self.read("会议纪要.html"))

    def test_invalid_authorization_never_sends(self):
        for denied in ("STOP", "AUTO_AGENT", "warning.txt", "session.txt", "transcript.md", "wrong-mode"):
            with self.subTest(denied=denied):
                self.request("claude-visual")
                write(self.folder / "state.txt", "starting")
                if denied == "wrong-mode":
                    write(self.folder / "AUTO_AGENT", "claude")
                elif denied == "warning.txt":
                    write(self.folder / "warning.txt", "中断")
                else:
                    layout.file_at(self.folder, denied).unlink()
                self.assertEqual(self.process(), 1)
                self.assertEqual(self.read("state.txt"), "agent_waiting")
                self.assertIn("手动重试", self.read("minutes.txt"))
                if denied == "warning.txt":
                    (self.folder / denied).unlink()
                elif denied not in ("wrong-mode", "AUTO_AGENT"):
                    write(layout.file_at(self.folder, denied), "synthetic")
        self.send.assert_not_called()
        self.images.assert_not_called()
        self.open.assert_not_called()

    def test_mode_changed_during_preparation_never_sends(self):
        self.export.side_effect = lambda folder: write(folder / "summary-mode.txt", "codex")
        self.assertEqual(self.process(), 1)
        self.send.assert_not_called()
        self.assertFalse((self.folder / "AUTO_AGENT").exists())

    def test_asr_failure_consumes_request_without_transmission(self):
        self.asr.return_value = 1
        self.assertEqual(self.process(), 1)
        self.assertIn("转写未完成", self.read("minutes.txt"))
        self.assertFalse((self.folder / "AUTO_AGENT").exists())
        self.send.assert_not_called()

    def test_failed_visual_does_not_resend_as_text_or_replace_old_edition(self):
        self.request("workbuddy-visual")
        (self.public / "会议录像.mp4").write_bytes(b"synthetic")
        self.images.return_value = [dict(id=1, sec=5, path="synthetic")]
        previous = {"会议纪要.html": "<h1>原有纪要</h1>", "会议纪要.md": "旧版", "summary.json": "{}",
                    "summary-model.txt": "previous", "summary-source.txt": "audio", "visual-count.txt": "4",
                    "visual-warning.txt": "原有警告"}
        for name, text in previous.items():
            write(layout.file_at(self.folder, name), text)
        self.send.side_effect = online.Unavailable("登录不可用。")
        self.assertEqual(self.process(), 1)
        self.assertEqual(self.process(), 1)
        self.assertIn("登录不可用", self.read("minutes.txt"))
        self.assertEqual(self.read("state.txt"), "agent_waiting")
        self.send.assert_called_once()
        self.asr.assert_called_once()
        self.open.assert_not_called()
        self.assertEqual(previous, {name: self.read(name) for name in previous})
        self.request("claude")
        self.send.side_effect = self.generate
        self.assertEqual(self.process(False, False), 0)
        self.assertEqual(self.read("summary-source.txt"), "claude")
        relisten_publish.restore(self.folder)
        self.assertEqual(previous, {name: self.read(name) for name in previous})
        self.assertEqual(self.read("state.txt"), "done")

    def test_render_failure_does_not_publish_a_partial_edition(self):
        write(self.public / "会议纪要.html", "existing")
        write(self.folder / "会议纪要.md", "original")
        with patch.object(report, "render", side_effect=ValueError("private diagnostic")):
            self.assertEqual(self.process(), 1)
        self.assertEqual(self.read("会议纪要.html"), "existing")
        self.assertEqual(self.read("会议纪要.md"), "original")
        self.assertNotIn("private diagnostic", self.read("minutes.txt"))
        self.assertEqual(self.read("state.txt"), "agent_waiting")
        self.open.assert_not_called()

    def test_launch_failure_keeps_ready_document(self):
        self.open.side_effect = OSError()
        self.assertEqual(self.process(), 0)
        self.assertEqual(self.read("state.txt"), "done")
        self.assertIn("未能自动打开", self.read("minutes.txt"))


if __name__ == "__main__":
    unittest.main()
