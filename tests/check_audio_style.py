"""Offline UI checks for audio-based reports. Only use an isolated synthetic session."""
from pathlib import Path
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path[:0] = [str(ROOT / "packages" / "browser-tests"), str(ROOT / "src")]
from playwright.sync_api import sync_playwright
import report


def fixture(folder):
    folder.mkdir()
    texts = [
        "清点蓝色盒子，共 37 个蓝色盒子。",
        "清点白色盒子，共 9 个白色盒子。",
        "读取原值，保留未指定的位域。",
        "合并新值，只更新目标位域。",
        "写回寄存器，执行一次写入。",
        "write reg 直接整寄存器写入，适用于已知完整值。",
        "write field 先读再改写，适用于只修改部分位域。",
        "周四前小林上传测试清单。",
        "已确定周五下午三点验收。",
    ]
    evidence = [dict(clock=f"00:00:{i*3+2:02d}", speaker="原音", text=t) for i, t in enumerate(texts)]
    # An intentionally shorter local transcript has different timestamps and indices.
    transcript = ("2026-12-28 16:54:00 · 00:00:12 · 现场讨论\n"
                  "- [00:00:01] 发言人1　准备清单。\n"
                  "- [00:00:05] 发言人2　单独搜索这句。\n"
                  "- [00:00:09] 发言人1　验收时间已定。\n")
    for name, value in {"transcript.md": transcript, "audio-mode.txt": "room",
                        "warning.txt": "录音中断，仅处理了保留下来的片段。",
                        "summary-model.txt": "synthetic"}.items():
        (folder / name).write_text(value, encoding="utf-8")
    subprocess.run([str(ROOT / "bin" / "ffmpeg.exe"), "-nostdin", "-loglevel", "error",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "32",
                    "-c:a", "aac", str(folder / "会议录音.m4a")], check=True)

    def figure(n, kind, title, rows, unit=""):
        return dict(topic=n, kind=kind, title=title, unit=unit,
                    items=[dict(label=l, value=v, hint=h, refs=[ref]) for l, v, h, ref in rows])

    data = dict(
        title="蓝鲸七号 · 样品清点与验收安排",
        overview="清点已完成。验收定在周五下午三点，小林在周四前上传测试清单。",
        audio_evidence=evidence,
        topics=[
            dict(title="样品清点结果", summary="蓝色盒子 37 个，白色盒子 9 个。", refs=[1, 2]),
            dict(title="位域更新流程", summary=(
                "先读取原值，合并新值后写回寄存器。读取寄存器后，保留未指定的位域，只替换本次配置需要修改的部分。"
                "多个位域属于同一个寄存器、同一个步骤时，先在软件里合并，再对该地址执行一次写入。"), refs=[3, 4, 5]),
            dict(title="两种寄存器操作", summary="根据是否知道完整值，选择写寄存器或写位域。", refs=[6, 7]),
            dict(title="清单与验收节点", summary="小林周四前上传测试清单，周五下午三点验收。", refs=[8, 9]),
        ],
        decisions=[dict(text="验收确定为周五下午三点。", refs=[9])],
        actions=[dict(task="上传测试清单", owner="小林", due="周四前", refs=[8])],
        questions=[dict(text="是否需要复查 AXI_PERFORMANCE_MONITOR_CHANNEL_INTERRUPT_MASK_REGISTER 的复位值？", refs=[7])],
        figures=[
            figure(1, "bars", "两类盒子数量", [("蓝色盒子", "37", "", 1), ("白色盒子", "9", "", 2)], "个"),
            figure(2, "flow", "读改写步骤", [("读取", "读取原值", "保留未指定的位域", 3),
                                            ("合并", "合并新值", "只更新目标位域", 4),
                                            ("写回", "写回寄存器", "执行一次写入", 5)]),
            figure(3, "compare", "写入方式", [("write reg", "直接整寄存器写入", "已知完整值", 6),
                                               ("write field", "先读再改写", "只修改部分位域", 7)]),
            figure(4, "timeline", "验收计划", [("周四前", "上传测试清单", "小林", 8),
                                             ("周五下午三点", "验收", "", 9)]),
        ])
    return report.render(folder, data, "audio")


def play_at(page, seconds):
    page.wait_for_function("""sec => {
        const p = document.querySelector('audio');
        return p && !p.paused && !p.seeking && !p.error && Math.abs(p.currentTime - sec) < 1;
    }""", arg=seconds)
    page.locator("audio").evaluate("p => p.pause()")


def check(page, path):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text[:240]) if msg.type == "error" else None)
    page.on("request", lambda req: errors.append("External request") if not req.url.startswith(("file:", "data:")) else None)
    page.route("http**/*", lambda route: route.abort())
    page.set_default_timeout(5000)
    page.goto(path.as_uri())
    assert page.url == path.as_uri()
    assert "蓝鲸七号" in page.title()
    assert "录音中断" in page.locator("body").inner_text()
    assert "小林" in page.locator("body").inner_text()
    assert page.locator("audio").get_attribute("src") == "会议录音.m4a"
    for kind in ("bars", "flow", "compare", "timeline"):
        assert page.locator(f'[data-figure="{kind}"]').is_visible(), kind
    bars = page.locator('[data-figure="bars"]')
    assert "37" in bars.inner_text() and "9" in bars.inner_text()
    widths = bars.locator("svg rect:last-child").evaluate_all("rects => rects.map(r => r.getBoundingClientRect().width)")
    assert len(widths) == 2 and abs(widths[1] / widths[0] - 9 / 37) < 0.01, widths
    assert page.locator("#decisions").is_visible() and page.locator("#actions").is_visible()
    assert page.locator("#questions").is_visible()
    assert page.locator("article [data-turn]").count() == 0
    for width, height, label in ((1440, 960, "desktop"), (375, 812, "mobile")):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("document.activeElement.blur()")
        page.evaluate("window.scrollTo({top:0,behavior:'instant'})")
        page.screenshot(path=str(TESTS / f"audio-style-{label}.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
        for figure in page.locator("[data-figure]").all():
            assert figure.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), figure.get_attribute("data-figure")
        if label == "mobile":
            page.locator(".outline summary").tap()
            page.locator('.outline a[href="#topic-2"]').tap()
            assert not page.locator(".outline details").evaluate("el => el.open")
        else:
            page.locator('.outline a[href="#topic-2"]').click()
        page.wait_for_function("location.hash === '#topic-2'")
        details = page.locator("article details.context").first
        details.locator("summary").click()
        assert "多个位域" in details.inner_text()
        details.locator("summary").click()
        # Raw audio citations can extend past the local ASR timeline.
        marker = page.locator('[data-audio-time="26"]').first
        if label == "mobile":
            marker.tap()
        else:
            marker.click()
        play_at(page, 26)
        assert page.locator("#source").is_visible()
        assert "周五下午三点验收" in page.locator("#audio-excerpt").inner_text()
        assert not page.locator("#turns li.active").count()
        page.locator("#query").fill("单独搜索")
        assert page.locator("#turns li:visible").count() == 1
        page.locator("#query").fill("")
        page.locator("#who").select_option(label="发言人1")
        assert page.locator("#turns li:visible").count() == 2
        page.locator("#who").select_option(value="")
        page.locator('#turns [data-turn="1"]').click()
        play_at(page, 1)
        assert page.locator("#audio-excerpt").is_hidden()
        assert page.locator("#turn-1.active").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "open source"
        page.locator("#close-source").click()
        page.locator("#source").wait_for(state="hidden")
        assert marker.evaluate("el => el === document.activeElement")
        page.locator("#open-source").click()
        page.locator("#source").wait_for(state="visible")
        page.keyboard.press("Escape")
        page.locator("#source").wait_for(state="hidden")
        print(label, "charts, raw audio, ASR, search, speaker and return passed.")

    page.set_viewport_size({"width": 800, "height": 1060})
    page.emulate_media(media="print")
    assert page.locator("#source").is_hidden()
    assert page.locator("[data-figure]:visible").count() == 4
    assert page.pdf(format="A4", print_background=True).startswith(b"%PDF")
    # Emulating the CSS media alone does not trigger the print event listeners.
    page.evaluate("window.dispatchEvent(new Event('beforeprint'))")
    assert "多个位域" in page.locator("article details.context").first.inner_text()
    page.screenshot(path=str(TESTS / "audio-style-print.png"), full_page=True)
    page.evaluate("window.dispatchEvent(new Event('afterprint'))")
    assert not page.locator("article details.context").first.evaluate("el => el.open")
    page.emulate_media(media="screen")
    page.locator("#all-text").check()
    page.emulate_media(media="print")
    assert page.locator("#turn-1").is_visible()
    assert not errors, errors
    print("Print with and without transcript, offline loading and script checks passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=TESTS, prefix="audio-style-") as tmp, sync_playwright() as pw:
        html = fixture(Path(tmp) / "2026-12-28_16-54-00")
        browser = pw.chromium.launch(executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                     headless=True, args=["--mute-audio", "--disable-background-networking"])
        try:
            check(browser.new_page(viewport={"width": 1440, "height": 960}, has_touch=True, offline=True), html)
        finally:
            browser.close()
