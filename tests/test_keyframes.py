"""Synthetic slides only. Run runtime/python.exe -I -X utf8 tests/test_keyframes.py."""
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

import keyframes
import live_frames
from keyframes import extract, FrameError, FFMPEG, FLAGS, VIDEO


def slide(number=0):
    rgb = np.full((360, 640, 3), (243, 243, 240), np.uint8)
    rgb[20:35, 45:285] = (21, 51, 63)
    rgb[50:54, 45:580] = (28, 143, 146)
    for j in range(7):
        y = 95 + j*32
        rgb[y:y+14, 110:205+((j+number)*47 % 310)] = (12, 78+number*7, 96)
    return rgb


def code():
    rgb = np.full((360, 640, 3), (12, 22, 33), np.uint8)
    rgb[:, 8:50] = (19, 29, 37)
    for j in range(12):
        y = 35+j*23
        rgb[y:y+8, 23:35] = (76, 92, 111)
        for k in range(2+j % 4):
            rgb[y:y+9, 60+k*67:108+k*67] = (187, 160+j*5, 242)
    return rgb


class FrameTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="视觉 测试 ' ", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.video = self.folder / VIDEO

    def encode(self, shots, fps=10, offset=0):
        with subprocess.Popen(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "rawvideo",
             "-s", "640x360", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "pipe:0",
             "-threads:v", "2", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
             "-g", str(fps*2), "-pix_fmt", "yuv420p", "-output_ts_offset", str(offset), self.video],
            stdin=subprocess.PIPE, creationflags=FLAGS
        ) as child:
            for image, frames in shots:
                data = image.tobytes()
                for _ in range(frames):
                    child.stdin.write(data)
            child.stdin.close()
            self.assertEqual(child.wait(timeout=60), 0)

    def test_slide_code_edit_mouse_and_noncontiguous_duplicate(self):
        first = slide()
        cursor = first.copy()
        cursor[148:159, 322:329] = (20, 20, 20)
        second = code()
        edit = second.copy()
        edit[60:68, 350:475] = (234, 215, 98)
        self.encode([(first, 20), (cursor, 15), (slide(5), 2), (second, 25), (edit, 23),
                     (slide(1), 35), (first, 20)], offset=.35)
        shots = extract(self.folder)
        self.assertEqual([s["id"] for s in shots], [1, 2, 3, 4], shots)
        self.assertEqual([s["path"].name for s in shots], [f"frame-{i:04d}.jpg" for i in range(1, 5)])
        for s, (a, b) in zip(shots, [(0,3.5), (3.7,6.2), (6.2,8.5), (8.5,12)]):
            self.assertTrue(a <= s["sec"]-.35 < b, shots)
            self.assertAlmostEqual((s["sec"]-.35)*10, round((s["sec"]-.35)*10), places=4)
            data = s["path"].read_bytes()
            self.assertTrue(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"))
        probe = subprocess.run([FFMPEG, "-hide_banner", "-i", shots[1]["path"], "-f", "null", "-"],
                               capture_output=True, creationflags=FLAGS, timeout=10, check=True)
        self.assertIn(b"640x360", probe.stderr)
        self.assertEqual(shots, extract(self.folder))
        self.assertEqual(len(extract(self.folder, limit=2)), 2)

    def test_blank_loading_and_bad_video(self):
        with self.assertRaises(FrameError):
            extract(self.folder)
        blank = np.zeros((360, 640, 3), np.uint8)
        spinner = blank.copy()
        spinner[168:188, 307:328] = 160
        self.encode([(blank, 25), (spinner, 20), (blank+255, 20)])
        self.assertEqual(extract(self.folder), [])
        self.video.write_bytes(b"bad mp4")
        with self.assertRaises(FrameError):
            extract(self.folder)

    def test_existing_files_preserved_on_retry(self):
        self.encode([(code(), 15)])
        frames = self.folder / "frames"
        frames.mkdir()
        mine = frames / "frame-0001.jpg"
        mine.write_bytes(b"existing user file")
        with self.assertRaises(FrameError):
            extract(self.folder)
        self.assertEqual(mine.read_bytes(), b"existing user file")

    def test_teal_slide_is_not_a_record_button(self):
        opening = slide()
        opening[215:246, 130:515] = (0, 123, 104)
        self.encode([(opening, 45), (code(), 46), (slide(4), 48)])
        shots = extract(self.folder)
        self.assertEqual(len(shots), 3)
        self.assertLess(shots[0]["sec"], 4.5)

    def test_long_coverage(self):
        self.encode([(slide(i), 103) for i in range(6)], fps=1)
        shots = extract(self.folder, limit=3)
        self.assertEqual(len(shots), 3)
        self.assertLess(shots[0]["sec"], 206)
        self.assertGreaterEqual(shots[-1]["sec"], 412)

    def test_three_hours_repeated_and_last_slide(self):
        # Accelerated 3-hour timeline: 270 slides, one non-contiguous repeat,
        # a final new page, and an IDR every 2 seconds as in the recorder.
        def page(n):
            rgb = np.full((144,256,3),244,np.uint8)
            lengths = np.random.default_rng(n).integers(65,224,size=7)
            for i,length in enumerate(lengths):
                rgb[20+15*i:28+15*i,24:length]=(25,80,142)
            return rgb.tobytes()
        pages = [*range(268),0,268]
        mkv = self.folder/"screen.mkv"
        subprocess.run([FFMPEG,"-v","error","-nostdin","-f","rawvideo","-s","256x144",
                        "-pix_fmt","rgb24","-r","1/40","-i","pipe:0","-vf","fps=1/2",
                        "-c:v","libx264","-preset","ultrafast","-g","1","-pix_fmt","yuv420p",
                        "-threads:v","2","-cluster_time_limit","1000",mkv],
                       input=b"".join(map(page,pages)),check=True,capture_output=True,
                       timeout=45,creationflags=FLAGS)
        subprocess.run([FFMPEG,"-v","error","-nostdin","-i",mkv,"-c:v","copy",self.video],
                       check=True,capture_output=True,timeout=20,creationflags=FLAGS)
        for key,val in (("video-mode","zoom"),("audio-mode","zoom"),("summary-mode","combined"),
                        ("screen-offset","0.000")):
            (self.folder/(key+".txt")).write_text(val)
        previous = [s["signature"] for s in live_frames.select(self.folder,0,30,[],8)]
        self.assertEqual(len(previous),1)
        self.assertEqual(live_frames.select(self.folder,10720,10750,previous,8),[])
        with patch.object(live_frames,"_cluster",wraps=live_frames._cluster) as header:
            final = live_frames.select(self.folder,10770,10800,previous,8)
            self.assertLess(header.call_count,100)  # resumed near the preceding range
        self.assertEqual(len(final),1)
        self.assertGreaterEqual(final[0]["sec"],10770)
        self.assertGreaterEqual(len(live_frames.select(self.folder,80,110,previous,8)),1)
        with patch.object(keyframes,"_jpeg",wraps=keyframes._jpeg) as singles:
            shots = extract(self.folder,exclude=previous)
        self.assertLess(singles.call_count,4)
        self.assertEqual([int(s["sec"]//40) for s in shots],[*range(1,268),269])
        self.assertEqual(shots[-1]["id"],268)
        self.assertGreater(shots[-1]["path"].stat().st_size,256)

    def test_webcam_tile_and_brief_transition(self):
        rng = np.random.default_rng(6)
        images = []
        for frame in range(74):
            image = slide() if frame < 36 else code()
            if frame == 36:
                image = slide(3)
            image[30:90, 495:610] = rng.integers(0, 255, (60, 115, 3), dtype=np.uint8)
            images.append((image, 3))
        self.encode(images)
        shots = extract(self.folder)
        self.assertEqual(len(shots), 2, shots)
        self.assertLess(shots[0]["sec"], 10.8)
        self.assertGreater(shots[1]["sec"], 11.)

    def test_continuous_motion_never_fills_a_quota(self):
        self.encode([(slide(i % 8), 3) for i in range(20)])
        self.assertEqual(extract(self.folder), [])


if __name__ == "__main__":
    unittest.main()
