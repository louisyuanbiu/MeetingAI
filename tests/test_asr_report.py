r"""Run via runtime\python.exe -I -B -X utf8 tests\test_asr_report.py. Synthetic local data only."""
from html import escape
import json
from pathlib import Path
import re
import tempfile
import unittest

import report


class ASRReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="中英校对 ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.saved = self.folder / "asr-review.json"
        self.transcript = self.folder / "transcript.md"
        self.transcript.write_text(
            "- [00:00:03] **我**　请检查 AXI 时序。\n"
            "- [00:00:03] 发言人2　延迟是 15 ns。\n"
            "- [00:02:08] 发言人1　我再核对一次。\n", encoding="utf-8")
        self.term = dict(id=1, time="00:00:03", raw="请检查 A X I 时序。", second="",
                         text="请检查 AXI 时序。", reason="规范专业术语", uncertain=False)
        self.doubt = dict(id=2, time="00:00:03", raw="延迟是 15 ns。", second="延迟是 50 ns。",
                          text="延迟是 15 ns。", reason="两次转写的数字不同", uncertain=True)
        self.data = dict(version=1, model="Whisper local", status="partial", checked=2, total=3,
                         items=[self.doubt, self.term])
        self.summary = dict(title="时序复查", questions=[dict(text="谁来复查？", refs=[3])])

    def render(self, mode="codex", save=True):
        if save:
            self.saved.write_text(json.dumps(self.data), encoding="utf-8-sig")
        return report.render(self.folder, self.summary, mode).read_text(encoding="utf-8")

    def row(self, html, n):
        return re.search(rf'<li id="turn-{n}" .*?</li>', html, re.S)[0]

    def test_review_and_playback_use_transcript_position(self):
        (self.folder / "会议录音.m4a").write_bytes(b"synthetic")
        text = self.render()
        self.assertIn("部分完成 · 已复核 2 / 3 段", text)
        self.assertIn("本机校对模型　Whisper local", text)
        self.assertIn('class="review-jump" href="#turn-2" data-turn="2"', text)
        self.assertIn("回听首段 00:00:03", text)
        self.assertIn('id="only-uncertain"', text)
        self.assertIn('href="#turn-3"', text)
        one, two, three = [self.row(text, n) for n in (1, 2, 3)]
        self.assertIn("已规范用词", one)
        self.assertIn(self.term["raw"], one)
        self.assertNotIn("<mark>", one)
        self.assertIn('data-sec="3" class="uncertain"', two)
        self.assertIn('href="#turn-2" data-turn="2"', two)
        self.assertIn("<mark>延迟是 15 ns。</mark>", two)
        self.assertIn('<details class="review-detail">', two)
        self.assertIn(self.doubt["second"], two)
        self.assertIn(self.doubt["reason"], two)
        self.assertIn("候选仅供比对", two)
        self.assertNotIn(self.doubt["second"], text.partition("</article>")[0])
        self.assertNotIn("review-detail", three)
        self.assertIn('data-sec="128"', three)

    def test_status_and_offline_report_without_media(self):
        self.doubt["second"] = None
        for mode in ("local", "extract"):
            text = self.render(mode)
            self.assertIn("查看首段 00:00:03", text)
            self.assertIn("原始转写", text)
            self.assertNotIn("第二候选", text)
            self.assertNotIn("<audio ", text)
            self.assertNotIn("<video ", text)
        for status, label in (("ok", "已完成"), ("disabled", "未启用"), ("unavailable", "模型不可用")):
            count = 3 if status == "ok" else 0
            self.data.update(status=status, items=[], checked=count)
            text = self.render()
            self.assertIn(f"{label} · 已复核 {count} / 3 段", text)
            self.assertNotIn('id="only-uncertain"', text)
            self.assertNotIn('class="review-jump"', text)

    def test_long_utterance_does_not_shift_match_or_references(self):
        long = "甲" * 910
        self.transcript.write_text(f"- [00:00:03] **我**　{long}\n- [00:00:03] 发言人2　延迟是 15 ns。\n",
                                   encoding="utf-8")
        self.term.update(text=long, uncertain=True)
        text = self.render()
        self.assertIn("2 段存疑", text)
        self.assertIn(self.term["raw"], self.row(text, 1))
        self.assertNotIn(self.term["raw"], self.row(text, 2))
        self.assertIn("<mark>"+"甲"*10+"</mark>", self.row(text, 2))
        self.assertIn(self.doubt["second"], self.row(text, 3))
        self.assertIn('href="#turn-3"', text)
        self.data.update(items=[self.doubt])
        self.assertIn('class="review-jump" href="#turn-3"', self.render())

    def test_inert_untrusted_fields(self):
        payload = '</summary><img src=x onerror="evil()"></style><script>alert(1)</script>'
        self.data["model"] = payload
        self.doubt.update(raw=payload, second=payload, reason=payload)
        text = self.render()
        self.assertEqual(text.count(escape(payload)), 4)
        self.assertEqual(text.count("<script>"), 1)
        self.assertNotIn("<img ", text)
        self.assertIn("connect-src 'none'", text)

    def test_stale_mismatched_or_duplicate_data_cannot_relabel_original(self):
        for key, wrong in (("time", "00:02:08"), ("text", "别的会议"), ("id", True), ("id", 0),
                           ("id", 1), ("id", 99), ("uncertain", "yes"), ("reason", "\ud800")):
            with self.subTest(key=key, wrong=wrong):
                self.data["items"] = [dict(self.doubt, **{key: wrong})]
                text = self.render()
                self.assertNotIn(self.doubt["second"], text)
                self.assertNotIn("<mark>", text)
                self.assertIn("不匹配", text)
        self.data["items"] = [self.doubt, self.doubt, self.term]
        text = self.render()
        self.assertNotIn(self.doubt["second"], text)
        self.assertIn(self.term["raw"], self.row(text, 1))

    def test_missing_or_invalid_review_keeps_old_document(self):
        previous = self.render(save=False)
        self.assertNotIn("中英校对", previous)
        for invalid in ("{", "[]", "null", '{"version":1}', json.dumps(dict(self.data, status=[])),
                        json.dumps(dict(self.data, checked=True)), json.dumps(dict(self.data, checked=4)),
                        json.dumps(dict(self.data, version=2))):
            self.saved.write_text(invalid, encoding="utf-8")
            self.assertEqual(previous, self.render(save=False))


if __name__ == "__main__":
    unittest.main()
