"""Build seekable local AAC/MP4 recordings after both capture clients have stopped."""
from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
import wave
from session_layout import file_at, video_allowed, work_dir

from transcribe import recording_mode, write


FFMPEG = Path(__file__).resolve().parents[1] / "bin" / "ffmpeg.exe"
AUDIO = "会议录音.m4a"
VIDEO = "会议录像.mp4"
RATE = 16_000
FLAGS = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
         if os.name == "nt" else 0)


class MediaError(Exception):
    pass


def _run(folder, *args):
    """Return final packet time and video frame count without requiring ffprobe."""
    cmd = [str(FFMPEG), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error",
           "-xerror", "-n", "-progress", "pipe:1", *args]
    try:
        p = subprocess.run(cmd, cwd=folder, creationflags=FLAGS, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=7200)
    except subprocess.TimeoutExpired as exc:
        raise MediaError("合成超时") from exc
    if p.returncode or p.stderr.strip():
        if b"No space left" in p.stderr:
            raise MediaError("磁盘空间不足")
        raise MediaError("媒体文件无法读取或写入，请检查文件完整性和磁盘空间")
    progress = dict(line.split("=", 1) for line in p.stdout.decode("ascii", "replace").splitlines()
                    if "=" in line)
    try:
        if progress.get("progress") != "end":
            raise MediaError("合成未结束")
        return int(progress["out_time_us"]) / 1_000_000, int(progress.get("frame", 0))
    except (KeyError, ValueError) as exc:
        raise MediaError("无法确认媒体时长") from exc


def _chunks(folder, sources=("out", "mic")):
    """Validate the exact sequence and lengths before handing indexing to FFmpeg."""
    chunks = sorted((folder / "audio").glob("*.ready"))
    if not chunks:
        raise MediaError("尚无完整录音")
    total = newest = 0
    for index, marker in enumerate(chunks):
        if marker.stem != f"{index:06d}":
            raise MediaError(f"录音缺少第 {index + 1} 个片段")
        lengths = []
        for source in sources:
            path = marker.with_suffix(f".{source}.wav")
            if not path.is_file():
                raise MediaError(f"录音片段 {path.name} 缺失")
            newest = max(newest, path.stat().st_mtime_ns)
            try:
                with wave.open(str(path), "rb") as f:
                    length = f.getnframes()
                    if ((f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 1, 2)
                            or not 0 < length <= RATE * 30):
                        raise MediaError(f"录音片段 {path.name} 格式或长度异常")
                    f.setpos(length - 1)
                    if len(f.readframes(1)) != 2:
                        raise MediaError(f"录音片段 {path.name} 不完整")
                    lengths.append(length)
            except (EOFError, wave.Error) as exc:
                raise MediaError(f"录音片段 {path.name} 不完整") from exc
        if len(set(lengths)) != 1:
            raise MediaError(f"第 {index + 1} 个片段的双轨长度不一致")
        total += lengths[0]
    return chunks, total / RATE, newest


def _check(path, duration, frames=0):
    # Read the finalized container back. A successful encode by itself does not
    # prove the MP4 index and both tracks survived a full disk or interruption.
    if not path.is_file() or path.stat().st_size == 0:
        raise MediaError("没有生成可播放的文件")
    # FFmpeg's combined progress follows the shorter stream. Check each
    # independently so an early screen failure never hides the audio tail.
    args = ("-f", "mov", "-i", path.name, "-map")
    output = ("-c", "copy", "-f", "null", "-")
    end, _ = _run(path.parent, *args, "0:a:0", *output)
    if end <= 0 or end < duration - .15:
        raise MediaError("合成后录音时长不足")
    if frames:
        video_end, count = _run(path.parent, *args, "0:v:0", *output)
        if count < frames:
            raise MediaError("合成后录像帧数不足")
        return video_end


def _audio(folder, room=False):
    sources = ("mic",) if room else ("out", "mic")
    chunks, duration, newest = _chunks(folder, sources)
    target = file_at(folder, AUDIO)
    if target.is_file() and target.stat().st_mtime_ns >= newest:
        try:
            _check(target, duration)
            return duration
        except MediaError:
            pass  # Rebuild a damaged export from the original pairs.
    temp = folder / f"mix-{uuid.uuid4().hex}.m4a"
    lists = []
    try:
        inputs = []
        for source in sources:
            # Only ASCII relative paths from validated numeric chunk names.
            # This also works inside sessions containing Chinese or apostrophes.
            with tempfile.NamedTemporaryFile("w", encoding="ascii", newline="\n", dir=folder,
                                             suffix=".ffconcat", delete=False) as stream:
                path = Path(stream.name)
                lists.append(path)
                stream.writelines(f"file audio/{m.stem}.{source}.wav\n" for m in chunks)
            inputs.extend(["-protocol_whitelist", "file", "-f", "concat", "-safe", "1",
                           "-i", path.name])
        # Preserve levels when only one side speaks. Limit simultaneous peaks.
        route = "[0:a]" if room else "[0:a][1:a]amix=inputs=2:normalize=0,"
        mix = route + "alimiter=limit=0.93:level=0:latency=1[mix]"
        _run(folder, *inputs, "-filter_complex", mix, "-map", "[mix]", "-c:a", "aac",
             "-b:a", "56k", "-ar", str(RATE), "-movflags", "+faststart", temp.name)
        _check(temp, duration)
        temp.replace(target)
    finally:
        for path in [temp, *lists]:
            path.unlink(missing_ok=True)
    return duration


def _video(folder, duration, warnings):
    original = folder / "screen.mkv"
    if not original.is_file():
        return
    before = original.stat()
    offset_file = folder / "screen-offset.txt"
    audio = file_at(folder, AUDIO)
    newest = max(before.st_mtime_ns, audio.stat().st_mtime_ns)
    offset = 0.0
    if offset_file.is_file():
        newest = max(newest, offset_file.stat().st_mtime_ns)
        try:
            offset = float(offset_file.read_text(encoding="utf-8-sig").strip())
            if not math.isfinite(offset) or abs(offset) >= duration:
                raise ValueError
        except ValueError:
            warnings.append("录屏起点异常，无法精确同步，已保留原始录屏。")
            offset = 0.0
    # An interrupted capture or locked input may have retained both files.
    # Reuse a validated export on summary retries rather than remuxing it.
    target = file_at(folder, VIDEO)
    early = "录屏提前结束，已保存现有画面和完整录音。"
    if target.is_file() and target.stat().st_mtime_ns >= newest:
        try:
            existing_end = _check(target, duration, 1)
        except MediaError:
            pass
        else:
            if existing_end + max(offset, 0) < duration - 1:
                warnings.append(early)
            return
    temp = folder / f"video-{uuid.uuid4().hex}.mp4"
    try:
        # The audio timeline is the reference used by ASR and HTML. Shift
        # only video; keep all audio even when screen capture stopped early.
        end, frames = _run(folder, "-itsoffset", f"{offset:.6f}", "-f", "matroska",
                           "-i", original.name, "-f", "mov", "-i", str(audio),
                           "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                           "-avoid_negative_ts", "disabled", "-use_editlist", "1",
                           "-movflags", "+faststart", temp.name)
        if frames < 1:
            raise MediaError("录屏中没有可用画面")
        _check(temp, duration, frames)
        after = original.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise MediaError("录屏文件仍在写入")
        temp.replace(target)
        if end < duration - 1:
            warnings.append(early)
        if not warnings:
            try:
                original.unlink()
            except OSError:
                warnings.append("录像已合成，另保留了原始录屏。")
    finally:
        temp.unlink(missing_ok=True)


def assemble(folder: Path) -> list[str]:
    folder = work_dir(Path(folder).absolute()).resolve(strict=True)
    warnings = []
    stage = "录音"
    try:
        if not FFMPEG.is_file():
            raise MediaError("缺少本地 FFmpeg 程序")
        room = recording_mode(folder) == "room"
        duration = _audio(folder, room)
        if video_allowed(folder, legacy=True):
            stage = "录像"
            _video(folder, duration, warnings)
    except MediaError as exc:
        warnings.append(f"{stage}合成失败，{exc}。已保留原始文件。")
    except OSError:
        warnings.append(f"{stage}合成失败，请检查磁盘空间、文件占用和目录权限。已保留原始文件。")
    try:
        write(folder / "media-warning.txt", "\n".join(warnings))
    except OSError:
        warnings.append("无法保存媒体处理状态。")
    return warnings


if __name__ == "__main__":
    problems = assemble(Path(sys.argv[1]))
    for problem in problems:
        print(problem)
    sys.exit(2 if problems else 0)
