"""Offline tests of consent boundaries and evidence in visual meeting summaries."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import keyframes
import online
import pipeline
import vision
from transcribe import write


def doc():
    return dict(title="灰度方案", overview="调整流量。", decisions=[], actions=[], questions=[], topics=[])


def shot(i, refs):
    return dict(id=i, title="灰度", caption="流量 5%", discussion="调整灰度比例。", refs=refs)


class VisualTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path(__file__).resolve().parent, prefix="图文测试 ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        (self.folder / "会议录像.mp4").touch()
        (self.folder / "frames").mkdir()

    def frames(self, n):
        items = []
        for i in range(1, n+1):
            p = self.folder / "frames" / f"frame-{i:04d}.jpg"
            p.write_bytes(b"\xff\xd8\xff" + bytes([i]) + b"\xff\xd9")
            items.append(dict(id=i, sec=i*10+.5, path=p))
        return items

    def test_mode_and_stop_gate(self):
        self.frames(1)
        with patch.object(keyframes, "extract") as take, patch.object(online, "generate",return_value=doc()) as send, \
             patch.object(pipeline, "run_worker", return_value=0):
            for mode in ("", "local", "codex", "visual"):
                write(self.folder / "summary-mode.txt", mode)
                self.assertEqual(pipeline.summarize(self.folder), ("local", None))
            (self.folder / "STOP").touch()
            for mode in ("", "local", "unknown"):
                write(self.folder / "summary-mode.txt", mode)
                self.assertEqual(pipeline.summarize(self.folder), ("local", None))
            send.assert_not_called()
            for mode, screen in (("codex", "display"), ("visual", "off")):
                write(self.folder / "summary-mode.txt", mode)
                write(self.folder / "video-mode.txt", screen)
                self.assertEqual(pipeline.summarize(self.folder), ("codex", doc()))
                send.assert_called_once_with(self.folder)
                send.reset_mock()
            take.assert_not_called()

    def test_room_ignores_stale_video_and_visual_preference(self):
        write(self.folder / "summary-mode.txt", "visual")
        write(self.folder / "audio-mode.txt", "room")
        write(self.folder / "video-mode.txt", "teams")
        (self.folder / "STOP").touch()
        self.frames(1)
        with patch.object(keyframes, "extract") as take, patch.object(online, "generate", return_value=doc()) as send:
            self.assertFalse(pipeline.visual_requested(self.folder))
            self.assertEqual(pipeline.summarize(self.folder), ("codex", doc()))
            send.assert_called_once_with(self.folder)
            take.assert_not_called()

    def test_unusable_video_or_response_reverts_to_text(self):
        write(self.folder / "summary-mode.txt", "visual")
        (self.folder / "STOP").touch()
        frames = self.frames(1)
        for result in (OSError(), [], frames):
            with patch.object(keyframes, "extract", side_effect=[result]) as extract, \
                 patch.object(online, "generate", side_effect=[online.Unavailable("图文核对失败"), doc()] if result==frames else [doc()]) as send:
                self.assertEqual(pipeline.summarize(self.folder), ("codex", doc()))
                extract.assert_called_once_with(self.folder)
                send.assert_called_with(self.folder)
                self.assertEqual(send.call_count, 2 if result==frames else 1)
                self.assertTrue(pipeline.read(self.folder, "visual-warning.txt"))
                self.assertEqual(pipeline.read(self.folder, "visual-count.txt"), "0")

    def test_batches_time_and_sources(self):
        records = [SimpleNamespace(clock=f"00:{i//6:02d}:{i%6*10:02d}", speaker="我", text=f"内容{i}") for i in range(1,11)]
        groups = []
        def invoke(exe, payload, merge, **kwargs):
            data = doc()
            if merge:
                self.assertNotIn("attachments", kwargs)
                self.assertEqual(len(payload.splitlines()), 2)
                data["topics"] = [dict(title="进度", summary="调整进度", refs=[1,10], frames=[1,10])]
            else:
                images = kwargs["attachments"]
                ids = [item["id"] for item in json.loads(payload.splitlines()[1])]
                self.assertEqual([blob[3] for blob in images], ids)
                groups.append(ids)
                if 9 in ids:
                    self.assertIn("内容8", payload)
                data["visuals"] = [dict(shot(i,[i]),sec=999) for i in ids if i in (1,10)]
            return data, "mock"
        with patch.object(online, "find_codex",return_value="test"), patch.object(online, "invoke",invoke):
            result, _ = vision.summarize(self.folder, records, self.frames(10))
            self.assertEqual(groups,[list(range(1,9)),[9,10]])
            self.assertEqual([i["sec"] for i in result["visuals"]],[10.5,100.5])
            self.assertEqual(result["topics"][0]["frames"],[1,10])

    def test_no_commitments_from_silent_slides(self):
        data = dict(doc(), visuals=[shot(1,[])], topics=[dict(title="演示", summary="灰度", refs=[], frames=[1])])
        frames = self.frames(1)
        with patch.object(online,"find_codex",return_value="test"), patch.object(online,"invoke",return_value=(data,"test")):
            result, _ = vision.summarize(self.folder, [], frames)
            self.assertEqual(result["visuals"][0]["discussion"],"")
            self.assertEqual(result["topics"][0]["refs"],[])
            data["decisions"] = [dict(text="同意上线", refs=[], frames=[1])]
            with self.assertRaises(ValueError):
                vision.summarize(self.folder, [], frames)

    def test_reject_unknown_or_duplicate_evidence(self):
        pics = vision.check_files(self.folder, self.frames(2))
        for item in ([shot(1,[2])], [shot(2,[1])], [shot(1,[1]),shot(1,[1])], [shot(True,[])]):
            with self.assertRaises(ValueError):
                vision.extract_visuals(dict(visuals=item), [1], pics, {1})
        for bad in (0,2,True,"1"):
            data = dict(doc(), questions=[dict(text="何时发布", refs=[1], frames=[bad])])
            with self.assertRaises(ValueError):
                online.validate(data, {1}, {"我"}, screen_ids={1})

    def test_reject_other_paths_and_invalid_jpeg(self):
        frames = self.frames(2)
        with self.assertRaises(ValueError):
            vision.check_files(self.folder,[dict(frames[0],path=frames[1]["path"])])
        with self.assertRaises(ValueError):
            vision.check_files(self.folder,frames*19)
        frames[0]["path"].write_bytes(b"not an image")
        with self.assertRaises(ValueError):
            vision._images([1],vision.check_files(self.folder,frames))
        (self.folder / "copy.jpg").hardlink_to(frames[1]["path"])
        with self.assertRaises(ValueError):
            vision.check_files(self.folder,[frames[1]])

    def test_cli_only_attaches_supplied_jpegs(self):
        frames = self.frames(2)
        images = vision._images([2,1],vision.check_files(self.folder,frames))
        paths = []
        def run(args, **kwargs):
            self.assertNotIn(str(self.folder), str(args))
            self.assertNotIn("敏感文本",str(args))
            self.assertIn("敏感文本",kwargs["input"].decode())
            paths.extend(Path(args[i+1]) for i, arg in enumerate(args) if arg=="--image")
            self.assertEqual([p.read_bytes() for p in paths],images)
            self.assertTrue(all(p.parent==Path(kwargs["cwd"]) for p in paths))
            return SimpleNamespace(returncode=0,stdout=json.dumps(doc()).encode(),stderr=b"model: mock\n")
        with patch.object(subprocess,"run",run):
            online.invoke("stub","敏感文本",False,attachments=images)
        self.assertTrue(all(not p.exists() for p in paths))


if __name__ == "__main__":
    unittest.main()
