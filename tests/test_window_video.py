"""Exercise only the WindowTest synthetic target. Requires tests/WindowTest.exe."""
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np
import media


TESTS = Path(__file__).resolve().parent
HARNESS = TESTS / "WindowTest.exe"


@unittest.skipUnless(HARNESS.is_file(), "build the synthetic HWND harness first")
class WindowRecording(unittest.TestCase):
    def test_only_the_chosen_window(self):
        with tempfile.TemporaryDirectory(dir=TESTS, prefix="window-test-") as temp:
            subprocess.run([str(HARNESS), temp], check=True, timeout=38,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            video = Path(temp, "screen.mkv")
            self.assertGreater(video.stat().st_size, 512)
            raw = subprocess.run([str(media.FFMPEG), "-hide_banner", "-nostdin", "-v", "error",
                                  "-i", str(video), "-map", "0:v:0", "-vf", "scale=112:72:flags=area",
                                  "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                                 check=True, stdout=subprocess.PIPE, timeout=15, creationflags=media.FLAGS)
            images = np.frombuffer(raw.stdout, dtype=np.uint8).reshape(-1, 72, 112, 3)
            r, g, b = np.moveaxis(images, -1, 0)
            leaked = ((r > 185) & (g < 70) & (b > 175)).sum(axis=(1, 2))
            self.assertFalse(np.any(leaked > 3), f"Magenta decoy leaked into frames {np.flatnonzero(leaked>3)}")
            colors = np.array([[36,192,98], [36,110,220], [235,186,40], [204,78,42],
                               [0,0,0], [12,195,190], [119,48,164], [156,66,66]])
            centers = np.median(images[:,18:54,28:84], axis=(1,2))
            errors = np.abs(centers[:,None,:] - colors[None,:,:]).max(axis=2)
            self.assertTrue(np.all(errors.min(axis=1) < 40), "Unexpected content in video")
            # Require the covered target to actually change, with a blank interval only for minimization.
            labels = np.argmin(errors, axis=1)
            counts = np.bincount(labels, minlength=len(colors))
            print(f"Checked {len(images)} encoded frames, counts for each state {counts.tolist()}")
            cursor = 0
            for label in [0,1,2,3,4,5,4,6,7]:
                indices = np.flatnonzero(labels[cursor:] == label)
                self.assertGreaterEqual(len(indices), 2, f"Missing stage {label}: {counts}")
                cursor += indices[1]+1


if __name__ == "__main__":
    unittest.main()
