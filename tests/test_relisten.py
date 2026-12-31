"""Isolated fixtures and fake RPC. No live calls, microphones or user data."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import codex_audio
import relisten
from minutes import Record
from online import Unavailable


def outcome(refs=(1,)):
    return {"title": "设备评审", "overview": "会议决定变更评审时间。", "actions": [],
            "topics": [], "questions": [], "decisions": [{"text": "评审改为周五。", "refs": list(refs)}]}


def brief(i=1, at=0):
    return {"index": i, "kind": "speech", "notes": [{"at": at, "detail": "那就定为周五。"}]}


class Process:
    def __init__(self, isolated=True, account="chatgpt", provider="openai", last="completed"):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO()
        messages = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"account": {"type": account}}},
            {"id": 3, "result": {"thread": {"id": "a"}, "model": "test", "isolatedDynamicTools": isolated,
                                 "modelProvider": provider}},
            {"id": 4, "result": {"turn": {"id": "b"}}},
            {"method": "item/completed", "params": {"threadId": "a", "turnId": "b",
                "item": {"type": "agentMessage", "text": json.dumps(outcome())}}},
            {"method": "turn/completed", "params": {"threadId": "a", "turn": {"id": "b", "status": last}}},
        ]
        for msg in messages:
            self.stdout.write(json.dumps(msg).encode()+b"\n")
        self.stdout.seek(0)


class TestAudio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = f = self.root/"录音记录"/"2026-09-09_10-00-00"
        (f/"audio").mkdir(parents=True)
        for name, text in {"STOP": "", "session.txt": "DEMO", "audio-mode.txt": "room",
                           "transcript.md": "不可发送旧转写", "会议纪要.md": "旧文档",
                           "会议纪要.html": "旧页面", "state.txt": "done"}.items():
            (f/name).write_text(text, encoding="utf8")
        with wave.open(str(f/"audio"/"000000.mic.wav"), "wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes(b"\x64\x00"*16000)
        (f/"audio"/"000000.ready").touch()
        for target in ["relisten.online.find_codex", "relisten.codex_audio.ask"]:
            p = patch(target)
            setattr(self, target.split(".")[-1], p.start())
            self.addCleanup(p.stop)

    def run_job(self, option="--send-audio"):
        return relisten.run(self.folder, option, self.root)

    def unchanged(self):
        self.assertEqual((self.folder/"会议纪要.md").read_text(encoding="utf8"),"旧文档")
        self.assertEqual((self.folder/"会议纪要.html").read_text(encoding="utf8"),"旧页面")

    def test_consent_closed_and_scoped(self):
        self.assertNotEqual(self.run_job(""),0)
        self.assertNotEqual(relisten.run(self.folder,"--send-audio",self.root/"another"),0)
        with relisten.locked(self.folder):
            self.assertEqual(self.run_job(),3)
        (self.folder/"STOP").unlink()
        self.assertNotEqual(self.run_job(),0)
        self.find_codex.assert_not_called()
        self.ask.assert_not_called()

    def test_publish_and_restore(self):
        self.ask.side_effect = [({"clips":[brief()]}, "test"), (outcome(), "test")]
        self.assertEqual(self.run_job(),0)
        self.assertIn("设备评审",(self.folder/"会议纪要.md").read_text(encoding="utf8"))
        self.assertTrue(self.ask.call_args_list[0].args[3][0].startswith(b"RIFF"))
        for call in self.ask.call_args_list:
            self.assertNotIn("不可发送旧转写",call.args[1])
            self.assertNotIn(str(self.folder),call.args[1])
        self.assertEqual(self.run_job("--restore"),0)
        self.assertEqual(self.ask.call_count,2)
        self.unchanged()

    def test_organized_run_and_restore_from_both_entry_points(self):
        f = self.folder
        entries = list(f.iterdir())
        work = f/"会议数据"
        work.mkdir()
        (work/".layout-v1").write_bytes(b"MeetingAI/1")
        for path in entries:
            if path.name == "transcript.md":
                path.rename(f/"逐字稿.md")
            elif path.name != "会议纪要.html":
                path.rename(work/path.name)
        self.ask.side_effect = [({"clips":[brief()]}, "test"), (outcome(), "test")]
        with relisten.locked(f):
            self.assertEqual(relisten.run(work,"--send-audio",self.root),3)
        self.assertEqual(self.run_job(),0)
        self.assertIn("设备评审",(f/"会议纪要.html").read_text(encoding="utf8"))
        self.assertTrue((work/"relisten-status.txt").is_file())
        self.assertEqual(relisten.run(work,"--restore",self.root),0)
        self.assertEqual((f/"会议纪要.html").read_text(encoding="utf8"),"旧页面")
        self.assertEqual((work/"会议纪要.md").read_text(encoding="utf8"),"旧文档")
        self.assertEqual({p.name for p in f.iterdir()},{"会议纪要.html","逐字稿.md","会议数据"})
        self.assertEqual(self.ask.call_count,2)

    def test_organized_relisten_only_uses_public_video(self):
        work = self.folder/"会议数据"
        work.mkdir()
        (work/".layout-v1").write_bytes(b"MeetingAI/1")
        (work/"audio-mode.txt").write_text("zoom")
        (work/"video-mode.txt").write_text("zoom")
        (work/"会议录像.mp4").write_bytes(b"not an export")
        with patch("keyframes.extract",return_value=[{"id":1}]) as extract:
            self.assertFalse(relisten.screen_candidates(work,lambda _:None)[0])
            extract.assert_not_called()
            (self.folder/"会议录像.mp4").write_bytes(b"public export")
            self.assertEqual(relisten.screen_candidates(work,lambda _:None),([{"id":1}],""))
            extract.assert_called_once_with(work)

    def test_bad_refs_never_replace(self):
        self.ask.side_effect = [({"clips":[brief()]}, "test"), (outcome([2]), "test")]
        self.assertNotEqual(self.run_job(),0)
        self.unchanged()

    def test_no_publish_on_partial_response_or_outage(self):
        for first in [({"clips":[]}, "test"), ({"clips":[brief(at=1)]}, "test"),
                      ({"clips":[{"index":1,"kind":"quiet","notes":[]}]}, "test"),
                      Unavailable("处理超时")]:
            self.ask.side_effect = [first]
            self.assertNotEqual(self.run_job(),0)
            self.unchanged()

    def test_partial_tail_and_long_recordings(self):
        for duration in (0.034, 60, 61.5, 240, 241.1, 1752.39775,4551.7635):
            groups = relisten.segments(duration)
            flat = [span for group in groups for span in group]
            self.assertTrue(all(1 <= len(group) <= 4 for group in groups))
            self.assertEqual(flat[0][0],0)
            self.assertEqual(flat[-1][-1],duration)
            for left, right in zip(flat,flat[1:]):
                self.assertEqual(left[1],right[0])

    def test_time_offsets_and_silence(self):
        results = {"clips":[{"index":1,"kind":"quiet","notes":[]},brief(2,11)]}
        spans = [(240,300),(300,312.4)]
        self.assertEqual(relisten.check_notes(results,spans)[0].clock,"00:05:11")
        for wrong in (brief(1), brief(2,13), brief(2,-1), brief(2,True)):
            results["clips"][1] = wrong
            with self.assertRaises(ValueError):
                relisten.check_notes(results,spans)

    def test_long_meeting_not_just_last_part(self):
        rows = [Record(f"00:{i:02d}:00","","一条发言","原音","") for i in range(50)]
        self.ask.return_value = outcome([46,50]), "test"
        with self.assertRaises(Unavailable):
            relisten.summarize(None,rows,set(),lambda msg:None)

    def test_no_wav_before_isolation_and_account_check(self):
        for proc in (Process(account="apiKey"),Process(isolated=False),Process(provider="other")):
            with self.assertRaises(Unavailable):
                codex_audio.Protocol(proc).ask("test",{},[b"audio"])
            self.assertNotIn(b"turn/start",proc.stdin.getvalue())

    def test_audio_sent_inline_and_turn_must_complete(self):
        proc = Process()
        self.assertEqual(codex_audio.Protocol(proc).ask("test",{},[b"audio"])[0],outcome())
        messages = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        thread = messages[3]["params"]
        self.assertTrue(thread["ephemeral"] and thread["isolatedDynamicTools"])
        self.assertEqual(thread["environments"],[])
        self.assertEqual(messages[-1]["params"]["input"][-1],
                         {"type":"audio","url":"data:audio/wav;base64,YXVkaW8="})
        with self.assertRaises(Unavailable):
            codex_audio.Protocol(Process(last="failed")).ask("test",{},[b"audio"])


if __name__ == "__main__":
    unittest.main()
