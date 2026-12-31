"""Read only the post-mute PCM files committed by Capture.Chunks.Flush."""
from __future__ import annotations

from contextlib import contextmanager
import io
import math
import os
from pathlib import Path
import stat
import struct
import wave


RATE = 16_000
CHUNK = RATE * 30
MODES = {"room", "zoom", "teams", "feishu", "tencent", "device"}
ROOM_HINT = ("本场声音只来自会议室共用麦克风，可能有多人轮流发言或插话。"
             "会议软件静音时仍有现场讨论。录屏可能来自单个窗口、显示器或整个桌面，忽略无关的窗口、聊天和通知。"
             "不要用画面中的姓名、头像或麦克风状态推断发言人。")


def screen_scope(folder):
    """A room microphone alone never authorizes sending a recording's pictures."""
    import learning
    from session_layout import video_allowed
    audio = learning.read(folder / "audio-mode.txt")
    video = learning.read(folder / "video-mode.txt")
    if audio not in MODES or not video_allowed(folder, audio, video):
        return None
    return audio, video


class AudioError(ValueError):
    """User-facing audio error. Never include a local path or file contents."""


@contextmanager
def _safe_errors():
    try:
        yield
    except AudioError:
        raise
    except (OSError, ValueError, OverflowError, TypeError, struct.error, wave.Error):
        raise AudioError("无法完整读取本场原始录音，请检查录音分片、目录和访问权限。") from None


def _identity(info, directory=False):
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if (not check(info.st_mode) or (not directory and info.st_nlink != 1)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise AudioError("原始录音包含链接或异常文件，已停止处理。")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def _check_directories(audio):
    # Check ancestors in order, before asking the OS for any children.
    for path in reversed(audio.parents):
        _identity(path.lstat(), directory=True)
    return _identity(audio.lstat(), directory=True)


def _read(path, stamp, offset, size):
    # Check the actual open handle too, so a replacement between inspection
    # and a later clip cannot silently supply different meeting audio.
    if _identity(path.lstat()) != stamp:
        raise AudioError("原始录音已变动，请重新选择会议。")
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != stamp:
            raise AudioError("录音文件已更换，已停止处理。")
        stream.seek(offset)
        raw = stream.read(size)
        if len(raw) != size or _identity(os.fstat(stream.fileno())) != stamp:
            raise AudioError("原始录音分片不完整或仍在写入。")
        return raw


def _inspect_wav(path, stamp):
    # Capture.cs uses NAudio PCM fmt(18). Accept standard PCM fmt(16) too.
    # No ancillary chunks, other encodings, metadata or trailing file bytes.
    size = stamp[3]
    if not 46 <= size <= 46 + CHUNK * 2 or size % 2:
        raise AudioError("原始录音分片大小异常。")
    head = _read(path, stamp, 0, 46)
    fmt_size = struct.unpack_from("<I", head, 16)[0]
    if fmt_size not in (16, 18):
        raise AudioError("原始录音格式不符合录音笔的 PCM 格式。")
    offset = 28 + fmt_size
    length = size - offset
    expected = (b"RIFF" + struct.pack("<I", size - 8) + b"WAVEfmt "
                + struct.pack("<IHHIIHH", fmt_size, 1, 1, RATE, RATE * 2, 2, 16)
                + bytes(fmt_size - 16) + b"data" + struct.pack("<I", length))
    if head[:offset] != expected or not 0 < length <= CHUNK * 2:
        raise AudioError("原始录音格式错误或文件已截断。")
    return offset, length // 2


def _mix(mic, out):
    import numpy as np
    # Preserve full level while only one party speaks. PCM is already gated;
    # never try to reconstruct missing intervals from video or another device.
    mixed = np.frombuffer(mic, "<i2").astype(np.int32)
    mixed += np.frombuffer(out, "<i2")
    return mixed.clip(-32768, 32767).astype("<i2").tobytes()


def _local_folder(folder):
    folder = Path(folder).absolute()
    if ".." in folder.parts or folder.drive.startswith("\\\\"):
        raise AudioError("请选择本机录音目录。")
    return folder


def _track_names(mode_path):
    stamp = _identity(mode_path.lstat())
    if stamp[3] > 64:
        raise AudioError("无法确认本场录音模式。")
    mode = _read(mode_path, stamp, 0, stamp[3]).decode("utf-8-sig").strip()
    if mode not in MODES:
        raise AudioError("无法确认本场录音模式。")
    return stamp, ("mic",) if mode == "room" else ("mic", "out")


def read_committed(folder, index: int) -> bytes | None:
    """Read only a completed 30-second capture chunk, even before STOP.

    Capture closes both WAVs before creating the empty ready marker. Leave the
    final partial chunk to AudioSource, which validates the entire stopped set.
    This reader handles PCM only; the caller checks live recording consent.
    """
    if type(index) is not int or not 0 <= index <= 999999:
        raise AudioError("录音分片序号超出范围。")
    with _safe_errors():
        folder = _local_folder(folder)
        audio = folder / "audio"
        stem = f"{index:06d}"
        marker = audio / (stem + ".ready")
        try:
            # A concurrent flush changes the directory's mtime, but not its identity.
            directory = _check_directories(audio)[:2]
            ready = _identity(marker.lstat())
        except FileNotFoundError:
            return None
        if ready[3]:
            raise AudioError("录音分片标记异常。")
        mode = folder / "audio-mode.txt"
        mode_stamp, names = _track_names(mode)
        tracks = []
        for name in names:
            path = audio / f"{stem}.{name}.wav"
            stamp = _identity(path.lstat())
            offset, count = _inspect_wav(path, stamp)
            if tracks and count != tracks[0][3]:
                raise AudioError("录音分片的双轨长度不同。")
            tracks.append((path, stamp, offset, count))
        if count < CHUNK:
            return None
        pcm = [_read(path, stamp, offset, CHUNK * 2)
               for path, stamp, offset, _ in tracks]
        if (_check_directories(audio)[:2] != directory or
                _identity(mode.lstat()) != mode_stamp or
                _identity(marker.lstat()) != ready or
                any(_identity(path.lstat()) != stamp for path, stamp, _, _ in tracks)):
            raise AudioError("读取期间录音分片或录音模式已变动。")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as writer:
            writer.setparams((1, 2, RATE, CHUNK, "NONE", "not compressed"))
            writer.writeframes(pcm[0] if len(pcm) == 1 else _mix(*pcm))
        return buffer.getvalue()


class AudioSource:
    """Snapshot all ready markers and track headers, including late final audio."""

    def __init__(self, folder):
        with _safe_errors():
            folder = _local_folder(folder)
            self.audio = folder / "audio"
            self.directory = _check_directories(self.audio)
            self.stop = folder / "STOP"
            self.stopped = _identity(self.stop.lstat())
            self.mode = folder / "audio-mode.txt"
            self.mode_stamp, tracks = _track_names(self.mode)
            files = {p.name: _identity(p.lstat()) for p in self.audio.iterdir()
                     if p.suffix.lower() in (".wav", ".ready", ".part")}
            count = sum(name.endswith(".ready") for name in files)
            if not count:
                raise AudioError("本场没有已保存的原始录音。")
            self.chunks = []
            for index in range(count):
                stem = f"{index:06d}"
                ready = files.pop(stem + ".ready", None)
                if ready is None or ready[3]:
                    raise AudioError("录音分片标记缺失或异常。")
                pair = []
                for track in tracks:
                    name = f"{stem}.{track}.wav"
                    stamp = files.pop(name, None)
                    if stamp is None:
                        raise AudioError("原始录音缺少必要音轨。")
                    path = self.audio / name
                    offset, length = _inspect_wav(path, stamp)
                    if (index < count - 1 and length != CHUNK) or (pair and length != pair[0][3]):
                        raise AudioError("录音时间线不连续或双轨长度不同。")
                    pair.append((path, stamp, offset, length))
                if len(tracks) == 1:
                    # Ignore a stale output track without opening it.
                    files.pop(stem + ".out.wav", None)
                self.chunks.append((stem, ready, pair))
            if files:
                raise AudioError("存在尚未完成或无法匹配的原始录音分片。")
            self.frames = (count - 1) * CHUNK + length
            self.duration = self.frames / RATE
            self._check_session()

    def _check_session(self):
        if (_check_directories(self.audio) != self.directory
                or _identity(self.stop.lstat()) != self.stopped
                or _identity(self.mode.lstat()) != self.mode_stamp):
            raise AudioError("录音目录或录音模式已变动，请重新选择会议。")

    def read_clip(self, start, end):
        """Return a standalone mono WAV for [start, end), rounded to samples."""
        with _safe_errors():
            if not (math.isfinite(start) and math.isfinite(end)
                    and 0 <= start < end <= self.duration + 1e-9):
                raise AudioError("原音片段时间超出了录音范围。")
            begin, stop = round(start * RATE), round(end * RATE)
            if begin >= stop:
                raise AudioError("原音片段过短。")
            self._check_session()
            buf = io.BytesIO()
            with wave.open(buf, "wb") as writer:
                writer.setparams((1, 2, RATE, stop - begin, "NONE", "not compressed"))
                for i in range(begin // CHUNK, (stop - 1) // CHUNK + 1):
                    stem, ready, pair = self.chunks[i]
                    if _identity((self.audio / (stem + ".ready")).lstat()) != ready:
                        raise AudioError("录音分片已变动，请重新选择会议。")
                    first = max(0, begin - i * CHUNK)
                    count = min(CHUNK, stop - i * CHUNK) - first
                    pcm = [_read(path, stamp, offset + first * 2, count * 2)
                           for path, stamp, offset, _ in pair]
                    writer.writeframesraw(pcm[0] if len(pcm) == 1 else _mix(*pcm))
            self._check_session()
            return buf.getvalue()


def inspect_audio(folder):
    return AudioSource(folder).duration


def read_clip(folder, start, end):
    return AudioSource(folder).read_clip(start, end)
