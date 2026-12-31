"""Render a local HTML document with transcript evidence and optional file playback."""
from pathlib import Path
from html import escape
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import os
import re
import base64
import stat
import tempfile
import time

from transcribe import write
from session_layout import (APPLICATIONS, file_at, public_dir, room_video, room_video_label,
                            session_name, video_allowed, work_dir)
from summary_agents import NAMES as AGENT_NAMES

CLOCK = r'\d{2,4}:[0-5]\d:[0-5]\d'
SPEAKER = r"(我|会议声|现场发言|发言人[1-9][0-9]*)"
LINE = re.compile(rf"^- \[({CLOCK})\] (\*\*)?{SPEAKER}(?(2)\*\*)\s+(.+)$")
BULLET = re.compile(rf"^- \[({CLOCK})\]\s*(.*)$")
MODE = {"codex": "Codex 在线整理", "local": "本机模型整理", "extract": "逐字摘录", "recorded": "未转写",
        "audio": "Codex 原音整理", **{key: f"{label} 在线整理" for key, label in AGENT_NAMES.items()}}
ONLINE_MODES = frozenset(("codex", "audio", *AGENT_NAMES))
CAPTURE_WARNINGS = ("warning.txt", "audio-warning.txt", "mic-warning.txt", "screen-warning.txt", "media-warning.txt")
WARNINGS = CAPTURE_WARNINGS + ("summary-warning.txt", "visual-warning.txt")
MEDIA = (("video", "会议录像.mp4", "录像"), ("audio", "会议录音.m4a", "录音"))
ICONS = {
    "date": "M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2z M3 10h18M8 3v4M16 3v4",
    "time": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
    "print": "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17.5 11.5h.2",
    "decisions": "M20.5 10a9 9 0 1 1-5-6 M8.5 11.5 12 15l9-11",
    "actions": "M8 5H5q-1 0-1 1v14q0 1 1 1h14q1 0 1-1V6q0-1-1-1h-3 M8 3h8v4H8z M8 14l3 3 5-6",
    "questions": "M4 18a9 9 0 1 1 4 2L3 21z M9 9a3 3 0 1 1 4 3q-1 .5-1 1.7M12 16.5h.01",
    "topics": "M4 4h16v16H4z M8 9h8M8 13h8M8 17h4",
    "search": "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M16 16l5 5",
    "back": "M4 12h15M11 5l-7 7 7 7",
    "play": "M7 4l12 8-12 8z",
    "down": "M5 10l7 7 7-7",
    "frame": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2z M3 17l5-5 4 4 4-5 5 6 M12 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0",
    "expand": "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
    "plus": "M5 12h14M12 5v14",
    "minus": "M5 12h14",
    "close": "M5 5l14 14M19 5 5 19",
}


def icon(kind):
    return ('<svg class="ico" aria-hidden="true" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="{ICONS[kind]}"/></svg>')


def read(folder, name):
    try:
        return file_at(folder, name).read_text(encoding='utf-8-sig', errors='replace').strip()
    except OSError:
        return ""


def h(value):
    return escape(value.strip()) if isinstance(value, str) else ""


def unmark(text):
    return re.sub(r"\\([\\*\[\]<>_~\x60])", r"\1", text)


@dataclass(frozen=True)
class Turn:
    clock: str
    speaker: str
    text: str
    utterance: int = 0

    @property
    def seconds(self):
        hh, mm, ss = map(int, self.clock.split(":"))
        return hh*3600 + mm*60 + ss


@dataclass(frozen=True)
class AudioCue(Turn):
    """Indices on audio summaries refer to audio evidence, never local ASR ids."""
    playable: bool = False


def parse_transcript(raw):
    turns, notes = [], []
    utterance = 0
    for line in raw.splitlines():
        match = LINE.fullmatch(line)
        if match:
            clock, _, speaker, text = match.groups()
            text = unmark(text)
            utterance += 1
            # Mirror minutes.read_transcript's indexing of unusually long lines.
            for start in range(0, len(text), 900):
                turns.append(Turn(clock, speaker, text[start:start+900], utterance))
        elif line.startswith("> "):
            notes.append(line[2:].strip())
    return turns, notes


REVIEW_STATUS = {"ok": "已完成", "partial": "部分完成", "unavailable": "模型不可用", "disabled": "未启用"}


@dataclass(frozen=True)
class Review:
    status: str
    model: str
    checked: int
    total: int
    items: dict
    unmatched: bool


def load_review(folder, turns):
    """Read optional local ASR evidence. Never take transcript text or seek times from it."""
    path = folder / "asr-review.json"
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 16 * 1024 * 1024
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        return None
    status, model = data.get("status"), data.get("model", "")
    checked, total, items = data.get("checked"), data.get("total"), data.get("items")
    if (not isinstance(status, str) or status not in REVIEW_STATUS or not isinstance(model, str)
            or type(checked) is not int or type(total) is not int or not 0 <= checked <= total
            or not isinstance(items, list) or re.search(r"[\ud800-\udfff]", model)):
        return None
    # Review ids count original utterances. Summary citations count 900-character
    # chunks. Multiple speakers can start within the same second.
    parts = defaultdict(list)
    for turn in turns:
        parts[turn.utterance].append(turn)
    valid, seen = {}, set()
    for item in items:
        if not isinstance(item, dict) or type(item.get("id")) is not int:
            continue
        key = item["id"]
        if key in seen:
            valid.pop(key, None)
            continue
        seen.add(key)
        group = parts.get(key)
        values = (item.get("raw"), item.get("reason", ""), item.get("second") or "")
        if (not group or item.get("time") != group[0].clock or type(item.get("uncertain")) is not bool
                or not all(isinstance(v, str) and not re.search(r"[\ud800-\udfff]", v) for v in values)
                or item.get("text") != "".join(t.text for t in group)
                or not item.get("raw", "").strip()):
            continue
        valid[key] = item
    return Review(status, model, checked, total, valid, len(valid) != len(items))


def review_status(review, turns, player):
    if not review:
        return ""
    status = REVIEW_STATUS[review.status]
    link = ""
    uncertain = {key for key, item in review.items.items() if item["uncertain"]}
    if uncertain:
        n = next(n for n, t in enumerate(turns, 1) if t.utterance in uncertain)
        label = "回听" if player else "查看"
        link = (f'<a class="review-jump" href="#turn-{n}" data-turn="{n}">'
                f'{len(uncertain)} 段存疑<span> · {label}首段 {turns[n-1].clock}</span></a>')
    warning = '<span>部分校对记录与逐字稿不匹配，已隐藏。</span>' if review.unmatched else ''
    return (f'<div class="review-status"><strong>中英校对</strong>'
            f'<span>{status} · 已复核 {review.checked} / {review.total} 段</span>{link}{warning}</div>')


def review_detail(item):
    uncertain = item["uncertain"]
    label = "对照转写" if uncertain else "已规范用词 · 查看原文" if item["raw"] != item["text"] else "查看校对记录"
    reason, second = h(item.get("reason")), h(item.get("second"))
    fields = [f'<dt>原始转写</dt><dd>{h(item["raw"])}</dd>']
    if second:
        fields.append(f'<dt>第二候选</dt><dd>{second}</dd>')
    if reason:
        fields.append(f'<dt>校对原因</dt><dd>{reason}</dd>')
    note = '<small>候选仅供比对，实际发言请以原始录音为准。</small>' if second else ''
    return (f'<details class="review-detail"><summary>{label}</summary>'
            f'<dl>{"".join(fields)}</dl>{note}</details>')


def metadata(folder, raw, mode, pictures):
    match = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-\d\d(?:_\d+)?", session_name(folder))
    if not match:
        match = re.search(r"(?m)^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):\d\d\s*·", raw)
    duration = re.search(rf"·\s*({CLOCK})\s*·", raw)
    duration = duration[1] if duration else ("" if mode == "audio" else read(folder, "duration.txt"))
    theme = "" if mode in ONLINE_MODES else " offline"
    label = "Codex 原音图文整理" if mode == "audio" and pictures else MODE[mode]
    bits = [f'<span class="mode{theme}">{label}</span>']
    audio = read(folder, "audio-mode.txt")
    source = "现场讨论" if audio == "room" else APPLICATIONS.get(audio)
    if source:
        bits.append(f'<span>{source}</span>')
    screen = room_video_label(room_video(folder)) if audio == "room" else ""
    if screen and file_at(folder, "会议录像.mp4").is_file():
        bits.append(f'<span>{screen}录屏</span>')
    if pictures:
        bits.append(f'<span class="mode visual-mode">{icon("frame")}结合 {len(pictures)} 张画面</span>')
    if match:
        date = "{} 年 {} 月 {} 日  {}:{}".format(*match.groups())
        bits.append(f'<span>{icon("date")}{date}</span>')
    if re.fullmatch(CLOCK, duration):
        label = "本机转写时长" if mode == "audio" else "时长"
        bits.append(f'<span>{icon("time")}{label} {duration}</span>')
    return '<div class="meta">' + ''.join(bits) + '</div>'


def jump(turns, i, compact=False):
    t = turns[i-1]
    label = t.clock if compact else f"{t.clock} · {t.speaker}"
    excerpt = t.text[:120] + ("…" if len(t.text)>120 else "")
    if isinstance(t, AudioCue):
        tip = f'原音片段 · {h(excerpt)}'
        if not t.playable:
            return f'<time title="{tip}">{h(label)}</time>'
        return (f'<a class="cue" href="#source" data-audio-time="{t.seconds}" '
                f'title="{tip}" aria-label="回听原音片段 {t.clock}">'
                f'{icon("play")}<span>{h(label)}</span></a>')
    return (f'<a class="cue" href="#turn-{i}" data-turn="{i}" '
            f'title="{h(t.speaker)} {t.clock}　{h(excerpt)}" aria-label="查看原话 · {h(t.speaker)} {t.clock}">'
            f'{icon("play")}<span>{h(label)}</span></a>')


def cited_pictures(row, pictures):
    ids = row.get("frames")
    if not pictures or not isinstance(ids, list):
        return {}
    keys = {key for key in ids if type(key) is int and key in pictures}
    return {key: pictures[key] for key in sorted(keys, key=lambda k: pictures[k].n)}


def picture_links(row, pictures):
    return ''.join(f'<a class="cue figure-link" href="#frame-{key}" title="{pic.title}">'
                   f'{icon("frame")}图 {pic.n}</a>' for key, pic in cited_pictures(row, pictures).items())


def citations(turns, row, compact=False, pictures=None):
    refs = row.get("refs")
    valid = dict.fromkeys(i for i in refs if type(i) is int and 1 <= i <= len(turns)) if isinstance(refs, list) else {}
    links = ''.join(jump(turns, i, compact) for i in valid) + picture_links(row, pictures)
    if not links:
        return '<span class="muted no-ref">原话待核对</span>'
    return '<div class="refs">' + links + '</div>'


def structured(data, turns, pictures):
    out = []
    for key, label, field in (("decisions", "已定事项", "text"), ("actions", "后续行动", "task"),
                              ("questions", "待确认事项", "text"), ("topics", "讨论要点", "summary")):
        source = data.get(key)
        rows = [r for r in source if isinstance(r, dict) and h(r.get(field))] if isinstance(source, list) else []
        if not rows:
            continue
        body = [f'<h2>{icon(key)}{label}<small>{len(rows)}</small></h2>']
        if key == "actions":
            body.append('<table><thead><tr><th scope="col">任务</th><th scope="col">负责人</th>'
                        '<th scope="col">截止时间</th><th scope="col">依据</th></tr></thead><tbody>')
            for row in rows:
                owner = h(row.get("owner")) or "待确认"
                due = h(row.get("due")) or "待确认"
                body.append(f'<tr><td>{h(row["task"])}</td><td data-label="负责人">{owner}</td>'
                            f'<td data-label="截止时间">{due}</td><td>{citations(turns, row, True, pictures)}</td></tr>')
            body.append('</tbody></table>')
        else:
            body.append('<ol>')
            for idx, row in enumerate(rows, 1):
                topic = h(row.get("title")) if key == "topics" else ""
                subhead = f'<h3>{topic}</h3>' if topic else ''
                body.append(f'<li><span class="num">{idx:02}</span><div>{subhead}<p>{h(row[field])}</p>'
                            f'{citations(turns, row, pictures=pictures)}</div></li>')
            body.append('</ol>')
        out.append((key, label, f'<section id="{key}">{"".join(body)}</section>'))
    return out


@dataclass(frozen=True)
class Picture:
    n: int
    sec: float
    title: str
    digest: bytes
    row: dict


def _jpeg_bytes(folder, key):
    """Never follow model-provided paths, junctions, file links, or other reparse points."""
    if type(key) is not int or key < 1:
        return b""
    frames = folder / "frames"
    try:
        path = frames / f"frame-{key:04d}.jpg"
        for item in (folder, frames, path):
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return b""
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 16 * 1024 * 1024:
            return b""
        if path.resolve(strict=True).parent != folder.resolve(strict=True) / "frames":
            return b""
        with path.open("rb") as stream:
            now = os.fstat(stream.fileno())
            if not os.path.samestat(now, info) or now.st_nlink != 1 or now.st_size != info.st_size:
                return b""
            raw = stream.read(info.st_size + 1)
    except (OSError, RuntimeError, ValueError):
        return b""
    if len(raw) != info.st_size or not raw.startswith(b"\xff\xd8\xff") or not raw.endswith(b"\xff\xd9"):
        return b""
    return raw


def load_pictures(folder, visuals):
    if not isinstance(visuals, list):
        return {}
    rows = [v for v in visuals if isinstance(v, dict) and type(v.get("id")) is int
            and type(v.get("sec")) in (int, float) and 0 <= v["sec"] < 36_000_000]
    pictures = {}
    for row in sorted(rows, key=lambda v: v["sec"]):
        key = row["id"]
        if key not in pictures and (jpeg := _jpeg_bytes(folder, key)):
            pictures[key] = Picture(len(pictures)+1, row["sec"], h(row.get("title")) or "会议画面",
                                    hashlib.sha256(jpeg).digest(), row)
    return pictures


def _write_illustrated(path, folder, html, pictures):
    """Stream checked JPEGs directly into a self-contained, atomic edition.

    Keep only the text and per-image digests in memory. Every slot comes
    from picture_markup, never a path supplied by the meeting or the model.
    """
    remaining = dict(pictures)
    # Keep potentially large drafts out of the user's document list. An
    # explicit staging area still gets its own same-volume temporary file.
    scratch = folder if path.parent == public_dir(folder) else path.parent
    with tempfile.TemporaryDirectory(dir=scratch, prefix=".illustrated-") as tmp:
        draft = Path(tmp) / path.name
        with draft.open("wb") as out:
            pos = 0
            for match in re.finditer(r'(?<= src="data:image/jpeg;base64,)@([1-9][0-9]*)@(?=")', html):
                key = int(match[1])
                pic = remaining.pop(key)
                raw = _jpeg_bytes(folder, key)
                if not raw or hashlib.sha256(raw).digest() != pic.digest:
                    raise ValueError("截图已变化，未替换原纪要。")
                out.write(html[pos:match.start()].encode("utf-8"))
                out.write(base64.b64encode(raw))
                pos = match.end()
            if remaining:
                raise ValueError("截图未能完整嵌入，未替换原纪要。")
            out.write(html[pos:].encode("utf-8"))
        for attempt in range(12):
            try:
                draft.replace(path)
                return
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(.05)


def picture_markup(key, pic, player, refs):
    """The caller formats refs against the correct evidence timeline."""
    hh, rest = divmod(int(pic.sec), 3600)
    mm, ss = divmod(rest, 60)
    clock = f"{hh:02}:{mm:02}:{ss:02}"
    cue = (f'<a class="cue" href="#source" data-frame-time="{pic.sec:.3f}" aria-label="回放 {clock}">'
           f'{icon("play")}{clock}</a>') if player else f'<time>{clock}</time>'
    caption, discussion = h(pic.row.get("caption")), h(pic.row.get("discussion"))
    parts = [f'<figure id="frame-{key}"><figcaption>'
             f'<div class="figure-title"><span>图 {pic.n}</span><h3>{pic.title}</h3>{cue}</div>'
             f'</figcaption><button class="shot" type="button" aria-haspopup="dialog" '
             f'aria-label="放大图 {pic.n} · {pic.title}">'
             f'<img alt="{pic.title}" src="data:image/jpeg;base64,@{key}@" loading="lazy" decoding="async">'
             f'<span class="interactive">{icon("expand")}放大</span></button>']
    if caption:
        parts.append(f'<p><strong>画面内容</strong>{caption}</p>')
    if discussion:
        parts.append(f'<p><strong>相关讨论</strong>{discussion}</p>')
    parts.append(refs + '</figure>')
    return ''.join(parts)


def gallery(pictures, turns, player):
    parts = [f'<h2>{icon("frame")}关键画面<small>{len(pictures)}</small></h2>']
    for key, pic in pictures.items():
        refs = citations(turns, pic.row) if pic.row.get("refs") else ""
        parts.append(picture_markup(key, pic, player, refs))
    return "visuals", "关键画面", '<section id="visuals">' + ''.join(parts) + '</section>'


def lightbox():
    return f"""<dialog id="viewer" aria-labelledby="viewer-label">
<div class="viewer-bar"><h2 id="viewer-label">查看画面</h2>
<div class="zoom-controls">
<button type="button" id="less" aria-label="缩小">{icon("minus")}</button>
<output id="ratio" aria-live="polite"></output>
<button type="button" id="more" aria-label="放大">{icon("plus")}</button>
<button type="button" id="actual">原图</button>
<button type="button" id="fit">适应窗口</button>
<button type="button" id="close" aria-label="关闭画面" autofocus>{icon("close")}</button>
</div></div>
<div id="canvas" tabindex="0" aria-label="放大后可滑动或用方向键查看细节"></div>
</dialog>"""


def fallback(folder, turns):
    """Keep local Markdown inert. Only known times are converted to internal links."""
    raw = read(folder, "会议纪要.md") or read(folder, "draft.md")
    by_time = defaultdict(list)
    for idx, turn in enumerate(turns, 1):
        by_time[turn.clock].append(idx)
    blocks, label, body = [], "", []

    def flush():
        if body:
            idx = f"part-{len(blocks)+1}"
            name = label or "会议内容"
            blocks.append((idx, name, f'<section class="fallback" id="{idx}"><h2>{h(name)}</h2>{"".join(body)}</section>'))
            body.clear()

    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("## "):
            flush()
            label = line[3:].strip()
        elif not line or line.startswith(("# ", "> ")) or re.search(rf"·\s*{CLOCK}\s*·\s*(?:会议声|现场讨论)", line):
            continue
        elif match := BULLET.fullmatch(line):
            clock, text = match.groups()
            text = re.sub(rf"^\*\*{SPEAKER}\*\*", r"\1", text)
            possible = by_time[clock]
            speaker = re.match(rf"^{SPEAKER}\s", text)
            if speaker:
                possible = [idx for idx in possible if turns[idx-1].speaker == speaker[1]]
            at = jump(turns, possible[0], True) if possible else f'<time>{clock}</time>'
            body.append(f'<p class="quote">{at}<span>{h(unmark(text))}</span></p>')
        elif not line.startswith(("本机自动整理。", "时间后的标签标明", "以下按关键词归类摘录")):
            body.append(f'<p>{h(unmark(line))}</p>')
    flush()
    return blocks


def media(folder):
    controls, players = [], []
    for tag, name, desc in MEDIA:
        if tag == "video" and not video_allowed(folder, legacy=True):
            continue
        path = file_at(folder, name)
        if not path.is_file() or not path.stat().st_size:
            continue
        active = not players
        controls.append(f'<button type="button" aria-pressed="{str(active).lower()}" data-media="{tag}">{desc}</button>')
        hidden = "" if active else " hidden"
        players.append(f'<{tag} controls preload="metadata" playsinline src="{name}" aria-label="会议{desc}"{hidden}></{tag}>')
    if not players:
        return ""
    switch = ('<div class="switch interactive" role="group" aria-label="切换回放来源">' +
              ''.join(controls) + '</div>') if len(players) > 1 else ""
    heading = "会议回放" if switch else "会议录像" if players[0].startswith("<video") else "会议录音"
    return (f'<div class="media"><div class="bar"><h2>{heading}</h2>{switch}</div>'
            f'{"".join(players)}<p id="media-msg" role="status" hidden></p></div>')


def transcript(turns, player, review=None, *, drawer=False):
    speakers = list(dict.fromkeys(t.speaker for t in turns))
    choices = "".join(f'<option>{h(speaker)}</option>' for speaker in speakers)
    search = (f'<div class="filters interactive"><label>{icon("search")}<input aria-label="搜索逐字稿" type="search" '
              f'id="query" placeholder="搜索逐字稿" autocomplete="off"></label>'
              f'<select id="who" aria-label="按发言人筛选"><option value="">全部发言人</option>{choices}</select></div>') if turns else ""
    reviews = review.items if review else {}
    if any(item["uncertain"] for item in reviews.values()):
        hint = "点击时间回听，展开对照转写" if player else "展开对照转写，核对标黄原话"
        search += ('<div class="review-filter interactive"><label>'
                   '<input id="only-uncertain" type="checkbox">只看存疑</label>'
                   f'<span>{hint}</span></div>')
    rows = []
    for n, t in enumerate(turns, 1):
        if t.speaker == '我':
            color = "mine"
        elif t.speaker.startswith("发言人"):
            color = f'person{int(t.speaker[-2:].lstrip("人")) % 4}'
        else:
            color = "mixed"
        at = jump(turns, n, True) if player else f'<time>{t.clock}</time>'
        item = reviews.get(t.utterance)
        uncertain = item and item["uncertain"]
        tag = ' class="uncertain"' if uncertain else ''
        badge = '<span class="review-flag">存疑</span>' if uncertain else ''
        text = f'<mark>{h(t.text)}</mark>' if uncertain else h(t.text)
        first = n == 1 or turns[n-2].utterance != t.utterance
        detail = review_detail(item) if item and first else ''
        rows.append(f'<li id="turn-{n}" data-sec="{t.seconds}"{tag}><div>'
                    f'<b class="{color}">{h(t.speaker)}</b>{at}{badge}</div><p>{text}</p>{detail}</li>')
    empty = ('<p class="empty">没有匹配的发言。<button type="button" id="clear">清除筛选</button></p>'
             if turns else '<p class="empty">本场未识别出发言。</p>')
    close = ('<button id="close-source" class="interactive" aria-label="关闭原文与回放" type="button">'
             + icon("close") + '</button>') if drawer else ""
    if drawer:
        search += review_status(review, turns, player)
    excerpt = ('<div id="audio-excerpt" class="interactive" aria-live="polite" hidden>'
               '<b></b><p></p></div>') if drawer else ""
    heading = "本机逐字稿" if drawer else "逐字稿"
    return (f'<aside id="source" aria-label="回放与逐字稿">{close}{player}{excerpt}'
            f'<div class="bar"><h2>{heading} <small id="matches" aria-live="polite">{len(turns)} 段</small></h2>'
            f'<button id="return" type="button" hidden>{icon("back")}返回纪要</button></div>'
            f'{search}<div id="scroll" tabindex="0" aria-label="逐字稿内容"><ol id="turns">{"".join(rows)}</ol>'
            f'<div id="empty"{" hidden" if turns else ""}>{empty}</div></div></aside>')


def digest(text):
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode('utf-8')).digest()).decode('ascii')


def learning_status(result):
    # Shared reports show counts for this meeting, never vocabulary or history
    # collected from a different meeting.
    if not isinstance(result,dict):
        return ""
    msg = {"disabled":"已关闭自动学习","unavailable":"学习未完成，原词库保留",
           "no_evidence":"本场没有足够的双模型发言证据"}.get(result.get("status"))
    if not msg:
        if result.get("status")!="ok":
            return ""
        msg = f'新增启用 {int(result["activated"])} 个 · 候选 {int(result["pending"])} 个'
        if result.get("images"):
            msg += f' · 核对 {int(result["images"])} 张共享画面'
        if result.get("review"):
            msg += f' · 含 {int(result["review"])} 个有分歧的候选'
    return f'<div class="review-status"><strong>本机词库</strong><span>{h(msg)}</span></div>'


def render_recording(folder: Path) -> Path:
    """Publish playback without implying the meeting was transcribed or summarized."""
    folder = work_dir(folder)
    player = media(folder)
    alert = "".join(f"<p>{h(msg)}</p>" for name in CAPTURE_WARNINGS if (msg := read(folder, name)))
    if alert:
        alert = f'<div class="notice">{alert}</div>'
    title = "会议回放"
    body = f"""<header><div class="wrap">
<div class="brand"><div class="logo" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>会议录音笔</div>
</div></header>
<main class="wrap"><article id="source">
{metadata(folder, "", "recorded", {})}
<h1>{title}</h1>
{alert}
{player}
<p class="overview">需要逐字稿时，请运行“模型下载管理器.exe”安装语音转写模型，再从“全部记录”选择本场，点击“重新整理”。</p>
<p class="note">请保留本场的原始录音，重新整理时需要使用这些文件。</p>
</article></main>"""
    style = CSS + "\nmain.wrap{display:block;max-width:860px}#source video{max-height:58vh}"
    script = "'use strict';\ndocument.documentElement.classList.add('js');\n" + PLAYER_SCRIPT
    return _write_page(folder, None, title, body, style, script, player, {})


def render(folder: Path, data: dict | None, mode: str, *, learning=None, output_dir=None) -> Path:
    """Write a self-contained report. Local audio/video use fixed, relative filenames."""
    folder = work_dir(folder)
    output = folder if output_dir is None else Path(output_dir)
    raw = read(folder, 'transcript.md')
    turns, notes = parse_transcript(raw)
    review = load_review(folder, turns)
    player = media(folder)
    if not data or mode not in ONLINE_MODES:
        data = {}
        mode = "local" if mode == "local" else "extract"
    audio_mode = read(folder, "audio-mode.txt")
    # A room recording needs its own matching screen selection. Old screen
    # files or a previous frames directory alone never enable pictures.
    has_visuals = (isinstance(data.get("visuals"), list) and (mode != "audio" or audio_mode)
                   and video_allowed(folder, audio_mode, legacy=mode != "audio"))
    pictures = load_pictures(folder, data["visuals"]) if has_visuals else {}
    evidence = turns
    if mode == "audio":
        import audio_report
        import audio_style
        evidence = [AudioCue(row["clock"], row["speaker"], row["text"], playable=bool(player))
                    for row in data["audio_evidence"]]
        blocks = audio_report.blocks(data, evidence, pictures, bool(player))
    else:
        blocks = structured(data, evidence, pictures) if data else fallback(folder, turns)
    warnings = [read(output if mode in AGENT_NAMES and file in ("summary-warning.txt", "visual-warning.txt")
                     else folder, file) for file in WARNINGS
                if mode != "audio" or file not in ("summary-warning.txt", "visual-warning.txt")]
    if has_visuals and mode == "audio":
        # During a transactional publish this warning is in the staged edition.
        warnings.append(read(output, "visual-warning.txt"))
    if pictures and mode != "audio":
        blocks.append(gallery(pictures, turns, player))
    if has_visuals and len(pictures) < len(data["visuals"]):
        warnings.append("部分关键画面缺失或无法读取，请对照会议录像核实。")
    warnings += [n for n in notes if re.search(r'录音中断|没有已保存|未识别出(?:现场)?发言|几乎没有音频信号|未能载入|尚未完成|未收到新录音', n)]
    notes = [n for n in notes if n not in warnings]
    title = h(data.get('title')) or ("会议发言摘录" if mode == "extract" else "会议纪要")
    overview = h(data.get('overview'))
    if not blocks and not overview:
        overview = "请查看逐字稿核对发言。" if turns else "本场没有可整理的发言。"
    elif mode == 'extract':
        overview = "以下为关键词匹配的原话摘录。请对照逐字稿核实决定、负责人和期限。"
    if mode == "audio":
        warnings = audio_report.notices(warnings)
    alert = ''.join(f'<p>{h(msg)}</p>' for msg in dict.fromkeys(warnings) if msg)
    if alert:
        alert = f'<div class="notice">{alert}</div>'
    navigation = ''.join(f'<a href="#{key}">{h(name)}{icon("down")}</a>' for key, name, _ in blocks) if len(blocks)>1 else ''
    if player or turns:
        navigation += f'<a class="jump-source" href="#source">{"回放与逐字稿" if player else "逐字稿"}{icon("down")}</a>'
    nav = f'<nav aria-label="文档目录">{navigation}</nav>' if navigation else ''
    cautions = ''.join(f'<p>{h(note)}</p>' for note in notes)
    if cautions:
        cautions = '<details><summary>转写说明</summary>' + cautions + '</details>'
    model = read(output, 'summary-model.txt') if mode in ONLINE_MODES else ""
    model_info = f'<p>整理模型　{h(model)}</p>' if model else ''
    if review and review.model:
        model_info += f'<p>本机校对模型　{h(review.model)}</p>'
    style = CSS + (REVIEW_CSS if review else "") + (GALLERY_CSS if pictures else "")
    script = SCRIPT + (VIEWER_JS if pictures else "")
    if mode == "audio":
        style += audio_style.CSS
        script += audio_style.SCRIPT
    basis = "自动转写和所选画面" if pictures else "自动转写"
    meta = metadata(folder, raw, mode, pictures)
    sources = transcript(turns, player, review, drawer=mode == "audio")
    if mode == "audio":
        basis = ("本场录音和所选录屏画面在线整理。图旁时间指向录像，原音时间指向发言片段"
                 if pictures else "本场录音在线整理，时间指向原音片段")
        basis += "。本机逐字稿和校对结果保留供对照，覆盖范围可能不同"
    note = f'本纪要基于{basis}。人名、数字、分工和期限请对照原始记录核实。{model_info}{cautions}'
    if mode == "audio":
        body = audio_report.page(data, blocks, meta, overview, alert, note, sources)
        if pictures:
            body += lightbox()
    else:
        body = f"""<header><div class="wrap">
<div class="brand"><div class="logo" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>会议录音笔<span>会议纪要</span></div>
<div class="tools interactive"><label><input type="checkbox" id="all-text">打印含逐字稿</label>
<button id="print" class="print" type="button">{icon('print')}打印 / PDF</button></div>
</div></header>
<main class="wrap">
<article>
{meta}
<h1>{title}</h1>
{f'<p class="overview">{overview}</p>' if overview else ''}
{review_status(review, turns, player)}{learning_status(learning)}
{alert}
{nav}
{''.join(section for _, _, section in blocks)}
<div class="note">{note}</div>
</article>
{sources}
</main>
{lightbox() if pictures else ''}"""
    return _write_page(folder, output_dir, title, body, style, script, player, pictures)


def _write_page(folder, output_dir, title, body, style, script, player, pictures):
    output = folder if output_dir is None else Path(output_dir)
    if player:
        script += "\n" + Path(__file__).with_name("playback_seek.js").read_text(encoding="utf-8-sig")
    policy = (f"default-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'; "
              f"script-src '{digest(script)}'; style-src '{digest(style)}'; media-src 'self' file:; connect-src 'none'")
    if pictures:
        policy += "; img-src data:"
    html = f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 会议录音笔</title>
<style>{style}</style></head>
<body>
{body}
<script>{script}</script></body></html>"""
    # Explicit staging directories must remain private until the entire
    # edition is ready. In-place reports go next to their playable media.
    path = file_at(folder, "会议纪要.html") if output_dir is None else output / "会议纪要.html"
    if pictures:
        _write_illustrated(path, folder, html, pictures)
    else:
        write(path, html, temp_dir=output)
    return path


CSS = """
:root{color-scheme:light;--ink:#152c31;--sub:#546a70;--teal:#00715e;--accent:#007b68;--rule:#dee7e6;--wash:#e8f5f1;--page:#f3f6f6}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);font:15px/1.78 "Segoe UI","Microsoft YaHei UI","PingFang SC","Noto Sans SC",sans-serif;background:var(--page);overflow-wrap:anywhere}
input,select,button{font:inherit;color:inherit}
button{cursor:pointer;border:none;background:none;padding:0}
a{text-decoration:none;color:var(--teal)}
a:hover,button:hover{text-decoration:underline;text-underline-offset:.26em}
:focus-visible{outline:3px solid #37a78d;outline-offset:2px}
:target{scroll-margin:20px}
[hidden],html:not(.js) .interactive{display:none!important}
p,h1,h2,h3,ol{padding:0;margin:0}
ol{list-style:none}
.ico{width:1.18em;height:1.18em;vertical-align:-.2em;flex:none}
.wrap{width:min(1260px,calc(100% - 80px));margin:auto}
header{background:#fff;border-bottom:1px solid var(--rule)}
header .wrap,.brand,.tools,.bar,.logo,.print,h2,.meta,.meta span,.filters,.cue,.refs,.filters label,summary,nav{display:flex;align-items:center}
header .wrap,.bar{justify-content:space-between}
header .wrap{min-height:70px;gap:16px}
.logo{background:var(--accent);width:32px;height:32px;border-radius:10px;gap:2px;justify-content:center;margin-right:10px}
.logo i{background:white;width:2.6px;height:6px;border-radius:2px}
.logo i:nth-child(2){height:15px}
.logo i:nth-child(3){height:21px}
.logo i:nth-child(4){height:12px;background:#8ef0cd}
.brand{font-size:17px;letter-spacing:.015em;font-weight:650;white-space:nowrap}
.brand span{font-size:15px;font-weight:400;color:var(--sub);border-left:1px solid var(--rule);padding-left:18px;margin-left:18px;line-height:1.15}
.tools{gap:17px;font-size:13px;color:var(--sub)}
.tools label{display:flex;align-items:center;gap:5px;cursor:pointer}
input[type=checkbox]{width:15px;height:15px;margin:0;accent-color:var(--accent)}
.print{gap:7px;border:1px solid #cbd9d6;border-radius:8px;color:var(--ink);padding:5px 13px;font-weight:600}
.print:hover{background:var(--page);text-decoration:none}
main.wrap{display:grid;grid-template-columns:minmax(0,1fr) clamp(340px,31vw,404px);gap:24px;align-items:start;margin-block:28px 44px}
article,aside{background:white;border:1px solid var(--rule);border-radius:16px;box-shadow:0 3px 12px #15363204;min-width:0}
article{padding:clamp(26px,3.1vw,48px)}
.meta{gap:9px 18px;font-size:13px;color:var(--sub);line-height:1.5;flex-wrap:wrap;font-variant-numeric:tabular-nums}
.meta span{gap:6px}
.mode{border-radius:5px;padding:4px 9px;background:var(--wash);color:var(--teal);font-weight:600}
.mode.offline{background:#f2f1eb;color:#75561c}
h1{font-size:clamp(28px,2.55vw,38px);letter-spacing:-.02em;line-height:1.36;margin-top:18px;font-weight:720;text-wrap:pretty}
.overview{font-size:16px;line-height:1.95;color:#314b50;margin-top:14px;white-space:pre-line}
.notice{background:#fff7e7;border-left:3px solid #d28b26;color:#774915;padding:10px 14px;font-size:14px;border-radius:3px;margin-top:18px}
.notice p+p{margin-top:5px}
nav{gap:8px 24px;flex-wrap:wrap;margin-top:24px;font-size:14px;font-weight:600}
nav a{display:flex;align-items:center;gap:4px}
nav .ico{width:14px}
section{border-top:1px solid var(--rule);margin-top:26px;padding-top:25px}
h2{font-size:20px;line-height:1.45;gap:9px;font-weight:680}
h2 .ico{color:var(--accent);width:21px;height:21px}
h2 small,.muted{color:var(--sub);font-size:13px;font-weight:400}
h3{font-size:16px;margin-bottom:4px}
section ol li{display:grid;grid-template-columns:26px minmax(0,1fr);gap:10px;margin-top:18px}
.num{font-size:14px;font-weight:650;color:var(--accent);font-variant-numeric:tabular-nums;margin-top:1px}
#topics p{color:#3c5359}
.refs{margin-top:7px;gap:4px 6px;flex-wrap:wrap}
.cue,time{font:500 12px/1.55 "Segoe UI","Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums;white-space:nowrap}
.cue{width:max-content;gap:4px;color:var(--teal);padding:2px 7px;border-radius:5px;background:#eff7f5}
.cue .ico{width:11px;height:11px;fill:currentColor}
.cue:hover,.cue:focus-visible{color:white;background:var(--teal);text-decoration:none}
.no-ref{font-size:12px}
table{width:100%;border-spacing:0;text-align:left;font-size:14px;margin-top:17px;border-collapse:collapse}
td,th{padding:12px 9px;vertical-align:top}
th{padding-block:7px;background:#f3f7f6;color:var(--sub);font-weight:500;font-size:13px;white-space:nowrap}
td{border-bottom:1px solid var(--rule)}
tr:last-child td{padding-bottom:0;border-bottom:0}
th:nth-child(1){width:47%}th:nth-child(2){width:16%}th:nth-child(3){width:20%}
td:first-child{font-weight:550}
td .refs{margin:0;flex-direction:column;align-items:start}
.fallback p{margin-top:12px}
.quote{display:flex;gap:12px;align-items:baseline}
.quote>a,.quote>time{flex:none}
.note{border-top:1px solid var(--rule);margin-top:28px;padding-top:18px;color:var(--sub);font-size:13px}
details{margin-top:10px}
summary{display:list-item;cursor:pointer;font-weight:600;color:var(--teal)}
details p{margin-top:6px}
aside{position:sticky;top:18px;display:flex;flex-direction:column;max-height:calc(100vh - 36px);overflow:hidden;padding:0 19px}
.bar{flex-shrink:0;gap:10px;padding:17px 0 12px}
.bar h2{font-size:17px}
.bar small{padding-top:2px}
.media{border-bottom:1px solid var(--rule);padding-bottom:18px;flex:none}
video,audio{display:block;width:100%;border-radius:10px}
video{background:#142127;aspect-ratio:16/9;max-height:32vh}
audio{height:42px}
.switch{display:flex;border-radius:8px;background:#edf2f1;padding:3px;font-size:13px}
.switch button{padding:2px 11px;color:var(--sub);border-radius:6px}
.switch button[aria-pressed=true]{background:white;color:var(--teal);box-shadow:0 1px 3px #102d2820;font-weight:600}
#media-msg{font-size:13px;color:#815319;margin-top:7px}
.filters{gap:8px;font-size:13px;margin-bottom:13px;flex:none}
.filters label,.filters select{border:1px solid #d1dfdc;border-radius:7px;padding:0 9px;height:35px;background:white;min-width:0}
.filters label{flex:1;gap:7px;color:var(--sub)}
.filters input{border:0;background:none;padding:0;width:100%;min-width:0;color:var(--ink);outline:none}
.filters label:focus-within{border-color:var(--teal)}
.filters select{max-width:47%}
#scroll{padding:0 10px 10px 19px;margin:0 -19px;border-top:1px solid var(--rule);overflow-y:auto;scrollbar-gutter:stable;scrollbar-width:thin;scrollbar-color:#c4d4d1 transparent;min-height:96px}
#scroll:focus-visible{outline-offset:-3px}
#turns li{border-bottom:1px solid #edf1f0;padding:14px 9px;margin-left:-9px}
#turns li:last-child{border:0}
#turns li>div{display:flex;align-items:center;gap:10px;margin-bottom:5px}
#turns b{font-size:13px;font-weight:650;color:var(--teal)}
#turns b.mine{color:#505eb4}#turns b.person2{color:#965320}#turns b.person3{color:#825285}#turns b.person0{color:#286286}#turns b.mixed{color:#52666c}
#turns p{font-size:14px;line-height:1.78;color:#2b4449}
#turns .cue,#turns time{color:#52696d;background:none;padding:0}
#turns .cue:hover{color:var(--accent);text-decoration:underline}
#turns .active,#turns li:target{background:var(--wash);box-shadow:inset 3px 0 var(--accent)}
#turns .active p{color:#143f35}
.empty{padding:25px 0;text-align:center;color:var(--sub);font-size:14px}
.empty button,#return{color:var(--teal);font-size:13px}
@media(min-width:901px){#return{display:none}}
@media(max-width:1120px){
 .wrap{width:calc(100% - 40px)}main.wrap{gap:16px}
 article{padding:24px}td,th{padding-inline:6px}
}
@media(max-width:900px){
 .wrap{width:min(760px,calc(100% - 28px))}
 main.wrap{grid-template-columns:1fr;margin-top:16px}
 aside{position:static;max-height:90vh}
 #source{scroll-margin-top:8px}video{max-height:34vh}
}
@media(max-width:630px){
 .brand{font-size:15px}.brand span,.tools label{display:none}.logo{width:29px;height:29px}
 header .wrap{min-height:58px}
 .print{font-size:12px;padding:4px 9px}
 .meta{font-size:12px;gap:9px 13px}.mode{order:1}
 article{padding:22px 17px}aside{padding-inline:16px}#scroll{margin-inline:-16px;padding-left:16px}
 h1{font-size:25px}h2{font-size:18px}.overview{font-size:15px}
 nav{gap:6px 14px;font-size:13px}
 section ol li{grid-template-columns:21px minmax(0,1fr);gap:7px}
 table,tbody,tr{display:block}thead{display:none}tr+tr{border-top:1px solid var(--rule);padding-top:13px;margin-top:15px}
 td{border:none;display:inline-block;padding:1px 14px 1px 0}
 td:first-child,td:last-child{display:block;padding:0}
 td .refs{margin-top:4px;flex-direction:row}
 td[data-label]:before{content:attr(data-label);font-size:12px;color:var(--sub);margin-right:6px}
 .quote{display:block}.quote>a,.quote>time{display:block;margin-bottom:4px}
}
@media(max-height:540px){aside{position:static;max-height:none}#scroll{max-height:60vh}}
@page{margin:15mm}
@media print{
 body{font-size:10.5pt;background:white}
 .wrap{width:100%}main.wrap{display:block;margin:10px 0}header .wrap{min-height:42px}
 nav,.tools,.media,.filters,#return,#empty,.cue .ico,.jump-source,aside{display:none!important}
 article,aside{border:0;padding:0;box-shadow:none;overflow:visible;max-height:none!important}
 h1{font-size:21pt}h2{font-size:14pt}h3,.overview{font-size:11pt}
 section{margin-top:15px;padding-top:14px}
 h1,h2,h3,thead{break-after:avoid}
 section li, #turns li,tr,.quote{break-inside:avoid}
 a.cue{padding:0;color:#385958;font-size:9pt}
 .full-print aside{display:block!important;position:static;break-before:page}
 .full-print #scroll{max-height:none;padding:0;margin:0;overflow:visible}
 .full-print #turns li[hidden]{display:block!important}
 .full-print #turns li{margin:0;background:white;box-shadow:none}
}
"""

REVIEW_CSS = """
.review-status,.review-filter,.review-filter label{display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px}
.review-status{margin-top:16px;font-size:13px;color:var(--sub);font-variant-numeric:tabular-nums}
.review-status strong{color:var(--ink);font-weight:600}
.review-jump,.review-flag{color:#774907;background:#fff1bb;border-radius:5px;font-weight:600}
.review-jump{padding:2px 8px}
.review-filter{justify-content:space-between;flex:none;margin:-2px 0 10px;font-size:12px;color:var(--sub)}
.review-filter label{gap:5px;cursor:pointer;font-size:13px;color:#774907;font-weight:600}
.review-flag{padding:0 6px;font-size:12px;margin-left:auto}
#turns mark{color:#493712;background:#fff1ad;padding:2px 0;box-decoration-break:clone}
.review-detail{font-size:13px;color:var(--sub);margin-top:6px}
.review-detail summary{width:fit-content;font-weight:500}
.review-detail dl{margin:6px 0;padding:9px 11px;border:1px solid var(--rule);border-radius:8px;background:white}
.review-detail dt{font-size:12px;font-weight:600}
.review-detail dd{margin:0;color:var(--ink);white-space:pre-wrap}
.review-detail dd+dt{margin-top:6px;padding-top:6px;border-top:1px solid var(--rule)}
.review-detail small{font-size:12px}
@media print{
 .review-filter,.review-detail,.review-jump span{display:none!important}
 .review-jump,.review-flag{padding:0;background:none}
 #turns mark{background:transparent;color:inherit;text-decoration:underline dotted}
}
"""

TRANSCRIPT_SCRIPT = """
'use strict';
document.documentElement.classList.add('js');
const id = key => document.getElementById(key);
const rows = Array.from(id('turns').children);
const query = id('query'), who = id('who'), view = id('scroll'), source = id('source');
const doubts = id('only-uncertain');
const refs = rows.map(row => ({sec: Number(row.dataset.sec), speaker: row.querySelector('b').textContent,
    text: (row.firstElementChild.textContent + row.querySelector('p').textContent).toLowerCase()}));
let previous = null, active = -1, manualUntil = 0, audioEvidence = false;
function filter() {
    const term = query.value.trim().toLowerCase();
    let count = 0;
    rows.forEach((row, i) => {
        const item = refs[i];
        row.hidden = !!((doubts && doubts.checked && !row.classList.contains('uncertain')) ||
            (who.value && item.speaker !== who.value) || (term && !item.text.includes(term)));
        if (!row.hidden) count++;
    });
    id('matches').textContent = count + ' 段';
    id('empty').hidden = !!count;
    view.scrollTop = 0;
}
function clearFilter() {
    query.value = ''; who.value = '';
    if (doubts) doubts.checked = false;
    filter();
}
if (query) {
    query.addEventListener('input', filter);
    who.addEventListener('change', filter);
    if (doubts) doubts.addEventListener('change', filter);
    id('clear').addEventListener('click', clearFilter);
}
for (const kind of ['wheel', 'touchstart', 'keydown']) {
    view.addEventListener(kind, () => { manualUntil = Date.now()+12000; }, {passive:true});
}
function select(i, force) {
    if (active === i && !force) return;
    if (active >= 0) rows[active].classList.remove('active');
    active = i;
    if (i < 0) return;
    const row = rows[i];
    row.classList.add('active');
    if (row.hidden || (!force && manualUntil > Date.now())) return;
    const bounds = row.getBoundingClientRect(), box = view.getBoundingClientRect();
    if (force || bounds.top < box.top || bounds.bottom > box.bottom)
        view.scrollTop += bounds.top - box.top - 8;
}
function sync(player) {
    if (audioEvidence || player.hidden || !rows.length) return;
    const t = Math.floor(player.currentTime);
    if (active >= 0 && refs[active].sec === t) return;
    let lo = 0, hi = refs.length;
    while (lo < hi) {
        const m = (lo + hi) >> 1;
        if (refs[m].sec <= t) lo = m + 1;
        else hi = m;
    }
    select(lo-1, false);
}
"""

PLAYER_SCRIPT = """
const players = Array.from(document.querySelectorAll('audio,video'));
let player = players[0];
const switches = Array.from(document.querySelectorAll('[data-media]'));
function message(text) {
    const box = document.getElementById('media-msg');
    if (box) { box.textContent = text; box.hidden = !text; }
}
function switchTo(next) {
    for (const b of switches) b.setAttribute('aria-pressed',String(idPlayer(b)===next));
    for (const p of players) { if (p !== next) p.pause(); p.hidden = p !== next; }
    player = next;
    message('');
}
function idPlayer(b) { return players.find(p => p.localName === b.dataset.media); }
function onError(p) {
    if (p !== player) return;
    const alternative = players.find(item => item !== p && !item.error);
    if (alternative) {
        const t = p.currentTime;
        switchTo(alternative);
        alternative.currentTime = t;
        message('当前文件无法播放，已切换回放来源。');
    } else message('无法播放，请确认录音和录像文件与此文档位于同一目录。');
}
function playAt(sec, play) {
    if (!player) return;
    if (player.error) onError(player);
    if (player.error) return;
    const p = player;
    p.currentTime = sec;
    if (play) p.play().catch(err => {
        if (p === player && err.name !== 'AbortError') {
            if (p.error) onError(p);
            else message('已定位到原话，请按播放器上的播放按钮。');
        }
    });
}
for (const p of players) {
    p.addEventListener('error', () => onError(p));
    p.addEventListener('playing', () => { if (p===player) message(''); });
}
if (player && player.error) onError(player);
for (const b of switches) b.addEventListener('click', () => {
    const next = idPlayer(b);
    if (player === next) return;
    const t = player.currentTime, play = !player.paused;
    switchTo(next); playAt(t, play);
});
"""

SCRIPT = TRANSCRIPT_SCRIPT + PLAYER_SCRIPT + """
for (const p of players) p.addEventListener('timeupdate', () => sync(p));
document.addEventListener('click', e => {
    const nav = e.target.closest('.jump-source');
    if (nav) {
        previous = nav;
        id('return').hidden = false;
        return;
    }
    const control = e.target.closest('[data-turn],[data-audio-time]');
    if (!control) return;
    e.preventDefault();
    const i = Number(control.dataset.turn)-1;
    audioEvidence = control.hasAttribute('data-audio-time');
    if (!audioEvidence && !rows[i]) return;
    if (!audioEvidence && rows[i].hidden) clearFilter();
    if (!source.contains(control)) {
        previous = control;
        id('return').hidden = false;
        const box = source.getBoundingClientRect();
        if (box.top < 0 || box.top > innerHeight * .4 || matchMedia('(max-width:900px)').matches)
            source.scrollIntoView({block:'start'});
    }
    manualUntil = 0;
    if (audioEvidence) {
        const audio = players.find(p => p.localName === 'audio' && !p.error);
        if (audio && audio !== player) switchTo(audio);
        select(-1, false);
        playAt(Number(control.dataset.audioTime), true);
        return;
    }
    select(i, true);
    playAt(refs[i].sec, true);
});
id('return').addEventListener('click', () => {
    if (previous) { previous.focus({preventScroll:true}); previous.scrollIntoView({block:'center'}); }
});
id('all-text').addEventListener('change', ev => {
    document.body.classList.toggle('full-print', ev.target.checked);
});
let savedCount;
window.addEventListener('beforeprint', () => {
    savedCount = id('matches').textContent;
    id('matches').textContent = rows.length + ' 段';
});
window.addEventListener('afterprint', () => { if (savedCount) id('matches').textContent = savedCount; });
id('print').addEventListener('click', () => window.print());
"""

GALLERY_CSS = """
.mode.visual-mode,.cue.figure-link{color:#435887;background:#edf1fc}
.cue.figure-link .ico{fill:none;width:14px;height:14px}
.cue.figure-link:hover,.cue.figure-link:focus-visible{color:#fff;background:#435887}
figure{margin:22px 0 0;break-inside:avoid}
figure+figure{border-top:1px solid var(--rule);padding-top:22px;margin-top:24px}
figure:target .shot{outline:2px solid var(--accent);outline-offset:2px}
.figure-title{display:flex;align-items:baseline;gap:10px;margin-bottom:11px}
.figure-title>span{color:#435887;font-size:14px;white-space:nowrap;font-weight:650}
.figure-title h3{font-size:17px;margin:0 auto 0 0}
.figure-title>.cue{flex:none}
.shot{display:block;position:relative;cursor:zoom-in;width:100%;border:1px solid var(--rule);border-radius:10px;overflow:hidden;background:var(--page)}
.shot img{display:block;width:100%;max-height:66vh;object-fit:contain}
.shot span{display:flex;align-items:center;gap:5px;position:absolute;bottom:9px;right:9px;color:#fff;padding:4px 9px;border-radius:6px;background:#112c35cb;font-size:13px}
.shot:hover span,.shot:focus-visible span{background:var(--teal)}
figure p{margin-top:11px;white-space:pre-line}
figure strong{color:var(--sub);font-weight:600;font-size:13px;margin-right:12px}
figure .refs{margin-top:12px}
body:has(#viewer[open]){overflow:hidden}
#viewer{background:#101c22;color:#fff;border:none;border-radius:14px;width:96vw;height:94vh;height:94dvh;padding:0;max-width:98vw;max-height:98dvh;overflow:hidden}
#viewer[open]{display:flex;flex-direction:column}
#viewer::backdrop{background:#08171ccd}
.viewer-bar,.zoom-controls{display:flex;align-items:center;gap:8px}
.viewer-bar{background:#1b2c34;padding:9px 15px;justify-content:space-between}
.viewer-bar h2{font-size:16px;font-weight:550;min-width:0;text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
.zoom-controls{flex:none;margin-left:auto}
.zoom-controls button{border-radius:7px;background:#ffffff13;min-width:38px;min-height:38px;padding:4px 10px;font-size:14px}
.zoom-controls button:hover,.zoom-controls button:focus-visible{background:#ffffff30;text-decoration:none}
#ratio{font-size:13px;min-width:46px;text-align:center;font-variant-numeric:tabular-nums}
#close{margin-left:8px}
#canvas{display:flex;overflow:auto;flex:1;min-height:0;overscroll-behavior:contain}
#canvas:focus-visible{outline-offset:-3px}
#canvas img{margin:auto;flex:none;cursor:zoom-in}
@media(max-width:720px){
 .viewer-bar{flex-wrap:wrap;padding:9px}.viewer-bar h2{width:100%;font-size:14px}
 .zoom-controls{width:100%;justify-content:space-between;gap:4px}
 .zoom-controls button{padding:2px 6px;min-height:42px;font-size:13px}#close{margin:0}
 .figure-title{gap:7px}.figure-title h3{font-size:15px}
}
@media print{
 #viewer,#viewer::backdrop,.shot span{display:none!important}
 .shot img{height:auto;max-height:126mm;object-fit:contain}
 figure{margin-top:13px}figure+figure{margin-top:18px;padding-top:15px}
 .shot{outline:none!important}
}
"""

VIEWER_JS = """
const viewer = id('viewer'), canvas = id('canvas'), ratio = id('ratio');
let picture = null, factor = 1, fitted = false, opener = null;
function zoom(value, location) {
    if (!picture || !picture.naturalWidth) return;
    const w = picture.naturalWidth, h = picture.naturalHeight;
    fitted = value === 'fit';
    const next = fitted ? Math.min(1, canvas.clientWidth / w, canvas.clientHeight / h)
                        : Math.min(5, Math.max(.05, value));
    const rect = picture.getBoundingClientRect(), box = canvas.getBoundingClientRect();
    const x = location ? location.clientX : box.left + canvas.clientWidth / 2;
    const y = location ? location.clientY : box.top + canvas.clientHeight / 2;
    const rx = fitted || !rect.width ? .5 : (x - rect.left) / rect.width;
    const ry = fitted || !rect.height ? .5 : (y - rect.top) / rect.height;
    picture.width = Math.max(1, Math.floor(w*next));
    picture.height = Math.max(1, Math.floor(h*next));
    factor = next;
    ratio.textContent = Math.round(factor*100) + '%';
    canvas.scrollLeft = rx*picture.width - canvas.clientWidth/2;
    canvas.scrollTop = ry*picture.height - canvas.clientHeight/2;
}
for (const button of document.querySelectorAll('.shot')) button.addEventListener('click', () => {
    opener = button;
    const shot = button.querySelector('img');
    id('viewer-label').textContent = shot.alt;
    picture = shot.cloneNode(false);
    canvas.replaceChildren(picture);
    viewer.showModal();
    if (picture.complete) zoom('fit');
    else picture.addEventListener('load', () => zoom('fit'), {once:true});
});
id('more').addEventListener('click', () => zoom(factor*1.5));
id('less').addEventListener('click', () => zoom(factor/1.5));
id('actual').addEventListener('click', () => zoom(1));
id('fit').addEventListener('click', () => zoom('fit'));
canvas.addEventListener('click', e => {
    if (picture && e.target === picture) zoom(factor >= 2 ? 'fit' : Math.max(1,factor*2), e);
});
viewer.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === '+' || e.key === '=') zoom(factor*1.5);
    if (e.key === '-') zoom(factor/1.5);
    if (e.key === '0') zoom('fit');
});
window.addEventListener('resize', () => { if (viewer.open && fitted) zoom('fit'); });
id('close').addEventListener('click', () => viewer.close());
viewer.addEventListener('close', () => {
    canvas.replaceChildren();
    picture = null;
    if (opener) opener.focus({preventScroll:true});
});
for (const link of document.querySelectorAll('[data-frame-time]')) link.addEventListener('click', e => {
    e.preventDefault();
    previous = link;
    id('return').hidden = false;
    const video = players.find(p => p.localName === 'video' && !p.error);
    if (video && video !== player) switchTo(video);
    const box = source.getBoundingClientRect();
    if (box.top < 0 || box.top > innerHeight*.4 || matchMedia('(max-width:900px)').matches)
        source.scrollIntoView({block:'start'});
    manualUntil = 0;
    playAt(Number(link.dataset.frameTime), true);
});
"""
