"""Synthetic transcripts and in-memory model responses only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import minutes
import online
import vision


def doc():
    return dict(title="模块评审", overview="讨论部署条件。", topics=[], decisions=[], actions=[], questions=[])


class ASRSummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).parent, prefix="不传路径 ")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.file = self.folder / "asr-review.json"
        self.transcript = self.folder / "transcript.md"
        self.line = "我周五前提交 core_DMA，limit < 30。"
        self.transcript.write_text("- [00:00:01] 发言人1　明确保留回退方案。\n"
                                   "- [00:00:40] **我**　我周五前提交 core\\_DMA，limit \\< 30。\n", encoding="utf-8")
        self.review = dict(version=1, status="partial", checked=1, total=2, model="不传本机模型名",
                           items=[dict(id=2, time="00:00:40", text=self.line, raw="不传首轮识别",
                                       second="不传二次识别", reason="不传词表和说明", uncertain=True)])
        self.save()
        stub = patch.object(online, "find_codex", return_value="fake")
        stub.start()
        self.addCleanup(stub.stop)

    def save(self):
        self.file.write_text(json.dumps(self.review, ensure_ascii=False), encoding="utf-8")

    def test_alignment_splits_same_second_and_old_sessions(self):
        self.transcript.write_text("- [00:00:40] 发言人1　" + "甲"*905 + "\n"
                                   "- [00:00:40] **我**　" + self.line + "\n", encoding="utf-8")
        def flags():
            return [r.uncertain for r in minutes.read_transcript(self.folder)[1]]
        self.assertEqual(flags(), [False, False, True])
        row = self.review["items"][0]
        row.update(id=1, text="甲"*905)
        self.review["status"] = "ok"
        self.save()
        self.assertEqual(flags(), [True, True, False])
        for field, bad in (("id", True), ("time", "00:00:41"), ("text", "旧文本"), ("uncertain", False)):
            self.review["items"] = [dict(row, **{field: bad})]
            self.save()
            self.assertFalse(any(flags()))
        self.review["items"] = [row]
        for status in ("disabled", "unavailable"):
            self.review["status"] = status
            self.save()
            self.assertFalse(any(flags()))
        self.file.write_text("{", encoding="utf-8")
        self.assertFalse(any(flags()))
        self.file.unlink()
        self.assertFalse(any(flags()))

    def test_text_batches_carry_only_flag_and_ids(self):
        self.transcript.write_text(self.transcript.read_text(encoding="utf-8").replace("明确", "甲"*680+"明确"),
                                   encoding="utf-8")
        stages = []
        def answer(exe, payload, merge):
            self.assertNotIn("不传", payload)
            stages.append(merge)
            result = doc()
            if merge:
                first, second = map(json.loads, payload.splitlines())
                self.assertNotIn("听写待核对", first)
                self.assertEqual(second["听写待核对"], [2])
                self.assertEqual(second["actions"], [])
                self.assertIn("听写待核对", second["questions"][0]["text"])
                result["decisions"] = [dict(text="保留回退方案", refs=[1]), dict(text="周五提交", refs=[2])]
            else:
                row = json.loads(payload)
                if row[0] == 1:
                    self.assertEqual(len(row), 4)
                    result["decisions"] = [dict(text="保留回退方案", refs=[1])]
                else:
                    self.assertEqual(row[3:], [self.line, "听写待核对"])
                    result["actions"] = [dict(task="提交", owner="我", due="周五", refs=[2])]
            return result, "mock"
        with patch.object(online, "invoke", answer), patch.object(online, "MAX_INPUT", 750):
            result = online.generate(self.folder)
        self.assertEqual(stages, [False, False, True])
        self.assertEqual([d["refs"] for d in result["decisions"]], [[1]])
        self.assertEqual(result["questions"][0]["refs"], [2])
        self.assertNotIn("不传", (self.folder / "summary.json").read_text(encoding="utf-8"))

    def test_visual_overlap_and_merge_keep_uncertain_refs(self):
        frames = []
        (self.folder / "frames").mkdir()
        for i in (1, 2):
            path = self.folder / "frames" / f"frame-{i:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff\x01\xff\xd9")
            frames.append(dict(id=i, sec=40+i, path=path))
        def answer(exe, payload, merge, **kwargs):
            self.assertNotIn("不传", payload + kwargs["instructions"])
            result = doc()
            if merge:
                for part in map(json.loads, payload.splitlines()):
                    self.assertEqual(part["听写待核对"], [2])
                result["actions"] = [dict(task="提交", owner="我", due="周五", refs=[2], frames=[2])]
            else:
                self.assertIn("听写待核对", payload)
                self.assertIn("运算符", kwargs["instructions"])
                idx = json.loads(payload.splitlines()[1])[0]["id"]
                result["visuals"] = [dict(id=idx, title="门限", caption="limit < 30", discussion="周五交付", refs=[2])]
            return result, "mock"
        with patch.object(online, "invoke", answer), patch.object(vision, "MAX_IMAGES", 1):
            result = online.generate(self.folder, frames)
        self.assertEqual(result["actions"], [])
        self.assertEqual(result["questions"][0]["frames"], [2])
        self.assertTrue(all("听写待核对" in item["discussion"] for item in result["visuals"]))

    def test_local_merge_never_recovers_uncertain_commitment(self):
        _, records = minutes.read_transcript(self.folder)
        def answer(folder, prompt):
            self.assertIn("听写待核对", prompt)
            self.assertNotIn("不传", prompt)
            return "行动|周五提交。|" + ("1" if "合并下列" in prompt else "2")
        with patch.object(minutes, "infer", answer):
            first = minutes.extract(self.folder, records)
            result = minutes.extract(self.folder, first, merging=True)
        self.assertEqual(result[0].kind, "待定")
        self.assertIn("听写待核对", minutes.render([], result, True))
        self.assertEqual(minutes.verify_sources(records, [], merged=True), [])


if __name__ == "__main__":
    unittest.main()
