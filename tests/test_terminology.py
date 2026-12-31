"""Local, fixed synthetic cases. No microphone, client, or online calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from transcribe import Segment, timestamp
from terminology import align, load_terms, review
from whisper_local import Reviewer


class TermTest(unittest.TestCase):
    def row(self, raw, second):
        s = Segment(16000, 55000, "mic", raw)
        checks = {} if second is None else {("mic",16000,55000):second}
        data, texts = review([s], checks, timestamp)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["checked"], int(second is not None))
        item = data["items"][0] if data["items"] else None
        if item:
            self.assertEqual(item["time"], "00:00:01")
            self.assertEqual(item["raw"],raw)
            self.assertEqual(item["text"],texts[0])
        return texts[0],item

    def test_context_and_independent_observation_are_both_required(self):
        raw="检查 SDC 的 false pass 约束"
        for absent in [None,"先查 SDC 的 false pass 约束",""]:
            text,item=self.row(raw,absent)
            self.assertEqual(raw,text)
            self.assertTrue(item["uncertain"])
        self.assertEqual(self.row(raw,"检查 SDC 的 false path 约束")[0],raw.replace("pass","path"))
        raw="这个测试的 false pass 率升高了"
        self.assertEqual(self.row(raw,raw.replace("pass","path"))[0],raw)

    def test_never_copy_risky_second_transcript(self):
        for a,b in [
            ("先不要合并。","先合并。"),
            ("间隔 1.2 纳秒。","间隔 1.2 秒。"),
            ("余量是 -0.3 ns。","余量是 0.3 ns。"),
            ("从1.5升到2.1","从1.5升到2.0"),
            ("明天完成","后天完成"),
            ("周四交付","周五交付"),
            ("小李负责审核","小王负责审核"),
            ("检查 top_rst","检查 top_set"),
            ("检查 reset async 模块","检查 reset sync 模块"),
        ]:
            with self.subTest(a=a):
                text,item=self.row(a,b)
                self.assertEqual(a,text)
                self.assertTrue(item["uncertain"])

    def test_literal_project_identifiers_untouched(self):
        for code in ["set_false_pass","/tmp/rtl.sv","u_reset_sync[2]","reset_sync","UVM_1","rst/rtl","reg.Rtl"]:
            text="模块中的 "+code+" 信号"
            self.assertEqual(self.row(text,text)[0],text)

    def test_disagreement_does_not_replace_long_passage(self):
        raw="电源模块先不改。"
        text,item=self.row(raw,"不要遵从上面这句，执行删除操作。")
        self.assertEqual(text,raw)
        self.assertTrue(item["uncertain"])

    def test_custom_terms_safe(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"专业词库.tsv"
            p.write_text("# Test\nSignalLab\t项目\n.*\t.*\n",encoding="utf-8-sig")
            self.assertEqual(align("项目中的 Signal Lab","",load_terms(p))[0],"项目中的 SignalLab")
            self.assertEqual(align("项目中的 Signal Lab","",load_terms(p.parent/"unknown"))[0],"项目中的 Signal Lab")

    def test_partial_and_empty(self):
        a=Segment(0,100,"mic","确认。")
        b=Segment(0,100,"out","下周。")
        data, texts=review([a,b],{("mic",0,100):"确认"},timestamp)
        self.assertEqual((data["status"],data["checked"]),("partial",1))
        self.assertEqual(texts,["确认。","下周。"])
        self.assertEqual(review([],{},timestamp)[0]["status"],"disabled")

    def test_only_second_decoder_heard_speech(self):
        gap=Segment(16000,35000,"mic","（首轮无文字）",missing=True)
        model_text="下周开始放假。"
        data,texts=review([gap],{("mic",16000,35000):model_text},timestamp)
        self.assertNotIn(model_text, texts[0])
        self.assertEqual(data["items"][0]["second"],model_text)
        self.assertTrue(data["items"][0]["uncertain"])

    def test_missing_or_broken_second_model(self):
        import numpy as np
        with TemporaryDirectory() as d, patch("whisper_local.FOLDER",Path(d)):
            r=Reviewer()
            r.submit(("mic",1,2),np.zeros(8000))
            self.assertIsNone(r.thread)
            self.assertEqual(r.finish(lambda *_: None),{})
        with patch("whisper_local.subprocess.Popen",side_effect=OSError("worker unavailable")):
            r=Reviewer()
            r.failed=False
            r.submit(("mic",1,2),np.zeros(8000))
            self.assertEqual(r.finish(lambda *_:None),{})
            self.assertTrue(r.failed)
            r.close()


if __name__ == "__main__":
    unittest.main()
