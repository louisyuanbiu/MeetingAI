$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$base = Join-Path $PSScriptRoot 'visual-demo\2026-12-26_10-00-00'
$stage = Join-Path $base 'fixture-src'
New-Item -ItemType Directory -Force -Path $stage | Out-Null
$voice = New-Object -ComObject SAPI.SpVoice
$voice.Voice = $voice.GetVoices() | Where-Object { $_.GetDescription() -like "*Huihui*" } | Select-Object -First 1
$voice.Rate=1
function Write-SyntheticSpeech([string]$name, [string]$speech) {
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type=18
    $stream.Open((Join-Path $stage "$name.wav"),3,$false)
    try {
        $voice.AudioOutputStream=$stream
        $null = $voice.Speak($speech,0)
    } finally { $stream.Close() }
}
Write-SyntheticSpeech '1' '今天评审搜索服务的灰度方案。大家同意，先给百分之五的用户开放。'
Write-SyntheticSpeech '2' '这段代码检查耗时和错误率。我负责明天中午前补齐边界测试。'
Write-SyntheticSpeech '3' '曲线符合预期。小林负责周一提交监控报告。全量发布时间待定。'

$OutputEncoding=[Text.UTF8Encoding]::new($false)
@'
import sys, pathlib, wave, subprocess, html, re
root, base=map(pathlib.Path,sys.argv[1:])
stage=base/'fixture-src'
sys.path.insert(0,str(root/'packages/browser-tests'))
from playwright.sync_api import sync_playwright

audio=base/'audio'
audio.mkdir(exist_ok=True)
for name,starts in [('mic',[(2,10.7)]), ('out',[(1,.66),(3,20.62)])]:
    track=bytearray(16000*30*2)
    for n,start in starts:
        with wave.open(str(stage/f'{n}.wav'),'rb') as f:
            assert (f.getnchannels(),f.getframerate(),f.getsampwidth()) == (1,16000,2)
            raw=f.readframes(f.getnframes())
        i=int(start*16000)*2
        assert i+len(raw)<=10*n*32000
        track[i:i+len(raw)]=raw
    with wave.open(str(audio/f'000000.{name}.wav'),'wb') as f:
        f.setparams((1,2,16000,0,'NONE','not compressed'))
        f.writeframes(track)
(audio/'000000.ready').touch()
(base/'screen-offset.txt').write_text('0.000',encoding='ascii')
(base/'duration.txt').write_text('00:00:30',encoding='ascii')

css="""
*{box-sizing:border-box}body{margin:0;width:1920px;height:1080px;overflow:hidden;color:#122f35;background:#f5f5ef;font-family:'Microsoft YaHei UI','Microsoft YaHei',sans-serif;font-size:30px;-webkit-font-smoothing:antialiased}
h1,p,h2{margin:0}small{font-size:24px}.top{height:133px;display:flex;align-items:center;justify-content:space-between;margin:0 108px;border-bottom:2px solid #d0d7d0;color:#385459;font-size:27px;letter-spacing:2px}
.brand,.top div,.foot,.mark{display:flex;align-items:center;gap:22px}.brand{font-weight:800;color:#153135;font-size:34px;letter-spacing:1px}.brand i{display:inline-block;transform:skewX(-25deg);height:38px;width:18px;background:#007d6b;border-radius:2px;margin-left:6px;box-shadow:25px 0 #70c9ac;margin-right:28px}
.foot{position:absolute;bottom:0;height:99px;left:108px;right:108px;border-top:2px solid #d0d7d0;font-size:25px;color:#53696c;letter-spacing:1px;justify-content:space-between}
.num{font-family:'Segoe UI',Arial,sans-serif;font-weight:600;font-variant-numeric:tabular-nums}
.label{font-size:26px;font-weight:700;color:#007d6b;letter-spacing:3px}.badge{background:#d1ede2;color:#006655;font-size:26px;border-radius:8px;padding:9px 21px;letter-spacing:.5px}
small{font-weight:500}.kicker{display:flex;align-items:center;gap:26px}.accent{color:#007565}.blip{height:14px;width:14px;background:#00a788;border-radius:50%;display:inline-block}
"""
def chrome(section,page):
    return f"""<div class="top"><div class="brand"><i></i>舟桥搜索 <span style="color:#aab7b3;margin:0 14px">/</span><span style="font-size:28px;font-weight:500;letter-spacing:2px">{section}</span></div><div class="num">RC-07 <span style="font-weight:400;color:#7d9696">·</span> 华东一区</div></div>
    <div class="foot"><span>模拟评审资料　·　仅供功能演示</span><span class="num">2026.12.26　　 {page}　 /　 03</span></div>"""

slide=chrome('发布评审','01')+"""
<div style="position:absolute;left:110px;top:217px">
<div class="kicker"><b class="label">发布计划</b><span style="height:3px;width:76px;background:#007d6b"></span></div>
<h1 style="font-size:102px;line-height:1.22;letter-spacing:-4px;margin:28px 0 30px">搜索服务灰度方案</h1>
<p style="font-size:37px;color:#465f61">先验证小流量表现，再逐级扩大开放范围。</p></div>
<svg style="position:absolute;top:164px;right:106px" width="576" height="386" viewBox="0 0 576 386">
<g fill="none" stroke-width="45" stroke-linecap="round">
<path d="M43 317H147 Q222 317 222 244 V212 Q222 138 298 138 H522" stroke="#b5e5cf"/>
<path d="M43 233H95 Q146 233 146 174 V128 Q146 54 222 54 H522" stroke="#047c68"/>
<path d="M298 319V294 Q298 221 372 221 H522" stroke="#23404a"/>
</g>
<g fill="#f5f5ef"><circle cx="519" cy="54" r="9"/><circle cx="519" cy="138" r="9"/><circle cx="519" cy="221" r="9"/></g>
</svg>
<div style="position:absolute;left:108px;right:108px;top:603px;height:286px;display:grid;grid-template-columns:1fr 1fr 1fr;gap:0;border-radius:24px;overflow:hidden">
""" + ''.join(f"""<div style="padding:34px 50px;background:{bg};color:{c};position:relative">
<span style="font-size:31px;font-weight:600">{title}</span>
<div class="num" style="font-size:96px;letter-spacing:-4px;line-height:1.23">{percent}<span style="font-size:54px;margin-left:8px">%</span></div>
<p style="font-size:28px;margin-top:7px">{sub}</p>
<span style="position:absolute;right:42px;top:36px;font:600 32px Arial">{symbol}</span></div>""" for bg,c,title,percent,sub,symbol in [
    ('#006e5c','#fff','首批验证','5','华东一区首发','→'),('#bcebd6','#103f35','扩大灰度','20','满足门槛后扩量','→'),('#e4eae6','#28434a','全量开放','100','具体时间待定','')])+'</div>'

source=[
    '<b>def</b> <em>can_expand</em>(p95_ms, error_rate, stable_min):',
    '    <i># 扩量前，三项指标必须同时满足</i>',
    '    <b>return</b> (',
    '        p95_ms &lt;= <u>180</u>',
    '        <b>and</b> error_rate &lt; <u>0.005</u>',
    '        <b>and</b> stable_min &gt;= <u>30</u>',
    '    )','','',
    '<i># 使用本轮监控结果验证</i>',
    'result = <em>can_expand</em>(<u>164</u>, <u>0.003</u>, <u>30</u>)',
    '<em>print</em>(result)']
code="""<style>body{background:#131d2a;color:#e2e9f3}.editor{font-family:Consolas,'Microsoft YaHei',monospace;font-size:36px;line-height:55px}.editor b{color:#d4a2ff;font-weight:400}.editor em{font-style:normal;color:#7bceff}.editor u{text-decoration:none;color:#ffbe77}.editor i{color:#86a699;font-style:normal}
.bar{display:flex;align-items:center}.n{font-size:28px;color:#6d8097;margin-right:53px;width:48px;text-align:right}.line{display:flex;height:55px;white-space:pre}.hl{background:#173941;box-shadow:inset 5px 0 0 #53daba}</style>
<div class="bar" style="height:89px;padding:0 60px;background:#233246;justify-content:space-between">
<div class="bar" style="gap:28px"><span style="font:bold 31px Consolas;color:#69dfc4">&lt; / &gt;</span><span class="num" style="font-size:28px">search-api</span><span style="color:#6c8099">/</span><span style="color:#bbcbde">release</span><span style="color:#6c8099">/</span><strong>gate.py</strong></div>
<div style="font-size:24px;color:#b6c8da">舟桥搜索　 ·　 代码评审　　02 / 03</div></div>
<div class="bar" style="height:78px;background:#172435"><div class="bar" style="gap:22px;height:100%;background:#131d2a;border-top:4px solid #6ae1bd;padding:0 50px"><span style="font:bold 26px Consolas;color:#ffcc6a">PY</span>gate.py <span style="color:#8da0b5">×</span></div><span style="padding:0 45px;color:#7b91ac;font-size:25px">test_gate.py</span></div>
<div class="editor" style="margin:26px 0 0 0">
""" + ''.join('<div class="line '+('hl' if 4<=i<=6 else '')+'"><span class="n" style="margin-left:45px">'+str(i)+'</span><span style="white-space:pre">'+s+'</span></div>' for i,s in enumerate(source,1)) + """
</div><div style="height:170px;position:absolute;bottom:53px;width:100%;border-top:2px solid #334356;background:#101824;padding:22px 57px">
<div style="color:#98b1ca;font-size:24px;letter-spacing:2px;margin-bottom:12px">终端　 /　 本地验证</div>
<div style="font:32px Consolas;line-height:41px"><span style="color:#65d8b6">❯ </span>python release/gate.py<br><span style="color:#76e4b5">True</span></div></div>
<div class="bar" style="background:#126358;position:absolute;bottom:0;height:53px;padding:0 50px;font-size:22px;justify-content:space-between;width:100%"><span>release/rc-07　　　分支演示</span><span>模拟代码　　　UTF-8　　　Python 3.12</span></div>"""

chart=chrome('灰度监控','03')+"""
<div style="position:absolute;top:190px;left:108px"><p class="label">09:00 — 09:30　 /　 每 5 分钟采样</p>
<h1 style="font-size:68px;letter-spacing:-2px;margin-top:14px">搜索耗时 P95 <small style="font-size:34px;color:#6a8380">（毫秒）</small></h1></div>
<div style="position:absolute;right:108px;top:178px;display:flex;gap:62px;align-items:center">
<div><p style="font-size:25px;color:#53696c">最新耗时</p><p class="num accent" style="font-size:67px">164 <small style="font-size:33px">ms</small></p></div><div style="height:98px;width:2px;background:#c8d6ce"></div>
<div><p style="font-size:25px;color:#53696c">当前错误率</p><p class="num" style="font-size:67px">0.30<span style="font-size:42px;margin-left:7px">%</span></p></div></div>
<svg width="1920" height="1080" style="position:absolute;top:0;left:0" xmlns="http://www.w3.org/2000/svg">
<defs><linearGradient id="a" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#63ce9e" stop-opacity=".45"/><stop offset="1" stop-color="#63ce9e" stop-opacity=".03"/></linearGradient></defs>"""
pts=[(255+i*241,870-(v-160)*21,v) for i,v in enumerate([178,172,174,166,163,167,164])]
coords=' '.join(f'{x},{y}' for x,y,_ in pts)
for value in range(160,181,5):
    y=870-(value-160)*21
    dashed='stroke-dasharray="16 12"' if value==180 else ''
    color='#a75b24' if value==180 else '#cdd9d2'
    chart+=f'<line x1="206" x2="1810" y1="{y}" y2="{y}" {dashed} stroke="{color}" stroke-width="2.5"/><text x="157" y="{y+10}" text-anchor="middle" font-size="28" font-family="Segoe UI" fill="#476663">{value}</text>'
chart+='<text x="1810" y="423" fill="#a75b24" text-anchor="end" font-weight="600" font-size="28">扩量门槛 180 ms</text>'
chart+=f'<polygon points="255,870 {coords} 1701,870" fill="url(#a)"/><polyline points="{coords}" fill="none" stroke="#007a66" stroke-width="8" stroke-linejoin="round"/>'
for i,(x,y,v) in enumerate(pts):
    if i==6:chart+=f'<circle cx="{x}" cy="{y}" r="33" fill="#bae9d9"/>'
    chart+=f'<circle cx="{x}" cy="{y}" r="12" fill="#f5f5ef" stroke="#007a66" stroke-width="7"/><text x="{x}" y="{y-45 if i else y-23}" text-anchor="middle" font-size="32" font-weight="650" font-family="Segoe UI" fill="#005e4e">{v}</text><text x="{x}" y="921" text-anchor="middle" font-family="Segoe UI" font-size="30" fill="#39585b">09:{i*5:02d}</text>'
chart+='</svg>'

with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True,args=['--disable-background-networking'])
    page=browser.new_page(viewport={'width':1920,'height':1080},device_scale_factor=1,offline=True)
    for i,body in enumerate((slide,code,chart),1):
        page.set_content('<!DOCTYPE html><html lang="zh-CN"><meta charset="UTF-8"><style>'+css+'</style><body>'+body+'</body></html>')
        page.screenshot(path=str(stage/f'{i}.png'))
    browser.close()
ff=str(root/'bin/ffmpeg.exe')
subprocess.run([ff,'-hide_banner','-loglevel','error','-y','-framerate','1/10','-start_number','1','-i',str(stage/'%d.png'),'-vf','fps=10','-c:v','libx264','-preset','veryfast','-threads:v','3','-g','20','-pix_fmt','yuv420p','-crf','16','-t','30','-an',str(base/'screen.mkv')],creationflags=subprocess.CREATE_NO_WINDOW,check=True)
subprocess.run([ff,'-hide_banner','-loglevel','error','-y','-framerate','1/10','-start_number','1','-i',str(stage/'%d.png'),'-vf','scale=800:450,tile=1x3','-frames:v','1',str(stage/'preview.jpg')],creationflags=subprocess.CREATE_NO_WINDOW,check=True)
print(base)
'@ | & "$root\runtime\python.exe" -I -X utf8 - $root $base
if($LASTEXITCODE -ne 0) {throw "Synthetic scene generation failed"}
