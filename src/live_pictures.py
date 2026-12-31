"""Session-local screen candidates. Only the recorder's current video is eligible."""
import hashlib
import math
from pathlib import Path
import stat
import tempfile

import learning
import vision
from relisten_audio import screen_scope
from session_layout import file_at


MAX_JPEG = vision.MAX_JPEG
MAX_BATCH = 10 * 1024 * 1024


def _clock(sec):
    n = int(sec)
    return f"{n//3600:02}:{n//60%60:02}:{n%60:02}"


def _directory(folder):
    path = folder/"live-frames"
    path.mkdir(exist_ok=True)
    if (path.resolve() != path or not path.is_dir() or
            getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("invalid live screenshot directory")
    return path


def _save(folder, idx, content):
    path = _directory(folder)
    name = path/f"frame-{idx:04d}.jpg"
    # Rename after close. A reader can never see a partially written JPEG.
    with tempfile.TemporaryDirectory(dir=path,prefix=".write-") as tmp:
        part = Path(tmp)/"image.jpg"
        part.write_bytes(content)
        part.rename(name)
    return name


class LivePictures:
    def __init__(self, folder, mode, source):
        self.folder = Path(folder)
        self.source = source
        self.video = learning.read(folder/"video-mode.txt")
        self.active = (mode == "combined" and screen_scope(folder) == (source, self.video)
                       and learning.read(folder/"live-visual.txt") == "on")
        self.sent = 0
        self.seen = []
        self.digests = set()
        self.kept = []
        self.descriptions = {}
        self.recurring = []
        self.warning = ""

    def allowed(self):
        f = self.folder
        return (self.active and learning.read(f/"live-visual.txt") == "on"
                and screen_scope(f) == (self.source, self.video)
                and learning.read(f/"live-mode.txt") == "combined"
                and learning.read(f/"summary-mode.txt") == "combined")

    def sample(self, start, end):
        self.warning = ""
        self.recurring = []
        if not self.allowed() or (self.folder/"STOP").exists():
            return []
        import live_frames
        matches = []
        rows = live_frames.select(self.folder, start, end, self.seen, vision.MAX_IMAGES, matched=matches)
        # Do not guess that the last slide is still on screen. Only carry
        # captions for distinct pages positively matched in this time window.
        self.recurring = [self.descriptions[id(s)] for s in matches if id(s) in self.descriptions][:vision.MAX_IMAGES]
        batch, size, unique = [], 0, set()
        for row in rows[:vision.MAX_IMAGES]:
            sec, photo = row["sec"], row["jpeg"]
            if (not math.isfinite(sec) or not start <= sec < end or not isinstance(photo, bytes)
                    or len(photo)>MAX_JPEG or not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9")
                    or size + len(photo)>MAX_BATCH):
                continue
            digest = hashlib.sha256(photo).digest()
            if digest in self.digests or digest in unique:
                continue
            unique.add(digest)
            size += len(photo)
            batch.append(dict(id=self.sent+len(batch)+1, sec=round(sec,3), jpeg=photo, signature=row["signature"]))
        return batch

    def submit(self, batch):
        # IDs never restart at a batch boundary. Only a fresh, ordered batch
        # can be submitted. The attachment bounds apply to one request only.
        if (not self.allowed() or (self.folder/"STOP").exists() or not 0 < len(batch) <= vision.MAX_IMAGES
                or any(row["id"] != n for n, row in enumerate(batch, self.sent+1))):
            return []
        self.sent += len(batch)
        return [dict(id=row["id"],sec=row["sec"],jpeg=row["jpeg"]) for row in batch]

    def accept(self, batch, brief, offset, count):
        """Map the model's opaque ids back to bytes, filenames and times we control."""
        indexed = {item["id"]:item for item in batch}
        accepted = []
        # Remember even pages the model chose not to display. A repeated
        # gallery, blank page or irrelevant slide should not cost another call.
        for row in batch:
            self.seen.append(row["signature"])
            self.digests.add(hashlib.sha256(row["jpeg"]).digest())
        for picture in brief.pop("pictures", []):
            idx = picture.get("id")
            if type(idx) is not int or idx not in indexed:
                continue
            row = indexed.pop(idx)
            try:
                name = _save(self.folder,idx,row["jpeg"])
            except (OSError, ValueError):
                self.warning = "部分实时截图无法保存。"
                continue
            refs = [r+offset for r in picture.get("refs",[]) if type(r) is int and 1<=r<=count][:5]
            meta = dict(id=idx, title=picture["title"],caption=picture["caption"],
                        discussion=picture.get("discussion","") if refs else "",refs=refs)
            self.descriptions[id(row["signature"])] = dict(title=meta["title"], caption=meta["caption"])
            self.kept.append((row["sec"], name, hashlib.sha256(row["jpeg"]).digest(), meta))
            accepted.append(dict(meta,clock=_clock(row["sec"])))
        if accepted:
            brief["pictures"] = sorted(accepted,key=lambda p:p["clock"])

    def final_frames(self, status):
        """Re-use only captured, verified images. Supplement with missing scenes and the short tail."""
        import keyframes
        f = self.folder
        if not self.allowed():
            return [], {}, "画面范围已发生变化，本次仅使用原音。"
        status("正在核对实时截图与剩余录像")
        warnings = []
        with tempfile.TemporaryDirectory(dir=f,prefix=".live-final-") as tmp:
            pending = []
            for sec, name, digest, meta in self.kept:
                try:
                    if (name.parent != _directory(f) or not learning.regular(name) or name.stat().st_size>MAX_JPEG):
                        raise ValueError("changed screenshot")
                    blob = name.read_bytes()
                    if hashlib.sha256(blob).digest()!=digest:
                        raise ValueError("changed screenshot")
                    target = Path(tmp)/name.name
                    target.write_bytes(blob)
                    pending.append((sec,target,meta))
                except (ValueError,OSError):
                    if not warnings:
                        warnings.append("部分实时截图已变更，未纳入最终版。")
            if learning.regular(file_at(f,"会议录像.mp4")):
                try:
                    supplement = keyframes.extract(f,exclude=self.seen)
                    for row in supplement:
                        pending.append((row["sec"], row["path"], None))
                except Exception:
                    warnings.append("未能补充会后截图。")
            if not pending:
                return [], {}, "".join(warnings)+"未选出可用的共享画面，已按原音整理。"
            # Normalize the two sources to the same validated path layout used for
            # manual reports and on-device terminology learning.
            stage = Path(tmp)/"frames"
            stage.mkdir()
            shots, cached = [], {}
            for n,(sec,path,meta) in enumerate(sorted(pending,key=lambda item:item[0]),1):
                if not learning.regular(path) or path.stat().st_size>MAX_JPEG:
                    raise ValueError("invalid frame")
                destination = stage/f"frame-{n:04d}.jpg"
                destination.write_bytes(path.read_bytes())
                shots.append((sec,destination))
                if meta is not None:
                    cached[n] = dict(meta,id=n,sec=sec)
            if not self.allowed():
                return [], {}, "画面范围已发生变化，本次仅使用原音。"
            return keyframes._publish(f,shots),cached,"".join(warnings)
