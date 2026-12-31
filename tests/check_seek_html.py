"""Exercise both exported players in isolated, offline Edge using synthetic media."""
from pathlib import Path
import shutil
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path[:0] = [str(TESTS), str(ROOT / "src"), str(ROOT / "packages/browser-tests")]
from playwright.sync_api import sync_playwright
from check_audio_pictures import build as illustrated_report
import report


def reports(root):
    drawer, plain = root / "drawer", root / "plain"
    drawer.mkdir()
    plain.mkdir()
    illustrated = illustrated_report(drawer)
    shutil.copyfile(drawer / "会议录音.m4a", plain / "会议录音.m4a")
    transcript = ("- [00:00:02] 发言人1　先检查连接。\n"
                  "- [00:00:07] 发言人2　超时后重试。\n"
                  "- [00:00:11] 发言人1　次数上限为三次。\n")
    for name in ("transcript.md", "会议纪要.md"):
        (plain / name).write_text(transcript, encoding="utf-8")
    return {"plain": report.render(plain, None, "local"), "drawer": illustrated}


def at(page, kind, seconds, *, playing=False):
    page.wait_for_function("""([kind, seconds, playing]) => {
        const p = document.querySelector(kind);
        return !p.hidden && !p.error && !p.seeking && p.paused !== playing
            && Math.abs(p.currentTime - seconds) < (playing ? 1 : 0.05)
            && [...document.querySelectorAll('audio,video')].every(m => m === p || (m.hidden && m.paused));
    }""", arg=[kind, seconds, playing])


def layout(page, name, prefix="seek"):
    controls = page.locator("#playback-skip")
    controls.scroll_into_view_if_needed()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    assert controls.evaluate("""bar => {
        const items = bar.querySelectorAll('button#skip-back,input#skip-seconds,button#skip-forward,select#playback-rate');
        return items.length === 4 && bar.scrollWidth <= bar.clientWidth + 1 && [...items].every(el => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= innerWidth
                && el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
        });
    }"""), name
    page.screenshot(path=str(TESTS / f"{prefix}-{name}.png"))


def plain_player(page, width):
    page.locator('article [data-turn="1"]').click()
    at(page, "audio", 2, playing=True)
    page.locator("#skip-forward").click()
    at(page, "audio", 12, playing=True)
    current = page.locator("audio").evaluate("p => { p.pause(); return p.currentTime; }")
    page.locator("#turn-3.active").wait_for()
    layout(page, f"plain-{width}")
    page.locator("#skip-back").click()
    at(page, "audio", current - 10)
    page.locator("#turn-1.active").wait_for()
    page.locator("#skip-back").click()
    at(page, "audio", 0)

    step = page.locator("#skip-seconds")
    step.fill("0")
    step.blur()
    assert step.input_value() == "1"
    page.locator("#skip-forward").click()
    at(page, "audio", 1)
    step.fill("6")
    step.press("Enter")
    for invalid in ("", "1.5"):
        step.fill(invalid)
        step.press("Enter")
        assert step.input_value() == "6"
    page.locator("#skip-forward").click()
    at(page, "audio", 7)
    page.locator("#turn-2.active").wait_for()
    step.fill("601")
    step.dispatch_event("change")
    assert step.input_value() == "600"
    layout(page, f"maximum-{width}")
    page.locator("#skip-forward").click()
    at(page, "audio", page.locator("audio").evaluate("p => p.duration"))
    page.locator("#skip-back").click()
    at(page, "audio", 0)


def drawer_player(page, width):
    page.locator("#frame-3 [data-audio-time]").click()
    at(page, "audio", 11, playing=True)
    page.locator("#skip-back").click()
    at(page, "audio", 1, playing=True)
    current = page.locator("audio").evaluate("p => { p.pause(); return p.currentTime; }")
    assert not page.locator("#turns li.active").count()
    step = page.locator("#skip-seconds")
    step.fill("5")
    step.press("Enter")
    page.locator("#skip-forward").click()
    at(page, "audio", current + 5)
    layout(page, f"drawer-{width}")
    page.locator("[data-media=video]").click()
    at(page, "video", current + 5)
    assert step.input_value() == "5"
    page.locator("#skip-forward").click()
    at(page, "video", current + 10)
    assert abs(page.locator("audio").evaluate("p => p.currentTime") - current - 5) < 0.05
    layout(page, f"video-{width}")
    page.locator("[data-media=audio]").click()
    at(page, "audio", current + 10)
    page.locator("#close-source").click()
    page.locator("#frame-3 [data-frame-time]").click()
    at(page, "video", 9.25, playing=True)
    page.locator("#skip-back").click()
    at(page, "video", 4.25, playing=True)
    page.locator("#close-source").click()
    assert page.evaluate("[...document.querySelectorAll('audio,video')].every(p => p.paused)")


def playback_rate(page, kind, width):
    rate = page.locator("#playback-rate")
    assert rate.locator("option").evaluate_all("opts => opts.map(o => o.value)") == ["0.5", "1", "1.25", "1.5", "2"]
    assert rate.input_value() == "1"
    if kind == "plain":
        page.locator('article [data-turn="1"]').click()
        at(page, "audio", 2, playing=True)
    else:
        page.locator("#frame-3 [data-frame-time]").click()
        at(page, "video", 9.25, playing=True)
    player = page.locator(".media :is(audio, video):not([hidden])")
    assert player.evaluate("p => p.playbackRate") == 1
    for speed in ("0.5", "2"):
        rate.select_option(speed)
        assert player.evaluate("p => !p.paused && p.playbackRate") == float(speed)
        if width == 1440:
            # Sample the media clock after the buffered audio has caught up to the new rate.
            actual = player.evaluate("""async p => {
                const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
                await wait(200);
                const start = performance.now(), before = p.currentTime;
                await wait(900);
                return (p.currentTime - before) * 1000 / (performance.now() - start);
            }""")
            print(f"{kind} {speed}x measured {actual:.2f}x")
            assert abs(actual - float(speed)) < 0.2 * max(float(speed), 1)
    paused_at = player.evaluate("p => { p.pause(); return p.currentTime; }")
    for speed in ("1.5", "1", "1.25"):
        rate.select_option(speed)
        assert player.evaluate("p => p.paused && p.playbackRate") == float(speed)
        assert abs(player.evaluate("p => p.currentTime") - paused_at) < 0.05
    layout(page, f"{kind}-{width}", prefix="rate")
    if kind == "drawer":
        page.locator("#close-source").click()
        page.locator("#frame-3 [data-audio-time]").click()
        at(page, "audio", 11, playing=True)
        assert player.evaluate("p => p.playbackRate") == 1.25
        page.locator("[data-media=video]").click()
        at(page, "video", 11, playing=True)
        assert player.evaluate("p => p.playbackRate") == 1.25
        page.locator("#close-source").click()


def check(page, kind, path, width):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text[:180]) if m.type == "error" else None)
    page.on("request", lambda r: errors.append(r.url) if not r.url.startswith(("data:", "file:")) else None)
    page.set_default_timeout(5000)
    page.goto(path.as_uri())
    assert page.locator("#playback-skip #skip-seconds").input_value() == "10"
    if kind == "plain":
        plain_player(page, width)
    else:
        drawer_player(page, width)
    playback_rate(page, kind, width)
    page.reload()
    assert page.locator("#skip-seconds").input_value() == ("600" if kind == "plain" else "5")
    assert page.locator("#playback-rate").input_value() == "1.25"
    assert page.locator(".media :is(audio, video):not([hidden])").evaluate("p => p.playbackRate") == 1.25
    page.locator("#all-text").evaluate("x => x.click()")
    page.emulate_media(media="print")
    assert page.locator("#turn-1").is_visible()
    assert page.locator("#playback-skip").is_hidden()
    assert page.locator("#playback-rate").is_hidden()
    assert not errors, errors
    print(kind, width, "px: playback, speed, seek, layout and print passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=TESTS, prefix="seek-") as tmp, sync_playwright() as pw:
        paths = reports(Path(tmp))
        browser = pw.chromium.launch(executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                     headless=True, args=["--mute-audio", "--disable-background-networking"])
        try:
            for width, height in ((1440, 900), (375, 812)):
                for kind, path in paths.items():
                    page = browser.new_page(viewport={"width": width, "height": height}, offline=True)
                    check(page, kind, path, width)
                    page.close()
        finally:
            browser.close()
