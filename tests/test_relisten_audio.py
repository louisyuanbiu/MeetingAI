"""Isolated fixtures, no recording device, user sessions, player or network."""
from io import BytesIO
import math
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import relisten_audio as audio


def pcm(values):
    return struct.pack(f"<{len(values)}h", *values)


def samples(raw):
    with wave.open(BytesIO(raw), "rb") as w:
        assert w.getparams()[:3] == (1, 2, 16_000)
        return w.readframes(w.getnframes())


class OriginalAudioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="原音合成 ")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "session"
        self.tracks = self.folder / "audio"
        self.tracks.mkdir(parents=True)
        self.mode = self.folder / "audio-mode.txt"
        self.mode.write_text("room", encoding="utf-8-sig")
        (self.folder / "STOP").touch()

    def chunk(self, i=0, mic=b"\0\0" * audio.RATE, out=None, naudio=False):
        for label, data in (("mic", mic), ("out", out)):
            if data is None:
                continue
            with BytesIO() as buf:
                with wave.open(buf, "wb") as w:
                    w.setparams((1, 2, audio.RATE, 0, "NONE", "not compressed"))
                    w.writeframes(data)
                raw = buf.getvalue()
            if naudio:  # WaveFileWriter's extended PCM header with cbSize=0
                raw = (raw[:4] + struct.pack("<I", len(raw) - 6) + raw[8:16]
                       + struct.pack("<I", 18) + raw[20:36] + bytes(2) + raw[36:])
            (self.tracks / f"{i:06d}.{label}.wav").write_bytes(raw)
        (self.tracks / f"{i:06d}.ready").touch()
        return self.tracks / f"{i:06d}.mic.wav"

    def invalid(self):
        with self.assertRaises(audio.AudioError) as exc:
            audio.inspect_audio(self.folder)
        self.assertNotIn(str(self.folder), str(exc.exception))

    def test_keeps_late_tail_and_exact_boundary_samples(self):
        self.chunk(0, pcm([-7]) * audio.CHUNK, naudio=True)
        self.chunk(1, pcm([80]) * audio.CHUNK)
        self.chunk(2, pcm([230, -240, 250]), naudio=True)
        (self.folder / "asr.txt").write_text("00:01:00")
        (self.folder / "duration.txt").write_text("00:07:00")
        src = audio.AudioSource(self.folder)
        self.assertEqual(src.duration, 60 + 3 / audio.RATE)
        self.assertEqual(samples(src.read_clip(30 - 1 / audio.RATE, src.duration)),
                         pcm([-7]) + pcm([80]) * audio.CHUNK + pcm([230, -240, 250]))
        self.assertEqual(samples(src.read_clip(30 - 1 / audio.RATE, 30)), pcm([-7]))
        self.assertEqual(samples(src.read_clip(30, 30 + 1 / audio.RATE)), pcm([80]))
        self.assertEqual(samples(src.read_clip(60, src.duration)), pcm([230, -240, 250]))

    def test_room_never_reads_unrelated_output_or_video(self):
        self.chunk(mic=pcm([100, -100, 0]), out=pcm([5, 6, 7]))
        (self.folder / "screen.mkv").write_bytes(b"other")
        (self.folder / "会议录音.m4a").write_bytes(b"stale")
        opened = []
        original = Path.open

        def observe(path, *args, **kwargs):
            opened.append(path.name)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", observe):
            raw = audio.read_clip(self.folder, 0, audio.inspect_audio(self.folder))
        self.assertEqual(samples(raw), pcm([100, -100, 0]))
        self.assertEqual(set(opened), {"000000.mic.wav", "audio-mode.txt"})

    def test_dual_track_silence_and_overflow(self):
        self.chunk(mic=pcm([0, 0, 120, -180, 32000, -32000, 100]),
                   out=pcm([500, 0, 0, 0, 1000, -2000, 100]))
        for mode in ("zoom", "teams", "tencent", "feishu", "device"):
            with self.subTest(mode=mode):
                self.mode.write_text(mode + "\n", encoding="utf-8")
                raw = audio.read_clip(self.folder, 0, 7 / audio.RATE)
                self.assertEqual(samples(raw), pcm([500, 0, 120, -180, 32767, -32768, 200]))

    def test_no_missing_or_mismatched_track(self):
        self.mode.write_text("zoom")
        self.chunk()
        self.invalid()
        self.chunk(out=pcm([1]))
        self.invalid()

    def test_only_committed_complete_sequence(self):
        self.invalid()
        self.chunk(0, pcm([0]) * audio.CHUNK)
        self.chunk(2)
        self.invalid()
        self.chunk(1)  # Unexpected short internal chunk
        self.invalid()
        self.chunk(1, pcm([1]) * audio.CHUNK)
        self.assertEqual(audio.inspect_audio(self.folder), 61)
        (self.tracks / "000002.ready").unlink()
        self.invalid()
        (self.tracks / "000002.ready").touch()
        (self.tracks / "000003.mic.wav.part").touch()
        self.invalid()

    def test_must_be_stopped_in_a_known_mode(self):
        self.chunk()
        self.mode.write_text("unrecognized")
        self.invalid()
        self.mode.unlink()
        self.invalid()
        self.mode.write_text("room")
        (self.folder / "STOP").unlink()
        self.invalid()

    def test_reject_malformed_and_truncated_wav(self):
        path = self.chunk(mic=pcm([0, 1, -1, 2]))
        data = path.read_bytes()
        for bad in (data[:-2], data + b"xx", data[:24] + struct.pack("<I", 8000) + data[28:],
                    data[:22] + b"\2\0" + data[24:], bytes(len(data)), b""):
            path.write_bytes(bad)
            self.invalid()

    def test_range_guards(self):
        self.chunk()
        source = audio.AudioSource(self.folder)
        for a, b in ((0, 0), (-1, 1), (0, 1.5), (math.nan, 1), (0, math.inf),
                     (1, 0), (0, 1e-12)):
            with self.assertRaises(audio.AudioError):
                source.read_clip(a, b)

    def test_reject_redirected_ancestor_before_any_audio_read(self):
        self.chunk()
        original = Path.lstat

        def redirect(path):
            if path == self.folder.parent:
                return SimpleNamespace(st_mode=stat.S_IFDIR,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, "lstat", redirect), patch.object(Path, "open") as opened:
            self.invalid()
            opened.assert_not_called()

    def test_reject_hard_link_before_opening_audio(self):
        target = self.chunk()
        os.link(target, self.folder.parent / "external.wav")
        with patch.object(audio, "_inspect_wav") as inspect:
            self.invalid()
            inspect.assert_not_called()

    def test_reject_changed_files_between_clips(self):
        target = self.chunk()
        src = audio.AudioSource(self.folder)
        self.assertTrue(src.read_clip(0, .1))
        target.write_bytes(b"replaced")
        with self.assertRaises(audio.AudioError):
            src.read_clip(.1, .2)
        self.chunk()
        src = audio.AudioSource(self.folder)
        self.mode.write_text("zoom")
        with self.assertRaises(audio.AudioError):
            src.read_clip(0, .1)


if __name__ == "__main__":
    unittest.main()
