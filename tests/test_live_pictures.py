"""Synthetic fixtures only. No capture device or network required."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import audio_vision
import keyframes
import live_codex
import live_frames
import live_meeting
import live_pictures
import online
from minutes import Record


class LivePicturesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = f = self.root/"录音记录"/"2026-12-28_10-00-00"
        fixture = Path(__file__).parent/"combined-fixture"/"录音记录"/f.name
        shutil.copytree(fixture,f,ignore=shutil.ignore_patterns("frames","STOP","*.m4a"))
        for key in ("summary-mode", "live-mode"):
            (f/(key+".txt")).write_text("combined")
        (f/"live-visual.txt").write_text("on")
        self.live = live_meeting.LiveSession(f, self.root)
        self.live.owner = os.getpid()
        self.live.exe = "mock"
        self.pics = self.live.pictures
        self.record = Record("00:00:07","","改到周五。","原音","改到周五。")
        self.row = dict(id=1,title="排期",caption="原定周二。",discussion="会上改为周五。",refs=[1])
        self.brief = dict(title="验收",summary="改到周五。",actions=[],decisions=[],pictures=[self.row])
        self.ask = self.enterContext(patch("codex_audio.ask",side_effect=AssertionError("unexpected call")))
        self.invoke = self.enterContext(patch.object(online,"invoke"))

    def test_display_before_stop_no_duplicate_upload(self):
        f = self.folder
        with patch.object(live_codex, "hear_with_images", return_value=([self.record],"mock",self.brief)) as hear:
            self.live.next_batch()
            images = hear.call_args.args[4]
            self.assertEqual(len(images),3)
        self.assertFalse((f/"STOP").exists())
        note = json.loads((f/"live-notes.json").read_text(encoding="utf-8-sig"))[0]
        self.assertEqual(note["pictures"][0]["clock"],"00:00:02")
        self.assertNotIn("jpeg",note["pictures"][0])
        self.assertEqual((f/"live-frames/frame-0001.jpg").read_bytes(),images[0]["jpeg"])
        self.assertFalse((f/"live-frames/frame-0002.jpg").exists())
        # Repeated slides do not require any new attachments. Reuse only
        # approved visual facts, never a previous oral conclusion as a fact.
        self.assertEqual(self.pics.sample(0,30),[])
        self.assertEqual(self.pics.recurring,[dict(title="排期",caption="原定周二。")])
        self.assertEqual(self.pics.sample(60,90),[])
        self.assertFalse(self.pics.recurring)
        (f/"STOP").touch()
        frames, cache, warning = self.pics.final_frames(lambda _:None)
        self.assertEqual((len(frames),len(cache),warning),(1,1,""))
        self.assertEqual(frames[0]["path"].read_bytes(),images[0]["jpeg"])
        self.verify_final(frames,cache,[])

    def verify_final(self,frames,cache,attached):
        self.invoke.return_value = (dict(title="验收",overview="确认安排。",figures=[],
            topics=[dict(title="验收",summary="改到周五。",refs=[1],frames=list(cache))],
            decisions=[],actions=[],questions=[],visuals=list(cache.values())),"mock")
        doc,_ = audio_vision.summarize("mock",self.folder,[self.record],{"audio"},frames,lambda _:None,prior=cache)
        self.assertEqual(len(doc["visuals"]),len(cache))
        args, kwargs = self.invoke.call_args
        self.assertEqual(kwargs["attachments"],attached)
        self.assertIn("已核对画面表",args[1])
        self.assertIn("原定周二",args[1])
        self.assertNotIn("没有附图",kwargs["instructions"])

    def test_middle_page_reindexed_and_tail_added(self):
        p = self.pics
        batch = p.sample(10,20)
        self.assertEqual(len(batch),1)
        p.submit(batch)
        p.accept(batch,self.brief,0,1)
        (self.folder/"STOP").touch()
        frames, cache, warning = p.final_frames(lambda _:None)
        self.assertEqual((len(frames),list(cache),warning),(3,[2],""))
        self.assertEqual(frames[1]["path"].read_bytes(),batch[0]["jpeg"])
        self.verify_final(frames,cache,[frames[i]["path"].read_bytes() for i in (0,2)])
        cache[2]["refs"]=[99]
        with self.assertRaises(ValueError):
            self.verify_final(frames,cache,[])

    def test_bad_video_keeps_voice(self):
        brief = dict(self.brief)
        del brief["pictures"]
        with patch.object(live_frames,"select",side_effect=OSError), \
             patch.object(live_codex,"hear",return_value=([self.record],"m",brief)):
            self.live.next_batch()
        self.assertEqual(self.live.records,[self.record])
        self.assertEqual(self.pics.sent,0)
        self.assertTrue(self.pics.warning)

    def test_stopping_during_selection(self):
        def stop(*args,**kwargs):
            (self.folder/"STOP").touch()
            return []
        with patch.object(live_frames,"select",side_effect=stop):
            self.live.next_batch()
        self.ask.assert_not_called()
        self.assertFalse(self.live.hashes)

    def test_opted_in_session_required(self):
        f = self.folder
        with patch.object(live_frames,"select") as select:
            for mode,src in [("combined","room"),("audio","zoom"),("local","zoom"),("visual","zoom")]:
                self.assertFalse(live_pictures.LivePictures(f,mode,src).sample(0,30))
            for key in ("summary-mode","live-mode","live-visual","video-mode","audio-mode"):
                file = f/(key+".txt")
                previous = file.read_bytes()
                file.write_text("off")
                self.assertEqual(self.pics.sample(0,30),[])
                self.assertEqual(self.pics.submit([self.row]),[])
                file.write_bytes(previous)
            select.assert_not_called()

    def test_cross_old_boundary_keep_dedup_and_discard_tampered(self):
        p = self.pics
        p.sent=35
        batch=p.sample(0,30)
        self.assertEqual([row["id"] for row in p.submit(batch)],[36,37,38])
        self.assertFalse(p.submit(batch))
        self.brief["pictures"].extend([dict(self.row,id=36,refs=[1,2]),dict(self.row,id=36)])
        p.accept(batch,self.brief,8,1)
        self.assertFalse(p.sample(0,30))
        self.assertEqual([r["refs"] for r in self.brief["pictures"]],[[9]])
        (self.folder/"live-frames/frame-0036.jpg").write_bytes(b"changed")
        (self.folder/"STOP").touch()
        with patch.object(keyframes,"extract",return_value=[]) as extract:
            frames, cache, warning = p.final_frames(lambda _:None)
        extract.assert_called_once_with(self.folder,exclude=p.seen)
        self.assertFalse(frames or cache)
        self.assertIn("变更",warning)

    def test_repeat_context_no_second_jpeg(self):
        self.ask.side_effect=None
        self.ask.return_value=({"clips":[dict(index=1,kind="speech",notes=[dict(at=4,detail="改到周五。")])],
                               "brief":dict(title="排期",summary="更正时间。",actions=[],decisions=[])},"mock")
        with patch.object(live_frames,"select",return_value=[]):
            self.pics.sample=lambda *args:[]
            self.pics.recurring=[dict(title="排期",caption="原定周二。")]
            self.live.next_batch()
        self.assertIn("原定周二",self.ask.call_args.args[1])
        self.assertNotIn("images",self.ask.call_args.kwargs)
        self.assertEqual(self.live.records[0].text,"改到周五。")
        self.assertNotIn("pictures",self.live.notes[0])

    def test_identical_bytes_are_suppressed_even_with_different_signatures(self):
        p = self.pics
        p.sent = 299
        def candidate(t, page):
            return dict(sec=t, jpeg=b"\xff\xd8\xff"+page+b"\xff\xd9", signature=object())
        with patch.object(live_frames, "select", return_value=[candidate(2,b"A"),candidate(7,b"A")]):
            first = p.sample(0,30)
        self.assertEqual([r["id"] for r in p.submit(first)],[300])
        p.accept(first,{},0,0)  # Not selected for display. Still don't send it again.
        with patch.object(live_frames, "select", return_value=[candidate(31,b"A"),candidate(37,b"B")]):
            second = p.sample(30,60)
        self.assertEqual([r["id"] for r in p.submit(second)],[301])
        self.assertEqual(second[0]["sec"],37)
