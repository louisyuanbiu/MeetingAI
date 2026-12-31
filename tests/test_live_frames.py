"""Silent synthetic screen captures. Never open the desktop or a meeting device."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import keyframes
import live_frames as lf

TESTS = Path(__file__).resolve().parent
SYNTHETIC = TESTS / "combined-fixture/录音记录/2026-12-28_10-00-00/screen.mkv"


class LiveFramesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.f = Path(temp.name)
        self.video = self.f/"screen.mkv"
        for name, text in {"audio-mode.txt":"zoom", "video-mode.txt":"zoom",
                           "summary-mode.txt":"combined", "screen-offset.txt":"0.000"}.items():
            (self.f/name).write_text(text, encoding="utf8")

    def ff(self, *args, raw=None):
        return subprocess.run([keyframes.FFMPEG, "-loglevel", "error", "-nostdin", *args,
            "-cluster_time_limit", "1000", "-flush_packets", "1", self.video],
            input=raw, check=True, capture_output=True, timeout=15, creationflags=keyframes.FLAGS)

    def synthetic(self, filter="null"):
        rgb = np.full((360,640,3),245,np.uint8)
        blank = rgb.tobytes()
        for n in range(7):
            rgb[50+n*40:64+n*40,90:230+(n*73)%295]=(28,143,146)
        self.ff("-f","rawvideo","-s","640x360","-pix_fmt","rgb24","-r","10","-i","pipe:0",
                "-vf",filter,"-c:v","libx264","-preset","ultrafast","-g","20","-pix_fmt","yuv420p",
                raw=blank*30+rgb.tobytes()*30)

    def test_scope_excludes_room_mismatch_disabled_and_stopped(self):
        with patch.object(lf, "_window",return_value=None) as reader:
            for name, value in (("video-mode.txt", "off"), ("video-mode.txt", "teams"),
                                ("audio-mode.txt", "room"), ("summary-mode.txt", "audio"),
                                ("screen-offset.txt", "nan"), ("STOP", "")):
                p = self.f/name
                old = p.read_bytes() if p.is_file() else None
                p.write_text(value)
                self.assertEqual(lf.select(self.f, 0, 30, [], 3), [])
                p.unlink() if old is None else p.write_bytes(old)
            reader.assert_not_called()
            (self.f/"video-mode.txt").write_text(r"\\.\DISPLAY2")
            self.assertEqual(lf.select(self.f,0,30,[],0),[])
            reader.assert_not_called()
            lf.select(self.f,0,30,[],3)
            reader.assert_called_once()

    def test_no_old_mp4_or_linked_media(self):
        stale = self.f/"会议录像.mp4"
        stale.write_bytes(b"do not inspect")
        with patch.object(lf,"_decode") as decode:
            self.assertEqual(lf.select(self.f,0,30,[],2),[])
            os.link(stale,self.video)
            self.assertEqual(lf.select(self.f,0,30,[],2),[])
            decode.assert_not_called()

    def test_offset_blank_scope_and_repeated_slide(self):
        self.synthetic()
        (self.f/"screen-offset.txt").write_text("1.75")
        self.assertFalse(lf.select(self.f,0,4,[],2))
        pages=lf.select(self.f,0,9,[],2)
        self.assertEqual(len(pages),1)
        self.assertTrue(4.75 <= pages[0]["sec"] < 7.75)
        self.assertTrue(pages[0]["jpeg"].startswith(b"\xff\xd8\xff"))
        self.assertIsInstance(pages[0]["signature"],keyframes.Sample)
        self.assertFalse(lf.select(self.f,0,9,[pages[0]["signature"]],2))

    def test_excludes_blur(self):
        self.synthetic("gblur=sigma=6")
        self.assertFalse(lf.select(self.f,0,6,[],2))

    def test_continues_past_36_with_nonconsecutive_repeats(self):
        def page(n):
            rgb=np.full((144,256,3),244,np.uint8)
            for i,length in enumerate(np.random.default_rng(n).integers(65,224,size=7)):
                rgb[20+15*i:28+15*i,24:length]=(25,80,142)
            return rgb.tobytes()
        slides=[*range(45),0,1,2,45,46]
        self.ff("-f","rawvideo","-s","256x144","-pix_fmt","rgb24","-r","1/6","-i","pipe:0",
                "-vf","fps=2","-c:v","libx264","-preset","ultrafast","-g","4","-pix_fmt","yuv420p",
                raw=b"".join(map(page,slides)))
        previous=[]
        positions=[]
        for start in range(0,300,30):
            matched=[]
            pages=lf.select(self.f,start,start+30,previous,8,matched)
            previous.extend(p["signature"] for p in pages)
            positions.extend(int(p["sec"]//6) for p in pages)
        self.assertEqual(positions,[*range(45),48,49])
        self.assertEqual([id(p) for p in matched],[id(p) for p in previous[:3]])

    def test_moving_webcam_does_not_repeat_or_mutate_signatures(self):
        # Two slides, both accompanied by a tile changing on every sample.
        rgb = np.full((144,256,3),240,np.uint8)
        for row in range(6):
            rgb[25+row*16:31+row*16,35:115+row*9] = (40,100,155)
        images=[]
        for n in range(44):
            if n == 22:
                rgb[92:112,105:210] = (5,42,170)
            rgb[16:48,192:240] = (235,180,10) if n%2 else (25,50,66)
            images.append(rgb.tobytes())
        self.ff("-f","rawvideo","-s","256x144","-pix_fmt","rgb24","-r","10/7","-i","pipe:0",
                "-c:v","libx264","-preset","ultrafast","-g","3","-pix_fmt","yuv420p",
                raw=b"".join(images))
        pages=lf.select(self.f,0,31,[],4)
        self.assertEqual(len(pages),2)
        prior=[page["signature"] for page in pages]
        originals=[(sig.light.copy(),sig.color.copy()) for sig in prior]
        self.assertTrue(all(sig.light[8,102]>0 for sig in prior))
        matched=[]
        self.assertEqual(len(lf.select(self.f,.7,31,prior[::-1],4,matched=matched)),0)
        self.assertEqual([id(s) for s in matched],[id(s) for s in prior])
        # Exercise the separate post-meeting scan against the same signatures.
        mp4=self.f/"private.mp4"
        subprocess.run([keyframes.FFMPEG,"-v","error","-nostdin","-i",self.video,"-c:v","copy",mp4],
                       check=True,capture_output=True,timeout=10,creationflags=keyframes.FLAGS)
        samples,times=keyframes._scan(mp4,31,self.f,False)
        self.assertEqual(len(keyframes._choose(samples,times,31,4)),2)
        self.assertEqual(len(keyframes._choose(samples,times,31,4,exclude=prior)),0)
        for sig,(light,color) in zip(prior,originals):
            np.testing.assert_array_equal(sig.light,light)
            np.testing.assert_array_equal(sig.color,color)

    def test_repeat_context_rechecked_before_release(self):
        self.synthetic()
        previous=[p["signature"] for p in lf.select(self.f,0,6,[],2)]
        self.assertEqual(len(previous),1)
        matched=[]
        with patch.object(lf,"_scope",side_effect=[("zoom","zoom",0.),None]):
            self.assertEqual(len(lf.select(self.f,0,6,previous,2,matched)),0)
        self.assertEqual(len(matched),0)
        with patch.object(lf,"_jpeg") as encode:
            for _ in range(2):
                self.assertEqual(len(lf.select(self.f,0,6,previous,2,matched)),0)
            encode.assert_not_called()
        self.assertEqual(len(matched),1)
        self.assertIs(matched[0],previous[0])

    @unittest.skipUnless(SYNTHETIC.exists(), "Generate tests/combined-fixture first")
    def test_unclosed_ffmpeg_file_reveals_only_new_pages(self):
        # Feed a private copy in three pieces, keeping the writer running
        # while each read occurs. No Matroska trailer/cue index exists yet.
        raw=SYNTHETIC.read_bytes()
        # Cut at slide boundaries using the actual packet times. Byte fractions
        # can include the next page when its encoding compresses better.
        stop_points=[]
        cursor=raw.find(lf.CLUSTER)
        while len(stop_points)<2:
            timestamp,length=lf._cluster(raw[cursor:cursor+32])
            if timestamp>=10*(len(stop_points)+1):
                stop_points.append(cursor)
            cursor+=length
        stop_points.append(len(raw))
        args=[keyframes.FFMPEG,"-hide_banner","-nostdin","-loglevel","error","-f","matroska","-i","pipe:0",
              "-map","0:v:0","-c:v","copy","-cluster_time_limit","1000","-flush_packets","1",self.video]
        previous=[]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              creationflags=keyframes.FLAGS) as writer:
            pos=0
            size=0
            try:
                for n, stop in enumerate(stop_points):
                    writer.stdin.write(raw[pos:stop])
                    writer.stdin.flush()
                    pos=stop
                    deadline=time.monotonic()+3
                    while time.monotonic()<deadline and (not self.video.exists() or self.video.stat().st_size<=size):
                        time.sleep(.04)
                    self.assertGreater(self.video.stat().st_size, size)
                    size=self.video.stat().st_size
                    pages=lf.select(self.f,0,30,previous,3)
                    self.assertIsNone(writer.poll())
                    self.assertEqual(len(pages),1)
                    self.assertTrue(n*10<=pages[0]["sec"]<(n+1)*10)
                    previous.append(pages[0]["signature"])
            finally:
                writer.stdin.close()
                writer.wait(timeout=10)
            self.assertEqual(writer.returncode,0)

    @unittest.skipUnless(SYNTHETIC.exists(), "Generate tests/combined-fixture first")
    def test_long_recording_decodes_only_recent_clusters(self):
        self.ff("-stream_loop","4","-i",SYNTHETIC,"-map","0:v:0","-c:v","copy")
        with patch.object(lf,"_decode",wraps=lf._decode) as decoder:
            pages=lf.select(self.f,120,150,[],3)
            self.assertEqual(len(pages),3)
            self.assertEqual([int(p["sec"]//10) for p in pages],[12,13,14])
            for call in decoder.call_args_list:
                self.assertLess(len(call.args[0]),self.video.stat().st_size/3)

    @unittest.skipUnless(SYNTHETIC.exists(), "Generate tests/combined-fixture first")
    def test_truncated_last_cluster_keeps_intact_pages(self):
        shutil.copyfile(SYNTHETIC,self.video)
        with self.video.open("r+b") as stream:
            stream.truncate(self.video.stat().st_size-35000)
        self.assertEqual(len(lf.select(self.f,0,30,[],3)),3)


if __name__=="__main__":
    unittest.main()
