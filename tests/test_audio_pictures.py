"""Synthetic audio+frame reports only. All fixtures live in temporary folders."""
import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import report


def fixture(folder):
    for name, text in {
        "audio-mode.txt": "zoom", "video-mode.txt": "zoom",
        "transcript.md": "- [00:00:01] 发言人1　本机逐字稿时间应独立于原音要点。",
        "会议录音.m4a": "placeholder", "会议录像.mp4": "placeholder",
    }.items():
        (folder / name).write_text(text, encoding="utf-8")
    (folder / "frames").mkdir()
    for i in (2, 3, 5):
        (folder / "frames" / f"frame-{i:04d}.jpg").write_bytes(b"\xff\xd8\xff" + bytes([i]) + b"\xff\xd9")
    return dict(title="云端服务 · 连接重试评审", overview="会议讨论了连接重试与恢复条件。",
                audio_evidence=[dict(clock="00:00:08", speaker="原音", text="先检查连接。"),
                                dict(clock="00:00:11", speaker="原音", text="超时后重试。")],
                visuals=[
                    dict(id=5, sec=14.75, title="失败率随时间变化", caption="恢复后失败率下降。", discussion="", refs=[]),
                    dict(id=3, sec=9.25, title="重试条件", caption="判断重试次数 i < 3。",
                         discussion="仅在超时后重试。", refs=[2])],
                figures=[dict(topic=1, kind="flow", title="处理步骤", unit="", items=[
                    dict(label="检查", value="先检查连接", hint="", refs=[1]),
                    dict(label="重试", value="超时后重试", hint="", refs=[2])])],
                topics=[dict(title="连接重试条件", summary="先检查连接，超时后重试。", refs=[1, 2], frames=[3]),
                        dict(title="代码片段", summary="画面显示重试上限。", refs=[], frames=[3])],
                actions=[dict(task="补充测试", owner="小杨", due="未明确", refs=[1], frames=[5])],
                questions=[dict(text="待确认恢复时点。", refs=[], frames=[5])], decisions=[])


class AudioPictureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.doc = fixture(self.folder)

    def render(self, **opts):
        return report.render(self.folder, self.doc, "audio", **opts).read_text(encoding="utf-8")

    def test_topic_has_single_embedded_jpeg_and_distinct_video_and_audio_times(self):
        html = self.render()
        body = html.split("</article>")[0]
        section = body.split('id="topic-1"')[1].split('</section>')[0]
        self.assertIn("Codex 原音图文整理", html)
        self.assertIn('data-figure="flow"', section)
        self.assertIn('id="frame-3"', section)
        self.assertIn('i &lt; 3', section)
        self.assertIn('data-frame-time="9.250"', section)
        self.assertIn('data-audio-time="11"', section.split('id="frame-3"')[1])
        self.assertNotIn('data-turn=', body)
        self.assertIn('data-turn="1"', html)
        self.assertEqual(html.count('id="frame-3"'), 1)
        self.assertEqual(html.count('href="#frame-3"'), 2)
        self.assertEqual(html.count('href="#frame-5"'), 2)
        self.assertIn('id="frame-5"', body.split('id="frame"')[1])
        self.assertEqual(html.count('src="data:image/jpeg;base64,'), 2)
        self.assertEqual(html.count('<dialog id="viewer"'), 1)
        self.assertNotIn('id="frame-2"', html)
        self.assertIn('img-src data:', html)
        self.assertIn("connect-src 'none'", html)

    def test_no_stale_images_or_visual_warnings_for_nonvisual_sessions(self):
        (self.folder / "visual-warning.txt").write_text("旧画面警告", encoding="utf-8")
        for audio, video in (("room", "zoom"), ("zoom", "off"), ("zoom", ""), ("", "zoom"), ("zoom", "zoom")):
            (self.folder / "audio-mode.txt").write_text(audio)
            (self.folder / "video-mode.txt").write_text(video)
            if audio == video == "zoom":
                del self.doc["visuals"]
            with patch.object(report, "load_pictures", side_effect=AssertionError):
                html = self.render()
            self.assertIn("Codex 原音整理", html)
            self.assertNotIn("旧画面警告", html)
            self.assertNotIn("img-src", html)
            self.assertNotIn('href="#frame-', html)
            self.assertNotIn('id="viewer"', html)
            if audio == "room" or video == "off":
                self.assertNotIn('<video ', html)

    def test_staged_visual_warning(self):
        self.doc["visuals"] = []
        stage = self.folder / "draft"
        stage.mkdir()
        (stage / "visual-warning.txt").write_text("截图缺失，本次只根据原音整理。", encoding="utf-8")
        (self.folder / "visual-warning.txt").write_text("旧版警告", encoding="utf-8")
        html = self.render(output_dir=stage)
        self.assertIn("截图缺失", html)
        self.assertNotIn("旧版警告", html)
        self.assertIn("Codex 原音整理", html)
        self.assertNotIn("img-src", html)

    def test_missing_frame_and_inert_metadata(self):
        (self.folder / "frames/frame-0005.jpg").unlink()
        self.doc["visuals"][1]["title"] = '"><script>fake()</script>'
        html = self.render()
        self.assertNotIn("<script>fake", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("部分关键画面缺失", html)
        self.assertNotIn('href="#frame-5"', html)
        self.assertEqual(html.count("src=\"data:image/jpeg;base64,"), 1)

    def test_long_deck_embeds_each_frame_once_with_correct_refs_and_bytes(self):
        self.doc["visuals"] = []
        expected = {}
        for idx in [*range(1,301), 10001]:
            raw = b"\xff\xd8\xff" + idx.to_bytes(4,"big") + b"\xff\xd9"
            (self.folder / "frames" / f"frame-{idx:04d}.jpg").write_bytes(raw)
            self.doc["visuals"].append(dict(id=idx,sec=idx,title=f"页面{idx}",caption="说明",refs=[1]))
            expected[idx] = base64.b64encode(raw).decode()
        self.doc["topics"][0]["frames"] = [300,37,10001,300]
        self.doc["topics"][0]["summary"] = '页面内容 src="data:image/jpeg;base64,@1@"'
        html = self.render()
        self.assertEqual(html.count('src="data:image/jpeg;base64,'), len(expected))
        self.assertIn('src=&quot;data:image/jpeg;base64,@1@&quot;', html)
        self.assertNotIn('src="data:image/jpeg;base64,@', html)
        for idx, data in expected.items():
            self.assertEqual(html.count(f'id="frame-{idx}"'), 1)
            self.assertIn(f'alt="页面{idx}" src="data:image/jpeg;base64,{data}"',html)
        for idx in (37,300,10001):
            self.assertEqual(html.count(f'href="#frame-{idx}"'), 1)
        self.assertLess(html.index('id="frame-37"'), html.index('id="frame-300"'))

    def test_file_changed_during_stream_keeps_previous_html(self):
        previous = self.render()
        original = report._write_illustrated

        def modify(*args):
            (self.folder / "frames/frame-0003.jpg").write_bytes(b"\xff\xd8\xffnew\xff\xd9")
            return original(*args)

        with patch.object(report,"_write_illustrated",side_effect=modify):
            with self.assertRaises(ValueError):
                self.render()
        self.assertEqual((self.folder/"会议纪要.html").read_text(encoding="utf-8"),previous)
        self.assertFalse(list(self.folder.glob(".illustrated-*")))


if __name__ == "__main__":
    unittest.main()
