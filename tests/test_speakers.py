"""Unit checks for meeting-local numbers and conservative handling of names."""
import numpy as np
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

import speakers
import transcribe as t


class SpeakerTest(unittest.TestCase):
    def test_room_split_needs_two_distinct_repeated_voices(self):
        x, y = np.eye(2, dtype=np.float32)
        a = speakers.Evidence(x, 2)
        b = speakers.Evidence(.32*x + np.sqrt(1 - .32**2)*y, 2)
        turns = [a, a, b, a, b]
        self.assertEqual(speakers.assign(turns), [1, 1, 1, 1, 1])
        self.assertEqual(speakers.assign(turns, room=True), [1, 1, 2, 1, 2])
        self.assertEqual(speakers.assign(turns[:-1], room=True), [1, 1, 1, 1])
        short = [speakers.Evidence(item.vector, .6) for item in turns]
        self.assertEqual(speakers.assign(short, room=True), [1, 1, 1, 1, 1])

    def test_numbering_and_short_replies(self):
        x, y, z = np.eye(3, dtype=np.float32)
        def e(vec, duration=3):
            return speakers.Evidence(vec, duration)
        # A short, high-confidence opening may precede the first anchor.
        evidence = [e(y,.4), e(x), e(y), e(z,.4), None, e(x,.6), e(x)]
        self.assertEqual(speakers.assign(evidence), [1, 2, 1, None, None, 2, 2])
        self.assertEqual(speakers.assign([e(x), e(y)]), [1,2])
        self.assertEqual(speakers.assign([None, e(y, .34)]), [None, None])

    def test_explicit_intros(self):
        def utter(speaker, text):
            return t.Segment(32000,64000,"out",text,speaker=speaker)
        records = [utter(1,"大家好，我叫周明。"), utter(2,"周明负责本次测试。"),
                   utter(3,"我叫小林。"), utter(3,"我叫张凯。"), utter(None,"我的名字叫小何。"),
                   utter(4,"Hi, my name is Alex."), utter(5,"我叫大家参加会议。")]
        refs = list(t.introductions(records))
        self.assertEqual(len(refs), 2)
        self.assertIn("发言人1 [00:00:02] “大家好，我叫周明”",refs[0])
        self.assertIn("发言人4",refs[1])

    def test_diarizer_error_preserves_unlabeled_turns(self):
        remote=t.Track.__new__(t.Track)
        remote.segments=[t.Segment(0, 40000, "out", "明天开会。")]
        remote.source="out"
        remote.duration=40000
        remote.peak=0.1
        remote.evidence=[None]
        remote.diarizer=None
        remote.speaker_warning=""
        with patch.object(speakers,"assign",side_effect=RuntimeError("damaged model")):
            remote.identify_turns()
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            t.publish(Path(folder),{"out":remote, "mic":SimpleNamespace(segments=[],peak=0)}, [])
            text=(Path(folder)/'transcript.md').read_text(encoding="utf-8")
            self.assertIn("**会议声**　明天开会。",text)
            self.assertIn("未能区分",text)
            self.assertNotIn("发言人1",text)
        self.assertEqual(remote.evidence,[])


if __name__ == "__main__":
    unittest.main()
