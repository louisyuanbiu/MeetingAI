"""Exercise embedded keyframes and dual playback offline, using only temporary synthetic data."""
from pathlib import Path
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path[:0] = [str(ROOT / "packages/browser-tests"), str(TESTS)]
from playwright.sync_api import sync_playwright
from test_audio_pictures import fixture
import report


def build(folder):
    data = fixture(folder)
    def encode(*args):
        subprocess.run([str(ROOT / "bin/ffmpeg.exe"), "-nostdin", "-loglevel", "error", "-y", *args],
                       check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    encode("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "18", "-c:a", "aac", str(folder / "会议录音.m4a"))
    encode("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=5", "-t", "18", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", str(folder / "会议录像.mp4"))
    for i, pattern in [(3, "testsrc2"), (5, "smptebars")]:
        encode("-f", "lavfi", "-i", f"{pattern}=size=1280x720", "-frames:v", "1", "-update", "1",
               str(folder / "frames" / f"frame-{i:04d}.jpg"))
    return report.render(folder, data, "audio")


def check(page, html):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text[:180]) if m.type == "error" else None)
    page.on("request", lambda r: errors.append("external request") if not r.url.startswith(("data:", "file:")) else None)
    page.route("http**/*", lambda r: r.abort())
    page.set_default_timeout(5000)
    page.goto(html.as_uri())
    assert page.locator(".shot").count() == 2
    assert page.locator(".shot img").evaluate_all("xs=>xs.every(x=>x.naturalWidth===1280)")
    for width in [1260, 375]:
        page.set_viewport_size({"width": width, "height": 850})
        page.locator("#topic-2 .figure-link").click()
        page.wait_for_function("location.hash === '#frame-3'")
        image = page.locator("#topic-1 .shot")
        if width == 375:
            image.tap()
        else:
            image.click()
        page.wait_for_function("document.querySelector('dialog').open && document.querySelector('#ratio').textContent")
        page.locator("#actual").click()
        assert page.locator("#ratio").inner_text() == "100%"
        page.locator("#more").click()
        assert page.locator("#ratio").inner_text() == "150%"
        page.locator("#fit").click()
        assert page.locator("dialog").evaluate("d=>d.scrollWidth <= d.clientWidth + 1")
        page.keyboard.press("Escape")
        page.locator("#viewer").wait_for(state="hidden")
        page.wait_for_function("document.activeElement.matches('#frame-3 .shot')")
        for control, kind, sec in [("#frame-3 [data-audio-time]", "audio", 11),
                                   ("#frame-3 [data-frame-time]", "video", 9.25),
                                   ("#frame-5 [data-frame-time]", "video", 14.75)]:
            button = page.locator(control)
            button.click()
            page.wait_for_function("""([kind,sec])=>{
                let p=document.querySelector(kind);
                return p && !p.hidden && !p.paused && !p.error && !p.seeking && Math.abs(p.currentTime-sec)<1
            }""", arg=[kind, sec])
            assert page.locator("#source").is_visible()
            assert page.locator("#audio-excerpt").is_visible() == (kind == "audio")
            assert not page.locator("#turns .active").count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator("#close-source").click()
            page.locator("#source").wait_for(state="hidden")
            assert button.evaluate("el=>document.activeElement===el")
            assert page.evaluate("Array.from(document.querySelectorAll('video,audio')).every(p=>p.paused)")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print(width, "px, dialog and both timelines passed")
    page.emulate_media(media="print")
    assert page.locator(".shot img:visible").count() == 2
    assert page.locator("#viewer").is_hidden()
    assert page.pdf(format="A4", print_background=True).startswith(b"%PDF")
    assert not errors, errors
    print("Offline print and CSP passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=TESTS, prefix="audio-pics-") as tmp, sync_playwright() as pw:
        html = build(Path(tmp))
        browser = pw.chromium.launch(executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                     headless=True, args=["--mute-audio", "--disable-background-networking"])
        try:
            check(browser.new_page(has_touch=True, offline=True), html)
        finally:
            browser.close()
