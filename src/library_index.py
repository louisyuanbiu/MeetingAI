"""Offline, portable index of published meeting reports. Never read recordings or transcripts."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime
from html import escape, unescape
from itertools import groupby
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from session_layout import APPLICATIONS, SESSION, DATA, public_dir, room_video, room_video_label, video_allowed, work_dir
from summary_agents import NAMES as AGENT_NAMES

INDEX = "会议纪要总览.html"
REPORT = "会议纪要.html"
SIGNATURE = "<!doctype html>\n<!-- MeetingAI:library-index:v1 -->"
TEMPLATE = Path(__file__).with_name("library_index.html")
SOURCES = {"room":"现场讨论", **APPLICATIONS, "device":"设备录音"}


def _local(path, directory=False):
    try:
        st = path.lstat()
    except OSError:
        return False
    return bool(not getattr(st,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1))


def _read(path, limit=256, prefix=False):
    try:
        if not _local(path) or (not prefix and path.stat().st_size > limit):
            return ""
        with path.open("rb") as stream:
            return stream.read(limit).decode("utf-8-sig", errors="ignore" if prefix else "strict").strip()
    except (OSError,UnicodeError):
        return ""


def _clean(text, limit):
    if not isinstance(text,str):
        return ""
    text = re.sub(r"[\ud800-\udfff]","\ufffd",text)
    text = " ".join(text.replace("\0","").split())
    return text if len(text)<=limit else text[:limit].rstrip()+"…"


def _entry(folder):
    if not SESSION.fullmatch(folder.name) or not _local(folder,True):
        return
    when = datetime.strptime(folder.name[:19],"%Y-%m-%d_%H-%M-%S")
    report = folder/REPORT
    if not _local(report) or not report.stat().st_size:
        return
    work = work_dir(folder)
    if (work.name==DATA or (work/"session.txt").exists()) and not _local(work/"STOP"):
        return
    source = _read(work/"summary-source.txt")
    excerpt = source=="extract" or _read(work/"state.txt")=="fallback"
    info = {}
    if not excerpt and source in ("","audio","codex",*AGENT_NAMES):
        try:
            raw = json.loads(_read(work/"summary.json",16*1024*1024) or "{}")
            if isinstance(raw,dict):
                info = raw
        except (ValueError, RecursionError):
            pass
    title = _clean(info.get("title"),180)
    if not title:
        # Some archived sessions contain only the stand-alone report. Read
        # just its title, never inline images, script text or meeting turns.
        head = _read(report,8192,prefix=True)
        match = re.search(r"<title(?:\s[^>]*)?>(.+?)</title\s*>",head,re.I|re.S)
        if match:
            title = _clean(unescape(match[1]),180).removesuffix(" · 会议录音笔")
    title = title or ("会议发言摘录" if excerpt else "会议纪要")
    audio_mode = _read(work/"audio-mode.txt")
    source_name = SOURCES.get(audio_mode, "")
    screen = room_video_label(room_video(work)) if audio_mode == "room" else ""
    allowed = video_allowed(work, audio_mode, legacy=True)
    if not allowed:
        info.pop("visuals", None)
    duration = _read(work/"duration.txt")
    if not re.fullmatch(r"\d{1,4}:[0-5]\d:[0-5]\d",duration):
        duration = ""
    seconds = sum(int(v)*k for v,k in zip(duration.split(":"),(3600,60,1))) if duration else 0
    counts = [(label,len(info[key])) for key,label in (("decisions","决定"),("actions","行动项"),
              ("questions","待确认"),("visuals","关键画面")) if isinstance(info.get(key),list) and info[key]]
    return dict(when=when, seq=int(folder.name[20:] or "1"), name=folder.name,
                title=title, summary=_clean(info.get("overview"),900), excerpt=excerpt, recorded=source=="recorded",
                source=source_name, agent=AGENT_NAMES.get(source,""), duration=duration, seconds=seconds, counts=counts,
                video=allowed and _local(folder/"会议录像.mp4"),
                screen=screen, audio=_local(folder/"会议录音.m4a"))


def _icon(name):
    return f'<svg class="icon" aria-hidden="true"><use href="#{name}"/></svg>'


def _row(row):
    name, when = row["name"], row["when"]
    duration = f'<span class="duration">{_icon("clock")}{row["duration"]}</span>' if row["duration"] else ""
    source = escape(row["source"])
    chip = f'<span class="origin">{source}</span>' if source else ""
    kind = "会议回放" if row["recorded"] else "发言摘录" if row["excerpt"] else "会议纪要"
    facts = "".join(f'<span>{label} <b>{number}</b></span>' for label,number in row["counts"])
    if row["video"]:
        label = f'{escape(row["screen"])}录屏' if row.get("screen") else "录像"
        facts += f'<span>{_icon("video")}{label}</span>'
    if row.get("agent"):
        facts += f'<span>{escape(row["agent"])} 整理</span>'
    if row["audio"]:
        facts += f'<span>{_icon("wave")}录音</span>'
    if row["excerpt"]:
        chip += '<span class="origin extract">摘录</span>'
    summary = escape(row["summary"])
    intro = (f'<p class="intro" id="p-{name}">{summary}</p>'
             f'<button class="expand" aria-expanded="false" aria-controls="p-{name}" hidden>展开摘要</button>'
             if summary else "")
    return f'''<article data-source="{source}" data-month="{when:%Y-%m}" data-date="{when:%Y-%m-%d}" data-seconds="{row["seconds"]}">
<div class="stamp"><time datetime="{when.isoformat()}" title="{when:%Y-%m-%d %H:%M:%S}">{when:%H:%M}</time>{duration}</div>
<div class="main"><h3><a href="./{name}/{REPORT}">{escape(row["title"])}<span class="go">查看{kind}{_icon("arrow")}</span></a>{chip}</h3>
{intro}<div class="facts">{facts}</div></div></article>'''


def _render(entries):
    sections = []
    for date, items in groupby(entries,lambda item:item["when"].date()):
        rows = list(items)
        day = "一二三四五六日"[date.weekday()]
        sections.append(f'''<section class="day"><h2><time datetime="{date}">{date.year} 年 {date.month} 月 {date.day} 日</time>
<span>周{day}</span><i></i><small>{len(rows)} 场</small></h2>
<div class="meetings">{"".join(map(_row,rows))}</div></section>''')
    months = sorted({r["when"].strftime("%Y-%m") for r in entries},reverse=True)
    sources = sorted({r["source"] for r in entries if r["source"]})
    fields = dict(count=len(entries),
                  dates=len(sections), updated=datetime.now().strftime("%Y-%m-%d %H:%M"),
                  months="".join(f'<option value="{m}">{m[:4]} 年 {int(m[5:])} 月</option>' for m in months),
                  sources="".join(f'<option>{escape(s)}</option>' for s in sources),
                  days="\n".join(sections))
    template = TEMPLATE.read_text(encoding="utf-8")
    return SIGNATURE+"\n"+re.sub(r"@@(\w+)@@",lambda m:str(fields[m[1]]),template)


@contextmanager
def _publishing():
    # Two meetings can finish together. Serialize scan + replace across
    # recorder workers, without a permanent lock file in the library.
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    token = create(None,False,r"Local\MeetingAI-Library-Index-1")
    if not token:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = wintypes.HANDLE(token)
    try:
        if kernel.WaitForSingleObject(handle,10000) not in (0,128):
            raise TimeoutError("会议总览正在更新")
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def build(library):
    library = Path(library).absolute()
    if not _local(library,True) or library.resolve(strict=True)!=library or library.drive.startswith("\\\\"):
        raise ValueError("无效的录音记录目录")
    target = library/INDEX
    with _publishing():
        entries = []
        for folder in library.iterdir():
            try:
                row = _entry(folder)
                if row:
                    entries.append(row)
            except (OSError, ValueError, RuntimeError):
                continue
        entries.sort(key=lambda r:(r["when"],r["seq"]),reverse=True)
        html = _render(entries)
        with tempfile.NamedTemporaryFile(dir=library,prefix=".index-",suffix=".tmp",delete=False) as tmp:
            stage = Path(tmp.name)
        try:
            stage.write_text(html,encoding="utf-8",newline="\n")
            for attempt in range(8):
                try:
                    if os.path.lexists(target):
                        if not _read(target,128,prefix=True).startswith(SIGNATURE):
                            raise FileExistsError("同名文件不是录音笔生成的总览，已保留")
                        stage.replace(target)
                    else:
                        stage.rename(target)
                    break
                except PermissionError:
                    if attempt==7:
                        raise
                    time.sleep(.08)
        finally:
            stage.unlink(missing_ok=True)
    return target


def refresh(folder, root):
    """Indexing never changes a meeting's publish or restore result."""
    try:
        outer = public_dir(folder)
        if outer.parent == root/"录音记录" and SESSION.fullmatch(outer.name):
            return build(outer.parent)
    except Exception:
        # Leave any previous valid index in place. The next publish retries.
        return None


if __name__=="__main__":
    print(build(Path(__file__).resolve().parents[1]/"录音记录"))
