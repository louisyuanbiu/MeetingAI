"""Synthetic tests for offline failover, privacy and reference validation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
import shutil
import unittest
import subprocess

import online
import pipeline
from transcribe import write

HERE = Path(__file__).resolve().parent


def source(n, text):
    return SimpleNamespace(clock="00:00:%02d" % n, speaker="发言人1", text=text)


def doc(ref):
    return dict(title="上线排期", overview="周五上线。", decisions=[dict(text="周五上线。", refs=[ref])],
                actions=[], questions=[], topics=[])


class OnlineTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=HERE, prefix="在线整理 ")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_source_integrity(self):
        allowed = {1,2}
        for bad in [0,3,-1,True,"2"]:
            with self.assertRaises(ValueError):
                online.validate(doc(bad), allowed, {"发言人1"})
        fake=doc(2)
        fake["overview"]="由发言人3承担。"
        with self.assertRaises(ValueError):
            online.validate(fake, allowed, {"发言人1"})

    def test_no_unrequested_transmission(self):
        def local(name, session):
            self.assertEqual(name,"minutes.py")
            return 0
        with patch.object(online,"generate",side_effect=AssertionError("no remote calls")) as service, \
             patch.object(pipeline,"run_worker",side_effect=local):
            for mode in ("","local","codex"):
                write(self.folder/"summary-mode.txt",mode)
                self.assertEqual(pipeline.summarize(self.folder),("local",None))
            (self.folder/"STOP").touch()
            for mode in ("","local"):
                write(self.folder/"summary-mode.txt",mode)
                self.assertEqual(pipeline.summarize(self.folder),("local",None))
            service.assert_not_called()

    def test_chunks_keep_original_ids(self):
        records=[source(1,"甲"*150),source(2,"乙"*150),source(3,"丙"*150)]
        stages=[]
        def reply(exe, payload, merge):
            stages.append(merge)
            if merge:
                return doc(3),"test"
            return doc(json.loads(payload.splitlines()[-1])[0]),"test"
        with patch.object(online,"find_codex",return_value="test"),patch.object(online,"invoke",reply), \
             patch.object(online,"MAX_INPUT",400):
            result,_=online.summarize(self.folder,records)
            self.assertEqual(stages,[False,False,True])
            self.assertEqual(result["decisions"][0]["refs"],[3])

    def test_safe_cli_flags(self):
        def run(args,**opts):
            self.assertNotIn("敏感发言",str(args))
            self.assertNotIn("会议录像",str(args))
            self.assertIn("--ephemeral",args)
            self.assertIn("read-only",args)
            self.assertIn("--no-subagents",args)
            self.assertIn("shell_tool",args)
            self.assertIn("敏感发言",opts["input"].decode())
            return SimpleNamespace(returncode=0,stdout=json.dumps(doc(1)).encode(),stderr=b'model: test\n')
        with patch.object(subprocess,"run",run):
            self.assertEqual(online.invoke("stub","敏感发言",False),(doc(1),"test"))

    def test_closed_meeting_timeout_uses_real_local_model(self):
        a=self.folder/"audio"
        a.mkdir()
        for suffix in ["mic","out"]:
            name=f"000000.{suffix}.wav"
            shutil.copyfile(HERE/"flow"/name,a/name)
        (a/"000000.ready").touch()
        (self.folder/"STOP").touch()
        write(self.folder/"summary-mode.txt","codex")
        with patch.object(online,"find_codex",return_value="stub"), \
             patch.object(online,"invoke",side_effect=subprocess.TimeoutExpired('stub',1)) as invoke:
            self.assertEqual(pipeline.process(self.folder,False),0)
            invoke.assert_called_once()
        self.assertEqual(pipeline.read(self.folder,"summary-source.txt"),"local")
        report=pipeline.read(self.folder,"会议纪要.html")
        self.assertIn("在线整理超时",report)
        self.assertIn("本机模型整理",report)
        self.assertIn("会议录音.m4a",report)
        self.assertNotIn("会议录像.mp4",report)
        self.assertTrue((a/"000000.out.wav").is_file())


if __name__ == "__main__":
    unittest.main()
