"""Bounded read-only previews from this recorder's still-open Matroska file."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import threading

import keyframes as k
from relisten_audio import AudioError, MODES, _check_directories, _identity, _read
from session_layout import video_allowed


CLUSTER = bytes.fromhex("1f43b675")
FRAME_BYTES = k.PIXELS * 3 // 2
MAX_WINDOW = 120
MAX_VIDEO_BYTES = 112 * 1024 * 1024
# One seek hint per worker. Never cache pictures, video payloads or file handles.
_cursor = threading.local()


def _setting(folder, name):
    path = folder / name
    stamp = _identity(path.lstat())
    if stamp[3] > 96:
        raise ValueError("unexpected screen metadata")
    return _read(path, stamp, 0, stamp[3]).decode('utf-8-sig').strip()


def _scope(folder):
    if (folder / "STOP").exists() or (folder / "warning.txt").exists():
        return None
    if _setting(folder, "summary-mode.txt") != "combined":
        return None
    audio = _setting(folder, "audio-mode.txt")
    if audio not in MODES:
        return None
    video = _setting(folder, "video-mode.txt")
    if not video_allowed(folder, audio, video):
        return None
    if audio != "room" and not ((video == audio and audio != "device") or re.fullmatch(r"\\\\\.\\DISPLAY[0-9]+", video, re.I)):
        return None
    offset = float(_setting(folder, "screen-offset.txt"))
    if not 0 <= offset < 10:
        return None
    return audio, video, offset


def _cluster(data):
    # FFmpeg writes a finite EBML size, optional CRC-32, then Cluster Timestamp
    # in milliseconds. Truncated headers are normal at the current write head.
    if len(data) < 12 or not data.startswith(CLUSTER) or not data[4]:
        return None
    width = 9 - data[4].bit_length()
    size = int.from_bytes(data[4:4+width], "big") - (1 << (7 * width))
    pos = 4 + width
    if data[pos:pos+2] == b"\xbf\x84":
        pos += 6
    if data[pos:pos+1] != b"\xe7" or len(data) < pos+2:
        return None
    n = data[pos+1] - 128
    if not 1 <= n <= 8 or pos+2+n > min(4+width+size, len(data)):
        return None
    return int.from_bytes(data[pos+2:pos+2+n], "big") / 1000, 4+width+size


def _window(path, begin, end):
    """Skip payloads by cluster size. Reuse only a verified offset in the same file."""
    stamp = _identity(path.lstat())
    with path.open("rb", buffering=0) as video:
        if _identity(os.fstat(video.fileno()))[:2] != stamp[:2]:
            raise ValueError("recording changed")
        prefix = video.read(min(stamp[3], 16384))
        pos = prefix.find(CLUSTER)
        if pos < 1 or not prefix.startswith(b"\x1aE\xdf\xa3"):
            return None
        header = prefix[:pos]
        hint = getattr(_cursor, "hint", None)
        if hint is not None:
            identity, before, size, offset, stamp_header = hint
            if identity == stamp[:2] and before <= begin and size <= stamp[3] and offset >= pos:
                video.seek(offset)
                if _cluster(video.read(32)) == stamp_header:
                    pos = offset
        first = last = None
        # The current encoder cuts clusters every second and emits an IDR
        # every two seconds. Include a few clusters before the requested PTS.
        while pos + 12 <= stamp[3]:
            video.seek(pos)
            raw = _cluster(video.read(32))
            if raw is None:
                break
            seconds, size = raw
            if seconds >= end or pos+size > stamp[3]:
                break
            if seconds >= begin-6:
                if first is None:
                    first = pos
                last = pos+size
            pos += size
        if first is None or not 0 < last-first <= MAX_VIDEO_BYTES:
            return None
        video.seek(first)
        part = video.read(last-first)
        if len(part) != last-first:
            return None
        # A growing Matroska file has no seek index yet. Resume at this
        # window's first complete cluster next time, including IDR preroll.
        if len(part) >= 32:
            _cursor.hint = stamp[:2], begin, stamp[3], first, _cluster(part[:32])
    return header + part, stamp[:2]


def _decode(blob, filters, count, encoding):
    # The snapshot has the original codec config and original PTS. The input
    # protocol is pipe-only. No command ever captures a window or desktop.
    args = [str(k.FFMPEG), "-hide_banner", "-nostats", "-nostdin", "-copyts",
            "-threads", "3", "-filter_threads", "1", "-protocol_whitelist", "pipe",
            "-f", "matroska", "-i", "pipe:0", "-map", "0:v:0", "-an", "-sn", "-dn",
            "-vf", filters + ",showinfo=checksum=0", "-frames:v", str(count),
            "-fps_mode", "passthrough", "-threads:v", "1", *encoding, "pipe:1"]
    result = subprocess.run(args, input=blob, capture_output=True, timeout=12, creationflags=k.FLAGS)
    times = [int(m[1]) for line in result.stderr.splitlines() if (m := k.TIMESTAMP.match(line))]
    if result.returncode or not times:
        raise ValueError("no complete video frames")
    return times, result.stdout, result.stderr


def _candidates(blob, begin, end, previous, count, matched=None):
    filters = (f"select='gte(t,{begin:.6f})*lt(t,{end:.6f})*"
               "(isnan(prev_selected_t)+gte(t-prev_selected_t,0.69999))',"
               f"scale={k.WIDTH}:{k.HEIGHT}:flags=area,format=yuv420p,settb=1/1000000")
    times, content, _ = _decode(blob, filters, 180, ["-f", "rawvideo"])
    if len(content) != len(times)*FRAME_BYTES:
        return []
    samples = []
    for i, pts in enumerate(times):
        sample = k._sample(content[i*FRAME_BYTES:(i+1)*FRAME_BYTES])
        if sample is not None:
            sample.pts = pts
        samples.append(sample)
    # Reject isolated transitions, recorder controls and empty screens. Rank by
    # stability and text/line coverage. Keep unmodified signatures so the final
    # post-meeting pass can compare them with keyframes._same.
    motion = k._ignore_persistent_motion(samples)
    ranked = []
    i = 0
    while i < len(samples):
        j = i + 1
        first = samples[i]
        if first is not None and not first.recorder:
            while j < len(samples) and samples[j] is not None and k._same(first, samples[j], motion):
                j += 1
            if j-i >= 2 and times[j-1] - times[i] >= 650000:
                frame = samples[i + min((j-i)//2, 4)]
                if not frame.recorder:
                    # A slide is most likely to persist into the following batch.
                    prior = next((old for old in reversed(previous) if k._same(frame, old, motion)), None)
                    if prior is None:
                        ranked.append((min(j-i, 9) + frame.detail * 3, frame))
                    elif isinstance(matched, list) and all(old is not prior for old in matched):
                        matched.append(prior)
        i = j
    chosen = []
    for _, frame in sorted(ranked, key=lambda row: -row[0]):
        if not any(k._same(frame, old, motion) for old in chosen):
            chosen.append(frame)
            if len(chosen) >= count:
                break
    return sorted(chosen, key=lambda frame: frame.pts)


def _jpeg(blob, frames, offset):
    targets = "+".join(f"eq(pts,{frame.pts})" for frame in frames)
    filters = (f"settb=1/1000000,select='{targets}',blurdetect=radius=20,"
               "metadata=print:key=lavfi.blur,format=yuvj420p")
    times, content, log = _decode(blob, filters, len(frames), ["-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe"])
    sharp = re.findall(rb"lavfi\.blur=([^\s]+)", log)
    parts = content.split(b"\xff\xd9")
    if (times != [frame.pts for frame in frames] or len(parts) != len(times)+1
            or parts[-1] or len(sharp) != len(times)):
        return []
    result = []
    for frame, part, blur in zip(frames, parts, sharp):
        if (not part.startswith(b"\xff\xd8\xff") or len(part) > 5*1024*1024-2
                or not 0 < float(blur) <= 9):
            continue
        result.append(dict(sec=round(offset + frame.pts/1e6, 3),
                           jpeg=part+b"\xff\xd9", signature=frame))
    return result


def select(folder, start, end, previous, limit, matched=None):
    """Return new pages. Append prior signatures still on screen to matched in time order."""
    try:
        if not (type(limit) is int and limit > 0 and math.isfinite(start) and math.isfinite(end)
                and 0 <= start < end and end-start <= MAX_WINDOW):
            return []
        folder = Path(folder).absolute()
        if ".." in folder.parts or folder.drive.startswith("\\\\"):
            return []
        directory = _check_directories(folder)[:2]
        scope = _scope(folder)
        if scope is None:
            return []
        offset = scope[2]
        begin, finish = max(0, start-offset), end-offset
        if begin >= finish:
            return []
        path = folder/"screen.mkv"
        snapshot = _window(path, begin, finish)
        if snapshot is None:
            return []
        blob, identity = snapshot
        # Do not expose matches before verifying the source and scope again.
        repeats = []
        frames = _candidates(blob, begin, finish, previous, min(limit, 8), repeats)
        pages = _jpeg(blob, frames, offset) if frames else []
        if (_check_directories(folder)[:2] != directory or _scope(folder) != scope
                or _identity(path.lstat())[:2] != identity):
            return []
        if isinstance(matched, list):
            matched.extend(item for item in repeats if all(old is not item for old in matched))
        return [page for page in pages if start <= page["sec"] < end]
    except (OSError, ValueError, TypeError, AudioError, subprocess.TimeoutExpired):
        # A missing or still-being-flushed picture never interrupts live audio.
        return []
