"""Open one of the two synthetic sample locations in a fresh headless Edge process."""
from pathlib import Path
import base64
import sys

TESTS = Path(__file__).resolve().parent
TARGET = TESTS / "visual-run" / "2026-12-26_10-00-00" / "会议纪要.html"
if "--example" in sys.argv:
    TARGET = TESTS.parent / "图文示例会议" / "会议纪要.html"
sys.path.insert(0, str(TESTS.parent / 'packages' / 'browser-tests'))
from playwright.sync_api import sync_playwright


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text[:250]) if msg.type == "error" else None)
    page.on("request", lambda req: errors.append(req.url[:120])
            if not req.url.startswith(("file:", "data:")) else None)
    page.set_default_timeout(5000)
    page.goto(TARGET.as_uri())
    assert page.url == TARGET.as_uri()
    print("Opened", page.title())
    page.wait_for_function("document.querySelector('video').readyState >= 1")
    for kind, filename in (("video", "会议录像.mp4"), ("audio", "会议录音.m4a")):
        item = page.locator(kind)
        assert item.get_attribute("src") == filename
        assert item.evaluate("el => el.src") == TARGET.with_name(filename).as_uri()
        assert item.evaluate("el => el.duration > 0 && !el.error")
    figures = page.locator("#visuals figure")
    count = figures.count()
    assert count == 3, count
    assert page.locator('.visual-mode').is_visible()
    page.wait_for_function("Array.from(document.images).every(img => img.complete && img.naturalWidth > 0)")
    for figure in figures.all():
        image = figure.locator(".shot img")
        encoded = image.get_attribute("src")
        prefix = "data:image/jpeg;base64,"
        assert encoded.startswith(prefix)
        jpeg = base64.b64decode(encoded[len(prefix):], validate=True)
        assert jpeg.startswith(b"\xff\xd8\xff") and jpeg.endswith(b"\xff\xd9")
        assert image.evaluate("img => img.naturalWidth > 600 && img.naturalHeight > 300")
        assert figure.locator("[data-frame-time]").count() == 1
    assert page.locator(".figure-link").count() > 0
    assert page.locator("figure [data-turn]").count() > 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    link = page.locator(".figure-link").first
    dest = link.get_attribute("href")
    link.click()
    page.wait_for_function('hash => location.hash === hash', arg=dest)
    assert page.locator(dest).is_visible()

    # Keep the figure's whole evidence area, title and video controls in view.
    shot = page.locator('figure').filter(has_text="can_expand")
    figure = shot.first if shot.count() else figures.first
    marker = figure.locator("[data-frame-time]")
    sec = float(marker.get_attribute("data-frame-time"))
    marker.click()
    page.wait_for_function("""sec => {
        const p = document.querySelector('video');
        return !p.paused && !p.seeking && p.readyState >= 2 && Math.abs(p.currentTime-sec)<1;
    }""", arg=sec)
    page.locator('video').evaluate("p=>p.pause()")
    figure.evaluate("el => el.scrollIntoView({block:'start'})")
    page.evaluate("Promise.all(Array.from(document.images).map(img=>img.decode()))")
    page.evaluate("new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
    page.screenshot(path=str(TESTS / "visual-desktop.png"))
    button = figure.locator(".shot")
    button.click()
    dialog = page.locator("#viewer")
    assert dialog.is_visible()
    assert dialog.locator("#canvas img").evaluate("el => el.complete && el.naturalWidth > 600")
    fit = dialog.locator("#ratio").inner_text()
    page.keyboard.press("+")
    assert dialog.locator("#ratio").inner_text() != fit
    dialog.locator("#actual").click()
    assert dialog.locator("#ratio").inner_text() == "100%"
    dialog.locator("#more").click()
    assert dialog.locator("#ratio").inner_text() == "150%"
    assert dialog.locator("#canvas").evaluate("el => el.scrollWidth > el.clientWidth")
    dialog.locator("#fit").click()
    page.keyboard.press("Escape")
    assert not dialog.is_visible()
    assert button.evaluate("el => el === document.activeElement")
    print(count, "embedded frames, media paths, linked citations and keyboard zoom passed")

    page.locator("[data-media=audio]").click()
    assert page.locator("audio").is_visible()
    for figure in figures.all():
        marker = figure.locator("[data-frame-time]")
        sec = float(marker.get_attribute("data-frame-time"))
        marker.click()
        page.wait_for_function("""sec => {
            const p = document.querySelector('video');
            return !p.hidden && !p.paused && !p.seeking && Math.abs(p.currentTime-sec)<1;
        }""", arg=sec)
        page.locator('video').evaluate("p=>p.pause()")
    print("Frame-to-video timestamps passed")

    for width, height in [(1000,720), (768,960), (393,852), (320,680)]:
        page.set_viewport_size({"width":width, "height":height})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        assert figures.first.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
    marker = figures.first.locator("[data-frame-time]")
    marker.tap()
    assert page.locator('video').evaluate("el=>el.getBoundingClientRect().top < innerHeight")
    page.locator("video").evaluate("el=>el.pause()")
    page.locator("#return").tap()
    assert marker.evaluate("el=>el.getBoundingClientRect().top < innerHeight")
    figures.first.locator(".shot").tap()
    assert dialog.is_visible()
    assert dialog.locator(".viewer-bar").evaluate("el => el.scrollWidth <= el.clientWidth"), "mobile zoom toolbar"
    dialog.locator("#more").tap()
    dialog.locator("#close").tap()
    assert not dialog.is_visible()
    page.emulate_media(media="print")
    assert not page.locator("aside").is_visible()
    assert page.locator("figure img:visible").count() == count
    assert not errors, errors
    print("Mobile, touch, printing and no external requests passed")


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            headless=True, args=['--mute-audio', '--disable-background-networking'])
        try:
            check(browser.new_page(viewport={"width":1440, "height":960}, has_touch=True))
        finally:
            browser.close()
