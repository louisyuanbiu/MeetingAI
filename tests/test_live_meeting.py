"""Synthetic recording lifecycle. No Codex or devices are contacted."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import live_codex
import live_meeting
import online
import pipeline
import relisten
from minutes import Record


class LiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = f = self.root/'录音记录'/'2026-12-28_13-00-00'
        (f/"audio").mkdir(parents=True)
        for name, value in {"summary-mode.txt":"audio","audio-mode.txt":"room","video-mode.txt":"off",
                            "session.txt":"test","live-mode.txt":"audio","live-owner.txt":str(os.getpid())}.items():
            (f/name).write_text(value,encoding="utf8")
        self.calls=0
        self.put(0,30)
        self.enterContext(patch.object(pipeline,"ROOT",self.root))
        self.asr=self.enterContext(patch.object(pipeline,"run_worker",return_value=0))
        self.media=self.enterContext(patch.object(pipeline,"export_media"))
        self.open=self.enterContext(patch.object(pipeline,"show_report"))
        self.enterContext(patch("learning.finish"))
        self.probe=self.enterContext(patch.object(live_codex,"probe",return_value=Path("mock.exe")))
        self.hear=self.enterContext(patch.object(live_codex,"hear",side_effect=self.batch))
        self.ask=self.enterContext(patch("codex_audio.ask",side_effect=self.finish))
        self.find=self.enterContext(patch("online.find_codex",return_value=Path("manual.exe")))
        self.clock=self.enterContext(patch.object(live_meeting,"time"))
        self.clock.sleep.side_effect=self.tick
        self.fired=False
        self.control=lambda n:self.stop()

    def read(self,name):
        return pipeline.read(self.folder,name)

    def put(self,n,seconds,value=1200):
        path=self.folder/"audio"/f"{n:06d}"
        with wave.open(str(path.with_suffix(".mic.wav")),"wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes(value.to_bytes(2,"little")*(16000*seconds))
        path.with_suffix(".ready").touch()

    def stop(self,normal=True):
        if normal:
            (self.folder/'AUTO_AUDIO').touch()
        (self.folder/'STOP').touch()
        self.fired=True

    def tick(self,_):
        self.calls+=1
        if self.calls>8:
            raise AssertionError('loop did not finish')
        self.control(self.calls)

    def batch(self,exe,clips,start,context):
        return ([Record("00:00:%02d" % start,"","验收改到周五。","原音","验收改到周五。")],
                "voice",dict(title="验收",summary="验收时间改为周五。",decisions=["周五验收。"],actions=[]))

    def finish(self,exe,prompt,schema,clips=()):
        if clips:
            return {"clips":[dict(index=1,kind="speech",notes=[dict(at=0,detail="小林跟进验收。")])]},"tail"
        return dict(title="验收时间",overview="周五验收。",
                    topics=[dict(title="验收",summary="验收改到周五。",refs=[1])],
                    decisions=[],actions=[],questions=[],figures=[]),"final"

    def process(self):
        return pipeline.process(self.folder,True,True,True)

    def test_before_stop_and_final_no_reupload(self):
        def control(n):
            self.assertFalse((self.folder/"STOP").exists())
            self.assertEqual(json.loads(self.read("live-notes.json"))[0]["end"],"00:00:30")
            self.assertFalse((self.folder/"会议纪要.html").exists())
            self.stop()
        self.control=control
        self.assertEqual(self.process(),0)
        self.assertTrue(self.fired)
        self.hear.assert_called_once()
        self.assertEqual(len(self.ask.call_args.args),3)
        self.assertEqual(self.ask.call_count,1)
        self.assertEqual(self.read("live-state.txt"),"done")
        self.find.assert_not_called()
        self.open.assert_called_once_with(self.folder)
        self.assertIn("验收",self.read("会议纪要.html"))

    def test_final_reads_only_remaining_partial_tail(self):
        self.put(1,5)
        self.assertEqual(self.process(),0)
        self.assertEqual(self.ask.call_count,2)
        self.assertEqual(len(self.ask.call_args_list[0].args[3][0]),160044)
        self.assertEqual(json.loads(self.read("summary.json"))["audio_evidence"][-1]["clock"],"00:00:30")

    def test_offline_does_not_reconnect_or_send_at_stop(self):
        self.probe.side_effect=[online.Unavailable("offline"),Path("back.exe")]
        self.control=lambda n:self.stop() if n==5 else None
        self.assertEqual(self.process(),1)
        self.assertEqual(self.read("state.txt"),"audio_waiting")
        self.assertEqual(self.read("live-state.txt"),"manual")
        self.assertEqual(self.calls,5)
        self.media.assert_called_once()
        self.assertEqual(self.process(),1)
        self.probe.assert_called_once()
        self.find.assert_not_called()
        self.hear.assert_not_called()
        self.ask.assert_not_called()
        self.open.assert_not_called()
        # Only this explicit post-stop request may now send the stored recording.
        self.assertEqual(relisten.run(self.folder,"--send-audio",self.root),0)
        self.assertEqual(self.read("state.txt"),"done")
        self.find.assert_called_once()

    def test_offline_then_explicit_resume_before_stop(self):
        self.probe.side_effect=[online.Unavailable("offline"),Path("on.exe")]
        def control(n):
            if n==2:
                self.assertEqual(self.read("live-state.txt"),"manual")
                self.hear.assert_not_called()
                (self.folder/"LIVE_RESUME").write_text("resume")
            if n==4:self.stop()
        self.control=control
        self.assertEqual(self.process(),0)
        self.assertEqual(self.probe.call_count,2)
        self.hear.assert_called_once()
        self.assertFalse((self.folder/"LIVE_RESUME").exists())

    def test_lost_connection_keeps_first_notes_without_retry(self):
        def callback(exe,clips,start,context):
            if start:raise online.Unavailable("offline")
            return self.batch(exe,clips,start,context)
        self.hear.side_effect=callback
        def control(n):
            if n==1:self.put(1,30)
            if n==4:self.stop()
        self.control=control
        self.assertEqual(self.process(),1)
        self.assertEqual(self.read("state.txt"),"audio_waiting")
        self.assertEqual(len(json.loads(self.read("live-notes.json"))),1)
        self.assertEqual(self.hear.call_count,2)
        self.assertIn("验收",self.hear.call_args.args[-1])
        self.probe.assert_called_once()
        self.ask.assert_not_called()
        self.open.assert_not_called()

    def test_late_worker_does_not_skip_manual_gate(self):
        self.stop()
        self.assertEqual(pipeline.process(self.folder,True,True),1)
        self.assertEqual(self.read("state.txt"),"audio_waiting")
        self.probe.assert_not_called()
        self.find.assert_not_called()
        self.ask.assert_not_called()

    def test_failed_initial_probe_with_short_already_ended_session(self):
        self.stop()
        self.probe.side_effect=online.Unavailable("offline")
        self.assertEqual(self.process(),1)
        self.probe.assert_called_once()
        self.ask.assert_not_called()

    def test_interruption_or_changed_scope(self):
        (self.folder/'live-mode.txt').write_text("combined")
        self.stop()
        self.assertEqual(self.process(),1)
        self.probe.assert_not_called()
        self.ask.assert_not_called()
        self.open.assert_not_called()

    def test_final_must_match_already_heard_audio(self):
        def control(n):
            self.put(0,30,1101)
            self.stop()
        self.control=control
        self.assertEqual(self.process(),1)
        self.ask.assert_not_called()
        self.open.assert_not_called()

    def test_automatic_fault_does_not_send_the_tail(self):
        self.control=lambda n:self.stop(False)
        self.assertEqual(self.process(),1)
        self.hear.assert_called_once()
        self.ask.assert_not_called()
        self.open.assert_not_called()

    def test_retry_at_stop_without_regrant_after_early_worker_died(self):
        (self.folder/"live-state.txt").write_text("manual")
        self.stop()
        self.assertEqual(self.process(),1)
        self.probe.assert_not_called()
        self.hear.assert_not_called()
        self.ask.assert_not_called()

    def test_no_implicit_probe_in_non_follow_call(self):
        self.stop()
        (self.root/"models").mkdir()
        self.assertEqual(pipeline.process(self.folder,False,True,True),0)
        self.probe.assert_not_called()
        self.ask.assert_not_called()
        self.hear.assert_not_called()

if __name__=="__main__":
    unittest.main()
