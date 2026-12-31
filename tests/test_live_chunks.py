"""Synthetic post-gate capture files only. No recorder, devices or online requests."""
from io import BytesIO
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


def frame(value):
    return struct.pack("<h", value)


class LiveChunkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.tracks = self.folder / "audio"
        self.tracks.mkdir()
        self.mode = self.folder / "audio-mode.txt"
        self.mode.write_text("room", encoding="utf-8-sig")
        self.ready = self.tracks / "000000.ready"

    def track(self, name="mic", pcm=None, index=0, extended=False):
        target = self.tracks / f"{index:06d}.{name}.wav"
        with wave.open(str(target), "wb") as writer:
            writer.setparams((1, 2, audio.RATE, 0, "NONE", "not compressed"))
            writer.writeframes(frame(7) * audio.CHUNK if pcm is None else pcm)
        if extended:
            # NAudio's PCM header uses fmt(18) and cbSize=0.
            raw = target.read_bytes()
            target.write_bytes(raw[:4] + struct.pack("<I", len(raw)-6) + raw[8:16]
                               + struct.pack("<I", 18) + raw[20:36] + bytes(2) + raw[36:])
        return target

    def read(self, index=0):
        return audio.read_committed(self.folder, index)

    def samples(self, raw):
        with wave.open(BytesIO(raw), "rb") as stream:
            self.assertEqual(stream.getparams()[:4], (1, 2, 16_000, 480_000))
            return stream.readframes(stream.getnframes())

    def rejected(self, index=0):
        with self.assertRaises(audio.AudioError) as exc:
            self.read(index)
        self.assertNotIn(str(self.folder), str(exc.exception))

    def test_uncommitted_audio_and_future_parts_are_not_opened(self):
        self.track()
        (self.tracks / "000001.mic.wav.part").touch()
        (self.tracks / "0.ready").touch()
        with patch.object(Path, "open") as opened:
            for i in (0, 1, 999999):
                self.assertIsNone(self.read(i))
            opened.assert_not_called()
        self.ready.touch()
        self.assertEqual(self.samples(self.read()), frame(7)*audio.CHUNK)

    def test_room_ignores_extra_track_and_video(self):
        self.track(extended=True)
        self.track("out", frame(-8)*audio.CHUNK)
        (self.folder / "会议录像.mp4").write_bytes(b"unused")
        self.ready.touch()
        seen = set()
        original = Path.open

        def observe(path, *args, **kwargs):
            seen.add(path.name)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", observe):
            raw = self.read()
        self.assertEqual(seen, {"audio-mode.txt", "000000.mic.wav"})
        self.assertEqual(self.samples(raw), frame(7)*audio.CHUNK)
        # The live reader must not weaken the separate stopped-audio path.
        with self.assertRaises(audio.AudioError):
            audio.AudioSource(self.folder)
        (self.folder/"STOP").touch()
        self.assertEqual(raw, audio.AudioSource(self.folder).read_clip(0, 30))

    def test_dual_track_matches_final_mixing_and_silent_intervals(self):
        self.track("mic", struct.pack("<4h",0,0,32000,-32000)*(audio.CHUNK//4))
        self.track("out", struct.pack("<4h",0,85,1500,-1500)*(audio.CHUNK//4), extended=True)
        self.ready.touch()
        for name in audio.MODES - {"room"}:
            with self.subTest(mode=name):
                self.mode.write_text(name,encoding="utf8")
                raw = self.read()
                expected = struct.pack("<4h",0,85,32767,-32768)*(audio.CHUNK//4)
                self.assertEqual(self.samples(raw), expected)
        (self.folder / "STOP").touch()
        self.assertEqual(raw, audio.AudioSource(self.folder).read_clip(0,30))

    def test_short_tail_only_appears_in_final_source(self):
        self.track()
        self.ready.touch()
        tail = frame(91)*(audio.CHUNK-1)
        self.track(index=1,pcm=tail)
        (self.tracks/"000001.ready").touch()
        self.assertIsNone(self.read(1))
        (self.folder/"STOP").touch()
        source = audio.AudioSource(self.folder)
        with wave.open(BytesIO(source.read_clip(30,source.duration)), "rb") as stream:
            self.assertEqual(stream.readframes(audio.CHUNK),tail)

    def test_invalid_index(self):
        for value in (-1, 1000000, 0.0, True, None, "000000"):
            with self.subTest(index=value):
                self.rejected(value)

    def test_marker_mode_and_track_errors(self):
        self.ready.write_bytes(b"unexpected")
        self.rejected()
        self.ready.write_bytes(b"")
        self.mode.write_text("unknown")
        self.track()
        self.rejected()
        self.mode.write_text("teams")
        self.rejected()
        self.track("out",frame(0))
        self.rejected()
        out = self.track("out")
        out.write_bytes(out.read_bytes()[:-2])
        self.rejected()
        self.track("out",frame(1)*(audio.CHUNK+1))
        self.rejected()

    def test_reject_links_before_opening_audio(self):
        mic = self.track()
        self.ready.touch()
        for path in (mic, self.ready, self.mode):
            link = self.folder/"linked"
            os.link(path,link)
            with patch.object(audio,"_inspect_wav") as inspected:
                self.rejected()
                inspected.assert_not_called()
            link.unlink()

        original = Path.lstat
        def redirected(path):
            if path == self.folder:
                return SimpleNamespace(st_mode=stat.S_IFDIR,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)
        with patch.object(Path,"lstat",redirected), patch.object(Path,"open") as opened:
            self.rejected()
            opened.assert_not_called()

    def test_reject_replacement_during_read_but_allow_next_chunk(self):
        original = audio._read
        self.track()
        self.ready.touch()
        def race(path,stamp,offset,size):
            result = original(path,stamp,offset,size)
            if size==audio.CHUNK*2:
                change()
            return result
        with patch.object(audio,"_read",race):
            change = lambda: self.track(index=1)
            self.assertEqual(self.samples(self.read()),frame(7)*audio.CHUNK)
            change = lambda: self.ready.write_bytes(b"changed")
            self.rejected()
            self.ready.write_bytes(b"")
            change = lambda: self.mode.write_text("zoom")
            self.rejected()


if __name__=="__main__":
    unittest.main()
