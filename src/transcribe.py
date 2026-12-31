"""Offline transcription of app audio + mic or a shared room microphone."""

import argparse
from collections import Counter
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
import os
import json
import re
import time
import wave
from session_layout import APPLICATIONS, file_at, room_video, room_video_label, session_name, transcript_link, work_dir
from model_paths import native_path

RATE = 16_000
MODELS = Path(__file__).resolve().parents[1] / "models"
ASR_FILES = ("model.int8.onnx", "tokens.txt", "silero_vad.onnx")
LABELS = {"out": "会议声", "mic": "我", "room": "现场发言"}


def recording_mode(folder, kind="audio"):
    """Missing markers are expected in older device recordings."""
    path = folder / f"{kind}-mode.txt"
    return path.read_text(encoding="utf-8-sig").strip() if path.is_file() else ""


def write(path, text, *, temp_dir=None):
    """Publish complete UTF-8 files even while the GUI reads status."""
    temp = (temp_dir or path.parent) / f".{path.name}.{os.getpid()}.tmp"
    try:
        temp.write_text(text, encoding="utf-8", newline="\n")
        for i in range(12):
            try:
                temp.replace(path)
                break
            except PermissionError:  # Short Windows sharing violations
                if i == 11:
                    raise
                time.sleep(0.05)
    finally:
        temp.unlink(missing_ok=True)


def timestamp(samples):
    minutes, sec = divmod(samples // RATE, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{sec:02d}"


def normalized(text):
    return "".join(c for c in text.casefold() if c.isalnum())


# Keep an explicit introduction as a reference, without renaming any voice.
# Reject third-party mentions, indirect speech and contradictory introductions.
INTRO = re.compile(
    r"^(?:(?:大家好|各位好|你好|您好)[ ，,。！!]*|(?:hello|hi)[ ,.!]+)?"
    r"(?:我叫|我的名字(?:叫|是)|my name is +)"
    r"(?P<name>[\u4e00-\u9fff]{2,4}|[A-Za-z][A-Za-z'-]{1,19}(?: [A-Za-z][A-Za-z'-]{1,19})?)"
    r"(?=$|[，,。.!！])", re.I
)


def introductions(lines):
    seen = {}
    for seg in lines:
        if seg.speaker is None:
            continue
        match = INTRO.match(seg.text.strip())
        if match and not re.search(r"一下|一声|过来|开会|负责|帮忙|进来|参加|他们|大家|我们| and$", match["name"], re.I):
            seen.setdefault(seg.speaker, {}).setdefault(match["name"].casefold(), (seg, match[0]))
    for speaker, values in sorted(seen.items()):
        if len(values) == 1:
            seg, phrase = next(iter(values.values()))
            yield f"自我介绍（转写待核对）　发言人{speaker} [{timestamp(seg.start)}] “{phrase}”"


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    source: str
    text: str
    envelope: bytes = b""
    speaker: int | None = None
    missing: bool = False

    def line(self):
        safe = re.sub(r"([\\*\[\]<>_~])", r"\\\1", self.text)
        tag = f"发言人{self.speaker}" if self.speaker is not None else f"**{LABELS[self.source]}**"
        return f"- [{timestamp(self.start)}] {tag}　{safe}"


def is_echo(mic, remote):
    # Suppress only nearly identical, contemporaneous utterances. Preserve
    # short answers, partial overlaps and a later repetition of a question.
    overlap = min(mic.end, remote.end) - max(mic.start, remote.start)
    longest = max(mic.end - mic.start, remote.end - remote.start)
    if overlap < 0.65 * longest or abs(mic.start - remote.start) > RATE:
        return False
    a, b = normalized(mic.text), normalized(remote.text)
    if min(len(a), len(b)) < 4:
        return False
    similarity = SequenceMatcher(None, a, b, autojunk=False).ratio()
    if similarity < 0.68:
        return False
    # Compare 20 ms energy envelopes as well as words. This avoids dropping
    # a real interruption just because both people used very similar terms.
    def centered(envelope):
        energy = np.frombuffer(envelope, dtype=np.float32)
        return energy - energy.mean()

    x, y = centered(mic.envelope), centered(remote.envelope)
    scale = np.linalg.norm(x) * np.linalg.norm(y)
    if scale <= 0:
        return False
    correlation = np.correlate(x, y, mode="full").max() / scale
    return correlation > (0.55 if similarity >= 0.87 else 0.82)


def combine(tracks):
    remote, local = tracks["out"].segments, tracks["mic"].segments
    result = remote.copy()
    first = 0
    for mic in local:
        while first < len(remote) and remote[first].end <= mic.start:
            first += 1
        last = first
        while last < len(remote) and remote[last].start < mic.end:
            last += 1
        if not any(is_echo(mic, other) for other in remote[first:last]):
            result.append(mic)
    return sorted(result, key=lambda s: s.start)


class Track:
    """Each source has a continuous VAD timeline, independent of WAV cuts."""

    def __init__(self, source, recognizer, config, reviewer=None):
        self.reviewer = reviewer
        self.source = source
        self.recognizer = recognizer
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
        self.window = config.silero_vad.window_size
        self.tail = np.empty(0, dtype=np.float32)
        self.duration = 0
        self.peak = 0
        self.segments = []
        self.unheard = []
        self.diarizer = None
        self.evidence = []
        self.speaker_warning = ""
        if source in ("out", "room"):
            try:
                from speakers import Diarizer
                self.diarizer = Diarizer(MODELS)
            except FileNotFoundError:
                # Speaker separation is optional. The primary transcript still
                # distinguishes microphone, room and meeting audio.
                pass
            except Exception:
                self.speaker_warning = f"说话人模型未能载入，已保留未区分发言人的{LABELS[source]}。"

    def identify_turns(self):
        if self.source not in ("out", "room") or not self.segments:
            return
        try:
            from speakers import assign
            ids = assign(self.evidence, room=self.source == "room")
            if len(ids) != len(self.segments):
                raise ValueError("发言段落不匹配")
            self.segments = [replace(seg, speaker=i) for seg, i in zip(self.segments, ids)]
        except Exception:
            self.speaker_warning = f"未能区分说话人，已保留完整{LABELS[self.source]}转写。"
        finally:
            self.evidence.clear()
            self.diarizer = None

    def feed(self, path):
        with wave.open(str(path), "rb") as f:
            n = f.getnframes()
            if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
                raise ValueError(f"{path.name} 需要单声道 16 kHz 16 位 PCM")
            data = np.frombuffer(f.readframes(n), dtype="<i2").astype(np.float32)
            if data.size != n:
                raise ValueError(f"{path.name} 不完整")
        self.duration += n
        if not n:
            return
        data /= 32768.0
        self.peak = max(self.peak, float(np.max(np.abs(data))))
        data = np.concatenate((self.tail, data))
        stop = len(data) - len(data) % self.window
        for i in range(0, stop, self.window):
            self.vad.accept_waveform(data[i:i + self.window])
        self.tail = data[stop:].copy()
        self._decode()

    def finish(self):
        if self.tail.size:
            self.vad.accept_waveform(np.pad(self.tail, (0, self.window - self.tail.size)))
        self.vad.flush()
        self._decode()

    def _decode(self):
        while not self.vad.empty():
            speech = self.vad.front
            samples = np.asarray(speech.samples, dtype=np.float32)
            start, end = speech.start, min(self.duration, speech.start + len(samples))
            self.vad.pop()
            if end <= start:
                continue
            samples = samples[:end-start]
            turns = [(0, len(samples), None)]
            if self.diarizer is not None:
                try:
                    turns = self.diarizer.turns(samples)
                except Exception:
                    self.speaker_warning = f"部分发言未能区分说话人，已保留为{LABELS[self.source]}。"
                    self.diarizer = None
            for left, right, evidence in turns:
                clip = samples[left:right]
                stream = self.recognizer.create_stream()
                # Pad clipped VAD edges for the acoustic model only.
                stream.accept_waveform(RATE, np.pad(clip, RATE // 5))
                self.recognizer.decode_stream(stream)
                text = " ".join(stream.result.text.split())
                if not normalized(text):
                    # ASR sometimes returns no words for a real VAD turn.
                    # Never promote a secondary-only hypothesis to a quote.
                    if self.reviewer is not None and len(clip) >= RATE//2:
                        key = (self.source, start+left, start+right)
                        self.reviewer.submit(key, clip)
                        self.unheard.append(Segment(key[1], key[2], self.source, "（首轮无文字）", missing=True))
                    continue
                frame = RATE // 50
                windows = clip[:len(clip)//frame*frame].reshape(-1, frame)
                envelope = np.abs(windows).mean(axis=1).tobytes()
                seg = Segment(start+left, start+right, self.source, text, envelope)
                self.segments.append(seg)
                if self.reviewer is not None:
                    self.reviewer.submit((self.source, seg.start, seg.end), clip)
                if self.source in ("out", "room"):
                    self.evidence.append(evidence)


QUESTION = re.compile(
    r"[?？]|待确认|未定|没定|待定|还不确定|暂无定论|是否|能否|怎么办|哪个|有待|待讨论|"
    r"\b(?:unclear|undecided|open question|to be confirmed|tbd)\b", re.I
)
DECISION = re.compile(
    r"决定|敲定|拍板|就这么定|定下来|达成一致|一致同意|确定(?:了|要|用|为|按|选择)|"
    r"最终(?:按|选|用|采用|确认|方案)|确认采用|同意(?:了|用|按)|结论|已通过|改为|"
    r"\b(?:agreed|decided|approved|decision|settled on|go with)\b", re.I
)
ACTION = re.compile(
    r"负责|跟进|安排|我来|我会|麻烦|请.{1,15}(?:做|把|发|看|确认|检查|联系|处理|提供)|"
    r"需要|记得|计划|下[一]?步|待办|截止|提交|交付|完成|发给|之前|今天|明天|后天|"
    r"(?:本|这|下)(?:个?星期|周|月)|(?:星期|周)[一二三四五六日天]|[0-9]+[月号日点时]|"
    r"\b(?:follow[ -]?up|by (?:the|next|[a-z]+day)|please|tomorrow|deadline|"
    r"action item|responsible|(?:i|we)(?: will|['’]ll)|next (?:week|steps?))\b", re.I
)


def highlights(segments):
    """Extract source statements only. Keep repeated commitments at different times."""
    groups = {name: [] for name in ("决策线索", "分工和期限", "待确认事项", "讨论摘录")}
    rest = []
    for s in segments:
        if QUESTION.search(s.text):
            groups["待确认事项"].append(s)
        elif DECISION.search(s.text):
            groups["决策线索"].append(s)
        elif ACTION.search(s.text):
            groups["分工和期限"].append(s)
        elif len(normalized(s.text)) >= 6:
            rest.append(s)

    # Prefer informative remarks from across the discussion to a long list
    # of greetings or a sample that covers only the start of the meeting.
    def terms(s):
        return set(re.findall(r"[\u4e00-\u9fff]{2}|[a-z0-9]{3,}", s.text.casefold()))

    counts = Counter(t for s in rest for t in terms(s))

    def score(s):
        return min(len(normalized(s.text)), 40) + sum(min(5, counts[t]) for t in terms(s))

    n = min(10, len(rest))
    for i in range(n):
        window = rest[i * len(rest) // n:(i + 1) * len(rest) // n]
        groups["讨论摘录"].append(max(window, key=score))
    if segments and not any(groups.values()):
        groups["讨论摘录"] = segments[:3]
    return groups


def publish(folder, tracks, warnings, checks=None):
    # Use the original recording's policy even when reprocessing old meetings.
    mode = recording_mode(folder)
    mic_mode = recording_mode(folder, "mic")
    app = APPLICATIONS.get(mode)
    sync = APPLICATIONS.get(mic_mode.removesuffix("-sync")) if mic_mode.endswith("-sync") else None
    room = mode == "room"
    group = tracks["mic" if room else "out"]
    source = "room" if room else "out"
    label = LABELS[source]
    lines = group.segments if room else combine(tracks)
    if checks:
        lines = list(lines)
        # Preserve existing speaker IDs and echo decisions. Only a local
        # comparison card exposes the unsupported alternative, never the LLM.
        for track in tracks.values():
            for gap in getattr(track, "unheard", ()):
                other = checks.get((gap.source, gap.start, gap.end), "")
                if len(normalized(other)) >= 2:
                    lines.append(gap)
        lines = sorted(lines, key=lambda seg:seg.start)
    duration = group.duration
    counts = Counter(s.source for s in lines)
    echoes = 0 if room else len(tracks["mic"].segments) - sum(
        s.source == "mic" and not s.missing for s in lines)
    notes = list(warnings)
    mic_warning = folder / "mic-warning.txt"
    if mic_warning.is_file():
        message = " ".join(mic_warning.read_text(encoding="utf-8-sig").split())
        if message:
            notes.append(message)
    speakers = {s.speaker for s in lines if s.speaker is not None}
    unassigned = sum(s.source == source and s.speaker is None for s in lines)
    if group.speaker_warning and counts[source]:
        notes.append(group.speaker_warning)
    elif unassigned:
        notes.append(f"{unassigned} 段{label}过短或难以辨别，保留“{label}”标签。")
    if not duration:
        notes.append("没有已保存的完整录音。请检查录音设备和保存目录。")
    elif room:
        if not lines:
            notes.append("未识别出现场发言。请检查麦克风、音量和与会者到麦克风的距离。")
    elif not lines:
        check = f"{app} 的音频连接" if app else "播放设备"
        if sync:
            notes.append(f"两路均未识别出发言。请检查{check}，并核对 {sync} 静音状态。")
        elif mic_mode == "manual":
            notes.append(f"两路均未识别出发言。请检查{check}和录音工具的麦克风开关。")
        else:
            notes.append(f"两路均未识别出发言。请检查{check}、麦克风和音量，必要时试听原始录音。")
    else:
        for source, name in [("out", "会议声"), ("mic", "麦克风")]:
            if not tracks[source].segments:
                if source == "mic" and sync:
                    notes.append("本场没有麦克风发言。静音或无法确认麦克风状态时，这条音轨会保持无声。")
                    continue
                if source == "mic" and mic_mode == "manual":
                    notes.append("本场没有麦克风发言。录音工具未开启麦克风时，这条音轨会保持无声。")
                    continue
                reason = "几乎没有音频信号" if tracks[source].peak < 0.001 else "未识别出发言"
                check = f"请检查 {app} 是否已连接会议音频。" if app and source == "out" else "请核对该路设备和音量。"
                notes.append(f"{name}{reason}，{check}")
    if echoes:
        notes.append(f"已略去 {echoes} 段与会议声高度相似的同步麦克风转写，可能是回声。")

    when = re.sub(r"^(\d{4}-\d\d-\d\d)_(\d\d)-(\d\d)-(\d\d)(?:_\d+)?$", r"\1 \2:\3:\4", session_name(folder))
    speaker_info = f"（约 {len(speakers)} 位发言人）" if speakers else ""
    if room:
        header = [f"{when}　·　{timestamp(duration)}　·　现场讨论 {len(lines)} 段{speaker_info}", "",
                  "> 现场讨论仅采集麦克风。所有参与者共用同一音轨，无法从编号判断谁是录音者。"]
        screen = room_video_label(room_video(folder))
        if screen:
            header.append(f"> 录屏范围为{screen}。会议软件内静音时仍录现场声音，不能根据画面上的姓名或静音状态判断谁在发言。")
    else:
        header = [f"{when}　·　{timestamp(duration)}　·　会议声 {counts['out']} 段{speaker_info}　·　我 {counts['mic']} 段", ""]
        if app:
            header.append(f"> 会议声仅采集所选 {app} 进程及其子进程的输出，可能包含 {app} 自身的提示音。")
        else:
            header.append("> 会议声来自所选播放设备，也可能含其他应用声音。")
        if sync:
            header.append(f"> “我”表示本机麦克风。仅在确认 {sync} 已取消静音时保留麦克风声音，此时也可能收进扬声器播放的声音。静音或状态不明时，麦克风音轨保持无声。")
        elif mic_mode == "manual":
            header.append("> “我”表示本机麦克风。仅在录音工具中手动开启时保留声音，不自动跟随会议静音，也可能收进扬声器播放的声音。")
        elif app:
            header.append(f"> “我”表示本机麦克风。即使在 {app} 中静音，麦克风仍会录音，也可能收进扬声器播放的声音。")
        else:
            header.append("> “我”表示本机麦克风。")
    if speakers:
        header.append("> 发言人编号按本场首次识别的顺序分配。相似声音、插话或多人同时说话时可能分错。")
        header.extend("> " + text for text in introductions(lines))
    header.extend("> " + w for w in notes)
    transcript = ["# 会议逐字稿", "", *header, ""]
    transcript.extend(s.line() for s in lines)
    if checks is not None:
        raw = "\n".join(transcript) + "\n"
        try:
            from terminology import review
            try:
                from learning import active
                learned = active(folder)
            except Exception:
                learned = []
            check, texts = review(lines, checks, timestamp, learned=learned)
            if len(texts) != len(lines):
                raise ValueError("Missing reviewed segments")
        except Exception:
            texts = [s.text for s in lines]
            check = dict(version=1, model="", status="unavailable", checked=0, total=len(lines), items=[])
        backup_stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + str(time.time_ns() % 1000000000)
        for name in ("transcript.raw.md", "asr-review.json"):
            path = folder / name
            if path.is_file() and not path.is_symlink():
                backup = folder / "校对历史" / backup_stamp
                backup.mkdir(parents=True, exist_ok=True)
                write(backup / name, path.read_text(encoding="utf-8-sig"))
        write(folder / "transcript.raw.md", raw)
        write(folder / "asr-review.json", json.dumps(check, ensure_ascii=False, indent=2) + "\n")
        lines = [replace(seg, text=text) for seg, text in zip(lines, texts, strict=True)]
        transcript = ["# 会议逐字稿", "", *header, ""]
        transcript.extend(s.line() for s in lines)
    draft = [
        "# 会议纪要草稿", "", *header, "",
        f"以下按关键词归类摘录，可能包含提议和未确认的内容。请对照[逐字稿]({transcript_link(folder)})或录音核实人名、数字和承诺。", "",
    ]
    if lines:
        for title, items in highlights(lines).items():
            if not items and title == "讨论摘录":
                continue
            draft.extend([f"## {title}", ""])
            draft.extend([s.line() for s in items] or ["未提取到明确线索。"])
            draft.append("")
    write(file_at(folder, "transcript.md"), "\n".join(transcript) + "\n", temp_dir=folder)
    write(folder / "draft.md", "\n".join(draft) + "\n")
    detail = f"{len(lines)} 段" if lines else "未识别出发言，请检查设备"
    if speakers:
        detail += f" · 约 {len(speakers)} 位{'现场' if room else '远端'}发言人"
    if not room and lines and not tracks["out"].segments:
        detail += " · 无会议声发言"
    elif lines and not tracks["mic"].segments:
        detail += " · 无麦克风发言"
    if checks is not None and lines:
        detail += f" · 双模型复核 {check['checked']}/{len(lines)} 段"
    if warnings:
        detail += " · 录音可能不完整"
    write(folder / "asr.txt", f"转写完成 · {timestamp(duration)} · {detail}")


def run(folder, follow):
    write(folder / "asr.txt", "转写中 · 正在载入本地模型")
    global np, sherpa_onnx  # Import here so runtime errors reach the GUI.
    import numpy as np
    import sherpa_onnx

    audio = folder / "audio"
    if not audio.is_dir():
        raise FileNotFoundError("找不到录音目录 audio")
    for name in ASR_FILES:
        if not (MODELS / name).is_file():
            raise FileNotFoundError(f"缺少本地模型文件 {name}")
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = native_path(MODELS / "silero_vad.onnx")
    config.silero_vad.threshold = 0.45
    config.silero_vad.min_speech_duration = 0.17
    config.silero_vad.min_silence_duration = 0.5
    config.silero_vad.max_speech_duration = 18.0
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=native_path(MODELS / "model.int8.onnx"), tokens=native_path(MODELS / "tokens.txt"),
        num_threads=2, language="auto", use_itn=True,
    )
    room = recording_mode(folder) == "room"
    # Room sessions have a single input. Ignore even a stale playback file.
    sources = {"mic": "room"} if room else {"out": "out", "mic": "mic"}
    from whisper_local import Reviewer
    reviewer = Reviewer()
    try:
        tracks = {file: Track(source, recognizer, config, reviewer) for file, source in sources.items()}
        _transcribe(folder, follow, tracks, room, reviewer)
    finally:
        reviewer.close()


def _transcribe(folder, follow, tracks, room, reviewer):
    audio = folder / "audio"
    group = tracks["mic" if room else "out"]
    write(folder / "asr.txt", "转写中 · 等待首段录音")
    warnings = []
    index = 0
    last = time.monotonic()
    while True:
        # STOP is written after the final ready marker. Read STOP first so
        # a racing shutdown can never skip a newly committed final chunk.
        finished = not follow or (folder / "STOP").exists()
        stem = f"{index:06d}"
        if (audio / f"{stem}.ready").is_file():
            for source, track in tracks.items():
                track.feed(audio / f"{stem}.{source}.wav")
            if not room and tracks["out"].duration != tracks["mic"].duration:
                raise ValueError(f"第 {index+1} 段两路录音时长不一致")
            index += 1
            last = time.monotonic()
            write(folder / "asr.txt", f"转写中 · 已处理 {timestamp(group.duration)}")
            continue
        if finished:
            break
        if time.monotonic() - last > 240:
            warnings.append("超过四分钟未收到新录音，仅处理了已保存的片段。")
            break
        time.sleep(0.4)

    if any(p.stem.isdigit() and int(p.stem) > index for p in audio.glob("*.ready")):
        raise ValueError(f"缺少片段 {index:06d}，请检查录音目录")
    if any(audio.glob("*.part")):
        warnings.append("有录音片段尚未完成保存，未纳入本次转写。")
    for track in tracks.values():
        track.finish()
    if group.segments:
        write(folder / "asr.txt", "转写中 · 正在区分" + ("现场" if room else "远端") + "发言人")
        group.identify_turns()
    def progress(done, total):
        write(folder / "asr.txt", f"本机双模型复核 · {done}/{total} 段")
    checks = reviewer.finish(progress)
    publish(folder, tracks, warnings, checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    folder = work_dir(args.folder.absolute()).resolve(strict=True)
    os.chdir(MODELS.parent)
    try:
        run(folder, args.follow)
    except Exception as exc:
        detail = " ".join(str(exc).split()) or type(exc).__name__
        write(folder / "asr.txt", "转写失败 · " + detail[:240])
        raise


if __name__ == "__main__":
    main()
