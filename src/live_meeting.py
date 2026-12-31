"""One recording's live notes. UI files are never read as model evidence."""
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import time

import learning
import live_codex
from live_pictures import LivePictures
import online
from relisten_audio import read_committed
from transcribe import write

MODES = ("combined", "audio")
STEP = live_codex.SECONDS


def _clock(seconds):
    return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"


def _running(pid):
    """A crashed recorder cannot keep an upload worker alive."""
    if not 0 < pid < 2**32:
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 258
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def update(folder, state, message):
    write(folder / "live-status.txt", message)
    write(folder / "live-state.txt", state)


class LiveSession:
    def __init__(self, folder, root):
        self.folder = Path(folder)
        self.root = root
        self.mode = learning.read(folder / "summary-mode.txt")
        self.source = learning.read(folder / "audio-mode.txt")
        self.pictures = LivePictures(folder, self.mode, self.source)
        self.exe = None
        self.records = []
        self.models = set()
        self.hashes = []
        self.notes = []
        self.manual = False
        self.owner = 0

    def allowed(self):
        f = self.folder
        return (self.mode in MODES and self.source in ("zoom", "teams", "tencent", "feishu", "device", "room")
                and learning.in_library(f, self.root)
                and learning.read(f/"live-mode.txt") == self.mode
                and learning.read(f/"summary-mode.txt") == self.mode
                and learning.read(f/"audio-mode.txt") == self.source
                and not (f/"warning.txt").exists())

    def status(self, state, message):
        update(self.folder, state, message)

    def hold(self, message):
        self.manual = True
        self.exe = None
        self.status("manual", message)

    def connect(self):
        self.status("checking", "正在检查 Codex 连接，录音保存在本机。")
        try:
            self.exe = live_codex.probe()
        except Exception:
            self.hold("Codex 暂不可用。录音继续保存在本机，手动开始后会补齐未整理的片段。")
            return
        self.manual = False
        self.status("live", "Codex 已连接，每 30 秒结合发言筛选共享画面。" if self.pictures.active else
                    "Codex 已连接。每录满 30 秒整理一次，结果会显示在这里。")

    def next_batch(self):
        f = self.folder
        start = len(self.hashes) * STEP
        clips = []
        for i in range(len(self.hashes), len(self.hashes)+4):
            if (f/"STOP").exists():
                return
            clip = read_committed(f, i)
            if clip is None:
                break
            clips.append(clip)
        if not clips or (f/"STOP").exists():
            return
        if not self.allowed() or not _running(self.owner):
            self.hold("录制状态已变化，已暂停在线整理。")
            return
        end = start + len(clips)*STEP
        context = "\n".join(record.text for record in self.records[-6:])
        visuals = self.pictures
        batch = []
        if visuals.active:
            self.status("listening", f"正在筛选 {_clock(start)} 至 {_clock(end)} 的共享画面。")
            try:
                batch = visuals.sample(start,end)
            except Exception:
                # A damaged or still-buffering video must not stop the microphone.
                visuals.warning = "本段暂未取得可用画面，先整理发言。"
        if (f/"STOP").exists() or not self.allowed() or not _running(self.owner):
            return
        images = visuals.submit(batch) if batch else []
        carry = {"room": True} if self.source == "room" and visuals.active else {}
        if visuals.recurring and visuals.allowed():
            carry["recurring"] = visuals.recurring
        if images:
            self.status("listening", f"Codex 正在核对 {_clock(start)} 至 {_clock(end)} 的发言和 {len(images)} 张画面。")
            rows, model, brief = live_codex.hear_with_images(self.exe, clips, start, context, images, **carry)
            visuals.accept(batch, brief, len(self.records), len(rows))
        else:
            evidence = "发言和已展示的画面" if "recurring" in carry else "发言"
            self.status("listening", f"Codex 正在整理 {_clock(start)} 至 {_clock(end)} 的{evidence}。")
            rows, model, brief = live_codex.hear(self.exe, clips, start, context, **carry)
        if brief:
            card = dict(start=_clock(start), end=_clock(end), **brief)
            write(f/"live-notes.json", json.dumps(self.notes+[card], ensure_ascii=False))
            self.notes.append(card)
        self.hashes.extend(hashlib.sha256(blob).digest() for blob in clips)
        self.records.extend(rows)
        self.models.add(model)
        extra = visuals.warning or ("" if brief else "本段没有新的要点。")
        if visuals.kept and not extra:
            extra = f"本场已选入 {len(visuals.kept)} 张关键画面。"
        self.status("live", f"已整理至 {_clock(end)}。" + extra)

    def run(self):
        f = self.folder
        owner = learning.read(f/"live-owner.txt")
        if not self.allowed() or not owner.isdecimal():
            self.hold("无法确认本场实时整理设置，请在会后手动整理。")
            return
        self.owner = int(owner)
        # A second start can never undo a previous offline decision.
        if learning.read(f/"live-state.txt") not in ("", "checking"):
            self.hold("上一次实时整理已停止，等待手动开始。")
            return
        if (f/"STOP").exists() and not learning.regular(f/"AUTO_AUDIO"):
            self.hold("录制已中断，未继续发送。")
            return
        if not (f/"STOP").exists() and not _running(self.owner):
            self.hold("录音笔已关闭，已停止在线整理。")
            return
        self.connect()
        while not (f/"STOP").exists():
            if not _running(self.owner) or not self.allowed():
                if (f/"STOP").exists():
                    break
                self.hold("录制中断，未继续发送。")
                return
            if self.manual:
                trigger = f/"LIVE_RESUME"
                if learning.read(trigger) == "resume":
                    trigger.unlink()
                    if not (f/"STOP").exists():
                        self.connect()
            else:
                try:
                    self.next_batch()
                except Exception:
                    self.hold("本次在线整理未完成。已暂停发送，录音继续保存在本机。")
            time.sleep(.5)
        if (self.manual and learning.regular(f/"LIVE_RESUME")
                and learning.read(f/"LIVE_RESUME") == "resume" and learning.regular(f/"AUTO_AUDIO")
                and self.allowed()):
            (f/"LIVE_RESUME").unlink()
            self.connect()
        if not self.manual:
            self.status("finishing", "正在核对剩余录音，准备最终纪要。")

    def checked_prefix(self, audio):
        """Only reuse in-memory notes for the exact same committed audio bytes."""
        if self.manual or not self.exe or not self.allowed() or audio.duration < len(self.hashes)*STEP:
            raise online.Unavailable("本场实时整理未完成，请手动整理。")
        for i, digest in enumerate(self.hashes):
            if hashlib.sha256(audio.read_clip(i*STEP, (i+1)*STEP)).digest() != digest:
                raise online.Unavailable("录音片段已变化，无法复用实时要点。")
        return len(self.hashes)*STEP, list(self.records), set(self.models)
