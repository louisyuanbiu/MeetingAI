"""Local media exports using only generated test tones and a test pattern."""
from array import array
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import wave

import media


TESTS = Path(__file__).resolve().parent


class MediaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="本地导出 ' ", dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.audio = self.folder / "audio"
        self.audio.mkdir()
        self.video = self.folder / media.VIDEO
        self.mix = self.folder / media.AUDIO
        self.screen = self.folder / "screen.mkv"

    def ffmpeg(self, *args):
        return subprocess.run([media.FFMPEG, "-nostdin", "-hide_banner", *args], cwd=self.folder,
                              creationflags=media.FLAGS, capture_output=True, check=True, timeout=30)

    def chunk(self, index, seconds, out=440, mic=810):
        stem = f"{index:06d}"
        for track, frequency in [("out", out), ("mic", mic)]:
            with wave.open(str(self.audio / f"{stem}.{track}.wav"), "wb") as f:
                f.setparams((1, 2, media.RATE, 0, "NONE", "not compressed"))
                cycle = array("h", (int(8000 * math.sin(2*math.pi*frequency*i/media.RATE))
                                    for i in range(media.RATE)))
                f.writeframes((cycle * math.ceil(seconds))[:round(seconds*media.RATE)].tobytes())
        (self.audio / f"{stem}.ready").touch()

    def pattern(self, seconds=2, offset=".30"):
        self.ffmpeg("-f", "lavfi", "-i", f"testsrc2=size=240x144:rate=10:duration={seconds}",
                    "-an", "-vcodec", "libx264", "-preset", "ultrafast", self.screen.name)
        (self.folder / "screen-offset.txt").write_text(offset, encoding="ascii")

    def test_cross_chunk_audio_persists_and_retries(self):
        self.chunk(0, 30, 440, 0)
        self.chunk(1, 1.25, 0, 810)
        self.assertEqual(media.assemble(self.folder), [])
        self.assertFalse(self.video.exists())
        data = self.ffmpeg("-i", self.mix.name, "-f", "s16le", "-").stdout
        pcm = array("h", data)
        self.assertAlmostEqual(len(pcm)/media.RATE, 31.25, delta=.07)
        for start, expected in [(1, 440), (30, 810)]:
            segment = pcm[media.RATE*start:media.RATE*(start+1)]
            crosses = sum(a < 0 <= b for a, b in zip(segment, segment[1:]))
            self.assertAlmostEqual(crosses, expected, delta=5)
        old = self.mix.stat().st_mtime_ns
        self.assertEqual(media.assemble(self.folder), [])
        self.assertEqual(old, self.mix.stat().st_mtime_ns)
        self.assertEqual(len(list(self.audio.glob("*.wav"))), 4)

    def test_room_only_exports_mic(self):
        (self.folder / "audio-mode.txt").write_text("room", encoding="utf-8")
        self.chunk(0, 1, 440, 810)
        self.chunk(1, 1, 440, 810)
        (self.audio / "000001.out.wav").unlink()
        self.screen.write_bytes(b"unrelated")
        self.assertEqual(media.assemble(self.folder), [])
        self.assertFalse(self.video.exists())
        self.assertEqual(self.screen.read_bytes(), b"unrelated")
        data = self.ffmpeg("-i", self.mix.name, "-f", "s16le", "-").stdout
        pcm = array("h", data)
        span = pcm[media.RATE//4:media.RATE*3//4]
        self.assertAlmostEqual(len(pcm)/media.RATE, 2, delta=.07)
        self.assertAlmostEqual(sum(a < 0 <= b for a, b in zip(span, span[1:])), 405, delta=5)

    def test_positive_lag_video_mux_and_retry(self):
        self.chunk(0, 2.35)
        self.pattern()
        self.assertEqual(media.assemble(self.folder), [])
        self.assertTrue(self.video.exists())
        self.assertFalse(self.screen.exists())
        data = self.video.read_bytes()
        self.assertLess(data.index(b"moov"), data.index(b"mdat"))
        check = self.ffmpeg("-copyts", "-i", self.video.name, "-vf", "showinfo",
                            "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
        logs = check.stderr.decode("utf-8", errors="replace")
        self.assertIn("Audio: aac", logs)
        self.assertIn("Video: h264", logs)
        self.assertRegex(logs, r"pts_time:0\.3\s")
        timestamp = self.video.stat().st_mtime_ns
        self.assertEqual(media.assemble(self.folder), [])
        self.assertEqual(timestamp, self.video.stat().st_mtime_ns)

    def test_negative_offset_and_cli(self):
        self.chunk(0, 1.8)
        self.pattern(2, "-0.2")
        proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TESTS.parent / "src/media.py"),
                               str(self.folder)], capture_output=True, creationflags=media.FLAGS)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        check = self.ffmpeg("-copyts", "-i", self.video.name, "-vf", "showinfo", "-f", "null", "-")
        frames = re.findall(rb"pts_time:([0-9.-]+)", check.stderr)
        self.assertAlmostEqual(float(frames[0]), 0, delta=.02)
        self.assertAlmostEqual(float(frames[-1]), 1.7, delta=.02)

    def test_interrupted_screen_retains_audio_tail(self):
        self.chunk(0, 6.4)
        self.pattern(2, ".35")
        warnings = media.assemble(self.folder)
        self.assertIn("录屏提前结束", warnings[0])
        self.assertTrue(self.screen.exists())
        self.assertTrue(self.video.exists())
        audio = self.ffmpeg("-i", self.video.name, "-map", "0:a", "-f", "s16le", "-")
        self.assertAlmostEqual(len(audio.stdout) / 2 / media.RATE, 6.4, delta=.07)
        timestamp = self.video.stat().st_mtime_ns
        self.assertEqual(media.assemble(self.folder), warnings)
        self.assertEqual(timestamp, self.video.stat().st_mtime_ns)

    def test_broken_mkv_keeps_audio_and_intermediate(self):
        self.chunk(0, 1.2)
        self.screen.write_bytes(b"bad mkv")
        warnings = media.assemble(self.folder)
        self.assertIn("录像合成失败", warnings[0])
        self.assertTrue(self.mix.exists())
        self.assertFalse(self.video.exists())
        self.assertEqual(self.screen.read_bytes(), b"bad mkv")
        self.assertFalse(list(self.folder.glob("*.ffconcat")))
        self.assertFalse(list(self.folder.glob("video-*.mp4")))

    def test_missing_or_truncated_wav(self):
        self.chunk(0, 2)
        path = self.audio / "000000.mic.wav"
        path.write_bytes(path.read_bytes()[:-32])
        self.assertIn("不完整", media.assemble(self.folder)[0])
        path.unlink()
        self.assertIn("缺失", media.assemble(self.folder)[0])
        self.assertFalse(self.mix.exists())


if __name__ == "__main__":
    unittest.main()
