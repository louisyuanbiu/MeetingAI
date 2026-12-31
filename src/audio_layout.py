"""Optional, source-linked figures for the final raw-audio edition only."""
import re
import unicodedata

import online


GUIDE = """
最后请挑出适合用图解读的主题，在 figures 中补充结构化内容。只填纯文本，禁止 HTML、脚本和链接。保留 topics 中的完整事实。图要帮助读者理解数值、先后关系、操作区别或排期，不要把正文逐句搬到图里。没有可靠依据就给空数组。
每个图对应本次 topics 数组中的一个主题，topic 从 1 起算。每个主题最多一张，全篇最多六张。title 不超过 32 字。每图 2 至 6 项。每项 label 不超过 24 字，value 不超过 54 字，hint 不超过 60 字，无需补充时写空串。每项 refs 必须是该主题 refs 的非空子集，直接指向支持该项的原音。数字、单位、对象名称、时间沿用原文。保留重要前提、否定和限制，用最后更正后的事实，不展示取消的旧安排。只从下列类型中选用：
bars 用于同一统计口径、同一单位的明确非负数量比较。unit 填一个共同单位，label 照录项目原名，value 只填原始阿拉伯数字字符串。不要换算、推算合计或比例，不要用版本号、地址、近似值、上下界或不同量纲作图。
flow 用于原文说明的有序操作。label 为步骤名，value 为具体操作，hint 为条件或输出。不要把并列事项串成流程。
compare 用于不同方式或方案的并列对照。label 为对象，value 为关键差异，hint 为适用条件。
timeline 用于实际排期。label 照录时间或相对期限，value 为事件，hint 为负责人或条件。按计划先后排列，禁用录音时间戳。flow、compare、timeline 的 unit 一律填空串。
"""

KINDS = ("bars", "flow", "compare", "timeline")


def schema():
    string = {"type": "string"}
    integer = {"type": "integer"}
    row = online._object({"label": string, "value": string, "hint": string,
                          "refs": {"type": "array", "items": integer}})
    figure = online._object({"topic": integer, "kind": {"type": "string", "enum": list(KINDS)},
                             "title": string, "unit": string,
                             "items": {"type": "array", "items": row}})
    core = online.schema()
    return online._object({**core["properties"], "figures": {"type": "array", "items": figure}})


def _short(value, limit, *, optional=False):
    if (not isinstance(value, str) or len(value) > limit or
            re.search(r"[\x00-\x1f<>]|://|听写待核对|发言人[0-9０-９]", value)):
        raise ValueError("invalid figure text")
    if not value.strip() and not optional:
        raise ValueError("missing figure text")
    return value.strip()


def _fold(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?%?", _fold(text)))


def _current(text):
    # Keep the revised side of explicit corrections. The prompt handles
    # cross-speaker context; these local checks only admit attributable text.
    parts = []
    for sentence in re.split(r"[。！？\n]", text):
        for part in re.split(r"[，；,;]", sentence):
            revised = re.split(r"改为|改到|改成|改至|更正为|调整[至到为]|变更为|推迟到|延期至", part)[-1]
            if not re.search(r"原定|原计划|取消|作废|尚未确认|听写待核对|听不清|存疑", revised):
                parts.append(_fold(revised))
    return "，".join(parts)


def _bar(item, unit, source):
    value = item["value"]
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?", value):
        return False
    # Bind the label to this exact quantity in either natural word order.
    # Don't let a shared citation interchange the two labels' values.
    name = re.escape(_fold(item["label"]))
    amount = re.escape(value + _fold(unit))
    pair = rf"(?:{name}(?:[:为有共计]|数量|总数)*{amount}|{amount}{name})"
    for clause in source.split("，"):
        if re.search(r"大约|约|接近|超过|至少|至多|不足|多于|少于|最低|最高|估计|预计|可能|大概|左右|[<>±≤≥]", clause):
            continue
        if re.search(rf"(?<![\d.+\-负]){pair}(?![a-zA-Z\d])", clause):
            return True
    return False


def _item(raw, kind, unit, allowed, records):
    refs = raw["refs"]
    if (not isinstance(refs, list) or not 1 <= len(refs) <= 5 or
            any(type(i) is not int or i not in allowed or not 1 <= i <= len(records) for i in refs)):
        raise ValueError("unlinked figure item")
    item = dict(label=_short(raw["label"], 24), value=_short(raw["value"], 54),
                hint=_short(raw["hint"], 60, optional=True), refs=list(dict.fromkeys(refs)))
    sources = [records[i-1] for i in item["refs"]]
    source = _current("\n".join(r["text"] if isinstance(r, dict) else r.text for r in sources))
    fields = ("label", "hint") if kind == "bars" else ("label", "value", "hint")
    if not source or any(not _numbers(item[k]) <= _numbers(source) for k in fields):
        raise ValueError("unverified figure content")
    if kind == "bars":
        if not _bar(item, unit, source):
            raise ValueError("unverified quantity")
    elif kind == "timeline":
        label = _fold(item["label"])
        if label not in source or not re.search(r"[年月日号周天点时分季期]|节前|节后|礼拜|星期|\d:\d", label):
            raise ValueError("unverified date")
    else:
        words = _fold(item["label"] + " " + item["value"]).lower()
        if not any(word in source.lower() for word in re.findall(r"(?=(\w\w))", words)):
            raise ValueError("unrelated figure")
    return item


def clean_figures(data, records):
    """Drop entire invalid charts, never just a bad bar or one missing step."""
    figures = data.get("figures")
    topics = data.get("topics")
    if not isinstance(figures, list) or not isinstance(topics, list):
        return []
    output, seen = [], set()
    for fig in figures[:6]:
        try:
            index, kind, rows = fig["topic"], fig["kind"], fig["items"]
            if (type(index) is not int or not 1 <= index <= len(topics) or index in seen or
                    kind not in KINDS or not isinstance(rows, list) or not 2 <= len(rows) <= 6):
                continue
            title = _short(fig["title"], 32)
            unit = _short(fig["unit"], 12, optional=True)
            if (kind == "bars") != bool(unit):
                continue
            topic = topics[index-1]
            if not _numbers(title) <= _numbers(topic["title"] + " " + topic["summary"]):
                continue
            allowed = set(topic["refs"])
            items = [_item(r, kind, unit, allowed, records) for r in rows]
            if kind in ("bars", "timeline"):
                if kind == "bars" and (not any(float(r["value"]) for r in items) or
                                       len({_fold(r["label"]) for r in items}) != len(items)):
                    continue
                # A later topic summary can supersede an earlier audio note.
                summary = _fold(topic["summary"])
                current = _current(topic["summary"])
                keys = [_fold(r["value"] + unit if kind == "bars" else r["label"]) for r in items]
                if any(k in summary and k not in current for k in keys):
                    continue
            output.append(dict(topic=index, kind=kind, title=title, unit=unit, items=items))
            seen.add(index)
        except (AttributeError, KeyError, ValueError, IndexError, TypeError):
            continue
    return output
