"""Only synthetic files, no microphone, network, or installed meeting library."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from minutes import Record
import relisten_publish as pub


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.f = Path(tmp.name) / "2026-12-24_10-20-30"
        self.f.mkdir()
        self.archive = self.f / "纪要备份"
        for name, value in {
            "summary-source.txt": "local", "state.txt": "fallback", "minutes.txt": "旧状态",
            "summary-warning.txt": "旧整理失败", "visual-warning.txt": "旧画面警告",
            "warning.txt": "录音中断", "会议纪要.html": "<h1>旧版</h1>", "会议纪要.md": "旧版",
            "transcript.md": "2026-12-24 10:20:30 · 00:29:00 · 现场讨论\n- [00:01:00] 发言人2　原逐字稿。",
            "audio-mode.txt": "room", "summary-mode.txt": "local", "会议录音.m4a": "合成占位",
        }.items():
            (self.f / name).write_text(value, encoding="utf-8")
        self.data = dict(title="讨论", overview="进度", topics=[], decisions=[], questions=[],
                         actions=[dict(task="提交", owner="未明确", due="未明确", refs=[1])])
        self.records = [Record("00:29:02", "", "尾部 <script>alert(2)</script>", "原音", "尾部")]
        self.old = self.files()

    def files(self):
        return {p.name: p.read_bytes() for p in self.f.iterdir() if p.is_file()}

    def publish(self):
        pub.publish(self.f, self.data, "sample-model", self.records)

    def read(self, name):
        return (self.f / name).read_text(encoding="utf-8")

    def test_organized_publish_and_late_failure_restore_both_locations(self):
        work=self.f/"会议数据"
        work.mkdir()
        (work/".layout-v1").write_bytes(b"MeetingAI/1")
        for name in self.old:
            if name=="transcript.md":
                (self.f/name).rename(self.f/"逐字稿.md")
            elif name not in {"会议纪要.html","会议录音.m4a"}:
                (self.f/name).rename(work/name)
        def snapshot():
            return {p.relative_to(self.f):p.read_bytes() for d in (self.f,work)
                    for p in d.iterdir() if p.is_file()}
        old = snapshot()
        real_replace = Path.replace
        def fail_state(p, destination):
            if destination == work/"state.txt":
                raise PermissionError("locked")
            return real_replace(p, destination)
        with patch.object(Path,"replace",fail_state), self.assertRaises(PermissionError):
            self.publish()
        self.assertEqual(snapshot(),old)
        self.assertFalse(list((work/"纪要备份").glob("*/manifest.json")))
        pub.publish(work,self.data,"synthetic",self.records)
        current = snapshot()
        self.assertIn("原逐字稿。",self.read("会议纪要.html"))
        self.assertIn("2026-12-24 10:20:30",(work/"会议纪要.md").read_text(encoding="utf-8"))
        self.assertEqual(next((work/"纪要备份").glob("*/会议纪要.html")).read_bytes(),self.old["会议纪要.html"])
        self.assertEqual({p.name for p in self.f.iterdir()},{"会议数据","会议录音.m4a","会议纪要.html","逐字稿.md"})
        pub.restore(self.f)
        self.assertEqual(snapshot(),old)
        pub.restore(work)
        self.assertEqual(snapshot(),current)

    def test_new_audio_edition_uses_distinct_index_and_restore(self):
        self.publish()
        files = self.files()
        self.assertEqual(self.read("summary-source.txt"), "audio")
        self.assertEqual(self.read("state.txt"), "done")
        self.assertEqual(self.read("summary-mode.txt"), "local")
        self.assertIn("[00:29:02] 原音", self.read("会议纪要.md"))
        html = self.read("会议纪要.html")
        self.assertIn("录音中断", html)
        self.assertNotIn("旧画面警告", html)
        self.assertNotIn("旧整理失败", html)
        self.assertIn("Codex 原音整理", html)
        self.assertIn("sample-model", html)
        self.assertIn('data-audio-time="1742"', html)
        self.assertNotIn('data-turn="1"', html.split("</article>")[0])
        self.assertIn('data-sec="60"', html)
        self.assertIn('原逐字稿。', html)
        self.assertNotIn("<script>alert", html)
        self.assertEqual(json.loads(self.read("summary.json"))["audio_evidence"][0]["clock"], "00:29:02")
        self.assertEqual({k:v for k,v in files.items() if k not in pub.FILES},
                         {k:v for k,v in self.old.items() if k not in pub.FILES})
        pub.restore(self.f)
        self.assertEqual(self.files(), self.old)
        pub.restore(self.f)
        self.assertEqual(self.files(), files)

    def test_no_transcript_is_required_and_no_false_player(self):
        for name in ["transcript.md", "会议录音.m4a", *pub.DOCUMENTS]:
            (self.f / name).unlink()
        self.publish()
        html = self.read("会议纪要.html")
        self.assertIn('00:29:02', html)
        self.assertNotIn('data-audio-time="1742"', html)
        self.assertFalse(list(self.archive.glob("*/manifest.json")))

    def test_failed_render_does_not_replace_anything(self):
        with patch.object(pub.report, "render", side_effect=RuntimeError("synthetic")):
            with self.assertRaises(RuntimeError):
                self.publish()
        self.assertEqual(self.old, self.files())
        self.assertFalse(self.archive.exists())

    def test_incomplete_generation_is_refused(self):
        self.data["actions"][0]["refs"] = [2]
        with self.assertRaises(ValueError):
            self.publish()
        self.data["actions"] = []
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.old, self.files())

    def test_late_permission_error_rolls_back(self):
        real_replace = Path.replace
        def fail_html(p, destination):
            if destination == self.f / "会议纪要.html":
                raise PermissionError("locked")
            return real_replace(p, destination)
        with patch.object(Path, "replace", fail_html):
            with self.assertRaises(PermissionError):
                self.publish()
        self.assertEqual(self.old, self.files())
        self.assertFalse(list(self.archive.glob("*/manifest.json")))

    def test_edited_backup_is_not_installed(self):
        self.publish()
        latest = self.files()
        next(self.archive.glob("*/会议纪要.md")).write_text("损坏", encoding="utf-8")
        with self.assertRaises(ValueError):
            pub.restore(self.f)
        self.assertEqual(self.files(), latest)

    def test_backup_survives_a_locked_rollback_target(self):
        real_replace = Path.replace
        def locked(p, destination):
            if destination == self.f / "会议纪要.html" or (
                    destination == self.f / "会议纪要.md" and p.read_text(encoding="utf-8") == "旧版"):
                raise PermissionError("locked")
            return real_replace(p, destination)
        with patch.object(Path, "replace", locked), self.assertRaises(PermissionError):
            self.publish()
        self.assertEqual(next(self.archive.glob("*/会议纪要.md")).read_bytes(), self.old["会议纪要.md"])
        pub.restore(self.f)
        self.assertEqual(self.old, self.files())

    def test_restore_ignores_user_paths(self):
        self.publish()
        latest = self.files()
        next(self.archive.glob("*/manifest.json")).write_text(
            json.dumps({"../other/会议纪要.md": "fake", "会议纪要.html": "fake"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            pub.restore(self.f)
        self.assertEqual(self.files(), latest)


if __name__ == "__main__":
    unittest.main()
