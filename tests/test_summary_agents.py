"""Offline protocol tests with a real short-lived fixture process and synthetic evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import online
import summary_agents as agents
from transcribe import write


STUB = r'''
import base64, json, sys
from pathlib import Path
agent, log = sys.argv[1:3]
args = sys.argv[3:]
assert '--no-session-persistence' in args and '--strict-mcp-config' in args
assert args[args.index('--tools')+1] == ''
assert args[args.index('--permission-mode')+1] == 'dontAsk'
assert not list(Path.cwd().iterdir())
assert ('PowerShell' in args) == (agent == 'workbuddy')
assert ('--disable-slash-commands' in args) == (agent == 'claude')
data = sys.stdin.buffer.read()
assert len(data.splitlines()) == 1
content = json.loads(data)['message']['content']
text = content[0]['text']
assert '模拟会议' not in str(args)
assert str(Path(log).parent) not in text
with open(log, 'a', encoding='utf-8') as fp:
    fp.write(json.dumps([agent, len(content), '模拟会议' in text])+'\n')
def out(**kwargs):
    print(json.dumps(kwargs))
out(type='system',subtype='init',tools=[],mcp_servers=[],model='fixture-v1')
if '连接测试' in text:
    assert len(content)==1 and '模拟会议' not in text
    answer = {'ready':True}
else:
    assert 'JSON Schema' in text and 'refs' in text
    answer = dict(title='汇编项目验收',overview='本周验收。',topics=[],decisions=[],actions=[],questions=[])
    if len(content) > 1:
        source=content[1]['source']
        assert source['type']=='base64' and source['media_type']=='image/jpeg'
        assert base64.b64decode(source['data'])==b'\xff\xd8\xfftest\xff\xd9'
        answer['visuals']=[dict(id=1,title='版本',caption='版本 2.1',discussion='本周验收。',refs=[1])]
        answer['topics']=[dict(title='进度',summary='本周验收。',refs=[1],frames=[1])]
    else:
        ref=2 if '第二段' in text or '各段纪要' in text else 1
        answer['decisions']=[dict(text='本周验收。',refs=[ref])]
out(type='assistant',message={'content':[{'type':'text','text':'discard'}]})
out(type='result',subtype='success',is_error=False,result='```json\n'+json.dumps(answer)+'\n```')
'''


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent, prefix="助手测试 ")
        self.addCleanup(temp.cleanup)
        self.f = Path(temp.name)
        self.log = self.f/"events"
        self.script = self.f/"cli.py"
        self.script.write_text(STUB,encoding="utf-8")
        self.stage = self.f/"stage"
        self.stage.mkdir()
        write(self.f/"transcript.md", "- [00:00:09] **我**　模拟会议，本周验收。")
        write(self.f/"会议纪要.md", "保留旧版")
        self.enterContext(patch.object(agents,"locate",side_effect=lambda key:[
            sys.executable, "-I","-X","utf8",str(self.script),key,str(self.log)]))
        self.enterContext(patch.object(online,"find_codex",side_effect=AssertionError("unexpected Codex")))

    def messages(self):
        return [json.loads(s) for s in self.log.read_text(encoding="utf-8").splitlines()]

    def test_workbuddy_images_and_staging(self):
        frame=self.f/"frames/frame-0001.jpg"
        frame.parent.mkdir()
        frame.write_bytes(b"\xff\xd8\xfftest\xff\xd9")
        result=online.generate(self.f,[dict(id=1,sec=9,path=frame)],agent="workbuddy",output_dir=self.stage)
        self.assertEqual(result["visuals"][0]["sec"],9)
        self.assertEqual(self.messages(),[["workbuddy",1,False],["workbuddy",2,True]])
        self.assertIn("WorkBuddy 图文整理",(self.stage/"会议纪要.md").read_text(encoding="utf-8"))
        self.assertEqual((self.f/"会议纪要.md").read_text(encoding="utf-8"),"保留旧版")

    def test_room_ignores_images(self):
        write(self.f/"audio-mode.txt","room")
        result=online.generate(self.f,["do-not-open"],agent="claude",output_dir=self.stage)
        self.assertEqual(result["decisions"][0]["refs"],[1])
        self.assertEqual(self.messages(),[["claude",1,False],["claude",1,True]])
        self.assertIn("Claude Code 在线整理",(self.stage/"会议纪要.md").read_text(encoding="utf-8"))

    def test_multiple_batches_one_probe_and_original_ids(self):
        write(self.f/"transcript.md", "- [00:00:01] **我**　模拟会议，"+"甲"*300+
              "\n- [00:00:09] **我**　第二段，"+"乙"*300)
        with patch.object(online,"MAX_INPUT",500):
            result=online.generate(self.f,agent="workbuddy",output_dir=self.stage)
        self.assertEqual(len(self.messages()),4)
        self.assertEqual(result["decisions"][0]["refs"],[2])

    def test_probe_never_receives_transcript_and_errors_stay_private(self):
        for event in [dict(type="result",is_error=True,errors=["login PRIVATE"]),
                      dict(type="system",subtype="init",tools=["Bash"]),
                      dict(type="result",subtype="success",result="not-json")]:
            result=subprocess.CompletedProcess([],0,json.dumps(event).encode(),b"PRIVATE")
            with patch.object(subprocess,"run",return_value=result) as send:
                with self.assertRaises(online.Unavailable) as error:
                    online.generate(self.f,agent="workbuddy",output_dir=self.stage)
                self.assertNotIn("PRIVATE",str(error.exception))
                self.assertEqual(send.call_count,1)
                self.assertNotIn("模拟会议",send.call_args.kwargs["input"].decode())
                self.assertFalse(list(self.stage.iterdir()))

    def test_no_unverified_answer(self):
        with patch.object(agents.Client,"_run",side_effect=[
                {"ready":True}, {"title":"x","overview":"x","decisions":[{"refs":[999],"text":"x"}],
                                "actions":[],"topics":[],"questions":[]}]) as run:
            run.side_effect=[(doc,"test") for doc in run.side_effect]
            with self.assertRaises(online.Unavailable):
                online.generate(self.f,agent="workbuddy",output_dir=self.stage)
            self.assertFalse(list(self.stage.iterdir()))

    def test_failures_including_timeouts_stop_after_probe(self):
        with patch.object(subprocess,"run",side_effect=subprocess.TimeoutExpired(["test"],2)) as proc:
            with self.assertRaisesRegex(online.Unavailable,"超时"):
                online.generate(self.f,agent="claude",output_dir=self.stage)
            self.assertEqual(proc.call_count,1)


if __name__ == "__main__":
    unittest.main()
