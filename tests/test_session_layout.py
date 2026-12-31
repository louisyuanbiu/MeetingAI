"""Offline layout and legacy-upgrade tests, never real meetings."""
from pathlib import Path
import msvcrt
import os
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

import keyframes
import learning
import media
import minutes
import organize_sessions as migrate
import pipeline
import report
import session_layout as layout


class SessionLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.f = f = self.root/"录音记录"/"2026-12-29_10-00-00"
        f.mkdir(parents=True)
        for name,value in {"session.txt":"example","state.txt":"done","STOP":"","worker.lock":"",
                           "transcript.md":"- [00:00:01] **我**　合成发言。\n","会议纪要.md":"摘录",
                           "会议纪要.html":"old","会议录音.m4a":"old audio","user.txt":"keep"}.items():
            (f/name).write_text(value,encoding="utf-8")
        (f/"纪要备份"/"previous").mkdir(parents=True)
        (f/"纪要备份"/"previous"/"manifest.json").write_text("{}")
        self.data = self.f/layout.DATA

    def move(self):
        return migrate.organize(self.f,self.root,apply=True)

    def test_organize_existing_and_keep_unknown_files(self):
        self.assertIn("待整理",migrate.organize(self.f,self.root))
        self.assertFalse(self.data.exists())
        self.assertEqual(layout.work_dir(self.f),self.f)
        self.assertIn("校验一致",self.move())
        self.assertTrue(self.data.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
        self.assertEqual({p.name for p in self.f.iterdir() if p.is_file()},
                         {"会议纪要.html","会议录音.m4a","逐字稿.md","user.txt"})
        self.assertEqual((self.data/"纪要备份/previous/manifest.json").read_text(),"{}")
        self.assertEqual(layout.work_dir(self.f),self.data)
        self.assertTrue(learning.in_library(self.data,self.root))
        self.assertEqual(layout.session_name(self.data),self.f.name)
        self.assertEqual(layout.file_at(self.data,"transcript.md"),self.f/"逐字稿.md")
        self.assertTrue(minutes.read_transcript(self.data)[1])
        self.assertEqual(self.move(),"已整理")
        with patch.object(pipeline,"ROOT",self.root), patch("subprocess.Popen") as start:
            pipeline.show_report(self.data)
            self.assertEqual(start.call_args.args[0][-1],self.f.name)

    def test_same_name_or_running_or_locked_skipped(self):
        (self.f/"逐字稿.md").write_text("keep")
        with self.assertRaises(FileExistsError):
            self.move()
        (self.f/"逐字稿.md").unlink()
        with (self.f/"worker.lock").open("r+b") as guard:
            msvcrt.locking(guard.fileno(),msvcrt.LK_NBLCK,1)
            with self.assertRaises(OSError):
                self.move()
        (self.f/"STOP").unlink()
        self.assertIn("跳过",self.move())
        self.assertFalse(self.data.exists())
        self.assertTrue((self.f/"transcript.md").exists())

    def test_forced_rename_failure_restores_original_files(self):
        before=migrate._inventory(self.f)
        move=migrate._move
        def fail(session,src,dst):
            if src==self.f/"worker.lock":
                raise PermissionError
            move(session,src,dst)
        with patch.object(migrate,"_move",side_effect=fail),self.assertRaises(PermissionError):
            self.move()
        self.assertFalse(self.data.exists())
        self.assertEqual(migrate._inventory(self.f),before)

    def test_invalid_marker_fails_without_reverting_to_flat(self):
        self.move()
        flag=self.data/layout.MARKER
        os.link(flag,self.f/"alias")
        with self.assertRaises(ValueError):
            layout.work_dir(self.f)
        self.assertFalse(learning.in_library(self.data,self.root))
        (self.f/"alias").unlink()
        flag.write_bytes(b"invalid")
        self.assertFalse(learning.in_library(self.data,self.root))
        with self.assertRaises(ValueError):
            layout.public_dir(self.data)

    def test_video_audio_and_html_are_exported_next_to_each_other(self):
        (self.f/"会议录音.m4a").unlink()
        fixture=Path(__file__).parent/"combined-fixture/录音记录/2026-12-28_10-00-00"
        shutil.copytree(fixture/"audio",self.f/"audio")
        for name in ("audio-mode.txt","video-mode.txt","screen.mkv","screen-offset.txt"):
            shutil.copyfile(fixture/name,self.f/name)
        self.move()
        self.assertEqual(media.assemble(self.f),[])
        self.assertEqual(media.assemble(self.data),[])
        self.assertTrue((self.f/media.VIDEO).stat().st_size>1000)
        self.assertTrue((self.f/media.AUDIO).stat().st_size>1000)
        shots=keyframes.extract(self.data)
        self.assertEqual(len(shots),3)
        self.assertEqual(shots[0]["path"].parent,self.data/"frames")
        doc=report.render(self.data,None,"extract")
        self.assertEqual(doc,self.f/"会议纪要.html")
        self.assertIn("会议录音.m4a",doc.read_text(encoding="utf8"))
        self.assertIn("会议录像.mp4",doc.read_text(encoding="utf8"))
        self.assertEqual({p.name for p in self.f.iterdir() if p.is_file()},
                         {"会议纪要.html","会议录音.m4a","会议录像.mp4","逐字稿.md","user.txt"})


if __name__=="__main__":
    unittest.main()
