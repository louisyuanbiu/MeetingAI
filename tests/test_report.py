r"""Run via runtime\python.exe -I -X utf8 tests\test_report.py. Only fabricated inputs."""
import base64
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import re
import tempfile
import unittest

import report

# Small, synthetic 8x8 solid-color JPEG from a generated test source.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAQTGF2YzYxLjE5LjEwMAD/2wBDAAgEBAQEBAUFBQUFBQYGBgYGBgYGBgYGBgYHBwc"
    "ICAgHBwcGBgcHCAgICAkJCQgICAgJCQoKCgwMCwsODg4RERT/xABMAAEBAAAAAAAAAAAAAAAAAAAABgEBAQAAAAAAAAAAAAAAAAAAB"
    "QcQAQAAAAAAAAAAAAAAAAAAAAARAQAAAAAAAAAAAAAAAAAAAAD/wAARCAAIAAgDASIAAhEAAxEA/9oADAMBAAIRAxEAPwCZALJ+/9k="
)


class Markup(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def find(self, name):
        return [a for k, a in self.tags if k == name]


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='报告测试 ')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "2026-12-25_10-11-12"
        self.folder.mkdir()
        self.write("transcript.md", """# 会议逐字稿

2026-12-25 10:11:12　·　00:04:00　·　会议声 2 段　·　我 1 段

> 发言人编号按本场首次识别的顺序分配。
- [00:00:04] **我**　我汇总。
- [00:00:04] **发言人2**　日期没定。
- [00:02:33] 发言人1　先测试。
""")
        self.doc = {
            "title": "演示",
            "overview": "范围已定。",
            "topics": [{"title": "范围", "summary": "测试先行", "refs": [3]}],
            "decisions": [{"text": "先测试。", "refs": [3, 3]}],
            "actions": [{"owner": "我", "due": "未明确", "task": "汇总结果", "refs": [1]}],
            "questions": [{"text": "何时开始？", "refs": [2]}]
        }

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def test_organized_session_public_report_and_private_frames(self):
        work = self.folder/"会议数据"
        work.mkdir()
        (work/".layout-v1").write_bytes(b"MeetingAI/1")
        (work/"summary-model.txt").write_text("synthetic")
        (work/"audio-mode.txt").write_text("zoom")
        (work/"video-mode.txt").write_text("zoom")
        frames = work/"frames"
        frames.mkdir()
        (frames/"frame-0001.jpg").write_bytes(JPEG)
        (self.folder/"transcript.md").rename(self.folder/"逐字稿.md")
        self.write("逐字稿.md", "- [00:00:00] 我　核对演示结果。")
        self.write("会议录音.m4a", "audio")
        self.write("会议录像.mp4", "video")
        self.doc.update(visuals=[dict(id=1, sec=0, title="样图", caption="仅供演示", discussion="",refs=[])])
        for folder in (self.folder,work):
            path = report.render(folder,self.doc,"codex")
            self.assertEqual(path,self.folder/"会议纪要.html")
            html = path.read_text(encoding="utf-8")
            for expected in ("核对演示结果。", "synthetic", "2026 年 12 月 25 日  10:11",
                             'src="会议录音.m4a"', 'src="会议录像.mp4"', 'id="frame-1"'):
                self.assertIn(expected,html)
            self.assertNotIn("会议数据",html)
            self.assertEqual({p.name for p in self.folder.iterdir()},
                             {"会议数据","会议录音.m4a","会议录像.mp4","会议纪要.html","逐字稿.md"})
            self.assertFalse((work/"会议纪要.html").exists())

    def build(self, mode="codex"):
        out = report.render(self.folder, self.doc if mode=="codex" else None, mode)
        self.assertEqual(out, self.folder / '会议纪要.html')
        self.assertFalse(list(self.folder.glob("*.tmp")))
        text = out.read_text(encoding='utf-8')
        self.markup = Markup(text)
        self.assertEqual(len(self.markup.find("script")), 1)
        policy = next(a['content'] for a in self.markup.find('meta') if a.get("http-equiv") == "Content-Security-Policy")
        for tag in ("script", "style"):
            body = re.search(rf"<{tag}>(.*?)</{tag}>",text,re.S)[1].encode("utf-8")
            expected = base64.b64encode(hashlib.sha256(body).digest()).decode("ascii")
            self.assertIn(f"{tag}-src 'sha256-{expected}'",policy)
        self.assertIn("connect-src 'none'",policy)
        ids = [attrs["id"] for tag, attrs in self.markup.tags if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        for tag, attrs in self.markup.tags:
            if "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"))
                self.assertIn(attrs["href"][1:], ids)
            if tag == "img":
                self.assertTrue(attrs["src"].startswith("data:image/jpeg;base64,"))
                self.assertTrue(base64.b64decode(attrs["src"].split(",")[1], validate=True).startswith(b"\xff\xd8\xff"))
            elif 'src' in attrs:
                self.assertIn(attrs['src'], ["会议录像.mp4", "会议录音.m4a"])
            self.assertFalse(any(key.startswith("on") for key in attrs))
        return text

    def test_playback_controls_are_self_contained_and_only_for_playback(self):
        self.assertNotIn('playback-skip', self.build())
        self.write("会议录像.mp4", "video")
        html = self.build()
        for name in ("skip-back", "skip-forward", "skip-seconds", "playback-rate"):
            self.assertIn(f'id="{name}"', html)

    def test_cloud_refs_and_media(self):
        self.write("会议录像.mp4", "video fixture")
        self.write("会议录音.m4a", "audio fixture")
        text = self.build()
        self.assertEqual(self.markup.find("video")[0]["src"],"会议录像.mp4")
        self.assertEqual(self.markup.find("audio")[0]["src"],"会议录音.m4a")
        self.assertIn('id="turn-3" data-sec="153"',text)
        self.assertIn('id="turn-1" data-sec="4"',text)
        self.assertIn('id="turn-2" data-sec="4"',text)
        self.assertIn("10:11",text)
        self.assertIn("00:04:00",text)
        self.assertIn("00:00:04 · 发言人2",text)
        self.assertIn("发言人编号按本场",text)
        self.assertEqual(text.count('href="#turn-3"'),3)
        self.assertIn("Codex 在线整理",text)

    def test_untrusted_fields_and_unknown_refs(self):
        payload = '</style></title><img src=x onerror=attack()><script>alert("unsafe")</script>'
        self.write("transcript.md",f"> {payload}\n- [00:01:23] **我**　{payload}")
        for key in ["title","overview"]:
            self.doc[key]=payload
        self.doc["actions"]=[{"task":payload,"owner":payload,"due":payload,"refs":[False, True, -1, 3, payload]}]
        self.write('summary-warning.txt',payload)
        text=self.build()
        self.assertIn('&lt;script&gt;',text)
        self.assertIn('原话待核对',text)
        self.assertNotIn('href="#turn-1"',text)
        self.assertNotIn('<img',text)

    def test_audio_only_and_legacy_fallback(self):
        self.write('会议录音.m4a','audio fixture')
        self.write('会议录像.mp4','')
        self.write('会议纪要.md','# 会议纪要\n## 后续行动\n- [00:00:04] **发言人2**　核对时间。\n- [00:04:55] <a href="https://example.com/">link</a>')
        self.write('summary-warning.txt','在线服务不可用')
        self.write('screen-warning.txt','未录制屏幕')
        text = self.build('local')
        self.assertNotIn('<video ',text)
        self.assertIn('<audio ',text)
        self.assertIn('本机模型整理',text)
        self.assertIn('在线服务不可用',text)
        self.assertIn('未录制屏幕',text)
        self.assertIn('href="#turn-2"',text.split("</article>")[0])
        self.assertNotIn('<a href="https:',text)

    def test_empty(self):
        self.write('transcript.md', '> 两路均未识别出发言。')
        text = self.build('extract')
        self.assertIn('两路均未识别出发言',text)
        self.assertIn('逐字摘录',text)
        self.assertNotIn('<audio ',text)
        self.assertNotIn('<video ',text)
        self.assertNotIn('id="query"',text)

    def test_long_turn_indexing_and_unknown_label(self):
        self.write('transcript.md', '- [00:00:01] **会议声**　' + '甲'*1100 + '\n- [02:34:18] 发言人12　测试。')
        text = self.build()
        self.assertIn('02:34:18 · 发言人12',text)
        self.assertIn('id="turn-2" data-sec="1"',text)

    def test_selected_frames_order_evidence_and_zoom(self):
        frames = self.folder / "frames"
        frames.mkdir()
        (frames/"frame-0008.jpg").write_bytes(JPEG)
        (frames/"frame-0004.jpg").write_bytes(JPEG)
        (frames/"frame-0003.jpg").write_bytes(JPEG)
        self.write("会议录像.mp4","sample")
        self.doc['visuals'] = [
            {"id":8, "sec":153.125, "title":"检查波形", "caption":"唤醒信号延后两个周期。", "discussion":"先测试。", "refs":[3]},
            {"id":4, "sec":4, "title":"分工", "caption":"提交清单", "discussion":"", "refs":[]}
        ]
        self.doc['actions'][0].update(refs=[],frames=[4])
        self.doc['topics'][0].update(frames=[8,8])
        self.doc['decisions'][0].update(frames=[8])
        self.doc['questions'][0].update(frames=[4])
        text = self.build()
        self.assertEqual(len(self.markup.find('img')),2)
        self.assertEqual([x["alt"] for x in self.markup.find("img")], ["分工","检查波形"])
        self.assertIn('img-src data:',text)
        self.assertIn('结合 2 张画面',text)
        self.assertNotIn("原话待核对",text)
        self.assertNotIn('frame-3"',text)
        self.assertNotIn('frame-0008.jpg',text)
        self.assertEqual(text.count('href="#frame-8"'),2)
        self.assertEqual(text.count('href="#frame-4"'),2)
        self.assertIn('data-frame-time="153.125"',text)
        self.assertIn('唤醒信号延后两个周期。',text)
        self.assertIn('href="#turn-3"',text.partition('<figure id="frame-8">')[2].partition('</figure>')[0])
        self.assertEqual(len(self.markup.find("dialog")),1)
        self.assertIn('aria-haspopup="dialog"', text)

    def test_visuals_ignore_invalid_inputs_and_never_follow_paths(self):
        frames = self.folder / 'frames'
        frames.mkdir()
        (frames/'frame-0001.jpg').write_bytes(JPEG)
        (frames/'frame-0002.jpg').write_bytes(b'<script>bad()</script>')
        (self.folder/'outside.jpg').write_bytes(JPEG)
        exploit = '"><script>bad()</script>'
        self.doc['visuals'] = [
            {"id":key,"sec":0,"title":"invalid","path":"../outside.jpg"}
            for key in ["../outside", "1", True, 0, 2, 3, 10000, [1]]
        ] + [{"id":1,"sec":float('nan'),"title":"invalid"},
             {"id":1,"sec":2.75,"title":exploit,"caption":exploit,"discussion":exploit,"refs":[]}]
        self.doc['actions'][0]['frames']=[1, exploit, 3, 10000]
        self.write('visual-warning.txt', '部分画面无法读取。')
        text = self.build()
        self.assertEqual(len(self.markup.find('img')),1)
        self.assertIn('部分画面无法读取。',text)
        self.assertIn('&lt;script&gt;',text)
        self.assertNotIn('invalid',text)
        self.assertNotIn('../outside',text)
        self.assertNotIn('data-frame-time="',text)

    def test_text_and_local_modes_exclude_images(self):
        frames = self.folder / 'frames'
        frames.mkdir()
        (frames/'frame-0001.jpg').write_bytes(JPEG)
        self.doc['visuals']=[]
        self.doc['actions'][0]['frames']=[1]
        self.assertNotIn('<img',self.build())
        self.doc['visuals']=[{"id":1,"sec":2,"title":"敏感画面"}]
        for mode in ['local', 'extract']:
            path = report.render(self.folder,self.doc,mode)
            text = path.read_text(encoding='utf-8')
            self.assertNotIn("data:image",text)
            self.assertNotIn("敏感画面",text)
            self.assertNotIn('img-src data:',text)
            self.assertNotIn('<dialog',text)

    def test_frame_link_is_not_embedded(self):
        frames = self.folder / "frames"
        frames.mkdir()
        original = self.folder / 'elsewhere.jpg'
        original.write_bytes(JPEG)
        link = frames / 'frame-0001.jpg'
        try:
            link.symlink_to(original)
        except OSError:
            link.hardlink_to(original)
        self.doc['visuals']=[{"id":1,"sec":1,"title":"不应显示"}]
        self.assertNotIn("data:image", self.build())


if __name__ == "__main__":
    unittest.main()
