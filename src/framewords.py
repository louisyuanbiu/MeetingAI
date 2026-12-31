"""Read only caller-selected local meeting JPEGs. No OCR cache or sidecars."""
from __future__ import annotations

import ctypes
import json
import math
import os
from pathlib import Path
import stat
import struct
import subprocess


EXE = Path(__file__).resolve().parents[1] / "bin" / "FrameWords.exe"
MAX_JPEG = 5 * 1024 * 1024
BATCH = 8


def _checked(path, directory=False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError("unexpected frame location")
    return info


def _selected(folder, frames):
    root = Path(folder).absolute()
    if (".." in root.parts or len(root.drive) != 2 or
            ctypes.windll.kernel32.GetDriveTypeW(root.anchor) not in (2, 3, 6)):
        raise ValueError("expected local meeting directory")
    directory = root / "frames"
    for parent in (*reversed(directory.parents), directory):
        _checked(parent, directory=True)
    selected, seen = [], set()
    for frame in frames:
        idx, sec = frame["id"], frame["sec"]
        if (type(idx) is not int or idx < 1 or idx in seen or
                type(sec) not in (int, float) or not math.isfinite(sec) or sec < 0):
            raise ValueError("unexpected frame metadata")
        seen.add(idx)
        # Never resolve or open the supplied path. Only the generated filename
        # can be used, and the caller's selection must match it exactly.
        path = directory / f"frame-{idx:04d}.jpg"
        if Path(frame["path"]).absolute() != path:
            raise ValueError("unexpected frame selection")
        info = _checked(path)
        if info.st_nlink != 1 or not 16 <= info.st_size <= MAX_JPEG:
            raise ValueError("unexpected JPEG size or link")
        selected.append((idx, float(sec), path, info))
    return selected


def _input(batch):
    data = bytearray(struct.pack("<I", len(batch)))
    for _, _, path, before in batch:
        with path.open("rb") as stream:
            now = os.fstat(stream.fileno())
            if (not os.path.samestat(now, before) or now.st_nlink != 1 or
                    now.st_size != before.st_size or now.st_mtime_ns != before.st_mtime_ns):
                raise ValueError("frame changed")
            jpeg = stream.read(now.st_size + 1)
        if len(jpeg) != now.st_size or not jpeg.startswith(b"\xff\xd8\xff") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("invalid JPEG")
        data.extend(struct.pack("<I", len(jpeg)))
        data.extend(jpeg)
    return data


def read_frames(folder, frames):
    """Return [{id, sec, lines}] in selection order, or [] if OCR is unavailable."""
    if os.name != "nt" or not isinstance(frames, (list, tuple)) or not frames:
        return []
    try:
        selected = _selected(folder, frames)
        result = []
        failures = 0
        for start in range(0, len(selected), BATCH):
            batch = selected[start:start+BATCH]
            data = _input(batch)
            # Keep the limit per OCR process. A slow page in a long deck
            # cannot invalidate previously checked pages or shift their ids.
            try:
                child = subprocess.run([str(EXE)], cwd=EXE.parent, input=data, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, timeout=4 + len(batch)*3,
                                       creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            except subprocess.TimeoutExpired:
                child = None
            if child is None or child.returncode:
                failures += 1
                if failures >= 2 or (child is not None and child.returncode == 3):
                    break  # Repeated failures or no installed OCR engine.
                continue
            failures = 0
            pages = json.loads(child.stdout.decode("utf-8"))
            if not isinstance(pages, list) or len(pages) != len(batch):
                return []
            for (idx, sec, _, _), lines in zip(batch, pages):
                if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
                    return []
                result.append({"id": idx, "sec": sec, "lines": lines})
        return result
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError, subprocess.SubprocessError):
        return []
