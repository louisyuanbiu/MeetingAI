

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
