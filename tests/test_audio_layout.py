"""Generated data and mocked final passes only. No access to recorded meetings."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import audio_layout as layout
import audio_report
from minutes import Record
from report import AudioCue
import online
import relisten


def make_row(label, value, ref):
    return dict(label=label, value=value, hint="", refs=[ref])


def example(kind="bars", unit="个"):
    source = {
        "bars": [("蓝色盒子", "37", "本次有 37 个蓝色盒子。"),
                 ("白色盒子", "9", "白色盒子共 9 个。")],
        "flow": [("读取", "读取寄存器", "先读取寄存器。"),
                 ("修改", "更新位域", "然后更新位域。")],
        "compare": [("write reg", "直接写入", "write reg 直接写入寄存器。"),
                    ("write field", "读改写", "write field 对位域做读改写。")],
        "timeline": [("周四前", "小林上传清单", "小林周四前上传清单。"),
                     ("周五下午三点", "验收", "验收原定周二，改为周五下午三点。")],
    }[kind]
    records = [Record("00:00:00", "", text, "原音", text) for _, _, text in source]
    items = [make_row(label, value, i) for i, (label, value, _) in enumerate(source, 1)]
    figure = dict(topic=1, title="核对结果", kind=kind, unit=unit if kind == "bars" else "", items=items)
    topic = dict(title="本次测试", summary="".join(r.text for r in records), refs=[1, 2])
    result = dict(title="测试例会", overview="核对本次测试。", topics=[topic],
                  decisions=[], actions=[], questions=[], figures=[figure])
    return result, records


class LayoutTest(unittest.TestCase):
    def test_title_spacing_and_escaping(self):
        self.assertEqual(audio_report.highlight('HPG 标准化与 A<B'), '<em>HPG</em> 标准化与 A&lt;B')

    def test_long_agenda_links_only_present_groups(self):
        data, rows = example()
        data["topics"] = data["topics"] * 16
        data["actions"] = [{"task": "核对清单", "refs": [1]}]
        cues = [AudioCue(row.clock, row.speaker, row.text) for row in rows]
        sections = audio_report.blocks(data, cues)
        html = audio_report.page(data, sections, "", "", "", "", "")
        self.assertIn("16 个议题", html)
        self.assertIn("1 项行动", html)
        self.assertIn('href="#actions"', html)
        self.assertNotIn('href="#questions"', html)
        self.assertNotIn('href="#decisions"', html)

    def test_supported_charts(self):
        for kind in layout.KINDS:
            with self.subTest(kind=kind):
                data, records = example(kind)
                self.assertEqual(layout.clean_figures(data, records), data["figures"])
                self.assertEqual(layout.clean_figures(data, [vars(r) for r in records]), data["figures"])

    def test_no_figure_and_bad_optional_data(self):
        data, rows = example()
        del data["figures"]
        self.assertEqual(layout.clean_figures(data, rows), [])
        for bad in (False, {}, "bars", None, [{"topic": 1}], [None], [[]]):
            self.assertEqual(layout.clean_figures(dict(data, figures=bad), rows), [])

    def test_entire_figure_dropped_on_invalid_item(self):
        data, rows = example()
        for bad in (dict(refs=[3]), dict(refs=[]), dict(refs=[True]), dict(refs=[2]),
                    dict(value="37.1"), dict(value="NaN"), dict(value="7"),
                    dict(value=37), dict(label="白色盒子"), dict(hint="未给出的 48 小时"),
                    dict(hint=None), dict(label="<script>"), dict(value="1e3"),
                    dict(label="X"*25), dict(label="")):
            variant = deepcopy(data)
            variant["figures"][0]["items"][0].update(bad)
            self.assertEqual(layout.clean_figures(variant, rows), [], bad)

    def test_index_unit_count_and_source_constraints(self):
        data, rows = example()
        for bad in (dict(topic=0), dict(topic=True), dict(topic=2), dict(unit="吨"),
                    dict(unit=""), dict(kind="html"), dict(title="额外总数 46"),
                    dict(items=[]), dict(items=data["figures"][0]["items"]*4)):
            variant = dict(data, figures=[dict(data["figures"][0], **bad)])
            self.assertEqual(layout.clean_figures(variant, rows), [], bad)
        data["topics"][0]["refs"] = [1]
        self.assertEqual(layout.clean_figures(data, rows), [])

    def test_no_approximate_wrong_unit_or_swapped_bars(self):
        data, _ = example()
        for text in ("约37个蓝色盒子", "37台蓝色盒子", "137个蓝色盒子",
                     "37个白色盒子，9个蓝色盒子", "37个蓝色盒子已作废", "蓝色盒子为-37个"):
            records = [{"text": text}, {"text": "白色盒子有 9 个"}]
            self.assertEqual(layout.clean_figures(data, records), [], text)

    def test_percent_and_decimal(self):
        data, _ = example(unit="%")
        data["figures"][0]["items"][0]["value"] = "37.5"
        records = [{"text": "蓝色盒子为 37.5%"}, {"text": "白色盒子为 9%"}]
        self.assertEqual(layout.clean_figures(data, records), data["figures"])

    def test_date_retraction(self):
        data, rows = example("timeline")
        data["figures"][0]["items"][1]["label"] = "周二"
        self.assertEqual(layout.clean_figures(data, rows), [])
        rows[1] = {"text": "周二验收。"}
        self.assertEqual(layout.clean_figures(data, rows), [])  # Final topic contains the correction.
        data["figures"][0]["items"][1]["label"] = "周六"
        self.assertEqual(layout.clean_figures(data, rows), [])

    def test_relative_holiday_dates(self):
        data, rows = example("timeline")
        for item, label in zip(data["figures"][0]["items"], ["节前", "节后"]):
            item["label"] = label
        self.assertEqual(layout.clean_figures(data, rows), [])
        records = [{"text": "节前上传清单。"}, {"text": "节后验收。"}]
        data["topics"][0]["summary"] = "节前上传清单，节后验收。"
        self.assertEqual(layout.clean_figures(data, records), data["figures"])

    def test_multiple_figures_isolated_and_no_duplicates(self):
        data, rows = example()
        chart = data["figures"][0]
        data["figures"] = [None, dict(chart, unit="秒"), chart, chart]
        self.assertEqual(layout.clean_figures(data, rows), [chart])

    def test_final_pass_only_and_core_schema_unchanged(self):
        data, rows = example()
        stages = []
        def groups(lines):
            stages.append(True)
            return [[lines[0]], [lines[1]]] if len(stages) == 1 else [lines]
        results = []
        for idx in range(1, 3):
            part = deepcopy(data)
            part.pop("figures")
            part["topics"][0]["refs"] = [idx]
            results.append((part, "mock"))
        with patch("online.batches", side_effect=groups), \
             patch("relisten.codex_audio.ask", side_effect=results + [(data, "mock")]) as ask:
            final, _ = relisten.summarize(None, rows, set(), lambda _: None)
        self.assertEqual(final["figures"], data["figures"])
        self.assertEqual([("figures" in call.args[2]["properties"]) for call in ask.call_args_list],
                         [False, False, True])
        self.assertNotIn("figures", online.schema()["properties"])

    def test_unverified_chart_never_invalidates_valid_summary(self):
        data, rows = example("compare")
        data["figures"][0]["items"][0]["refs"] = [90]
        with patch("relisten.codex_audio.ask", return_value=(data, "mock")):
            result, _ = relisten.summarize(None, rows, set(), lambda _: None)
        self.assertEqual(result["topics"], data["topics"])
        self.assertNotIn("figures", result)


if __name__ == "__main__":
    unittest.main()
