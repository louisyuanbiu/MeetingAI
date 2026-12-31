r"""Opt-in real WGC + WASAPI smoke test using only two owned windows and idle VB-CABLE.

Run runtime\python.exe -I -X utf8 tests\check_room_window.py [--keep] [--app-window].
No desktop source, real meeting client, default device, network or ASR.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np
import media
import session_layout as layout

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
PROBE = TESTS / "wetype-cable"
sys.path.insert(0, str(PROBE))
import dual_compare as signal


def run(*cmd, cwd=TESTS):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=55,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        details = result.stdout[:3000] + result.stderr[:3000]
        raise RuntimeError(f"{cmd[0]} exited with {result.returncode}\n{details.decode('utf-8', 'replace')}")
    return result.stdout


def record(stage, scope):
    win = Path(os.environ["SystemRoot"])
    net = win / "Microsoft.NET/Framework64/v4.0.30319"
    refs = ("netstandard", "WPF/UIAutomationClient", "WPF/UIAutomationTypes", "WPF/WindowsBase",
            "System.Runtime.WindowsRuntime", "System.Runtime.InteropServices.WindowsRuntime", "System.Runtime")
    sources = ("ZoomMute", "ZoomMuteLabel", "Capture", "ProcessAudio", "ZoomAudio",
               "MeetingApp", "ZoomWindow", "WindowCapture", "ScreenRecorder")
    binary = stage / "bin"
    binary.mkdir()
    exe = binary / "RoomWindowTest.exe"
    libs = ["NAudio.Core.dll", "NAudio.Wasapi.dll"]
    for name in libs + ["ffmpeg.exe"]:
        shutil.copyfile(ROOT / "bin" / name, binary / name)
    run(net / "csc.exe", "/nologo", "/codepage:65001", "/utf8output", "/optimize+", "/platform:x64",
        "/define:MEETINGAI_WINDOW_FIXTURE", f"/out:{exe}", f"/win32manifest:{ROOT / 'src/app.manifest'}",
        "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
        *(f"/r:{net / ref}.dll" for ref in refs),
        *(f"/r:{win / 'System32/WinMetadata'}/Windows.{ref}.winmd" for ref in ("Foundation", "Graphics")),
        *(f"/r:{binary / lib}" for lib in libs),
        *(ROOT / "src" / f"{src}.cs" for src in sources), TESTS / "RoomWindowTest.cs", cwd=stage)
    # Fixed synthetic speech used by the existing dual-recorder test.
    with wave.open(str(PROBE / "sample.wav"), "rb") as src, wave.open(str(stage / "probe.wav"), "wb") as dst:
        dst.setparams(src.getparams())
        dst.writeframes(src.readframes(12 * signal.RATE))
    print(run(exe, scope, cwd=stage).decode("utf-8", "replace").strip(), flush=True)


def decode(path, *args):
    return run(media.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error",
               "-i", path, *args, "-")


def check_video(path, marks=None):
    raw = decode(path, "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 198, 352, 3)
    palette = np.array([[36, 192, 98], [36, 110, 220], [235, 186, 40], [12, 195, 190]])
    center = np.median(frames[:, 60:140, 90:260], axis=(1, 2))
    distances = np.abs(center[:, None] - palette).max(axis=2)
    index = distances.argmin(axis=1)
    count = np.bincount(index, minlength=4)
    r, g, b = np.moveaxis(frames, -1, 0)
    leaked = np.count_nonzero((r > 185) & (g < 70) & (b > 175))
    bars = frames[:, 16, 10:210:5].mean(axis=2)
    contrast = (bars[:, 1::2] - bars[:, ::2]).mean(axis=1)
    print(f"{path.suffix} frames={len(frames)}, slide counts={count}, "
          f"magenta pixels={leaked}, min bar contrast={min(contrast):.1f}")
    assert np.all(distances.min(axis=1) < 40) and np.all(np.diff(index) >= 0)
    assert np.all(count >= [1, 28, 15, 32]) and leaked == 0 and min(contrast) > 170
    if marks is not None:
        # Sample the muxed presentation timeline including any initial WGC delay.
        raw = decode(path, "-map", "0:v:0", "-vf", "fps=10:start_time=0,crop=2:2:176:98",
                     "-pix_fmt", "rgb24", "-f", "rawvideo")
        pixels = np.frombuffer(raw, np.uint8).reshape(-1, 4, 3)[:, 0]
        slides = np.abs(pixels[:, None] - palette).max(axis=2).argmin(axis=1)
        edges = np.array([np.flatnonzero(slides == v)[0] / 10 for v in (2, 3)])
        errors = edges - np.array(list(map(float, marks.read_text().split())))
        print("MP4 slide timestamps vs mic pause/resume (seconds):", errors)
        assert max(abs(errors)) < .5


def check_audio(stage, audio, label):
    pause, resume = map(float, (stage / "marks.txt").read_text().split())
    ref = signal.envelope(signal.pcm(stage / "probe.wav"))
    offset, observed = signal.align(ref, audio)
    t = np.arange(len(ref)) / 100 + offset / signal.RATE
    muted = (t > pause + .30) & (t < resume - .30)
    scores = []
    for region in (t < pause - .45, t > resume + .45):
        a, b = ref[region], observed[region]
        scores.append(round(float(a @ b / max(np.linalg.norm(a) * np.linalg.norm(b), 1)), 4))
    print(f"{label} audio {len(audio) / signal.RATE:.2f}s, envelope agreement before/after={scores}, "
          f"pause peak RMS={observed[muted].max():.2f} vs probe {ref[muted].max():.2f}")
    assert min(scores) > .93 and ref[muted].max() > 400 and observed[muted].max() < 10


def validate(stage, keep, scope):
    session = next((stage / "录音记录").iterdir())
    work = layout.work_dir(session)
    audio = work / "audio"
    assert layout.room_video(work) == scope and (audio / "000000.ready").is_file()
    assert [p.name for p in audio.glob("*.wav")] == ["000000.mic.wav"]
    check_audio(stage, signal.pcm(audio / "000000.mic.wav"), "WAV")
    check_video(work / "screen.mkv")
    warnings = media.assemble(work)
    assert not warnings, warnings
    video = session / media.VIDEO
    assert (session / media.AUDIO).is_file() and video.is_file()
    check_video(video, stage / "marks.txt")
    aac = decode(video, "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-f", "s16le")
    check_audio(stage, np.frombuffer(aac, "<i2"), "MP4")
    if keep:
        output = Path(tempfile.mkdtemp(prefix="room-window-result-", dir=TESTS))
        shutil.copytree(stage, output, dirs_exist_ok=True, ignore=shutil.ignore_patterns("bin"))
        print("Synthetic session saved to", output / session.relative_to(stage))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="keep validated synthetic session under tests")
    parser.add_argument("--app-window", action="store_true", help="use the application-window filter on our test HWND")
    args = parser.parse_args()
    scope = "window" if args.app_window else "zoom"
    with tempfile.TemporaryDirectory(prefix="room-window-", dir=TESTS) as temporary:
        record(Path(temporary), scope)
        validate(Path(temporary), args.keep, scope)
