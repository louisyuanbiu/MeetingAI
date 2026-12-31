"""Exercise only the local synthetic browser fixture in a clean headless profile."""
from pathlib import Path
import sys
tests = Path(__file__).resolve().parent
sys.path.insert(0,str(tests.parent/'packages'/'browser-tests'))
from playwright.sync_api import sync_playwright
target = sorted(tests.glob("ui-录音记录-*/*/会议纪要.html"))[-1]
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                  headless=True, args=['--mute-audio','--disable-background-networking'])
    page=browser.new_page(viewport={'width':1440,'height':940})
    errors=[]
    page.on('console',lambda msg: errors.append(msg.text[:180]) if msg.type=='error' else None)
    page.on('pageerror',lambda err:errors.append(str(err)))
    page.goto(target.as_uri())
    print("Opened",target)
    print(page.title(),errors)
    print(page.evaluate("[...document.querySelectorAll('video,audio')].map(p=>[p.tagName,p.duration,p.readyState,p.error?.message])"))
    page.screenshot(path=str(tests/'web.png'))
    page.wait_for_function("document.querySelector('video').readyState>=1",timeout=4000)
    page.locator('#query').fill('测试报告')
    assert page.locator('#turns li:visible').count()==1
    page.locator('#query').fill('')
    page.locator('#who').select_option(label="我")
    assert page.locator('#turns li:visible').count()==2
    marker=page.locator('article [data-turn]').first
    index=marker.get_attribute("data-turn")
    sec=float(page.locator('#turn-'+index).get_attribute("data-sec"))
    marker.click()
    page.wait_for_function("t=>Math.abs(document.querySelector('video').currentTime-t)<1.2",arg=sec,timeout=5000)
    page.locator('[data-media=audio]').click()
    page.wait_for_function("t=>Math.abs(document.querySelector('audio').currentTime-t)<2",arg=sec,timeout=5000)
    page.locator('audio').evaluate("el=>el.pause()")
    page.set_viewport_size({"width":393,"height":852})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.evaluate("scrollTo(0,0)")
    page.screenshot(path=str(tests/'mobile.png'))
    page.emulate_media(media='print')
    assert not page.locator("aside").is_visible()
    print("Search, speaker selection, cited time, video/audio seek, mobile and print passed.",errors)
    assert not errors
    browser.close()
