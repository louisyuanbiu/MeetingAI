"""The real library, browser and network are never used by these tests."""
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import library_index
import session_layout as layout


INDEX = "会议纪要总览.html"
REPORT = "会议纪要.html"
PRIVATE = "PrivateTranscript_12345678"


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.links = []
        self.words = []
        self.hidden = False
        self.feed(source)
        self.close()
        self.visible = " ".join(self.words)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        if tag == "a" and "href" in dict(attrs):
            self.links.append(dict(attrs)["href"])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.words.append(data)


class LibraryIndexTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root/"本地测试 # & 空格"/"录音记录"
        self.library.mkdir(parents=True)

    def meeting(self, name, title, *, flat=False, archive=False):
        f = self.library/name
        f.mkdir()
        (f/REPORT).write_text(
            f'<!doctype html><html><head><title>{escape(title)} · 会议录音笔</title></head>'
            f'<body><h1>{escape(title)}</h1><section>{PRIVATE}</section></body></html>',
            encoding="utf-8")
        if archive:
            return f, None
        w = f if flat else f/layout.DATA
        if not flat:
            w.mkdir()
            (w/layout.MARKER).write_bytes(layout.VERSION)
        for file, text in {"session.txt": PRIVATE, "state.txt": "done", "STOP": "",
                           "audio-mode.txt": "room", "summary-source.txt": "audio",
                           "duration.txt": "00:15:00", "transcript.raw.md": PRIVATE,
                           "summary.json": json.dumps(dict(title=title, overview="核对设计进度。",
                               actions=[], decisions=[], questions=[], visuals=[], topics=[],
                               audio_evidence=[dict(text=PRIVATE)]), ensure_ascii=False)}.items():
            (w/file).write_text(text, encoding="utf-8")
        layout.file_at(w, "transcript.md").write_text(PRIVATE, encoding="utf-8")
        return f, w

    def check_index(self, *sessions):
        path = library_index.build(self.library)
        self.assertEqual(path, self.library/INDEX)
        source = path.read_text(encoding="utf-8-sig")
        page = Page(source)
        self.assertEqual(page.links, [f"./{s.name}/{REPORT}" for s in sessions])
        self.assertEqual([(path.parent/link).resolve(strict=True) for link in page.links],
                         [(s/REPORT).resolve(strict=True) for s in sessions])
        self.assertNotIn(PRIVATE, source)
        self.assertNotIn(str(self.root), source)
        return page

    def test_old_new_and_html_only_sessions_are_sorted_and_portable(self):
        old, _ = self.meeting("2025-12-31_23-59-59", "去年排期", flat=True)
        new, _ = self.meeting("2026-12-29_14-03-12_2", "版本复核")
        latest, _ = self.meeting("2026-12-29_14-03-12_10", "同秒开始")
        copied, _ = self.meeting("2026-01-01_00-00-01", "ARM & RISC-V", archive=True)
        page = self.check_index(latest, new, copied, old)
        for label in ("去年排期", "版本复核", "ARM & RISC-V", "核对设计进度"):
            self.assertIn(label, page.visible)

    def test_empty_rebuild_updates_renamed_and_removed_reports(self):
        self.check_index()
        f,w = self.meeting("2026-11-28_11-00-00", "初版设计")
        self.assertIn("初版设计", self.check_index(f).visible)
        for path in (w/"summary.json", f/REPORT):
            path.write_text(path.read_text(encoding="utf-8").replace("初版设计", "新版设计"),
                            encoding="utf-8")
        page = self.check_index(f)
        self.assertIn("新版设计", page.visible)
        self.assertNotIn("初版设计", page.visible)
        (f/REPORT).unlink()
        self.check_index()

    def test_active_recording_and_unrelated_files_do_not_create_links(self):
        _,w = self.meeting("2026-10-01_08-00-00", "录制尚未完成")
        (w/"STOP").unlink()
        (w/"state.txt").write_text("asr")
        self.meeting("非会议目录", "不应索引", archive=True)
        self.meeting("2026-02-31_22-00-00", "无效日期", archive=True)
        other = self.library/"单独保存的复核.html"
        other.write_text(PRIVATE)
        f,w = self.meeting("2026-10-01_09-00-00", "会议发言摘录", flat=True)
        (w/"summary.json").unlink()
        (w/"state.txt").write_text("fallback")
        (w/"summary-source.txt").write_text("extract")
        self.assertIn("摘录", self.check_index(f).visible)
        self.assertEqual(other.read_text(), PRIVATE)

    def test_untrusted_title_and_overview_stay_text(self):
        unsafe = '<img src=x onerror="alert(1)">'
        f,w = self.meeting("2026-10-01_09-00-00", "技术评审 "+unsafe)
        data = json.loads((w/"summary.json").read_text(encoding="utf-8"))
        injected = '</script><a href="https://invalid.example/">test</a>'
        data["overview"] = "讨论建议 "+injected
        (w/"summary.json").write_text(json.dumps(data),encoding="utf-8")
        page = self.check_index(f)
        self.assertIn("技术评审", page.visible)
        self.assertIn("讨论建议", page.visible)
        raw = (self.library/INDEX).read_text(encoding="utf-8")
        self.assertNotIn(unsafe, raw)
        self.assertNotIn(injected, raw)

    def test_broken_metadata_uses_html_title_without_exposing_body(self):
        f,w = self.meeting("2026-11-03_11-12-13", "页面标题")
        (w/"summary.json").write_bytes(b"{\xff")
        self.assertIn("页面标题", self.check_index(f).visible)

    def test_invalid_unicode_in_one_summary_does_not_break_other_links(self):
        one,w = self.meeting("2026-12-01_12-13-14", "首次沟通")
        (w/"summary.json").write_text(r'{"title":"\ud800","overview":"\udfff"}',encoding="utf-8")
        two,_ = self.meeting("2026-12-02_13-14-15", "正常会议")
        self.assertIn("正常会议", self.check_index(two,one).visible)

    def test_hardlinked_report_and_metadata_are_not_followed(self):
        f,_ = self.meeting("2026-09-02_11-12-13", "外部报告")
        os.link(f/REPORT,self.root/"other.html")
        good,w = self.meeting("2026-09-02_11-12-14", "有效页面")
        (w/"summary.json").unlink()
        meta = self.root/"elsewhere.json"
        meta.write_text(json.dumps({"title":PRIVATE,"overview":PRIVATE}))
        os.link(meta,w/"summary.json")
        self.assertIn("有效页面", self.check_index(good).visible)

    def test_user_owned_file_is_not_replaced(self):
        target = self.library/INDEX
        target.write_text(PRIVATE)
        with self.assertRaises(FileExistsError):
            library_index.build(self.library)
        self.assertEqual(target.read_text(), PRIVATE)

    def test_failed_publish_preserves_previous_index(self):
        old,_ = self.meeting("2026-12-01_11-00-00", "原始记录")
        self.check_index(old)
        path = self.library/INDEX
        before = path.read_bytes()
        new,_ = self.meeting("2026-12-02_12-00-00", "新增记录")
        with patch.object(Path, "replace", side_effect=OSError("simulated disk failure")):
            with self.assertRaises(OSError):
                library_index.build(self.library)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p for p in self.library.iterdir() if p.is_file()], [path])
        self.check_index(new, old)


if __name__ == "__main__":
    unittest.main()
