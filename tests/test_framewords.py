"""Offline Windows OCR tests. All imagery is drawn from synthetic strings."""
import os
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import framewords


def make_page(path, alternate=False):
    """Generate a mock slide and return its path. No screen or live app used."""
    draw = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$image=[Drawing.Bitmap]::new(1600,900)
$canvas=[Drawing.Graphics]::FromImage($image)
$canvas.Clear([Drawing.Color]::White)
$canvas.TextRenderingHint=[Drawing.Text.TextRenderingHint]::AntiAliasGridFit
function Draw-Label([string]$text,[string]$family,[int]$size,[int]$y){
    $font=[Drawing.Font]::new($family,$size,[Drawing.GraphicsUnit]::Pixel)
    $canvas.DrawString($text,$font,[Drawing.Brushes]::Black,86,$y)
    $font.Dispose()
}
Draw-Label 'AuroraChip' 'Segoe UI' 62 62
Draw-Label '星河芯片项目' 'Microsoft YaHei UI' 48 178
Draw-Label 'dma_bridge_v2' 'Consolas' 48 303
Draw-Label 'if (dma_bridge_v2 < 32) return 0;' 'Consolas' 40 421
Draw-Label '时钟频率 250 MHz' 'Microsoft YaHei UI' 42 546
Draw-Label '密码占位符（测试用）' 'Microsoft YaHei UI' 40 653
Draw-Label 'API_KEY = [REDACTED]' 'Consolas' 38 760
$bytes=[IO.MemoryStream]::new()
$image.Save($bytes,[Drawing.Imaging.ImageFormat]::Jpeg)
$canvas.Dispose()
$image.Dispose()
$bytes.WriteTo([Console]::OpenStandardOutput())
$bytes.Dispose()
"""
    if alternate:
        draw = (draw.replace("AuroraChip","BlueSky").replace("星河芯片项目","新世界项目")
                .replace("dma_bridge_v2","DMA").replace("时钟频率 250 MHz","AlphaCore"))
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    data = subprocess.check_output([str(shell), "-NoProfile", "-NonInteractive", "-Command", draw],
                                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=20)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class FrameWordsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path(__file__).parent, prefix="合成图 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.frames = self.root / "frames"
        self.frames.mkdir()
        self.path = self.frames / "frame-0002.jpg"
        self.item = dict(id=2, sec=20.75, path=self.path)

    def read(self, *items):
        return framewords.read_frames(self.root, list(items or [self.item]))

    def test_offline_page(self):
        make_page(self.path)
        (self.frames / "frame-0001.jpg").write_bytes(b"not selected")
        before = set(self.root.rglob("*"))
        result = self.read()
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["id"], result[0]["sec"]), (2, 20.75))
        text = "\n".join(result[0]["lines"])
        for token in ("AuroraChip", "星河芯片", "dma_bridge_v2", "< 32", "250 MHz", "密码", "API_KEY"):
            self.assertIn(token, text)

    def test_batch_order_and_pipe_only(self):
        selected = []
        for i in range(18, 0, -2):
            path = self.frames / f"frame-{i:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff" + bytes([i])*20 + b"\xff\xd9")
            selected.append(dict(id=i, path=path, sec=i+0.5))

        def fake(args, **kwargs):
            self.assertEqual(args, [str(framewords.EXE)])
            data = kwargs["input"]
            self.assertNotIn(str(self.root).encode(), data)
            count, = struct.unpack_from("<I", data)
            offset, result = 4, []
            for _ in range(count):
                size, = struct.unpack_from("<I", data, offset)
                result.append([str(data[offset+7])])
                offset += size+4
            self.assertEqual(offset, len(data))
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(result).encode())

        with patch.object(framewords.subprocess, "run", side_effect=fake) as call:
            self.assertEqual(self.read(*selected), [dict(id=x["id"], sec=x["sec"], lines=[str(x["id"])])
                                                    for x in selected])
            self.assertEqual(call.call_count, 2)

    def test_long_deck_and_late_ids(self):
        selected = []
        for n in [*range(1,301), 10001]:
            path = self.frames / f"frame-{n:04d}.jpg"
            path.write_bytes(b"\xff\xd8\xff" + struct.pack("<I", n) + bytes(20) + b"\xff\xd9")
            selected.append(dict(id=n, path=path, sec=n+0.25))

        def fake(args, **kwargs):
            data = kwargs["input"]
            count, = struct.unpack_from("<I", data)
            self.assertLessEqual(count, 8)
            self.assertEqual(kwargs["timeout"], 4 + 3 * count)
            offset, lines = 4, []
            for _ in range(count):
                size, = struct.unpack_from("<I", data, offset)
                n, = struct.unpack_from("<I", data, offset+7)
                if n == 57 and fail_middle:
                    raise subprocess.TimeoutExpired("ocr", 1)
                lines.append([str(n)])
                offset += size+4
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(lines).encode())

        for fail_middle in (False, True):
            with patch.object(framewords.subprocess,"run",side_effect=fake) as call:
                pages = self.read(*selected)
                self.assertEqual(call.call_count, 38)
                self.assertEqual(pages, [dict(id=p["id"],sec=p["sec"],lines=[str(p["id"])])
                                         for p in selected if not fail_middle or p["id"] not in range(57,65)])

    def test_limits_and_allowlist(self):
        self.path.write_bytes(b"\xff\xd8\xff" + bytes(32) + b"\xff\xd9")
        with patch.object(framewords.subprocess, "run") as engine:
            for item in [dict(self.item, id=True), dict(self.item, id=3), dict(self.item, sec=float("nan")),
                         dict(self.item, path=self.frames / ".." / "frames" / self.path.name),
                         dict(self.item, path=self.root / self.path.name), {}]:
                self.assertEqual(self.read(item), [])
            self.assertEqual(self.read(self.item, self.item), [])
            self.assertEqual(self.read(*([self.item]*37)), [])
            outside = self.root / "other.jpg"
            outside.hardlink_to(self.path)
            self.assertEqual(self.read(), [])
            outside.unlink()
            with self.path.open("ab") as f:
                f.truncate(framewords.MAX_JPEG + 1)
            self.assertEqual(self.read(), [])
            engine.assert_not_called()

    def test_failure_and_timeout(self):
        self.path.write_bytes(b"\xff\xd8\xff" + bytes(32) + b"\xff\xd9")
        self.assertEqual(self.read(), [])
        self.path.write_bytes(b"\xff\xd8\xff\xc0\x00\x0b\x08\xff\xff\xff\xff\x01\x01\x11\x00\xff\xd9")
        self.assertEqual(self.read(), [])
        with patch.object(framewords.subprocess, "run", side_effect=subprocess.TimeoutExpired("ocr", 1)) as call:
            self.assertEqual(self.read(), [])
            self.assertEqual(call.call_args.args[0], [str(framewords.EXE)])
            self.assertNotIn(str(self.root).encode(), call.call_args.kwargs["input"])


if __name__ == "__main__":
    unittest.main()
