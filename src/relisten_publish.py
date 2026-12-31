"""Publish a complete audio-based edition while holding the meeting's worker.lock."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile

import online
import report
from audio_layout import clean_figures
from session_layout import file_at, session_name, work_dir

# Never replace recording preferences, raw media, local transcripts, or ASR review.
DOCUMENTS = ("会议纪要.md", "会议纪要.html")
FILES = ("summary.json", "summary-model.txt", "summary-source.txt",
         "summary-warning.txt", "visual-count.txt", "visual-warning.txt",
         "minutes.txt", *DOCUMENTS, "state.txt")  # Publish "done" only after HTML.
BACKUPS = "纪要备份"
STAMP = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}")


def _directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("纪要目录不可用")
    return path


def _file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("纪要文件类型异常")
    return True


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _commit(folder, stage, *, prior_status=None):
    """Stage *all* previous files on the same volume before the first replace.

    Complete a durable snapshot before touching the visible files so even an
    interruption or a locked rollback target leaves an independent undo copy.
    """
    archive = folder / BACKUPS
    archive.mkdir(exist_ok=True)
    _directory(archive)
    previous = stage / "previous"
    previous.mkdir()
    hashes = {}
    # Resolve once so the snapshot, commit and rollback use the same files.
    # Backup manifests retain the original relative names in both layouts.
    targets = {name: file_at(folder, name) for name in FILES}
    for name in FILES:
        if _file(targets[name]):
            # Transcript workers put progress in these two files before the
            # new edition is ready. Undo must not revive an in-progress job.
            if prior_status and name in ("state.txt", "minutes.txt"):
                (previous / name).write_text(prior_status[name], encoding="utf-8")
            else:
                shutil.copyfile(targets[name], previous / name)
            hashes[name] = _digest(previous / name)
    (previous / "manifest.json").write_text(json.dumps(hashes, ensure_ascii=False), encoding="utf-8")
    archived = any(name in hashes for name in DOCUMENTS)
    if archived:
        previous = previous.rename(archive / datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    changed = []
    try:
        for name in FILES:
            if _file(stage / name):
                (stage / name).replace(targets[name])
            elif name in hashes:
                targets[name].unlink()
            else:
                continue
            changed.append(name)
    except BaseException:
        rollback_error = None
        for name in reversed(changed):
            try:
                if name in hashes:
                    shutil.copyfile(previous / name, stage / name)
                    (stage / name).replace(targets[name])
                else:
                    targets[name].unlink(missing_ok=True)
            except OSError as exc:
                rollback_error = exc
        if rollback_error:
            raise rollback_error
        if archived:
            previous.rename(stage / "previous")
        raise


def publish(folder, data, model, records, *, frames=None, visual_warning=""):
    """Use audio segment ids as refs. They do not align with transcript ids."""
    folder = _directory(work_dir(folder))
    if not records or not model.strip() or not any(data.get(key) for key in online.GROUPS):
        raise ValueError("原音整理结果为空")
    evidence = []
    for r in records:
        if not re.fullmatch(report.CLOCK, r.clock) or not r.text.strip():
            raise ValueError("原音片段信息不完整")
        evidence.append(dict(clock=r.clock, speaker=r.speaker, text=r.text))
    allowed = set(range(1, len(records)+1))
    picked = None
    if frames is not None:
        import vision
        from relisten_audio import screen_scope
        if screen_scope(folder) is None:
            raise ValueError("本场不使用录屏")
        pictures = vision.check_files(folder, frames) if data.get("visuals") else {}
        picked = vision.extract_visuals(data, set(pictures), pictures, allowed)
    doc = online.validate(data, allowed, {r.speaker for r in records},
                          screen_ids=set(picked) if picked else None)
    if picked is not None:
        doc["visuals"] = sorted(picked.values(), key=lambda row: row["sec"])
    figures = clean_figures(data, records)
    if figures:
        doc["figures"] = figures
    doc["audio_evidence"] = evidence
    # Reuse the normal Markdown format, retaining the original recording warnings.
    header = []
    start = re.fullmatch(r"(\d{4}-\d\d-\d\d)_(\d\d-\d\d-\d\d)(?:_\d+)?", session_name(folder))
    if start:
        header.append(start[1] + " " + start[2].replace("-", ":"))
    for file in report.WARNINGS:
        if file not in ("summary-warning.txt", "visual-warning.txt"):
            warning = report.read(folder, file)
            if warning:
                header.append("> " + warning)
    if visual_warning:
        header.append("> " + visual_warning)
    markdown = online.markdown(doc, model, records, header).replace(
        "\nCodex 图文整理 · ", "\nCodex 原音图文整理 · ", 1).replace(
        "时间标注对应原始发言或录屏画面。", "时间标注指向原音片段或录屏画面。", 1).replace(
        "\nCodex 在线整理 · ", "\nCodex 原音整理 · ", 1).replace(
        "时间标注对应原始发言。", "时间标注指向原音片段。本机逐字稿保留供对照。", 1)
    outputs = {
        DOCUMENTS[0]: markdown, "summary-source.txt": "audio",
        "summary-model.txt": model, "state.txt": "done",
        "summary.json": json.dumps(doc, ensure_ascii=False, indent=2),
        "minutes.txt": "纪要完成 · Codex 原音图文整理" if picked else "纪要完成 · Codex 原音整理",
        "visual-count.txt": str(len(picked or {})), "summary-warning.txt": "", "visual-warning.txt": visual_warning,
    }
    with tempfile.TemporaryDirectory(dir=folder, prefix=".relisten-") as tmp:
        stage = Path(tmp)
        for name, text in outputs.items():
            (stage / name).write_text(text, encoding="utf-8", newline="\n")
        report.render(folder, doc, "audio", output_dir=stage)
        if not all(_file(stage / name) and (stage / name).stat().st_size for name in DOCUMENTS):
            raise ValueError("纪要文件不完整")
        _commit(folder, stage)


def restore(folder):
    """Undo the last replacement, first backing up the current edition."""
    folder = _directory(work_dir(folder))
    archive = _directory(folder / BACKUPS)
    versions = sorted(p for p in archive.iterdir() if STAMP.fullmatch(p.name))
    if not versions:
        raise ValueError("尚无可恢复的纪要")
    source = _directory(versions[-1])
    manifest = source / "manifest.json"
    if not _file(manifest) or manifest.stat().st_size > 8192:
        raise ValueError("备份清单缺失或无效")
    hashes = json.loads(manifest.read_text(encoding="utf-8"))
    if (not isinstance(hashes, dict) or not set(hashes).issubset(FILES)
            or not any(name in hashes for name in DOCUMENTS)):
        raise ValueError("备份清单内容无效")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".relisten-") as tmp:
        stage = Path(tmp)
        for name, expected in hashes.items():
            if not _file(source / name):
                raise ValueError("备份文件缺失")
            shutil.copyfile(source / name, stage / name)
            if _digest(stage / name) != expected:
                raise ValueError("备份内容已变化，未恢复")
        _commit(folder, stage)
