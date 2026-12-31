r"""Offline WebView2 checks. Run runtime\python.exe -I -X utf8 tests\check_playback_seek.py [app.exe [old_report.py]]."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
BIN = ROOT / "bin"
sys.path.insert(0, str(ROOT / "src"))
import report


def fixtures(root, old=None):
    # The same silent recording is played in every positive case. Neither
    # microphone nor desktop capture is involved.
    audio = root / "会议录音.m4a"
    video = root / "会议录像.mp4"
    subprocess.run([BIN / "ffmpeg.exe", "-nostdin", "-loglevel", "error",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=5",
                    "-map", "0:a", "-t", "50", "-c:a", "aac", audio,
                    "-map", "1:v", "-t", "50", "-c:v", "libx264", "-pix_fmt", "yuv420p", video],
                   check=True)
    doc = dict(title="回放测试", overview="合成测试数据",
               audio_evidence=[dict(clock="00:00:15", speaker="我", text="合成测试。")],
               topics=[dict(title="定位", summary="合成测试。", refs=[1])])
    for name in ("audio", "both", "legacy", "empty"):
        folder = root / name
        folder.mkdir()
        (folder / "transcript.md").write_text("- [00:00:15] 我　合成测试。\n", encoding="utf-8")
        if name != "empty":
            shutil.copy2(audio, folder)
        if name == "both":
            shutil.copy2(video, folder)
        if name == "legacy":
            if old:
                path = runpy.run_path(str(old))["render"](folder, None, "extract")
            else:
                # A portable archive fixture for checkouts without the old renderer.
                path = folder / "会议纪要.html"
                path.write_text('''<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; media-src 'self' file:">
<aside id="source"><div class="media"><audio controls src="会议录音.m4a"></audio>
<p id="media-msg" hidden></p></div></aside>''', encoding="utf-8")
            # Exercise archives from before or after seek controls were introduced.
            assert "playback-rate" not in path.read_text(encoding="utf-8")
            original = path.read_bytes()
        elif name == "audio":
            report.render(folder, doc, "audio")
        else:
            report.render(folder, None, "extract")
    return original


def compile_test(folder):
    # AppDomain.BaseDirectory also determines Session.Root. Keep all app
    # preferences, test data and the WebView2 profile inside the temp directory.
    folder.mkdir()
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    exe = folder / "PlaybackSeekTest.exe"
    libraries = ["Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"]
    for name in libraries + ["WebView2Loader.dll"]:
        shutil.copy2(BIN / name, folder)
    subprocess.run([framework / "csc.exe", "/nologo", "/platform:x64", "/codepage:65001",
                    "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                    "/r:" + str(framework / "netstandard.dll"), *("/r:" + name for name in libraries),
                    "/out:" + str(exe), TESTS / "PlaybackSeekTest.cs"], cwd=folder, check=True)
    return exe


def main():
    app = Path(sys.argv[1]).resolve(strict=True) if len(sys.argv) > 1 else BIN / "MeetingAI.exe"
    root = Path(tempfile.mkdtemp(dir=TESTS, prefix="playback-"))
    try:
        exe = compile_test(root / "bin")
        original = fixtures(root, Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else None)
        env = dict(os.environ, WEBVIEW2_USER_DATA_FOLDER=str(root / "profile"),
                   WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--disable-background-networking --disable-component-update")
        for mode in ("test", "reopen"):
            test = subprocess.run([exe, app, mode], cwd=root, env=env, timeout=120,
                                  creationflags=subprocess.CREATE_NO_WINDOW,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            print(test.stdout.decode("utf-8", errors="replace"), end="")
            test.check_returncode()
        assert (root / "legacy" / "会议纪要.html").read_bytes() == original, "Legacy report was rewritten"
    finally:
        # Chromium may keep a profile file open briefly after WebView2.Dispose().
        for attempt in range(50):
            try:
                shutil.rmtree(root)
                break
            except OSError:
                if attempt == 49:
                    raise
                time.sleep(.1)


if __name__ == "__main__":
    main()
