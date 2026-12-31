"""Offline tests for one-turn audio and screenshot processing. Synthetic inputs only."""
import base64
import io
import json
import unittest
from unittest.mock import patch
import wave

import codex_audio
import live_codex
import online
import vision


def sample():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        f.writeframes(b"\x12\x00"*16000*30)
    return stream.getvalue()


def data():
    return {
        "clips": [
            {"index": 1, "kind": "speech", "notes": [{"at": 3, "detail": "口头改为周五验收。"}]},
            {"index": 2, "kind": "speech", "notes": [{"at": 12, "detail": "小林核对发布上限。"}]},
        ],
        "brief": {
            "title": "验收排期与发布门槛",
            "summary": "原排期周二，本批发言改为周五验收。画面上的发布上限待核实。",
            "decisions": [{"text": "周五验收。", "refs": [1]}],
            "actions": [{"text": "小林核对发布上限。", "refs": [2]}],
            "pictures": [
                dict(id=12, title="原排期", caption="计划周二验收。", discussion="口头改为周五。", refs=[1]),
                dict(id=13, title="代码", caption="P95_ms <= 180", discussion="小林跟进。", refs=[2]),
            ],
        },
    }


class FusionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips = [sample()] * 2

    def setUp(self):
        self.images = [
            dict(id=12, sec=61.25, jpeg=b"\xff\xd8\xffabc\xff\xd9", path="never-send-this.jpg"),
            dict(id=13, sec=90.125, jpeg=b"\xff\xd8\xffxyz\xff\xd9"),
        ]
        self.response = data()
        self.ask = self.enterContext(patch.object(codex_audio, "ask", return_value=(self.response, "mock")))

    def listen(self):
        return live_codex.hear_with_images("dummy", self.clips, 60, "用户口头更正", self.images)

    def test_single_call_and_separate_evidence(self):
        records, model, brief = self.listen()
        self.assertEqual(model, "mock")
        self.assertEqual([r.clock for r in records], ["00:01:03", "00:01:42"])
        self.assertNotIn("180", "".join(r.text for r in records))
        self.assertEqual(brief["actions"], ["小林核对发布上限。"])
        self.assertEqual(brief["decisions"], ["周五验收。"])
        self.assertEqual(brief["pictures"], self.response["brief"]["pictures"])
        self.assertEqual(self.ask.call_count, 1)
        _, prompt, schema, clips = self.ask.call_args.args
        self.assertEqual(clips, self.clips)
        self.assertEqual(self.ask.call_args.kwargs["images"], [i["jpeg"] for i in self.images])
        self.assertNotIn("never-send-this", prompt)
        self.assertIn("用户口头更正", prompt)
        self.assertIn("私钥", prompt)
        self.assertIn("禁止操作工具", prompt)
        self.assertIn("口头更正", prompt)
        order = next(json.loads(line) for line in prompt.splitlines() if line.startswith('[{"image":'))
        self.assertEqual(order, [dict(image=1, id=12, audio=1, at=1.25),
                                 dict(image=2, id=13, audio=2, at=.125)])
        self.assertIn("pictures", schema["properties"]["brief"]["required"])
        self.assertNotIn("pictures", live_codex.SCHEMA["properties"]["brief"]["required"])

    def test_silent_screen_keeps_facts_but_never_commitments(self):
        self.response["clips"] = [dict(index=i, kind="quiet", notes=[]) for i in (1,2)]
        records, _, brief = self.listen()
        self.assertEqual(records, [])
        self.assertEqual((brief["decisions"], brief["actions"]), ([], []))
        self.assertNotIn("周五", brief["summary"])
        self.assertEqual(brief["pictures"][1]["caption"], "P95_ms <= 180")
        for picture in brief["pictures"]:
            self.assertEqual((picture["refs"], picture["discussion"]), ([], ""))
        self.response["brief"]["pictures"] = []
        self.assertEqual(self.listen()[2], {})

    def test_reject_unapproved_ids_repeated_ids_and_fabricated_paths(self):
        pictures = self.response["brief"]["pictures"]
        pictures[0].update(clock="03:05:06", path="bad.jpg", url="file:dummy")
        pictures.extend(dict(pictures[0], id=i, title="untrusted") for i in [12, 4, 33, 12.0, True, "13"])
        checked = self.listen()[2]["pictures"]
        self.assertEqual([p["id"] for p in checked], [12,13])
        self.assertEqual(checked[0]["title"], "原排期")
        self.assertEqual(set(checked[0]), {"id","title","caption","refs","discussion"})

    def test_invalid_refs_never_authorize_claims_or_discussion(self):
        brief = self.response["brief"]
        for bad in ([], [3], [12], [True], [0], [1,3], ["1"], "1", None):
            brief["pictures"][1]["refs"] = bad
            brief["actions"][0]["refs"] = bad
            brief["decisions"][0]["refs"] = bad
            card = self.listen()[2]
            self.assertEqual(card["pictures"][1]["discussion"], "")
            self.assertEqual(card["actions"], [])
            self.assertEqual(card["decisions"], [])

    def test_reject_bad_or_unrelated_images_before_rpc(self):
        first, second = self.images
        for diff in (dict(id=True), dict(id=12), dict(id=-1), dict(id=0), dict(sec=-1),
                     dict(sec=True), dict(sec=59.99), dict(sec=120), dict(sec=float("nan")),
                     dict(jpeg="file:test.jpg"), dict(jpeg=b"\xff\xd8\xffpartial")):
            self.images = [first, dict(second, **diff)]
            with self.assertRaises(online.Unavailable):
                self.listen()
        self.ask.assert_not_called()

    def test_payload_limits_before_rpc(self):
        for limit in ("MAX_JPEG", "MAX_ATTACHMENTS", "MAX_IMAGES"):
            with patch.object(vision, limit, 1), self.assertRaises(online.Unavailable):
                self.listen()
        self.ask.assert_not_called()

    def test_unavailable_means_no_replay_or_retry(self):
        self.ask.side_effect = online.Unavailable("offline")
        with self.assertRaises(online.Unavailable):
            self.listen()
        self.ask.assert_called_once()

    def test_no_images_preserves_original_return(self):
        self.images = []
        self.response["brief"].update(actions=[], decisions=[])
        del self.response["brief"]["pictures"]
        self.assertEqual(self.listen()[2], self.response["brief"])
        self.assertNotIn("images", self.ask.call_args.kwargs)
        self.ask.assert_called_once()

    def test_protocol_embeds_both_kinds_in_the_same_turn(self):
        protocol = codex_audio.Protocol(None)
        answers = [{}, {"account":{"type":"chatgpt"}},
                   {"modelProvider":"openai", "isolatedDynamicTools":True,
                    "model":"mock", "thread":{"id":"session"}}, {"turn":{"id":"batch"}}]
        events = [{"method":"item/completed", "params":{"threadId":"session","turnId":"batch",
                   "item":{"type":"agentMessage","text":json.dumps(self.response)}}},
                  {"method":"turn/completed", "params":{"threadId":"session",
                   "turn":{"id":"batch", "status":"completed"}}}]
        images = [row["jpeg"] for row in self.images]
        with patch.object(protocol,"rpc",side_effect=answers) as call, patch.object(protocol,"send"), \
                patch.object(protocol,"events",return_value=iter(events)):
            value, model = protocol.ask("batch",live_codex.FUSION_SCHEMA,self.clips,images=images)
        self.assertEqual((value,model),(self.response,"mock"))
        self.assertEqual([c.args[0] for c in call.call_args_list].count("turn/start"),1)
        turn=call.call_args.args[1]
        self.assertTrue(call.call_args_list[2].args[1]["ephemeral"])
        self.assertTrue(call.call_args_list[2].args[1]["isolatedDynamicTools"])
        for kind, mime, expected in (("audio","audio/wav",self.clips),("image","image/jpeg",images)):
            urls=[obj["url"] for obj in turn["input"] if obj["type"]==kind]
            self.assertTrue(all(url.startswith("data:"+mime+";base64,") for url in urls))
            self.assertEqual([base64.b64decode(url.split(",")[1]) for url in urls], expected)


if __name__ == "__main__":
    unittest.main()
