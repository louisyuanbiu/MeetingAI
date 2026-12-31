"""Synthetic recording sessions only. No microphone, online service, or UI launch."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave
import shutil

import learning
import online
import pipeline
import relisten


class AutomaticAudioTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "models").mkdir()
        self.folder = f = self.root / "录音记录" / "2026-09-09_10-00-00"
        (f / "audio").mkdir(parents=True)
        for name, value in {
            "session.txt": "synthetic", "summary-mode.txt": "audio", "audio-mode.txt": "room",
            "transcript.md": "- [00:00:00] 现场发言　仅供本机核对的内容。",
            "draft.md": "本机草稿", "AUTO_AUDIO": "", "STOP": "",
        }.items():
            (f / name).write_text(value, encoding="utf-8")
        with wave.open(str(f / "audio" / "000000.mic.wav"), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(b"\x64\x00" * 16000)
        (f / "audio" / "000000.ready").touch()

        self.enterContext(patch.object(pipeline, "ROOT", self.root))
        self.worker = self.enterContext(patch.object(pipeline, "run_worker", return_value=0))
        self.learn = self.enterContext(patch.object(learning, "finish", return_value=None))
        self.find = self.enterContext(patch.object(online, "find_codex", return_value="synthetic"))
        self.text_call = self.enterContext(patch.object(online, "generate"))
        self.rpc = self.enterContext(patch.object(relisten.codex_audio, "ask"))
        self.native_launch = pipeline.show_report
        self.start = self.enterContext(patch.object(pipeline, "show_report"))
        self.export = self.enterContext(patch.object(pipeline, "export_media", side_effect=self.make_media))
        self.responses()

    def make_media(self, folder):
        (folder / "会议录音.m4a").write_bytes(b"fixture")

    def responses(self):
        speech = {"index": 1, "kind": "speech",
                  "notes": [{"at": 0, "detail": "清点了37个蓝色盒子和9个白色盒子。"}]}
        figure = dict(topic=1, kind="bars", title="盒子数量", unit="个",
                      items=[dict(label=name, value=value, hint="", refs=[1])
                             for name, value in (("蓝色盒子", "37"), ("白色盒子", "9"))])
        result = dict(title="清点结果", overview="已完成清点。",
                      topics=[dict(title="盒子", summary=speech["notes"][0]["detail"], refs=[1])],
                      actions=[], decisions=[], questions=[], figures=[figure])
        self.rpc.side_effect = [({"clips": [speech]}, "fake"), (result, "fake")]

    def read(self, name):
        return pipeline.read(self.folder, name)

    def run_auto(self):
        return pipeline.process(self.folder, follow=True, open_final=True)

    def assert_private(self):
        self.find.assert_not_called()
        self.rpc.assert_not_called()
        self.text_call.assert_not_called()
        self.start.assert_not_called()

    def test_html_is_published_before_launch_and_audio_only_is_sent(self):
        observed = []

        def open_html(path):
            self.learn.assert_not_called()
            observed.append((self.read("state.txt"), self.read("summary-source.txt"),
                             (Path(path) / "会议纪要.html").read_text(encoding="utf-8")))

        self.start.side_effect = open_html
        self.assertEqual(self.run_auto(), 0)
        self.assertEqual(observed[0][:2], ("done", "audio"))
        html = observed[0][2]
        self.assertIn('data-figure="bars"', html)
        self.assertIn("会议录音.m4a", html)
        self.assertIn("仅供本机核对的内容", html)
        self.assertEqual(json.loads(self.read("summary.json"))["figures"][0]["kind"], "bars")
        self.assertFalse((self.folder / "AUTO_AUDIO").exists())
        self.worker.assert_called_once_with("transcribe.py", self.folder, "--follow")
        self.learn.assert_called_once_with(self.folder, [], root=self.root)
        self.start.assert_called_once_with(self.folder)
        self.text_call.assert_not_called()
        self.assertTrue(self.rpc.call_args_list[0].args[3][0].startswith(b"RIFF"))
        self.assertEqual(self.rpc.call_count, 2)
        for call in self.rpc.call_args_list:
            self.assertNotIn("仅供本机核对的内容", call.args[1])
            self.assertNotIn("本机草稿", call.args[1])
            self.assertNotIn(str(self.folder), call.args[1])

    def test_no_launch_without_open_final(self):
        self.assertEqual(pipeline.process(self.folder, True), 0)
        self.assertEqual(self.read("summary-source.txt"), "audio")
        self.start.assert_not_called()

    def test_overview_follows_automatic_publish_manual_edit_and_restore(self):
        index = self.folder.parent/"会议纪要总览.html"
        self.assertEqual(self.run_auto(),0)
        initial = index.read_text(encoding="utf8")
        self.assertIn("清点结果",initial)
        self.assertNotIn("仅供本机核对的内容",initial)
        self.responses()
        replies = list(self.rpc.side_effect)
        replies[1][0]["title"]="第二次核对"
        self.rpc.side_effect = replies
        self.assertEqual(relisten.run(self.folder,"--send-audio",self.root),0)
        edited = index.read_text(encoding="utf8")
        self.assertIn("第二次核对",edited)
        self.assertNotIn("清点结果",edited)
        self.assertEqual(relisten.run(self.folder,"--restore",self.root),0)
        restored = index.read_text(encoding="utf8")
        self.assertIn("清点结果",restored)
        self.assertNotIn("第二次核对",restored)
        self.assertEqual(restored.count(f'href="./{self.folder.name}/会议纪要.html"'),1)

    def test_overview_conflict_never_loses_the_published_meeting(self):
        index=self.folder.parent/"会议纪要总览.html"
        index.write_text("自己的文件",encoding="utf8")
        self.assertEqual(self.run_auto(),0)
        self.assertIn("清点结果",self.read("会议纪要.html"))
        self.assertEqual(index.read_text(encoding="utf8"),"自己的文件")

    def test_duplicate_worker_cannot_relaunch_or_resend(self):
        self.assertEqual(self.run_auto(), 0)
        self.assertEqual(self.run_auto(), 0)
        self.assertEqual(self.read("state.txt"), "done")
        self.start.assert_called_once()
        self.assertEqual(self.rpc.call_count, 2)
        self.worker.assert_called_once()

    def test_interrupted_session_is_never_sent(self):
        (self.folder / "AUTO_AUDIO").unlink()
        self.assertEqual(self.run_auto(), 1)
        self.assertEqual(self.read("state.txt"), "audio_failed")
        self.assertIn("未发送原音", self.read(relisten.STATUS))
        self.assertTrue((self.folder / "会议录音.m4a").exists())
        self.assert_private()

    def test_warning_rejects_accidental_marker(self):
        (self.folder / "warning.txt").write_text("录音中断", encoding="utf8")
        self.assertEqual(self.run_auto(), 1)
        self.assert_private()

    def test_live_recording_cannot_send_or_mux(self):
        (self.folder / "STOP").unlink()
        self.assertEqual(self.run_auto(), 1)
        self.export.assert_not_called()
        self.assert_private()

    def test_user_retry_does_not_send_even_with_stale_marker(self):
        self.assertEqual(pipeline.process(self.folder, False, True), 0)
        self.assertEqual(self.read("summary-source.txt"), "local")
        self.assert_private()

    def test_local_mode_no_send_or_launch(self):
        (self.folder / "summary-mode.txt").write_text("local", encoding="utf8")
        self.assertEqual(self.run_auto(), 0)
        self.assertEqual(self.read("summary-source.txt"), "local")
        self.assert_private()

    def test_asr_failure_still_generates_final_html(self):
        self.worker.return_value = 1
        (self.folder / "transcript.md").unlink()
        self.assertEqual(self.run_auto(), 0)
        self.assertIn("Codex 原音整理", self.read("会议纪要.html"))
        self.assertIn("逐字稿未完成", self.read(relisten.STATUS))
        self.learn.assert_not_called()
        self.start.assert_called_once()

    def test_subprocess_failure_still_uses_audio(self):
        self.worker.side_effect = OSError("test")
        self.assertEqual(self.run_auto(), 0)
        self.start.assert_called_once()

    def test_launch_failure_preserves_ready_html(self):
        self.start.side_effect = OSError("test")
        self.assertEqual(self.run_auto(), 0)
        self.assertIn("未能自动打开", self.read(relisten.STATUS))
        self.assertEqual(self.read("state.txt"), "done")
        self.assertIn("Codex 原音整理", self.read("会议纪要.html"))

    def test_no_shell_association_still_keeps_document(self):
        self.start.side_effect = NotImplementedError("test")
        self.assertEqual(self.run_auto(), 0)
        self.assertIn("选择本场查看纪要", self.read(relisten.STATUS))
        self.assertEqual(self.read("state.txt"), "done")

    def test_failed_request_does_not_open_stale_files_and_can_retry_manually(self):
        (self.folder / "会议纪要.html").write_text("旧版", encoding="utf8")
        self.rpc.side_effect = online.Unavailable("服务暂不可用。")
        self.assertEqual(self.run_auto(), 1)
        self.assertEqual(self.read("state.txt"), "audio_failed")
        self.assertIn("服务暂不可用", self.read(relisten.STATUS))
        self.assertEqual(self.run_auto(), 1)
        self.assertIn("服务暂不可用", self.read(relisten.STATUS))
        self.assertIn("重试整理", self.read(relisten.STATUS))
        self.assertEqual(self.read("会议纪要.html"), "旧版")
        self.assertFalse((self.folder / "AUTO_AUDIO").exists())
        self.assertTrue((self.folder / "会议录音.m4a").is_file())
        self.assertTrue((self.folder / "audio" / "000000.mic.wav").is_file())
        self.text_call.assert_not_called()
        self.worker.assert_called_once()
        self.start.assert_not_called()
        self.responses()
        self.assertEqual(relisten.run(self.folder, "--send-audio", self.root), 0)
        self.assertEqual(self.read("state.txt"), "done")
        self.assertIn("Codex 原音整理", self.read("会议纪要.html"))

    def test_no_implicit_access_outside_session_library(self):
        (self.folder / "session.txt").unlink()
        self.assertEqual(self.run_auto(), 1)
        self.assert_private()

    def test_broken_audio_never_posts_or_opens(self):
        (self.folder / "audio" / "000000.mic.wav").unlink()
        self.assertEqual(self.run_auto(), 1)
        self.assertEqual(self.read("state.txt"), "audio_failed")
        self.assert_private()

    def setup_combined(self):
        f = self.folder
        for name, value in (("summary-mode.txt","combined"), ("AUTO_AUDIO","combined"),
                            ("audio-mode.txt","zoom"), ("video-mode.txt","zoom")):
            (f/name).write_text(value,encoding="utf-8")
        shutil.copyfile(f/"audio/000000.mic.wav",f/"audio/000000.out.wav")
        (f/"会议录像.mp4").write_bytes(b"synthetic placeholder")

    def test_automatic_combined_requires_matching_scope(self):
        self.setup_combined()
        (self.folder/"AUTO_AUDIO").write_text("")
        self.assertEqual(self.run_auto(),1)
        self.assert_private()

    def test_combined_falls_back_with_missing_or_disabled_screen(self):
        self.setup_combined()
        (self.folder/"会议录像.mp4").unlink()
        with patch("keyframes.extract") as extract:
            self.assertEqual(self.run_auto(),0)
            extract.assert_not_called()
        self.assertIn("没有可用的录像", self.read("会议纪要.html"))
        self.assertEqual(self.read("visual-count.txt"),"0")
        self.assertEqual(self.rpc.call_count,2)
        self.start.assert_called_once_with(self.folder)

    def test_combined_ignores_stale_screen_for_room(self):
        self.setup_combined()
        (self.folder/"audio-mode.txt").write_text("room")
        with patch("keyframes.extract") as extract:
            self.assertEqual(self.run_auto(),0)
            extract.assert_not_called()
        self.assertNotIn("visuals",json.loads(self.read("summary.json")))
        self.assertNotIn("会议录像.mp4",self.read("会议纪要.html"))

    def test_vision_failure_reuses_listening_pass(self):
        self.setup_combined()
        with patch("keyframes.extract", return_value=[dict(id=1)]), \
             patch("audio_vision.summarize", side_effect=ValueError("bad refs")):
            self.assertEqual(self.run_auto(),0)
        self.assertIn("画面核对未完成",self.read("会议纪要.html"))
        self.assertEqual(self.rpc.call_count,2)
        self.assertEqual(self.read("visual-count.txt"),"0")
        self.start.assert_called_once_with(self.folder)

    def test_native_report_launch_only(self):
        self.assertEqual(self.run_auto(),0)
        with patch("subprocess.Popen") as run, patch.object(os,"startfile") as external:
            self.native_launch(self.folder)
            external.assert_not_called()
            self.assertEqual(run.call_args.args[0], [str(self.root/"bin"/"MeetingAI.exe"),"--report",self.folder.name])

    def test_new_frames_only_published_and_learned(self):
        self.setup_combined()
        folder = self.folder
        (folder/"frames").mkdir()
        frames=[]
        for number in [1,2]:
            path=folder/"frames"/f"frame-{number:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff"+bytes([number])*120+b"\xff\xd9")
            frames.append({"id":number, "path":path, "sec":number/5})
        self.text_call.assert_not_called()
        picture=dict(id=2,title="样品统计",caption="蓝色盒子",discussion="完成清点",refs=[1])
        result=dict(title="清点结果",overview="已完成清点。",visuals=[picture],
                    topics=[dict(title="样品",summary="清点了蓝色盒子。",refs=[1],frames=[2])],
                    actions=[],decisions=[],questions=[],figures=[])
        with patch("keyframes.extract",return_value=frames) as extract, \
             patch("online.invoke",return_value=(result,"fake")) as invoke:
            self.assertEqual(self.run_auto(),0)
            extract.assert_called_once_with(folder)
        self.assertEqual(len(invoke.call_args.kwargs["attachments"]),2)
        self.assertNotIn("仅供本机核对",invoke.call_args.args[1])
        self.learn.assert_called_once_with(folder,[frames[1]],root=self.root)
        self.assertEqual(self.rpc.call_count,1)
        self.assertEqual(self.read("visual-count.txt"),"1")
        self.assertIn("Codex 原音图文整理",self.read("会议纪要.html"))
        self.assertIn('id="frame-2"',self.read("会议纪要.html"))
        self.assertNotIn('id="frame-1"',self.read("会议纪要.html"))
        self.start.assert_called_once_with(folder)


if __name__ == "__main__":
    unittest.main()
