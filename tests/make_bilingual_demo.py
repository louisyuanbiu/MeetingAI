"""Build the offline listening report from completed synthetic evaluation artifacts only."""
import base64
from difflib import SequenceMatcher
from html import escape
import io
import json
from pathlib import Path
import re
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate_bilingual as ev


def local(path):
    if path.resolve() != path or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("只接受独立的本机合成样本。")
    return path


def pcm(path):
    with wave.open(str(local(path))) as f:
        assert f.getparams()[:3] == (1, 2, 16000)
        return f.readframes(f.getnframes())


def clips(run, group):
    folder = run / group
    if group == "holdout":
        files = [folder / f"sample-{i}.wav" for i in range(6)]
    else:
        ev.check_tracks(group, folder)
        files = ([ev.SOURCE/f"{i}.wav" for i in range(5)] if group == "base" else
                 [ev.SOURCE/"compare"/f"{speed}-{i}.wav" for speed in (0,4) for i in range(4)])
    track = b"".join(pcm(folder/"audio"/f"{i:06d}.mic.wav") for i in range(2))
    offset = 0
    for file in files:
        # Extract the exact sample interval, not the rounded transcript stamp.
        piece = pcm(file)
        start = track.find(piece, offset)
        if start < 0 or start % 2 or not piece:
            raise ValueError("逐句音频与转写输入不匹配。")
        offset = start + len(piece)
        output = io.BytesIO()
        with wave.open(output,"wb") as f:
            f.setparams((1,2,16000,0,"NONE","not compressed"))
            f.writeframes(track[start:offset])
        yield base64.b64encode(output.getvalue()).decode("ascii"), len(piece)/32000


def highlight(ref, text):
    a, b = ev.normalize(ref), ev.normalize(text)
    if a == b:
        return escape(text)
    # Align after scoring normalization. Expand partial spelling errors and
    # deleted suffixes to the whole word, while preserving the original display.
    indexes = [i for i,c in enumerate(text) if ev.normalize(c) or
               (c in ".点-−负" and text[i+1:i+2].isdigit())]
    if len(indexes)!=len(b) or not indexes:
        return "<mark>"+escape(text or "缺失")+"</mark>"
    changed = set()
    for kind, _, _, i, j in SequenceMatcher(None,a,b,autojunk=False).get_opcodes():
        if kind=="equal":
            continue
        changed.update(indexes[i:j] or [indexes[max(0,i-1)]])
    for word in re.finditer("[a-zA-Z]+",text):
        span = range(*word.span())
        if changed.intersection(span):
            changed.update(span)
    return "".join(("<mark>"+escape(c)+"</mark>") if i in changed else escape(c)
                   for i,c in enumerate(text)).replace("</mark><mark>","")


def section(title, hint, refs, old, final, tags, reviews, sounds, key):
    previous, current = ev.score(refs,old), ev.score(refs,final)
    before, after = ev.totals(previous), ev.totals(current)
    source = "旧版转写" if key=="A" else "复核前"
    def kpi(label, i):
        def value(t):
            return f"{t[i]}/{t[i+1]}" if i!=4 else f"{t[i]/t[i+1]:.2%}"
        return f'<div>{label}<strong><s>{value(before)}</s> → {value(after)}</strong></div>'
    summary = (f'<div class="summary"><h2>{title}</h2><p>{hint}</p>'
               f'<div class="kpis">{kpi("术语命中",0)}{kpi("整句全对",2)}{kpi("字符错误率",4)}</div></div>')
    cards=[]
    for i, ((truth,_),left,right,tag,review,(sound,length),x,y) in enumerate(
            zip(refs,old,final,tags,reviews,sounds,previous,current,strict=True),1):
        label=f"{key}{i:02d}"
        uncertain=bool(review.get("uncertain"))
        if review and ev.normalize(review["text"])!=ev.normalize(right):
            raise ValueError("复核记录与逐字稿不匹配。")
        badge=(' <b class="warn">存疑</b>' if uncertain else '')
        if y.errors:
            badge+='<b class="bad">仍有误</b>'
        elif x.errors:
            badge+='<b>已纠正</b>'
        else:
            badge+='<b>与原文一致</b>'
        review_html=''
        if review:
            second=escape(review.get("second") or "未提供第二候选")
            review_html=f'<aside><span>第二候选</span><div>{second}<small>{escape(review["reason"])}</small></div></aside>'
        cards.append(f'''<article data-old="{int(x.errors>0)}" data-error="{int(y.errors>0)}" data-check="{int(uncertain)}">
<header><em>{label}</em><span>{tag}</span>{badge}
<button class="play" aria-label="回听 {label}" aria-pressed="false">▶ 回听 {length:.1f} 秒</button>
<audio preload="none" src="data:audio/wav;base64,{sound}"></audio></header>
<div class="line"><span>合成原文</span><div>{escape(truth)}</div></div>
<div class="line"><span>{source}</span><div>{highlight(truth,left)}</div></div>
<div class="line final"><span>最终转写</span><div>{highlight(truth,right)}</div></div>
{review_html}</article>''')
    return summary, f'<section><h2>{title}</h2>{"".join(cards)}</section>'


def main():
    old=ev.baseline()
    run=ev.latest()
    meta=json.loads(local(run/"completed.json").read_text(encoding="utf-8"))
    if meta["baseline"]!=ev.BASE_HASH or not meta["holdout"]:
        raise ValueError("需要含新增对照的完整复测。")
    reviews, sounds = [], []
    for group in ("base","compare","holdout"):
        data=json.loads(local(run/group/"asr-review.json").read_text(encoding="utf-8-sig"))
        indexed={row["id"]:row for row in data["items"]}
        reviews.extend(indexed.get(i,{}) for i in range(1,data["total"]+1))
        sounds.extend(clips(run,group))
    part1=section("A　已知样本 · 13 条","默认语速 9 条，另 4 条为加速复读。旧版与最终转写使用相同音频。",
                  ev.REF,old,ev.read_pair([run/g for g in ev.GROUPS]),ev.RATE_LABELS,reviews[:13],sounds[:13],"A")
    holdout=run/"holdout"
    part2=section("B　新增对照 · 6 条","单独合成的混淆词和数字对照。比较本次复核前后，不计入 A 组。",
                  ev.holdout_references(),ev.utterances(holdout/"transcript.raw.md",meta["holdout"]),
                  ev.utterances(holdout/"transcript.md",meta["holdout"]),["默认"]*6,reviews[13:],sounds[13:],"B")
    page=TEMPLATE.replace("@SUMMARY@",part1[0]+part2[0]).replace("@SAMPLES@",part1[1]+part2[1])
    dest=ev.OUTPUT/"转写对照与回听.html"
    if dest.exists():local(dest)
    dest.write_text(page,encoding="utf-8")
    print(dest,len(page),"chars")


TEMPLATE="""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; media-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>中英文转写对照与回听 · 会议录音笔</title>
<style>
*{box-sizing:border-box} body{margin:auto;background:#f3f6f6;color:#173338;font:16px/1.7 'Microsoft YaHei UI',sans-serif}
main{max-width:1050px;padding:36px 28px 70px;margin:auto}h1,h2,p{margin:0}h1{font-size:32px;letter-spacing:-.5px}
h2{font-size:19px}p,footer{font-size:14px;color:#506770}em{font:700 15px Consolas,monospace;color:#007968}
.intro{font-size:13px;color:#087969;letter-spacing:1px;font-weight:700}.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:22px 0}
.summary,article{background:white;border:1px solid #d8e5e3;border-radius:14px;padding:20px 24px}
.summary p{min-height:52px;margin-top:4px}.kpis{display:flex;justify-content:space-between;gap:6px;border-top:1px solid #e1eae9;padding-top:14px;color:#546b74;font-size:13px}
strong{display:block;color:#007568;font-size:17px;font-variant-numeric:tabular-nums}s{font-size:14px;color:#66787c;text-decoration:none;font-weight:400}
nav,header{display:flex;align-items:center;gap:9px;flex-wrap:wrap}nav{position:sticky;top:0;background:#f3f6f6;padding:13px 0;border-bottom:1px solid #dce5e4;z-index:1}
button{font-family:inherit;font-size:14px;padding:8px 14px;background:white;color:#23474b;border:1px solid #cededc;border-radius:20px;cursor:pointer}
button:hover{border-color:#007966}button[aria-pressed=true]{background:#007767;color:white;border-color:#007767}
.play{margin-left:auto;background:#e4f5f1;color:#006d5d;border:none;font-weight:700}.play:hover{box-shadow:0 0 0 1px #007966}
output{font-size:13px;color:#556973;margin-left:auto}section h2{margin:24px 0 12px}article{margin:12px 0;overflow-wrap:anywhere}
header{margin-bottom:10px}header span{font-size:13px}b{color:#007366;background:#e2f4ef;padding:2px 8px;border-radius:5px;font-size:12px}
.warn{background:#fff0d0;color:#815000}.bad,mark{background:#ffe1db;color:#952416;border-radius:3px}mark{font-weight:700}
.line,aside{display:grid;grid-template-columns:88px 1fr;align-items:baseline;gap:6px;margin:5px 0}
span{color:#60777b;font-size:14px}.final{font-weight:600;color:#005f53}.final span{color:inherit}
aside{border-top:1px dashed #d7e3e2;margin-top:12px;padding-top:9px;color:#41565f;font-size:14px}small{display:block;color:#677b81;font-size:13px}
footer{margin-top:24px}button:focus-visible{outline:3px solid #547bd6}article.active{border-color:#007767;box-shadow:0 0 0 1px #007767}
@media(max-width:860px){.grid{grid-template-columns:1fr}.summary p{min-height:auto;margin-bottom:12px}}
@media(max-width:540px){main{padding:20px 13px}h1{font-size:25px}article,.summary{padding:14px}button{font-size:13px;padding:7px 10px}
.line,aside{grid-template-columns:65px 1fr}strong{font-size:14px}s{font-size:12px}header,nav{gap:6px}output{display:none}}
</style></head><body><main><div class="intro">会议录音笔　/　本机语音测试</div>
<h1>中英文转写对照与回听</h1>
<p>Windows 慧慧合成语音 · 所有片段均已嵌入，点击回听即可本地播放。</p>
<div class="grid">@SUMMARY@</div>
<p>复核使用已知技术词表，A 组也参与了规则调整。合成读音无法覆盖真人口音、重叠讲话和会议噪声，结果只反映这批样本。</p>
<nav aria-label="筛选样本"><button data-filter="all" aria-pressed="true">全部</button>
<button data-filter="old">原来听错</button><button data-filter="error">仍有误</button><button data-filter="check">存疑</button><output aria-live="polite"></output></nav>
<p>红色标记错词或缺字位置。存疑表示两次听写有分歧，最终转写仍可能正确。第二候选只在复核记录提供时展示，不参与评分。</p>
@SAMPLES@
<footer>按预先指定的术语逐次计数。整句比较忽略大小写、空格和普通标点，统一数字写法，保留负号与小数点。字符错误率按各句最少增删改次数之和除以参考字符总数计算。</footer>
</main><script>
const cards=[...document.querySelectorAll('article')],filters=[...document.querySelectorAll('[data-filter]')];
let playing;
function stop(){
 if(!playing)return;
 const item=playing,btn=item.querySelector('button'),a=item.querySelector('audio');
 playing=null;a.pause();item.classList.remove('active');btn.textContent=btn.dataset.label;btn.setAttribute('aria-pressed',false);
}
for(const card of cards){
 const btn=card.querySelector('button'),a=card.querySelector('audio');btn.dataset.label=btn.textContent;
 btn.onclick=async()=>{
  if(playing===card){stop();return}
  stop();playing=card;card.classList.add('active');btn.textContent='■ 停止';btn.setAttribute('aria-pressed',true);
  try{a.currentTime=0;await a.play()}catch(e){if(playing===card){stop();btn.textContent='重试播放'}}
 };
 a.onended=()=>{if(playing===card)stop()};
}
for(const btn of filters){
 const f=btn.dataset.filter,match=el=>f==='all'||el.dataset[f]==='1';
 btn.textContent+=' '+cards.filter(match).length;
 btn.onclick=()=>{
  stop();filters.forEach(b=>b.setAttribute('aria-pressed',b===btn));
  cards.forEach(el=>el.hidden=!match(el));
  document.querySelectorAll('section').forEach(el=>el.hidden=!el.querySelector('article:not([hidden])'));
  document.querySelector('output').textContent='显示 '+cards.filter(match).length+' 条';
  const start=document.querySelector('.grid').getBoundingClientRect().bottom+window.scrollY;
  if(window.scrollY>start)window.scrollTo(0,start);
 };
}
filters[0].click();
</script></body></html>"""


if __name__=="__main__":
    main()
