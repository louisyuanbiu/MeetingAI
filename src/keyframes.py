"""Local, timestamp-preserving selection of readable screen captures."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading

import numpy as np

from media import FFMPEG, FLAGS, VIDEO
from session_layout import file_at, work_dir


WIDTH, HEIGHT = 256, 144
PIXELS = WIDTH * HEIGHT
SCAN_SECONDS = 300
TIMESTAMP = re.compile(rb"^\[Parsed_showinfo_\d+ @ [^]]+\] n:\s*\d+\s+pts:\s*(-?\d+) ")


class FrameError(RuntimeError):
    """A local diagnostic safe to display without including tool output."""


def _command(video, options=()):
    # Only permit a local MP4 input. Keep its actual audio-relative video PTS,
    # including the delay before the first screen frame.
    return [str(FFMPEG), "-hide_banner", "-nostdin", "-nostats", "-n", "-copyts",
            "-threads", "3", "-filter_threads", "1", "-protocol_whitelist", "file",
            *options, "-f", "mov", "-i", str(video), "-map", "0:v:0", "-an", "-sn", "-dn"]


def _duration(video):
    probe = subprocess.run([*_command(video), "-frames:v", "0", "-c:v", "copy",
                            "-f", "null", "-"], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=30, creationflags=FLAGS)
    match = re.search(rb"^  Duration: (\d+):(\d+):(\d+\.\d+)", probe.stderr, re.M)
    if probe.returncode or not match:
        raise FrameError("无法读取会议录像的画面或时长。")
    hours, minutes, sec = map(float, match.groups())
    return hours*3600 + minutes*60 + sec


@dataclass
class Sample:
    pts: int
    light: np.ndarray
    color: np.ndarray
    detail: float
    recorder: bool


def _sample(raw):
    data = np.frombuffer(raw, np.uint8)
    y = data[:PIXELS].reshape(HEIGHT, WIDTH)
    uv = data[PIXELS:].reshape(2, HEIGHT//2, WIDTH//2)
    light = y.reshape(72, 2, 128, 2).mean((1, 3)).astype(np.int16)
    color = uv.reshape(2, 18, 4, 32, 4).mean((2, 4)).astype(np.int16)
    # Ignore the clock and taskbar. Count tiles containing edges, rather than
    # penalizing predominantly dark code or mostly white document slides.
    image = light[2:66]
    gradient = np.maximum(np.abs(image - np.roll(image, 1, 0)),
                          np.abs(image - np.roll(image, 1, 1)))
    occupied = ((gradient >= 6).reshape(16, 4, 32, 4).sum((1, 3)) >= 2)
    count = np.count_nonzero(occupied)
    if count < 5 or np.ptp(image) < 14:
        return None
    if count < 20:
        rows, cols = np.nonzero(occupied)
        if np.ptp(rows) < 5 and np.ptp(cols) < 7:
            return None  # loading spinner or small centred logo

    # Edge-of-recording preference only. While capturing, the recorder shows
    # a wide red stop button surrounded by a near-white panel.
    u, v = uv
    red = (u >= 102) & (u < 137) & (v > 167) & (light < 143)
    button = red.sum(1)
    recorder = False
    for row in np.flatnonzero(button > 19):
        cols = np.flatnonzero(red[row])
        if row > 10 and row < 68 and np.mean(light[row-8:row-4, cols]) > 197:
            if np.mean(light[row+3:row+9, cols]) > 173:
                recorder = True
                break
    return Sample(0, image, color, min(1., count / 100), recorder)


def _scan(video, duration, scratch, sparse, *, begin=0., end=None):
    # Our H.264 recorder emits a keyframe every two seconds. For long meetings,
    # avoid decoding intervening P-frames. Rescan unusually sparse third-party
    # encodings at the normal cadence if the keyframe pass misses coverage.
    end = duration if end is None else end
    step = .29 if duration < 180 else .59
    filters = (f"select='gte(t,{begin:.6f})*lt(t,{end:.6f})*"
               f"(isnan(prev_selected_t)+gte(t-prev_selected_t,{step-0.00001:.6f}))',"
               f"scale={WIDTH}:{HEIGHT}:flags=area,format=yuv420p,"
               "settb=1/1000000,showinfo=checksum=0")
    options = ["-skip_frame", "nokey"] if sparse else []
    if begin:
        options += ["-ss", f"{begin:.6f}"]
    if end < duration:
        options += ["-t", f"{end-begin:.6f}"]
    args = _command(video, options)
    args += ["-vf", filters, "-fps_mode", "passthrough",
             "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    samples = []
    with tempfile.TemporaryFile(dir=scratch) as logs:
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=logs,
                              creationflags=FLAGS) as process:
            timer = threading.Timer(1800, process.kill)
            timer.daemon = True
            timer.start()
            try:
                while raw := process.stdout.read(PIXELS*3//2):
                    if len(raw) != PIXELS*3//2:
                        raise FrameError("录像预览帧不完整。")
                    samples.append(_sample(raw))
                if process.wait():
                    raise FrameError("会议录像没有可解码的画面。")
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
        logs.seek(0)
        times = [int(m[1]) for line in logs if (m := TIMESTAMP.match(line))]
    if len(times) != len(samples):
        raise FrameError("无法核对录像画面的时间戳。")
    for frame, pts in zip(samples, times):
        if frame is not None:
            frame.pts = max(0, pts)
    return samples, times


def _same(a, b, motion=None):
    # Ignore tiny local cursor/caret changes without requiring an entire slide
    # to change. Distributed changes spanning several blocks include new rows
    # of code and ink on a graph. Chroma catches equal-brightness highlights.
    mask = np.abs(a.light - b.light) > 7
    if motion is not None:
        mask[motion[0]] = False
    count = np.count_nonzero(mask)
    if count > 44:
        return False
    if count > 10 and np.count_nonzero(mask.reshape(16, 4, 32, 4).sum((1, 3)) >= 2) >= 3:
        return False
    chroma = np.abs(a.color - b.color) > 11
    if motion is not None:
        chroma[:, motion[1]] = False
    return np.count_nonzero(chroma) <= 4


def _ignore_persistent_motion(samples):
    """Identify a moving webcam tile. Never modify signatures kept across batches."""
    if len(samples) < 24:
        return
    changes = np.zeros((16, 32), dtype=np.int32)
    pairs = 0
    for left, right in zip(samples, samples[1:]):
        if left is None or right is None:
            continue
        blocks = np.abs(left.light - right.light).reshape(16, 4, 32, 4)
        changes += (blocks > 7).sum((1, 3)) >= 3
        pairs += 1
    motion = changes > pairs * .32
    if pairs < 20 or not 3 <= motion.sum() <= 65:
        return  # Broad motion belongs to a demo, video, or scrolling page.
    mask = motion.repeat(4, 0).repeat(4, 1)
    color_mask = np.pad(motion, ((1, 1), (0, 0)))
    return mask, color_mask


def _choose(samples, times, duration, limit=None, exclude=()):
    motion = _ignore_persistent_motion(samples)
    chosen = []
    step = (np.median(np.diff(times)) / 1e6) if len(times) > 1 else duration
    index = 0
    while index < len(samples):
        first = samples[index]
        end = index + 1
        if first is not None:
            while end < len(samples) and samples[end] is not None and _same(first, samples[end], motion):
                end += 1
            finish = times[end] / 1e6 if end < len(times) else duration
            hold = finish - times[index] / 1e6
            # Anchor just after the content settles, not mid-transition.
            offset = min((end-index)//2, max(1, int(3/max(step, .01))))
            frame = samples[index+offset]
            # Videos, scrolling and slide transitions should not generate
            # arbitrary snapshots. Keep only the first settled appearance.
            if (end-index >= 2 and hold >= min(.65, duration*.15) and not frame.recorder and
                    not any(_same(frame, old, motion) for old in reversed(chosen)) and
                    not any(_same(frame, old, motion) for old in exclude)):
                chosen.append(frame)
        index = end
    return _spread(chosen, duration, limit)


def _spread(frames, duration, limit):
    """Preserve optional explicit preview limits, spreading them over the timeline."""
    if limit is None or len(frames) <= limit:
        return frames
    if limit <= 0:
        return []
    chosen, bins, deferred = [], set(), []
    for frame in frames:
        bucket = int(frame.pts / 1e6 * limit / max(duration, .01))
        if bucket in bins:
            deferred.append(frame)
        else:
            chosen.append(frame)
            bins.add(bucket)
    chosen.extend(deferred[:max(0, limit-len(chosen))])
    return sorted(chosen[:limit], key=lambda s: s.pts)


def _jpeg(video, frame, destination):
    # Seek just before the target, then trim by the exact presentation time.
    seek = max(0, frame.pts/1e6 - 2.5)
    vf = f"settb=1/1000000,select='gte(pts,{frame.pts})',showinfo=checksum=0"
    args = [*_command(video, ["-ss", f"{seek:.6f}"]), "-vf", vf, "-frames:v", "1",
            "-fps_mode", "passthrough", "-c:v", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj444p",
            "-f", "image2", "-update", "1", str(destination)]
    p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                       creationflags=FLAGS, timeout=90)
    actual = next((int(m[1]) for line in p.stderr.splitlines() if (m := TIMESTAMP.match(line))), None)
    if (p.returncode or actual is None or abs(actual-frame.pts) > 2_000 or
            not destination.is_file() or destination.stat().st_size < 256):
        raise FrameError("无法按原始时间定位清晰截图。")
    return actual / 1e6


def _render(video, frames, scratch, sparse):
    """Decode nearby targets together. Fall back to checking each seek when needed."""
    shots = []
    while len(shots) < len(frames):
        start = len(shots)
        first = frames[start]
        batch = []
        for frame in frames[start:start+32]:
            if frame.pts - first.pts > (300 if sparse else 60)*1e6:
                break
            batch.append(frame)
        paths = [scratch / f"frame-{n:04d}.jpg" for n in range(start+1, start+len(batch)+1)]
        if len(batch) > 1:
            seek = max(0, first.pts/1e6-2.5)
            options = ["-ss", f"{seek:.6f}", "-t", f"{batch[-1].pts/1e6-seek+1:.6f}"]
            if sparse:
                options += ["-skip_frame", "nokey"]
            targets = "+".join(f"eq(pts,{s.pts})" for s in batch)
            vf = f"settb=1/1000000,select='{targets}',showinfo=checksum=0"
            args = [*_command(video, options), "-vf", vf, "-frames:v", str(len(batch)),
                    "-fps_mode", "passthrough", "-c:v", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj444p",
                    "-f", "image2", "-start_number", str(start+1), "frame-%04d.jpg"]
            p = subprocess.run(args, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True,
                               creationflags=FLAGS, timeout=90)
            times = [int(m[1]) for line in p.stderr.splitlines() if (m := TIMESTAMP.match(line))]
            if (not p.returncode and times == [s.pts for s in batch] and
                    all(path.is_file() and path.stat().st_size >= 256 for path in paths)):
                shots.extend((s.pts/1e6, path) for s, path in zip(batch, paths))
                continue
            for path in paths:
                path.unlink(missing_ok=True)
        shots.extend((_jpeg(video, s, path), path) for s, path in zip(batch, paths))
    return shots


def _publish(folder, shots):
    # Never enumerate a previous run's screenshots as model inputs. Only
    # freshly decoded files are candidates, and unrelated files stay intact.
    frames = folder / "frames"
    if frames.is_symlink() or frames.is_junction() or frames.resolve().parent != folder:
        raise FrameError("截图目录不是本场会议内的普通目录。")
    frames.mkdir(exist_ok=True)
    marker = frames / ".meetingai-frames.json"
    previous = {}
    if marker.exists() or marker.is_symlink():
        try:
            if marker.is_symlink():
                raise ValueError
            # A long meeting may legitimately grow the manifest. Still reject
            # oversized foreign data without loading it into memory first.
            size = marker.stat().st_size
            if size > 256_000 and size > 256_000 + 128*sum(1 for _ in frames.glob("frame-*.jpg")):
                raise ValueError
            previous = json.loads(marker.read_text(encoding="ascii"))
            if not isinstance(previous, dict):
                raise ValueError
        except (ValueError, OSError) as exc:
            raise FrameError("截图索引有冲突，已保留现有文件。") from exc
    output = []
    for i, (sec, source) in enumerate(shots, 1):
        target = frames / source.name
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if target.is_symlink() or (target.exists() and (not target.is_file() or
                target.stat().st_size > 32*1024*1024 or
                hashlib.sha256(target.read_bytes()).hexdigest() not in (digest, previous.get(source.name)))):
            raise FrameError("已有同名截图被修改，已保留原文件。")
        previous[source.name] = digest
        output.append({"id": i, "sec": sec, "path": target})
    for item, (_, source) in zip(output, shots):
        source.replace(item["path"])
    if shots:
        index = shots[0][1].parent / "index.json"
        index.write_text(json.dumps(previous), encoding="ascii")
        index.replace(marker)
    return output


def extract(folder: Path, limit=None, *, exclude=()) -> list[dict]:
    """Write selected JPEGs locally and return only this run's chronological list."""
    folder = work_dir(Path(folder).absolute()).resolve(strict=True)
    video = file_at(folder, VIDEO)
    if not video.is_file() or video.is_symlink() or not video.stat().st_size:
        raise FrameError("未找到本场会议的可用录像。")
    if limit is not None:
        limit = int(limit)
        if limit <= 0:
            return []
    try:
        duration = _duration(video)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".frames-") as temp:
            scratch = Path(temp)
            # Fixed work per window, fixed cadence regardless of meeting length.
            # Small overlaps let pages settle even across a window boundary.
            selected, seen = [], list(exclude)
            keys_only = duration > 600
            decoded = False
            for offset in range(0, int(duration)+1, SCAN_SECONDS):
                if offset >= duration:
                    break
                begin, end = max(0, offset-4), min(duration, offset+SCAN_SECONDS+4)
                sparse = duration > 600
                frames, times = _scan(video, duration, scratch, sparse, begin=begin, end=end)
                if sparse and len(times) < (end-begin)/3.5:
                    frames.clear()
                    sparse = False
                    frames, times = _scan(video, duration, scratch, False, begin=begin, end=end)
                if not times:
                    continue  # A window may lie entirely in a screen capture gap.
                decoded = True
                fresh = _choose(frames, times, end, exclude=seen)
                if fresh and not sparse:
                    keys_only = False
                selected.extend(fresh)
                seen.extend(fresh)
                frames.clear()
            if not decoded:
                raise FrameError("会议录像没有可解码的画面。")
            selected.sort(key=lambda s: s.pts)
            shots = _render(video, _spread(selected, duration, limit), scratch, keys_only)
            return _publish(folder, shots) if shots else []
    except subprocess.TimeoutExpired as exc:
        raise FrameError("本地截图处理超时。") from exc
    except OSError as exc:
        raise FrameError("无法读取录像或写入截图，请检查 FFmpeg、磁盘空间和目录权限。") from exc
