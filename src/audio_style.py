"""Locally embedded styles and behaviour for the raw audio edition."""

CSS = r"""

:root{--ink:#15283e;--sub:#5c7086;--rule:#e0e7ef;--accent:#1d69b3;--teal:#185f9e;--wash:#e9f3fc;--page:#f3f6fa}
body{font-family:"Segoe UI","Microsoft YaHei UI","PingFang SC",sans-serif}
.wrap{width:min(1176px,calc(100% - 76px))}
header{border-color:#e7edf4;background:#fff}
header .wrap{min-height:66px}
.logo{border-radius:11px;background:linear-gradient(135deg,#278fce,#1e5caa)}
.logo i:nth-child(4){background:#c3f0ff}
.brand span{font-size:14px}
.tools{gap:12px}.tools label{margin-right:6px}
.tools button,#close-source{border:1px solid var(--rule);box-shadow:0 2px 4px #1b36510a;background:white;color:#29445d;border-radius:22px;display:inline-flex;align-items:center;gap:6px;padding:7px 15px;white-space:nowrap;font-weight:600}
.tools #open-source{color:var(--teal);background:#f3f8fe;border-color:#d5e5f7}
.tools button:hover,#close-source:hover,.tools #open-source:hover{background:#e2effd;text-decoration:none}
main.wrap{display:grid;grid-template-columns:230px minmax(0,1fr);gap:clamp(25px,3.5vw,52px);align-items:start;margin:36px auto 60px}
article{padding:0;background:none;box-shadow:none;border:none}
article:only-child{grid-column:1/-1}
#brief{padding:0 5px 6px}
.meta{font-size:13px;gap:9px 16px}
.meta .mode{border-radius:24px;color:#184974;padding:5px 13px;gap:8px;background:#e1eefb}
.meta .mode:before{content:"";height:7px;width:7px;border-radius:50%;background:#12856c}
.meta .visual-mode{gap:5px;color:#27598a;background:#e7eff9}
.meta .visual-mode:before{display:none}
h1{font-size:clamp(29px,2.5vw,36px);line-height:1.36;letter-spacing:-.032em;margin:16px 0 10px;font-weight:730;text-wrap:balance}
h1 em{font-style:normal;color:var(--accent)}
.overview{font-size:16px;line-height:1.88;margin-top:0;color:#475e76}
.shortcuts{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.shortcuts a{display:inline-flex;align-items:center;gap:7px;padding:5px 12px;border-radius:9px;font-size:13px;font-weight:600;color:#24598b;background:#fff;border:1px solid #d8e4f2}
.shortcuts a:hover{background:#e6f1fd;text-decoration:none}
.shortcuts a .ico{width:16px;height:16px}
.notice{font-size:13px;line-height:1.65;margin-top:15px;padding:9px 13px;border:1px solid #ebd8af;background:#fffaee;color:#805614;border-radius:9px}
.notice p+p{margin:0}
.outline{margin:0;display:block;position:sticky;top:24px;max-height:calc(100vh - 46px);overflow:auto;scrollbar-width:thin;scrollbar-color:#c5d5e5 transparent}
.outline details{margin:0}
.outline summary{display:flex;align-items:center;justify-content:space-between;color:#657991;font-size:13px;letter-spacing:.05em;padding:5px 13px 12px}
.outline summary::-webkit-details-marker{display:none}
.outline details[open] summary svg{transform:rotate(180deg)}
.outline a{display:grid;grid-template-columns:21px minmax(0,1fr);line-height:1.55;align-items:start;gap:7px;padding:9px 12px;border-radius:9px;font-size:13.5px;color:#516982;font-weight:450}
.outline a>span:first-child,.outline a>svg{color:#8196ae;font-size:12px;font-variant-numeric:tabular-nums;margin-top:2px}
.outline a svg{width:16px;height:16px}
.outline a+a{margin-top:2px}
.outline a:hover,.outline a[aria-current]{background:#e3eefb;color:#185aa1;text-decoration:none}
.outline a[aria-current]{font-weight:650}
.outline a[aria-current]>span:first-child,.outline a[aria-current] svg{color:#1c64aa}
.paper{position:relative;margin-top:20px;padding:26px 30px 23px;border-radius:19px;background:white;border:1px solid #dfe7f0;box-shadow:0 3px 9px #12375d03}
.paper h2{font-size:21px;font-weight:690;letter-spacing:-.01em;display:block;margin:0 0 10px;line-height:1.48;padding-left:16px;position:relative}
.paper h2:before{content:"";position:absolute;width:5px;height:.91em;left:0;top:.28em;border-radius:3px;background:#246db6}
.paper p{line-height:1.88;font-size:15.5px;color:#334a62}
.paper p+p{margin-top:8px}
.paper .context{font-size:14px;margin-top:14px;border-top:1px dashed var(--rule);padding-top:12px}
.paper .context summary{font-weight:550}
.paper .context[open] p:first-of-type{margin-top:8px}
.paper .refs{gap:6px;margin:15px 0 0;align-items:center}
.audio-ref{font-size:12px;color:#62788e;margin-right:4px}
.paper .cue,.paper time{color:#396285;background:#f1f6fb;border-radius:6px;padding:3px 8px;gap:4px}
.paper .cue:hover{background:#1c66ac;color:white}
.paper .cue:focus-visible{outline-color:#5790ce}
.paper .cue.playing{background:#1d66ad;color:white}
.paper .cue .ico{width:10px}
.paper .cue.figure-link{background:#e9f0fb;color:#285893}
.paper .cue.figure-link .ico{width:14px}
.paper .cue.figure-link:is(:hover,:focus-visible){color:white;background:#185f9e}
.paper .events li{display:grid;grid-template-columns:25px minmax(0,1fr);gap:13px;margin:0;padding-top:4px}
.paper .events li+li{border-top:1px solid #eaf0f5;margin-top:18px;padding-top:18px}
.pin{display:flex;align-items:center;justify-content:center;border-radius:8px;color:#226aaa;background:#eaf4ff;width:26px;height:26px;font-weight:650;font-size:13px}
#decisions .pin{color:#0f7966;background:#def5ed}
#questions .pin{background:#f1f5fa;color:#5e728c}
.assign{display:flex;gap:8px 22px;margin-top:7px;color:var(--sub);font-size:13px;flex-wrap:wrap}
.assign b{padding-left:5px;color:var(--ink);font-size:14px;font-weight:600}
.paper figure{padding:18px 20px;margin:17px 0 0;background:#f4f8fd;border:1px solid #e4edf7;border-radius:14px}
.paper figcaption{font-size:14px;font-weight:650;color:#234765;margin-bottom:14px}
.paper figure ol{display:grid;gap:14px}
.paper figure li{padding:0;margin:0;display:block;min-width:0}
.paper figure li div{display:flex;gap:5px;flex-direction:column}
.paper figure strong{color:#155894;font-size:15px;font-weight:650;line-height:1.5}
.paper figure[id^="frame-"]{background:#f7f9fc;border-color:#e0e9f3}
.paper .figure-title{align-items:center}
.paper .figure-title h3{line-height:1.5;min-width:0;font-size:16px}
.paper .figure-title>span{color:#2364a1;font-size:13px}
.paper .figure-title .cue{background:#e5eefb;color:#215c95}
.paper .figure-title .cue:is(:hover,:focus-visible){color:#fff;background:#1c66ac}
.paper .shot{background:#e7eef6}
.paper .shot span{background:#15283ecd}
.paper .shot:hover span{background:#1c66ac}
.paper figure p{font-size:14px;line-height:1.75}
.paper figure p strong{font-size:13px}
.paper figure[data-figure] strong{margin-right:0}
.paper figure[id^="frame-"] .refs{margin-top:9px}
.paper figure[id^="frame-"] .refs .cue{background:#e8eff8}
.paper figure[id^="frame-"] .refs .cue:is(:hover,:focus-visible){background:#1c66ac}
.paper figure li span{font-size:14px;line-height:1.65;color:#213c59}
.paper figure small{font-size:13px;line-height:1.6;color:#536b83}
.paper [data-figure=bars]{background:white;border:0;padding:0}
.measure+.measure{margin-top:12px}
.measure>div{display:flex;align-items:baseline;gap:8px;line-height:1.15;flex-wrap:wrap}
.measure b{color:var(--accent);margin-left:auto;font-size:24px;letter-spacing:-.025em;font-variant-numeric:tabular-nums}
.measure b small{margin-left:4px}
.measure svg{color:#226abb;height:11px;width:100%;display:block;border-radius:6px;margin-top:8px}
.measure:nth-of-type(even) svg{color:#74a6da}
.measure:nth-of-type(3n) svg{color:#398e99}
.paper [data-figure=flow] ol{display:flex;align-items:stretch;gap:28px;counter-reset:flow}
.paper [data-figure=flow] li{position:relative;flex:1;padding:14px 15px 17px;border:1px solid #cfe0f2;background:white;border-radius:11px}
.paper [data-figure=flow] li:last-child{border-color:#b7dfda;background:#edf9f6}
.paper [data-figure=flow] li:last-child strong{color:#117661}
.paper [data-figure=flow] li+li:before{content:"";position:absolute;top:50%;left:-23px;width:16px;height:2px;background:#78a0cb}
.paper [data-figure=flow] li+li:after{content:"";position:absolute;top:calc(50% - 3px);left:-14px;width:6px;height:6px;transform:rotate(45deg);border-top:2px solid #78a0cb;border-right:2px solid #78a0cb}
.paper [data-figure=flow] .step-num{display:block;color:#6385ae;font-size:12px;line-height:1.3;margin-bottom:7px;font-weight:600;letter-spacing:.075em}
.paper [data-figure=compare] ol{grid-template-columns:repeat(2,minmax(0,1fr))}
.paper [data-figure=compare] ol.n3{grid-template-columns:repeat(3,minmax(0,1fr))}
.paper [data-figure=compare] li{border-radius:11px;padding:13px 16px;background:white;border:1px solid #d9e6f5}
.paper [data-figure=compare] small{margin-top:3px;border-top:1px dashed #dae5f1;padding-top:9px}
.paper [data-figure=timeline] ol{display:block;padding-left:8px}
.paper [data-figure=timeline] li{position:relative;padding:0 0 18px 23px;border-left:2px solid #c7ddef}
.paper [data-figure=timeline] li:last-child{padding-bottom:0;border-left-color:transparent}
.paper [data-figure=timeline] li:before{content:"";position:absolute;left:-6px;top:4px;background:#3182c5;border:2px solid white;box-shadow:0 0 0 2px #c2daf2;border-radius:50%;width:7px;height:7px}
.paper [data-figure=timeline] li:last-child:before{background:#12846f;box-shadow:0 0 0 2px #b6ded5}
.paper [data-figure=timeline] li div{display:grid;gap:4px 20px;grid-template-columns:minmax(110px,24%) 1fr}
.paper [data-figure=timeline] li small{grid-column:2}
.note{margin-top:24px;padding:17px 6px;color:#657992}
#source{grid-column:1/-1;min-width:0}
#source .review-status{margin:0 0 10px;gap:4px 10px;font-size:12px}
#source .bar{padding-right:39px}
#audio-excerpt{margin:0 0 14px;padding:12px 14px;border-radius:11px;background:#edf5fd;color:#234865;font-size:14px;line-height:1.65;max-height:20vh;overflow:auto;flex-shrink:0}
#audio-excerpt b{font-size:13px;color:#185a98}
#audio-excerpt p{margin:4px 0 0}
#source #return{display:none}
#source #close-source{position:absolute;top:11px;right:13px;justify-content:center;width:33px;height:33px;padding:4px}
.shade{display:none}
@media screen{
.js #source{display:none}
.js body.open-source #source{display:flex;position:fixed;z-index:6;right:0;top:0;width:min(470px,100%);height:100dvh;max-height:100dvh;box-shadow:-8px 0 30px #1029471c;border-radius:18px 0 0 18px;overflow:auto}
.js body.open-source .shade{display:block;position:fixed;z-index:5;inset:0;background:rgba(13,29,48,.23)}
.js body.open-source{overflow:hidden}
.js body.open-source #scroll{flex:1;max-height:none;min-height:110px}
}
@media(max-width:1080px){
 .wrap{width:calc(100% - 46px)}main.wrap{grid-template-columns:187px minmax(0,1fr);gap:22px}
 .paper{padding:22px}.paper figure{padding:15px}.paper [data-figure=flow] ol{gap:24px}
 .paper [data-figure=flow] li{padding:11px}
}
@media(max-width:860px){
 main.wrap{display:block;margin-top:17px}.wrap{width:min(750px,calc(100% - 32px))}
 .outline{position:static;max-height:none;margin-bottom:12px;border-bottom:1px solid var(--rule)}
 .outline summary{padding:2px 4px 12px}.outline details[open] div{padding-bottom:12px}
}
@media(max-width:660px){
 .wrap{width:calc(100% - 24px)}.brand{font-size:14px}.brand span{display:none}
 .brand .logo{width:24px;height:24px;gap:1px;margin-right:7px}
 header .wrap{gap:7px}.tools{gap:6px}.tools label{display:none}
 .tools button{font-size:12px;padding:6px 9px;gap:4px}
 .meta{font-size:12px;gap:6px 10px}.meta .mode{order:0;padding:4px 10px}
 h1{font-size:26px;margin-top:13px;letter-spacing:-.02em}#brief{padding:2px 4px}
 .overview,.paper p{font-size:15px;line-height:1.8}.paper{padding:18px 16px;border-radius:15px;margin-top:15px}
 .paper h2{font-size:18px;padding-left:13px}.paper h2:before{width:4px}
 .paper figure{padding:14px}.paper [data-figure=compare] ol,.paper [data-figure=compare] ol.n3{grid-template-columns:1fr}
 .paper [data-figure=timeline] li div{grid-template-columns:1fr}.paper [data-figure=timeline] li small{grid-column:1}
 .paper .events li{gap:9px}.paper .events li+li{margin-top:12px;padding-top:12px}
 .paper .cue{font-size:11.5px;padding:3px 6px}
 .paper .figure-title{display:grid;grid-template-columns:1fr auto;gap:6px}
 .paper .figure-title h3{grid-column:1/-1;grid-row:2;font-size:15px}
 .paper figure[id^="frame-"]{padding:12px}
 .paper .shot span{padding:3px 6px;font-size:11px;right:5px;bottom:5px}
}
@media(max-width:380px){.tools button .ico{display:none}.tools button{padding:6px 8px}.logo{display:none}}
@media(min-width:661px){
 .paper [data-figure=flow] ol:is(.n5,.n6){flex-direction:column;gap:15px}
 .paper [data-figure=flow] ol:is(.n5,.n6) li{display:flex;gap:16px;padding:12px 16px}
 .paper [data-figure=flow] ol:is(.n5,.n6) li+li:before{width:2px;height:14px;left:23px;top:-15px}
 .paper [data-figure=flow] ol:is(.n5,.n6) li+li:after{display:none}
}
@media(max-width:660px){
 .paper [data-figure=flow] ol{flex-direction:column;gap:20px}
 .paper [data-figure=flow] li{display:flex;gap:13px;padding:12px}
 .paper [data-figure=flow] li+li:before{width:2px;height:12px;left:20px;top:-16px}
 .paper [data-figure=flow] li+li:after{left:17px;top:-13px;transform:rotate(135deg)}
}
@media print{
 .outline,#close-source,.shade,.interactive{display:none!important}
 .wrap{width:100%}main.wrap{margin:0;display:block}header .wrap{min-height:34px}
 h1{font-size:20pt}.overview,.paper p,.paper figure li span{font-size:10.5pt;line-height:1.6}
 .paper h2{font-size:14pt}.paper{border:none;box-shadow:none;padding:13px 0;margin:0;border-radius:0;break-inside:avoid}
 .paper figure{break-inside:avoid;margin-top:8px;padding:11px;print-color-adjust:exact}
 .paper:has(.shot){break-inside:auto}
 .paper figure p{font-size:10pt}
 .paper .context summary{display:none}.paper .cue{padding:0 5px;font-size:9pt}
 .paper .refs{margin-top:6px}.notice,.meta,.note{font-size:9pt}
}
"""

SCRIPT = r"""

const showButton=id('open-source'), hideButton=id('close-source');
const audioExcerpt=id('audio-excerpt');
const parts=Array.from(document.querySelectorAll('.outline a'));
const outline=document.querySelector('.outline details');
let lastControl=null;
function setSide(visible, from){
    document.body.classList.toggle('open-source',visible);
    showButton.setAttribute('aria-expanded',String(visible));
    if(visible){
        if(from && !source.contains(from))lastControl=from;
        if(!source.contains(document.activeElement))hideButton.focus({preventScroll:true});
    }else{
        for(const p of players)p.pause();
        document.querySelectorAll('.cue.playing').forEach(b=>b.classList.remove('playing'));
        (lastControl||showButton).focus({preventScroll:true});
    }
}
document.addEventListener('click',e=>{
    const target=e.target.closest('#open-source,[data-audio-time],[data-frame-time],[data-turn],.jump-source');
    if(target){
        audioExcerpt.hidden=!target.hasAttribute('data-audio-time');
        if(!audioExcerpt.hidden){
            audioExcerpt.querySelector('b').textContent='原音要点 · '+target.textContent.trim();
            audioExcerpt.querySelector('p').textContent=target.title.replace(/^原音片段 · /,'');
            audioExcerpt.scrollTop=0;
        }
    }
    if(target && !source.contains(target)){
        setSide(true,target);
        if(target.hasAttribute('data-frame-time')){
            audioEvidence=true;
            select(-1,false);
        }
        if(target.dataset.audioTime || target.dataset.frameTime){
            document.querySelectorAll('.cue.playing').forEach(b=>b.classList.remove('playing'));
            target.classList.add('playing');
        }
    }
},true);
hideButton.addEventListener('click',()=>setSide(false));
document.querySelector('.shade').addEventListener('click',()=>setSide(false));
document.addEventListener('keydown',e=>{
    if(!document.body.classList.contains('open-source'))return;
    if(e.key==='Escape'){e.preventDefault();setSide(false)}
    if(e.key!=='Tab')return;
    const focusEls=Array.from(source.querySelectorAll('button,input,select,summary,a,[tabindex="0"],audio,video'))
        .filter(el=>el.getClientRects().length && !el.disabled);
    if(e.shiftKey && document.activeElement===focusEls[0]){
        e.preventDefault();focusEls.at(-1).focus();
    }else if(!e.shiftKey && document.activeElement===focusEls.at(-1)){
        e.preventDefault();focusEls[0].focus();
    }
});
if(outline && parts.length){
    const smallScreen=matchMedia('(max-width:860px)');
    outline.open=!smallScreen.matches;
    smallScreen.addEventListener('change',()=>{outline.open=!smallScreen.matches});
    const areas=parts.map(a=>id(a.hash.slice(1)));
    let current=-1;
    function indicate(){
        let i=areas.findLastIndex(el=>el && el.getBoundingClientRect().top<innerHeight*.24);
        if(scrollY+innerHeight>=document.documentElement.scrollHeight-3 && scrollY>0)i=parts.length-1;
        i=Math.max(0,i);
        if(i===current)return;
        if(current>=0)parts[current].removeAttribute('aria-current');
        current=i;
        const el=parts[i];
        el.setAttribute('aria-current','location');
        if(!smallScreen.matches && outline.open){
            const rail=outline.parentNode, rect=el.getBoundingClientRect(), container=rail.getBoundingClientRect();
            if(rect.top<container.top || rect.bottom>container.bottom)
                rail.scrollTop+=rect.top-container.top-50;
        }
    }
    indicate();
    window.addEventListener('scroll',indicate,{passive:true});
    parts.forEach(a=>a.addEventListener('click',()=>{if(smallScreen.matches)outline.open=false}));
}
let folded=[];
window.addEventListener('beforeprint',()=>{
    folded=[...document.querySelectorAll('details.context:not([open])')];
    folded.forEach(el=>el.open=true);
});
window.addEventListener('afterprint',()=>{folded.forEach(el=>el.open=false);folded=[]});

"""
