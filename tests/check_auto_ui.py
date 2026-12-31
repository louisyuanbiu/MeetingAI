"""Click through the WinForms handoff offline, without touching the installed recorder."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
WIN = Path(os.environ["SystemRoot"])
NET = WIN / "Microsoft.NET/Framework64/v4.0.30319"
HIDDEN = subprocess.CREATE_NO_WINDOW

STUB = """# MEETINGAI OFFLINE UI STUB
import msvcrt
import os
from pathlib import Path
import sys
import time

session = Path(sys.argv[1]).resolve()
assert session.parents[2] == Path(__file__).resolve().parents[1] / 'tests'
assert session.name == '会议数据' and (session/'.layout-v1').read_bytes() == b'MeetingAI/1'
assert sys.argv[2:] in (['--follow'], ['--follow','--live'])
with (session/'worker.lock').open('a+b') as guard:
    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    mode = (session/'summary-mode.txt').read_text(encoding='utf-8-sig').strip()
    assert ('--live' in sys.argv[2:]) == (mode in ('audio','combined'))
    marker = session/'AUTO_AUDIO'
    agent = session/'AUTO_AGENT'
    stop = session/'STOP'
    assert not marker.exists() and not agent.exists() and not stop.exists()
    (session/'state.txt').write_text('asr')
    (session/'stub.ready').touch()
    deadline = time.monotonic() + 14
    while not stop.exists():
        assert time.monotonic() < deadline
        time.sleep(.01)
    interrupted = os.environ["MEETINGAI_TEST_FAULT"] == "1"
    assert marker.exists() == (mode in ('audio','combined') and not interrupted)
    if mode == 'combined':
        assert marker.read_text(encoding='utf8') == 'combined'
        assert (session/'room-video.txt').read_text(encoding='utf-8-sig') == 'desktop'
    external = mode in ('workbuddy', 'claude')
    assert agent.exists() == (external and not interrupted)
    if agent.exists():
        assert agent.read_text(encoding='utf-8') == mode
        agent.unlink()
    assert (session/'audio/000000.ready').is_file()
    assert not (session/'audio/000000.out.wav').exists()
    assert (session/'screen.mkv').exists() == (mode == 'combined')
    marker.unlink(missing_ok=True)
    if not interrupted:
        (session.parent/'会议纪要.html').write_text('<html>fixture</html>')
        (session.parent/'逐字稿.md').write_text('room transcript')
        (session/'summary-source.txt').write_text('audio' if mode=='combined' else mode)
    (session/'state.txt').write_text(('agent_waiting' if external else 'audio_failed') if interrupted else 'done')
    (session/'stub.done').write_text(mode)
"""


def run(args, cwd, **options):
    result = subprocess.run(args, cwd=cwd, capture_output=True, creationflags=HIDDEN,
                            timeout=20, **options)
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
    if result.returncode:
        raise RuntimeError(output or f"{args[0]} exited with {result.returncode}")
    if output:
        print(output)


def check(stage):
    for name in ("runtime", "src", "bin", "tests/mock"):
        (stage / name).mkdir(parents=True)
    for name in ("python.exe", "python312.dll", "python312._pth", "python312.zip",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copyfile(ROOT / "runtime" / name, stage / "runtime" / name)
    (stage / "src/pipeline.py").write_text(STUB, encoding="utf-8")
    shutil.copyfile(ROOT / "bin/ffmpeg.exe", stage / "bin/ffmpeg.exe")
    (stage / "tests/mock/000000.ready").touch()
    (stage / "tests/mock/000000.mic.wav").write_bytes(b"placeholder")
    app = stage / "bin/UITest.exe"
    refs = ["/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll", f"/r:{NET}/netstandard.dll"]
    refs.extend(f"/r:{NET}/{name}.dll" for name in
                ("System.Runtime.WindowsRuntime", "System.Runtime.InteropServices.WindowsRuntime",
                 "System.Runtime"))
    refs.extend(f"/r:{WIN}/System32/WinMetadata/Windows.{name}.winmd"
                for name in ("Foundation", "Graphics"))
    files = [ROOT / "src" / (name + ".cs") for name in
             ("MeetingApp", "ZoomWindow", "WindowCapture", "ScreenRecorder",
              "Design", "Session", "LivePanel", "Recorder", "Reader")]
    run([NET / "csc.exe", "/nologo", "/codepage:65001", "/platform:x64", "/utf8output",
         "/define:MEETINGAI_VIDEO_FIXTURE,MEETINGAI_WINDOW_FIXTURE", f"/out:{app}", *refs, *files, TESTS / "UITest.cs"],
        stage)
    run([app,"--layout"], stage)
    run([app,"--relisten"], stage)
    for mode in ("desktop", "local", "codex", "visual", "audio", "interrupted", "combined",
                 "workbuddy", "workbuddy-visual", "claude", "claude-visual", "workbuddy-interrupted"):
        external = mode.startswith(("workbuddy", "claude"))
        if external:
            (stage/"options.txt").write_text(mode.removesuffix("-interrupted") + "\nzoom\nzoom", encoding="utf-8")
        env = dict(os.environ, MEETINGAI_TEST_AUDIO=str(int(mode in ("audio", "interrupted"))),
                   MEETINGAI_TEST_AGENT=str(int(external)),
                   MEETINGAI_TEST_COMBINED=str(int(mode in ("combined","desktop"))),
                   MEETINGAI_TEST_FAULT=str(int(mode.endswith("interrupted"))),
                   MEETINGAI_TEST_VISUAL=str(int(mode == "visual")),
                   MEETINGAI_TEST_CODEX=str(int(mode != "local")), MEETINGAI_TEST_ZOOM="0")
        run([app, "--auto-audio", mode], stage, env=env)
    # Repeat the live host test under the same Windows DPI policy as the installed app.
    aware = stage / "bin/UITestDpi.exe"
    run([NET / "csc.exe", "/nologo", "/codepage:65001", "/platform:x64", "/utf8output",
         "/define:MEETINGAI_VIDEO_FIXTURE,MEETINGAI_WINDOW_FIXTURE", f"/out:{aware}",
         f"/win32manifest:{ROOT/'src/app.manifest'}", *refs, *files, TESTS / "UITest.cs"], stage)
    run([aware, "--auto-audio", "combined"], stage,
        env=dict(env, MEETINGAI_TEST_AGENT="0", MEETINGAI_TEST_COMBINED="1", MEETINGAI_TEST_FAULT="0"))
    shutil.copyfile(stage / "tests/auto-audio-idle.png", TESTS / "auto-audio-idle.png")
    for name in ("auto-workbuddy-idle.png", "auto-claude-idle.png", "room-window-idle.png", "room-screen-picker.png",
                 "room-app-idle.png","room-desktop-idle.png"):
        shutil.copyfile(stage / "tests" / name, TESTS / name)
    shutil.copyfile(stage / "tests/auto-combined-idle.png", TESTS / "auto-combined-idle.png")
    shutil.copyfile(stage / "tests/live-in-recorder.png", TESTS / "live-in-recorder.png")
    shutil.copyfile(stage / "tests/live-recorder-waiting.png", TESTS / "live-recorder-waiting.png")


if __name__ == "__main__":
    with TemporaryDirectory(dir=TESTS, prefix="auto-ui-") as temp:
        work = Path(temp).resolve()
        assert work.parent == TESTS and work.name.startswith("auto-ui-")
        check(work)
