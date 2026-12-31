"""One-time local upgrade of stopped recorder folders. Never contact a model."""
import ctypes
import hashlib
import msvcrt
import os
from pathlib import Path
import re
import stat
import sys

from session_layout import DATA, MARKER, VERSION, SESSION, PUBLIC, work_dir

ROOT = Path(__file__).resolve().parents[1]
# Do not sweep unrelated user notes or files into the hidden directory.
FILES = frozenset("""
asr-review.json asr.txt transcript.md transcript.raw.md draft.md 会议纪要.md
session.txt STOP state.txt worker.lock worker.log summary.json duration.txt
summary-mode.txt summary-model.txt summary-source.txt summary-warning.txt
audio-mode.txt audio-warning.txt video-mode.txt room-video.txt mic-mode.txt mic-warning.txt
media-warning.txt screen-warning.txt screen-offset.txt screen.mkv minutes.txt
warning.txt visual-count.txt visual-warning.txt relisten-status.txt
live-mode.txt live-notes.json live-owner.txt live-state.txt live-status.txt live-visual.txt
""".split())
DIRS = {"audio", "frames", "live-frames", "纪要备份", "校对历史"}


def _validate(path, directory):
    st = path.lstat()
    if (getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
        raise ValueError("目录含链接或异常项目，未整理")


def _inventory(item):
    result = {}
    def walk(path):
        if path.is_dir():
            _validate(path, True)
            for child in path.iterdir():
                walk(child)
        else:
            _validate(path, False)
            with path.open("rb") as src:
                result[path.relative_to(item)] = hashlib.file_digest(src, "sha256").digest()
    walk(item)
    return result


def _move(session, source, target):
    if (not source.resolve(strict=True).is_relative_to(session)
            or not target.parent.resolve(strict=True).is_relative_to(session)
            or os.path.lexists(target)):
        raise ValueError("文件位置冲突，已停止整理")
    # Same volume, Windows rename refuses to overwrite an existing file.
    source.rename(target)


def organize(folder, root=ROOT, *, apply=False):
    """Verify every recorder file before and after moving, undo a failed batch."""
    folder = Path(folder).absolute()
    if (folder.parent != root/"录音记录" or not SESSION.fullmatch(folder.name)
            or folder.resolve(strict=True) != folder):
        raise ValueError("不是本机录音库内的会议目录")
    _validate(folder.parent,True)
    _validate(folder,True)
    if work_dir(folder) != folder:
        return "已整理"
    if not all((folder/n).is_file() for n in ("session.txt","STOP","worker.lock","state.txt")):
        return "跳过未结束或不完整的场次"
    for name in ("session.txt","STOP","worker.lock","state.txt"):
        _validate(folder/name,False)
    if ((folder/"state.txt").read_text(encoding="utf-8-sig").strip() not in
            {"done","fallback","audio_failed","audio_waiting","agent_waiting","failed","minutes_failed","asr_failed"}
            or any(os.path.lexists(folder/n) for n in ("AUTO_AUDIO","AUTO_AGENT","LIVE_RESUME"))):
        return "跳过可能仍在处理的场次"
    data = folder/DATA
    lock = folder/"worker.lock"
    plan = []
    for source in sorted(folder.iterdir()):
        n = source.name
        if n in FILES or n in PUBLIC.values():
            _validate(source, False)
        elif n in DIRS or re.fullmatch(r"备份_\d{8}_\d{6}_\d{3}",n):
            _validate(source, True)
        else:
            continue
        dest = folder/PUBLIC[n] if n in PUBLIC else source if n in PUBLIC.values() else data/n
        if dest != source and os.path.lexists(dest):
            raise FileExistsError("已有同名文件，未移动任何项目")
        plan.append((source,dest))
    moves = []
    created = False
    marked = False
    try:
        with lock.open("r+b") as guard:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            # Windows byte-range locks deny reads from a second handle.
            inventory = {src:_inventory(src) for src,dst in plan if src != lock}
            inventory[lock] = {Path("."):hashlib.file_digest(guard, "sha256").digest()}
            total = sum(map(len, inventory.values()))
            if not apply:
                return f"待整理，{total} 个文件"
            data.mkdir()
            created = True
            attrs = data.lstat().st_file_attributes
            if not ctypes.windll.kernel32.SetFileAttributesW(str(data),attrs|stat.FILE_ATTRIBUTE_HIDDEN):
                raise ctypes.WinError()
            for src,dst in plan:
                if src != dst and src != lock:
                    _move(folder,src,dst)
                    moves.append((src,dst))
        _move(folder,lock,data/lock.name)
        moves.append((lock,data/lock.name))
        for src,dst in plan:
            if _inventory(dst) != inventory[src]:
                raise OSError("文件核对失败")
        with (data/MARKER).open("xb") as flag:
            marked = True
            flag.write(VERSION)
        if work_dir(folder)!=data:
            raise OSError("目录标记验证失败")
        return f"已整理，{total} 个原文件校验一致"
    except BaseException:
        # Never remove an original or overwrite a new file during rollback.
        for src,dst in reversed(moves):
            _move(folder,dst,src)
        if marked:
            (data/MARKER).unlink()
        if created:
            try:
                data.rmdir()   # succeeds only if empty
            except OSError:
                pass
        raise


if __name__ == "__main__":
    if sys.argv[1:] not in ([],["--apply"]):
        raise SystemExit("仅支持预览或 --apply")
    for folder in sorted((ROOT/"录音记录").iterdir()):
        if folder.is_dir() and SESSION.fullmatch(folder.name):
            print(folder.name,organize(folder,apply="--apply" in sys.argv))
