"""Mapping between the recorder's private work directory and its public results."""
from pathlib import Path
import re
import stat


DATA = "会议数据"
MARKER = ".layout-v1"
VERSION = b"MeetingAI/1"
SESSION = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:_\d+)?")
PUBLIC = {"transcript.md": "逐字稿.md", "会议纪要.html": "会议纪要.html",
          "会议录音.m4a": "会议录音.m4a", "会议录像.mp4": "会议录像.mp4"}
APPLICATIONS = {"zoom": "Zoom", "teams": "Teams", "tencent": "腾讯会议", "feishu": "飞书会议"}
_ROOM_SOURCES = {"window": "指定应用窗口", "desktop": "整个桌面",
                 **{app: name+" 窗口" for app, name in APPLICATIONS.items()}}


def _check_data(path):
    """Only an ordinary marked child of a timestamped session may address its parent."""
    if (not SESSION.fullmatch(path.parent.name) or path.drive.startswith("\\\\")
            or ".." in path.parts or path.resolve(strict=True) != path.absolute()):
        raise ValueError("会议数据目录位置异常")
    for folder in (path.parent,path):
        info = folder.lstat()
        if (not stat.S_ISDIR(info.st_mode) or
                getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("会议数据目录不能使用链接")
    flag = path/MARKER
    info = flag.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(VERSION)
            or getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or flag.read_bytes() != VERSION):
        raise ValueError("会议数据目录标记无效")


def work_dir(folder):
    """Accept a session selected from Explorer, a worker path, or a legacy flat session."""
    path = Path(folder)
    if path.name == DATA:
        _check_data(path)
        return path
    candidate = path/DATA
    try:
        candidate.lstat()
    except FileNotFoundError:
        return path
    _check_data(candidate)
    return candidate


def public_dir(folder):
    path = Path(folder)
    if path.name != DATA:
        return path
    _check_data(path)
    return path.parent


def session_name(folder):
    return public_dir(folder).name


def file_at(folder, name):
    """Map only known output names. Temporary and backup files stay in the work tree."""
    path = Path(folder)
    if path.name == DATA and name in PUBLIC:
        return public_dir(path)/PUBLIC[name]
    return path/name


def transcript_link(folder):
    return "../逐字稿.md" if Path(folder).name == DATA else "transcript.md"


def room_video_label(source):
    """Fixed local labels only. Never echo a window title, handle or device path."""
    if re.fullmatch(r"\\\\\.\\DISPLAY[0-9]+", source):
        return "所选显示器"
    return _ROOM_SOURCES.get(source, "")


def _source_setting(folder, name):
    path = Path(folder) / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ""
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 32
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("录屏来源标记无效")
    return path.read_text(encoding="utf-8-sig").strip()


def room_video(folder):
    """Only an explicitly paired room screen selection can supply pictures.

    Old room sessions may contain stale video-mode.txt, screen or frame files.
    A raw recording path, legacy directory or video file alone is not consent.
    """
    try:
        source = _source_setting(folder, "room-video.txt")
        if (room_video_label(source) and _source_setting(folder, "audio-mode.txt") == "room"
                and _source_setting(folder, "video-mode.txt") == source):
            return source
    except (OSError, ValueError):
        pass
    return ""


def video_allowed(folder, audio=None, video=None, *, legacy=False):
    """Enforce the room pairing even after partial changes to saved settings.

    Only readers of old, non-room exports can opt into missing video-mode.txt.
    Never reinterpret a room marker as permission for an online recording.
    """
    try:
        if audio is None:
            audio = _source_setting(folder, "audio-mode.txt")
        if video is None:
            video = _source_setting(folder, "video-mode.txt")
        if video == "off" or (not video and not legacy):
            return False
        if audio == "room":
            return bool(video and room_video(folder) == video)
        if video in ("window", "desktop"):
            return False
        try:
            (Path(folder)/"room-video.txt").lstat()
        except FileNotFoundError:
            return True
    except (OSError, ValueError):
        pass
    return False
