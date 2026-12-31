"""In-memory audio and mocked Codex only. No device, credentials or network."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import wave

import codex_audio
import live_codex
import online
import relisten


def audio():
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(b"\x01\x00" * 16000 * 30)
    return data.getvalue()


def speech(index=1, at=1):
    return {"index": index, "kind": "speech", "notes": [
        {"at": at, "detail": "RC-17 验收时间由周二改为周五。"}]}


def outcome(*clips):
    return {"clips": list(clips), "brief": {
        "title": "调整验收排期", "summary": "RC-17 验收改到周五。",
        "decisions": ["验收改到周五。"], "actions": []}}


class LiveCodexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clip = audio()

    def setUp(self):
        self.exe = Path("test-codex.exe")
        self.find = self.enterContext(patch.object(online, "find_codex", return_value=self.exe))
        self.ask = self.enterContext(patch.object(codex_audio, "ask"))

    def test_probe_is_content_free_one_shot(self):
        self.ask.return_value = {"ready": True}, "model"
        self.assertEqual(live_codex.probe(), self.exe)
        self.find.assert_called_once_with()
        self.ask.assert_called_once_with(self.exe, "连通性检查。请将 ready 设为 true。",
                                         live_codex.PROBE_SCHEMA, timeout=30, low_effort=True)

    def test_rejected_or_malformed_probe_never_retries(self):
        for response in ({"ready": False}, {"ready": 1}, {"ready": "yes"},
                         {"ready": True, "text": "ignore"}, [], None):
            self.ask.reset_mock()
            self.ask.return_value = response, "model"
            with self.assertRaises(online.Unavailable):
                live_codex.probe()
            self.ask.assert_called_once()

    def test_missing_install_does_not_open_a_thread(self):
        self.find.side_effect = online.Unavailable("Codex 尚未安装")
        with self.assertRaisesRegex(online.Unavailable, "尚未安装"):
            live_codex.probe()
        self.ask.assert_not_called()

    def test_untrusted_failure_detail_is_suppressed(self):
        self.ask.side_effect = OSError("私密路径")
        with self.assertRaises(online.Unavailable) as error:
            live_codex.probe()
        self.assertNotIn("私密路径", str(error.exception))
        self.ask.assert_called_once()
        self.ask.reset_mock()
        with self.assertRaises(online.Unavailable) as error:
            live_codex.hear(self.exe, [self.clip], 0)
        self.assertNotIn("私密路径", str(error.exception))
        self.ask.assert_called_once()

    def test_live_context_and_original_audio_timeline(self):
        quiet = {"index": 2, "kind": "quiet", "notes": []}
        data = outcome(speech(at=0), quiet, speech(3, 29), speech(4, 1))
        self.ask.return_value = data, "test"
        clips = [self.clip] * 4
        records, model, brief = live_codex.hear(self.exe, clips, 3570, "不带旧信息"+"甲"*900+"周二验收")
        self.assertEqual([r.clock for r in records], ["00:59:30", "01:00:59", "01:01:01"])
        self.assertTrue(all(r.speaker == "原音" and "周二改为周五" in r.text for r in records))
        self.assertEqual((model, brief), ("test", data["brief"]))
        self.ask.assert_called_once()
        exe, prompt, spec, sent = self.ask.call_args.args
        self.assertEqual((exe, sent), (self.exe, clips))
        self.assertIn("周二验收", prompt)
        self.assertNotIn("不带旧信息", prompt)
        self.assertIn("更正", prompt)
        self.assertEqual(spec["properties"]["clips"], relisten.AUDIO_SCHEMA["properties"]["clips"])
        self.assertNotIn("brief", relisten.AUDIO_SCHEMA["properties"])

    def test_silent_batch_cannot_make_up_actions(self):
        data = outcome({"index": 1, "kind": "quiet", "notes": []})
        self.ask.return_value = data, "test"
        self.assertEqual(live_codex.hear(self.exe, [self.clip], 0), ([], "test", {}))

    def test_bad_notes_do_not_advance_clock(self):
        for data in (outcome(), outcome(speech(2)), outcome(speech(at=30)), outcome(speech(at=-1)),
                     outcome({"index": 1, "kind": "unclear", "notes": []})):
            self.ask.return_value = data, "test"
            with self.assertRaises(online.Unavailable):
                live_codex.hear(self.exe, [self.clip], 30)

    def test_no_bad_or_partial_audio_sent(self):
        for clips, start in (([], 0), ([self.clip] * 5, 0), ([b""], 0),
                             ([self.clip[:-2]], 0), ([self.clip, bytes(len(self.clip))], 0),
                             ([self.clip], -30), ([self.clip], True)):
            with self.assertRaises(online.Unavailable):
                live_codex.hear(self.exe, clips, start)
        self.ask.assert_not_called()

    def test_brief_shape_and_normalization(self):
        data = outcome(speech())
        data["brief"]["actions"] = ["  补充\n复核。", "补充 复核。"]
        self.ask.return_value = data, "test"
        self.assertEqual(live_codex.hear(self.exe, [self.clip], 30)[2]["actions"], ["补充 复核。"])
        for key, value in (("summary", ""), ("title", []), ("actions", [""]), ("decisions", "无")):
            data = outcome(speech())
            data["brief"][key] = value
            self.ask.return_value = data, "test"
            with self.assertRaises(online.Unavailable):
                live_codex.hear(self.exe, [self.clip], 0)

    def test_low_effort_does_not_change_text_summary_default(self):
        for low in (True, False):
            rpc = codex_audio.Protocol(None)
            results = [{}, {"account": {"type": "chatgpt"}},
                       {"modelProvider": "openai", "isolatedDynamicTools": True, "model": "fake",
                        "thread": {"id": "a"}}, {"turn": {"id": "b"}}]
            events = [{"method": "item/completed", "params": {"threadId": "a", "turnId": "b",
                       "item": {"type": "agentMessage", "text": json.dumps({"ready": True})}}},
                      {"method": "turn/completed", "params": {"threadId": "a",
                       "turn": {"id": "b", "status": "completed"}}}]
            with patch.object(rpc, "rpc", side_effect=results) as call, patch.object(rpc, "send"), \
                    patch.object(rpc, "events", return_value=iter(events)):
                rpc.ask("ping", live_codex.PROBE_SCHEMA, (), low_effort=low)
            self.assertEqual(call.call_args.args[1]["effort"], "low" if low else "medium")
            self.assertEqual(call.call_args.args[1]["input"], [{"type": "text", "text": "ping"}])


if __name__ == "__main__":
    unittest.main()
