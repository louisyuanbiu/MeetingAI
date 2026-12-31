"""Offline browser checks for the local index using only synthetic meeting data."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import library_index

TESTS = Path(__file__).resolve().parent
sys.path.insert(0,str(TESTS.parent/"packages/browser-tests"))
from playwright.sync_api import sync_playwright


def fixture(lib):
    for i,(title,source,time) in enumerate([
        ("SDK 数据通路与接口验证排期评审","room","2026-12-28_15-19-16"),
        ("RC-17 验收清单、代码边界条件与发布评审","zoom","2026-12-28_14-03-12"),
        ("会议发言摘录","","2026-11-25_17-11-34")]):
        folder=lib/time
        folder.mkdir()
        (folder/"会议纪要.html").write_text(f'<meta charset="utf-8"><title>{title}</title><h1>{title}</h1>',encoding="utf8")
        for key,text in {"session.txt":"synthetic","STOP":"","duration.txt":["00:35:45","01:15:51","00:00:30"][i],
                         "audio-mode.txt":source,"state.txt":"done" if i<2 else "fallback"}.items():
            (folder/key).write_text(text,encoding="utf8")
        (folder/"会议录音.m4a").touch()
        if i==1:
            (folder/"会议录像.mp4").touch()
        if i<2:
            summary=["接口适配已完成，测试环境还缺少两组样例。先核对数据通路，再按模块验证异常返回和重试机制。小组计划在本周五同步验证报告和未决问题。",
                     "验收时间改为周五下午三点，小林周四前上传清单。优化后 P95 延迟从 230 ms 降至 146 ms，低于 180 ms 上限。错误数尚未复核，会议决定暂不发布。发言人负责补充发布检查的边界测试，复核后再决定是否可以上线。"][i]
            (folder/"summary.json").write_text(json.dumps(dict(title=title,overview=summary,
                decisions=["a"]*i,actions=["b"]*(i+1),questions=["v"]*2,visuals=[1]*i*3)),encoding="utf8")
    return library_index.build(lib)


def check(page,path,preview=False):
    errors=[]
    page.on("pageerror",lambda exc: errors.append(str(exc)))
    page.on("request",lambda req: errors.append("external") if not req.url.startswith(("data:","file:")) else None)
    page.set_default_timeout(4500)
    page.goto(path.as_uri())
    assert page.locator("article:visible").count()==3
    links = page.locator("article a").evaluate_all("els=>els.map(el=>el.href)")
    for width in (1240,786,390,320):
        page.set_viewport_size({"width":width,"height":900})
        page.wait_for_timeout(130)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if preview and width in (1240,390):
            page.screenshot(path=TESTS/f"library-sample-{width}.png",full_page=True)
    page.locator(".expand:visible").first.click()
    assert page.locator(".full").count()==1
    page.locator("#query").fill("2026-12-28")
    assert page.locator("article:visible").count()==2
    page.locator("#query").fill("not-documented")
    assert page.locator("#empty").is_visible()
    page.locator("#reset").click()
    page.select_option("#sort","asc")
    assert page.locator("article a").first.get_attribute("href").startswith("./2026-11")
    page.select_option("#sort","desc")
    page.select_option("#month","2026-11")
    assert page.locator("article:visible").count()==1
    page.select_option("#month","")
    page.select_option("#source","现场讨论")
    assert page.locator("article:visible").count()>0
    page.select_option("#source","")
    for i,url in enumerate(links):
        page.locator("article a").nth(i).click()
        page.wait_for_url(url)
        assert page.locator("h1").count()>=1
        page.go_back()
        page.wait_for_url(path.as_uri())
    assert not errors,errors
    print("Offline search, filters, navigation, sorting, mobile and desktop layout passed")


if __name__=="__main__":
    with TemporaryDirectory(dir=TESTS) as tmp, sync_playwright() as pw:
        path=fixture(Path(tmp))
        browser=pw.chromium.launch(executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                   headless=True,args=["--mute-audio","--disable-background-networking"])
        try:
            check(browser.new_page(offline=True),path,preview=True)
        finally:
            browser.close()
