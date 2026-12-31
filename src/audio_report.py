"""Presentation for Codex listening reports. No network, arbitrary markup or generated JS."""
from decimal import Decimal
import re

from report import h, icon, jump, cited_pictures, picture_links, picture_markup
from audio_layout import clean_figures


def highlight(raw):
    """Pick a short subject from the actual title, never a generated claim."""
    text = raw.strip()
    m = re.match(r"(.{2,18}?)(?=\s*[·｜|、，：]|(?:标准化|项目|方案|评审|会议纪要))", text)
    if not m:
        m = re.match(r"[A-Za-z][A-Za-z0-9_./+-]*|.{2,8}?(?=会议|讨论|分析|报告|规划|总结)", text)
    if not m or m.end() == len(text):
        return h(text)
    tail = text[len(m[0].rstrip()):]
    return '<em>' + h(m[0]) + '</em>' + (' ' if tail[:1].isspace() else '') + h(tail)


def notices(warnings):
    # The recorder and local transcription may report the same interruption.
    messages = list(dict.fromkeys(warnings))
    stopped = "录音中断失败，电脑可能已休眠，已保存中断前的录音。"
    timeout = "超过四分钟未收到新录音，仅处理了已保存的片段。"
    if stopped in messages and timeout in messages:
        messages[messages.index(stopped)] = "录音中断，超过四分钟未收到新音频。电脑可能已休眠，本纪要仅覆盖已保存的片段。"
        messages.remove(timeout)
    return messages


def links(evidence, refs):
    indexes = sorted({idx for idx in refs if type(idx) is int and 1 <= idx <= len(evidence)},
                     key=lambda idx: (evidence[idx-1].seconds, idx))
    distinct = {evidence[i-1].clock:i for i in indexes}
    return ''.join(jump(evidence, i, True) for i in distinct.values())


def cite(evidence, row, pictures=None):
    items = links(evidence, row.get("refs", []))
    if items:
        items = '<span class="audio-ref">原音</span>' + items
    items += picture_links(row, pictures)
    return '<div class="refs">' + items + '</div>' if items else ''


def figure(fig, evidence):
    """Render only the bounded fields of a validated figure, never model HTML."""
    kind = fig.get("kind")
    items = fig.get("items", [])
    if kind not in ("bars", "flow", "compare", "timeline") or not 2 <= len(items) <= 6:
        return ''
    cap = h(fig["title"])
    if kind == "bars":
        vals = [Decimal(str(row["value"])) for row in items]
        if any(not v.is_finite() or v < 0 for v in vals) or max(vals) == 0:
            return ''
        unit = h(fig.get("unit"))
        parts = []
        for row, val in zip(items, vals):
            width = max(0, min(100, float(val / max(vals) * 100)))
            hint = f'<small>{h(row["hint"])}</small>' if row.get("hint") else ""
            parts.append(f'<div class="measure"><div><strong>{h(row["label"])}</strong>{hint}'
                         f'<b>{h(row["value"])}<small>{unit}</small></b></div>'
                         '<svg aria-hidden="true" viewBox="0 0 100 5" preserveAspectRatio="none">'
                         '<rect width="100" height="5" fill="#e9eff6"/>'
                         f'<rect width="{width:.4f}" height="5" fill="currentColor"/></svg></div>')
        chart = ''.join(parts)
    else:
        steps = []
        for i, row in enumerate(items, 1):
            extra = f'<small>{h(row["hint"])}</small>' if row.get("hint") else ""
            dot = f'<span class="step-num">{i:02}</span>' if kind == "flow" else ""
            steps.append(f'<li>{dot}<div><strong>{h(row["label"])}</strong>'
                         f'<span>{h(row["value"])}</span>{extra}</div></li>')
        chart = f'<ol class="n{len(steps)}">{"".join(steps)}</ol>'
    return f'<figure data-figure="{kind}"><figcaption>{cap}</figcaption>{chart}</figure>'


def topic_text(summary, has_figure):
    # Split only at sentence boundaries. Make long technical explanations skimmable.
    parts = re.split(r'(?<=[。！？])(?=[^”’」』）])', summary.strip())
    if len(parts) < 2 or len(summary) < 85:
        return f'<p>{h(summary)}</p>'
    remaining = ''.join(f'<p>{h(sentence)}</p>' for sentence in parts[1:] if sentence.strip())
    if has_figure and remaining:
        return (f'<p>{h(parts[0])}</p><details class="context"><summary>讨论细节</summary>'
                f'{remaining}</details>')
    return f'<p>{h(parts[0])}</p>{remaining}'


def blocks(doc, evidence, pictures=None, player=False):
    figures = {}
    for fig in clean_figures(doc, evidence):
        figures[fig["topic"]] = figure(fig, evidence)
    sections = []
    remaining = dict(pictures or {})

    def embed(keys):
        # A frame can support several claims. Store its JPEG only once, at
        # its first cited topic; other claims retain a link to this anchor.
        images = []
        for key in keys:
            pic = remaining.pop(key, None)
            if pic:
                images.append(picture_markup(key, pic, player, cite(evidence, pic.row)))
        return ''.join(images)

    def section(key, title, body):
        name = h(title)
        sections.append((key, title,
            f'<section id="{key}" class="paper"><h2>{name}</h2>{body}</section>'))

    for key, name in (("decisions", "会议决定"), ("actions", "后续行动")):
        items = []
        for i, row in enumerate(doc.get(key, []), 1):
            if key == "decisions":
                items.append(f'<li><span class="pin">{icon("decisions")}</span>'
                             f'<div><p>{h(row["text"])}</p>{cite(evidence,row,pictures)}</div></li>')
            else:
                task = h(row["task"])
                owner, due = h(row.get("owner")) or "未明确", h(row.get("due")) or "未明确"
                items.append(f'<li><span class="pin">{icon("actions")}</span><div><p>{task}</p>'
                             f'<div class="assign"><span>负责人 <b>{owner}</b></span>'
                             f'<span>期限 <b>{due}</b></span></div>{cite(evidence,row,pictures)}</div></li>')
        if items:
            section(key, name, f'<ol class="events">{"".join(items)}</ol>')
    topics = []
    for idx, row in enumerate(doc.get("topics", []), 1):
        chart = figures.get(idx, "")
        explain = topic_text(row["summary"], bool(chart))
        intro, sep, tail = explain.partition('<details')
        body = intro + chart + sep + tail + cite(evidence, row, pictures)
        body += embed(cited_pictures(row, pictures))
        topics.append((f'topic-{idx}', row["title"], body))
    # Put the core explanation before the follow-up work, with actual decisions first.
    actions = sections.pop() if sections and sections[-1][0] == "actions" else None
    for args in topics:
        section(*args)
    if remaining:
        section("frame", "关键画面", embed(list(remaining)))
    if actions:
        sections.append(actions)
    pending = []
    for i, row in enumerate(doc.get("questions", []), 1):
        pending.append(f'<li><span class="pin">{i:02}</span><div><p>{h(row["text"])}</p>'
                       f'{cite(evidence, row, pictures)}</div></li>')
    if pending:
        section("questions", "待确认事项", f'<ol class="events">{"".join(pending)}</ol>')
    return sections


def toc(sections):
    if not sections:
        return ''
    items = [("brief", "会议概览")] + [(key, label) for key, label, _ in sections]
    entries = []
    for key, label in items:
        if key.startswith('topic-'):
            prefix = f'<span>{int(key[6:]):02}</span>'
        else:
            prefix = icon("topics" if key == "brief" else key)
        entries.append(f'<a href="#{key}">{prefix}<span>{h(label)}</span></a>')
    return ('<nav class="outline" aria-label="纪要目录"><details open><summary>本场目录'
            + icon("down") + '</summary><div>' + ''.join(entries) + '</div></details></nav>')


def page(doc, sections, meta, overview, warning, note, sources):
    heading = highlight(doc["title"])
    cards = ''.join(item[2] for item in sections)
    shortcuts = ""
    if len(sections) > 15:
        labels = (("decisions", "项决定"), ("topics", "个议题"),
                  ("actions", "项行动"), ("questions", "项待确认"))
        links = []
        for key, unit in labels:
            count = len(doc.get(key, []))
            if count:
                anchor = "topic-1" if key == "topics" else key
                links.append(f'<a href="#{anchor}">{icon(key)}{count} {unit}</a>')
        shortcuts = '<div class="shortcuts interactive">' + ''.join(links) + '</div>'
    return f"""<header><div class="wrap">
<div class="brand"><div class="logo" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>会议录音笔<span>原音纪要</span></div>
<div class="tools interactive"><label><input type="checkbox" id="all-text">打印含逐字稿</label>
<button id="open-source" type="button" aria-expanded="false" aria-controls="source">{icon("play")}原文与回放</button>
<button id="print" class="print" type="button">{icon('print')}打印 / PDF</button></div>
</div></header>
<main class="wrap">{toc(sections)}
<article>
<div id="brief">{meta}<h1>{heading}</h1><p class="overview">{overview}</p>{shortcuts}{warning}</div>
{cards}
<div class="note">{note}</div>
</article>
<button class="shade interactive" type="button" aria-label="收起回放" tabindex="-1"></button>
{sources}
</main>"""
