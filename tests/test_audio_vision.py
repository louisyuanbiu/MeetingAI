"""Offline synthetic checks of original-audio notes + shared-screen fusion."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import audio_vision
from minutes import Record
import online
import vision


def note(seconds, text):
    return Record(vision._clock(seconds), "", text, "原音", text)


def topic(refs, frames, summary="盒子已清点。"):
    return dict(title="清点", summary=summary, refs=refs, frames=frames)


def picture(idx, refs):
    return dict(id=idx, title="复核步骤", caption="表中标示蓝色和白色两个类别。",
                discussion="周五下午验收。", refs=refs, sec=999)


def edition(topics, images=()):
    return dict(title="合成验收示例", overview="清点已完成，验收时间有调整。", topics=topics,
                decisions=[], actions=[], questions=[], visuals=list(images))


def bars():
    items = [dict(label=color + "盒子", value=count, hint="", refs=[i])
             for i, (color, count) in enumerate([("蓝色", "37"), ("白色", "9")], 1)]
    return dict(topic=1, kind="bars", title="两类盒子数量", unit="个", items=items)


class AudioVisionTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.folder = root = Path(tmp.name)
        (root / "STOP").touch()
        (root / "audio-mode.txt").write_text("zoom")
        (root / "video-mode.txt").write_text("zoom")
        (root / "frames").mkdir()
        (root / "transcript.md").write_text("禁止传输旧逐字稿", encoding="utf-8")
        (root / "frames" / "frame-0036.jpg").write_bytes(b"\xff\xd8\xffstale\xff\xd9")
        self.frames = self.pictures(2)
        self.records = [note(1, "有 37 个蓝色盒子。"), note(12, "有 9 个白色盒子。"),
                        note(24, "取消周二的验收，改到周五下午。")]
        self.invoke = self.enterContext(patch.object(online, "invoke"))
        self.status = []

    def pictures(self, count):
        result = []
        for i in range(1, count + 1):
            path = self.folder / "frames" / f"frame-{i:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff" + bytes([i]) + b"\xff\xd9")
            result.append(dict(id=i, sec=10*i+.3, path=path))
        return result

    def summarize(self):
        return audio_vision.summarize("mock", self.folder, self.records, {"audio"},
                                      self.frames, self.status.append)

    def test_image_only_fact_spoken_change_and_figure(self):
        data = edition([topic([1, 2], [1], "蓝色盒子37个，白色盒子9个。"),
                        topic([], [2], "屏幕展示验收标准。")], [picture(2, []), picture(1, [1, 2])])
        data["decisions"] = [dict(text="周二验收改到周五下午。", refs=[3], frames=[2])]
        data["figures"] = [bars()]
        self.invoke.return_value = (data, "picture")
        result, model = self.summarize()
        self.assertEqual(model, "audio, picture")
        self.assertEqual([v["sec"] for v in result["visuals"]], [10.3, 20.3])
        self.assertEqual(result["visuals"][1]["discussion"], "")
        self.assertEqual(result["figures"], [bars()])
        self.assertEqual(result["topics"][1]["refs"], [])
        self.assertEqual(result["decisions"], data["decisions"])
        args, kwargs = self.invoke.call_args
        self.assertNotIn("旧逐字稿", args[1])
        self.assertIn("取消周二", args[1])
        self.assertEqual([j[3] for j in kwargs["attachments"]], [1, 2])
        self.assertIn(vision.VISUAL_RULES, kwargs["instructions"])
        self.assertIn(vision.FRAME_RULES, kwargs["instructions"])
        self.assertIn("figures", kwargs["spec_override"]["required"])

    def test_reject_invalid_links_and_silent_commitments(self):
        invalid = [
            edition([topic([1], [2])], [picture(1, [])]),
            edition([topic([1], [36])], [picture(36, [])]),
            edition([topic([1], [1])], [picture(1, [77])]),
            edition([topic([4], [1])], [picture(1, [])]),
            edition([topic([1], [1])], [picture(1, [1]), picture(1, [2])]),
            edition([topic([1], [1])], [dict(picture(1, [1]), discussion="发言人3负责。")]),
            dict(edition([topic([1], [])], [picture(1, [])]),
                 decisions=[dict(text="正式批准", refs=[], frames=[1])]),
            dict(edition([topic([1], [])], [picture(1, [])]),
                 actions=[dict(task="交付", owner="小林", due="周五", refs=[], frames=[1])]),
        ]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.invoke.return_value = (item, "picture")
                self.summarize()

    def test_no_useful_screen_still_accepts_audio_result(self):
        data = edition([topic([1, 2], [])])
        data["figures"] = [dict(bars(), unit="台")]
        self.invoke.return_value = (data, "picture")
        result, _ = self.summarize()
        self.assertFalse(result["visuals"])
        self.assertNotIn("figures", result)

    def test_only_valid_recorded_scope_can_send(self):
        for file, value in (("audio-mode.txt", "room"), ("audio-mode.txt", "other"),
                            ("video-mode.txt", "off"),
                            ("audio-mode.txt", ""), ("video-mode.txt", "")):
            path = self.folder / file
            path.write_text(value)
            with self.assertRaises(ValueError):
                self.summarize()
            path.write_text("zoom")
        (self.folder / "STOP").unlink()
        with self.assertRaises(ValueError):
            self.summarize()
        self.invoke.assert_not_called()

    def test_no_other_path_or_invalid_jpeg(self):
        self.frames[0]["path"] = self.frames[1]["path"]
        with self.assertRaises(ValueError):
            self.summarize()
        self.frames = self.pictures(2)
        self.frames[0]["path"].write_bytes(b"not jpeg")
        with self.assertRaises(ValueError):
            self.summarize()
        self.invoke.assert_not_called()

    def test_merge_carries_original_ids_and_omits_repeat_attachments(self):
        seen = []
        final_only = []
        self.frames = self.pictures(10)
        self.records = [note(10*i, f"测试用例{i}。") for i in range(1, 11)]

        def invoke(exe, payload, merge, **kwargs):
            final_only.append("figures" in kwargs["spec_override"]["required"])
            if merge:
                self.assertFalse(kwargs["attachments"])
                self.assertNotIn("visuals", kwargs["spec_override"]["required"])
                self.assertIn("复核步骤", payload)
                return edition([topic([1, 10], [1, 10])]), "combined"
            ids = [item["id"] for item in json.loads(payload.splitlines()[1])]
            seen.append(ids)
            if ids[0] == 9:
                self.assertIn("测试用例8", payload)
            self.assertEqual(ids, [image[3] for image in kwargs["attachments"]])
            keep = 1 if 1 in ids else 10
            return edition([topic([keep], [keep])], [picture(keep, [keep])]), "images"

        self.invoke.side_effect = invoke
        doc, model = self.summarize()
        self.assertEqual(seen, [list(range(1, 9)), [9, 10]])
        self.assertEqual(final_only, [False, False, True])
        self.assertEqual(model, "audio, combined, images")
        self.assertEqual([v["id"] for v in doc["visuals"]], [1, 10])
        self.assertEqual(doc["topics"][0]["frames"], [1, 10])
        self.assertEqual(doc["topics"][0]["refs"], [1, 10])

    def test_cross_batch_and_unreviewed_frame_ids_are_rejected(self):
        self.frames = self.pictures(9)
        self.invoke.return_value = edition([topic([1], [9])], [picture(9, [1])]), "images"
        with self.assertRaises(ValueError):
            self.summarize()
        self.invoke.side_effect = [(edition([topic([1], [1])], [picture(1, [1])]), "images"),
                                   (edition([topic([], [9])], [picture(9, [])]), "images"),
                                   (edition([topic([1], [2])]), "merged")]
        with self.assertRaises(ValueError):
            self.summarize()

    def test_multilevel_merge_preserves_images_and_uses_figures_only_once(self):
        self.frames = self.pictures(5)
        finals = []

        def invoke(exe, payload, merge, **kwargs):
            final = "figures" in kwargs["spec_override"]["required"]
            finals.append(final)
            if not merge:
                order = json.loads(payload.splitlines()[1])
                if order:
                    idx = order[0]["id"]
                    return edition([topic([], [idx], "屏幕上的代码。")], [picture(idx, [])]), "imgs"
                rows = [json.loads(line) for line in payload.splitlines()[3:]]
                return edition([topic([line[0] for line in rows], [])]), "audio"
            docs = [json.loads(line) for line in payload.splitlines()]
            refs = sorted({r for doc in docs for t in doc["topics"] for r in t["refs"]})
            ids = [v["id"] for doc in docs for v in doc["visuals"]]
            result = edition([topic(refs, ids, "蓝色盒子37个，白色盒子9个。")])
            if final:
                result["figures"] = [bars()]
            return result, "merged"

        self.invoke.side_effect = invoke
        with patch.object(vision, "MAX_IMAGES", 1), patch.object(online, "MAX_INPUT", 15):
            doc, _ = self.summarize()
        self.assertEqual(finals.count(True), 1)
        self.assertTrue(finals[-1])
        self.assertEqual([v["id"] for v in doc["visuals"]], [1, 2, 3, 4, 5])
        self.assertEqual(doc["topics"][0]["frames"], [1, 2, 3, 4, 5])
        self.assertEqual(doc["figures"], [bars()])

    def test_long_meeting_must_include_both_ends_of_audio(self):
        self.records = [note(i, "讨论清单。") for i in range(40)]
        self.invoke.return_value = (edition([topic([1], [1])], [picture(1, [40])]), "test")
        with self.assertRaises(ValueError):
            self.summarize()

    def test_hundreds_of_live_pages_merge_without_resending_or_losing_pages(self):
        self.frames = []
        prior = {}
        for idx in range(1,301):
            path = self.folder/"frames"/f"frame-{idx:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff" + str(idx).encode() + b"\xff\xd9")
            self.frames.append(dict(id=idx, path=path, sec=idx*36-.5))
            prior[idx] = dict(picture(idx, [idx]), sec=idx*36-.5, caption="本页说明。"*80)
        records = [note(i*36-3,f"评审第{i}页。") for i in prior]
        seen = []
        def invoke(exe,payload,merge,**kwargs):
            self.assertFalse(kwargs["attachments"])
            self.assertLessEqual(len(payload), online.MAX_INPUT)
            if merge:
                groups = [json.loads(line) for line in payload.splitlines()]
                ids = [i for doc in groups for row in doc["topics"] for i in row["frames"]]
                self.assertTrue(set(ids) <= {v["id"] for doc in groups for v in doc["visuals"]})
            else:
                lines = payload.splitlines()
                ids = [v["id"] for v in json.loads(lines[lines.index("已核对画面表")+1])]
                seen.extend(ids)
            edges = [min(ids),max(ids)]
            return edition([topic(edges,edges)]), "mock"
        self.invoke.side_effect=invoke
        doc,_ = audio_vision.summarize("mock",self.folder,records,{"audio"},self.frames,
                                       self.status.append,prior=prior)
        self.assertEqual(seen,list(prior))
        self.assertEqual([row["id"] for row in doc["visuals"]],list(prior))
        self.assertEqual(doc["visuals"][-1]["caption"],prior[300]["caption"])
        self.assertEqual(doc["topics"][0]["frames"],[1,300])

    def test_timeout_is_redacted(self):
        self.invoke.side_effect = subprocess.TimeoutExpired("private-meeting", 1)
        with self.assertRaises(online.Unavailable) as exc:
            self.summarize()
        self.assertNotIn("private-meeting", str(exc.exception))


if __name__ == "__main__":
    unittest.main()
