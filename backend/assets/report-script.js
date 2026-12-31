
'use strict';
document.documentElement.classList.add('js');
const id = key => document.getElementById(key);
const rows = Array.from(id('turns').children);
const query = id('query'), who = id('who'), view = id('scroll'), source = id('source');
const doubts = id('only-uncertain');
const refs = rows.map(row => ({sec: Number(row.dataset.sec), speaker: row.querySelector('b').textContent,
    text: (row.firstElementChild.textContent + row.querySelector('p').textContent).toLowerCase()}));
let previous = null, active = -1, manualUntil = 0, audioEvidence = false;
function filter() {
    const term = query.value.trim().toLowerCase();
    let count = 0;
    rows.forEach((row, i) => {
        const item = refs[i];
        row.hidden = !!((doubts && doubts.checked && !row.classList.contains('uncertain')) ||
            (who.value && item.speaker !== who.value) || (term && !item.text.includes(term)));
        if (!row.hidden) count++;
    });
    id('matches').textContent = count + ' 段';
    id('empty').hidden = !!count;
    view.scrollTop = 0;
}
function clearFilter() {
    query.value = ''; who.value = '';
    if (doubts) doubts.checked = false;
    filter();
}
if (query) {
    query.addEventListener('input', filter);
    who.addEventListener('change', filter);
    if (doubts) doubts.addEventListener('change', filter);
    id('clear').addEventListener('click', clearFilter);
}
for (const kind of ['wheel', 'touchstart', 'keydown']) {
    view.addEventListener(kind, () => { manualUntil = Date.now()+12000; }, {passive:true});
}
function select(i, force) {
    if (active === i && !force) return;
    if (active >= 0) rows[active].classList.remove('active');
    active = i;
    if (i < 0) return;
    const row = rows[i];
    row.classList.add('active');
    if (row.hidden || (!force && manualUntil > Date.now())) return;
    const bounds = row.getBoundingClientRect(), box = view.getBoundingClientRect();
    if (force || bounds.top < box.top || bounds.bottom > box.bottom)
        view.scrollTop += bounds.top - box.top - 8;
}
function sync(player) {
    if (audioEvidence || player.hidden || !rows.length) return;
    const t = Math.floor(player.currentTime);
    if (active >= 0 && refs[active].sec === t) return;
    let lo = 0, hi = refs.length;
    while (lo < hi) {
        const m = (lo + hi) >> 1;
        if (refs[m].sec <= t) lo = m + 1;
        else hi = m;
    }
    select(lo-1, false);
}

const players = Array.from(document.querySelectorAll('audio,video'));
let player = players[0];
const switches = Array.from(document.querySelectorAll('[data-media]'));
function message(text) {
    const box = document.getElementById('media-msg');
    if (box) { box.textContent = text; box.hidden = !text; }
}
function switchTo(next) {
    for (const b of switches) b.setAttribute('aria-pressed',String(idPlayer(b)===next));
    for (const p of players) { if (p !== next) p.pause(); p.hidden = p !== next; }
    player = next;
    message('');
}
function idPlayer(b) { return players.find(p => p.localName === b.dataset.media); }
function onError(p) {
    if (p !== player) return;
    const alternative = players.find(item => item !== p && !item.error);
    if (alternative) {
        const t = p.currentTime;
        switchTo(alternative);
        alternative.currentTime = t;
        message('当前文件无法播放，已切换回放来源。');
    } else message('无法播放，请确认录音和录像文件与此文档位于同一目录。');
}
function playAt(sec, play) {
    if (!player) return;
    if (player.error) onError(player);
    if (player.error) return;
    const p = player;
    p.currentTime = sec;
    if (play) p.play().catch(err => {
        if (p === player && err.name !== 'AbortError') {
            if (p.error) onError(p);
            else message('已定位到原话，请按播放器上的播放按钮。');
        }
    });
}
for (const p of players) {
    p.addEventListener('error', () => onError(p));
    p.addEventListener('playing', () => { if (p===player) message(''); });
}
if (player && player.error) onError(player);
for (const b of switches) b.addEventListener('click', () => {
    const next = idPlayer(b);
    if (player === next) return;
    const t = player.currentTime, play = !player.paused;
    switchTo(next); playAt(t, play);
});

for (const p of players) p.addEventListener('timeupdate', () => sync(p));
document.addEventListener('click', e => {
    const nav = e.target.closest('.jump-source');
    if (nav) {
        previous = nav;
        id('return').hidden = false;
        return;
    }
    const control = e.target.closest('[data-turn],[data-audio-time]');
    if (!control) return;
    e.preventDefault();
    const i = Number(control.dataset.turn)-1;
    audioEvidence = control.hasAttribute('data-audio-time');
    if (!audioEvidence && !rows[i]) return;
    if (!audioEvidence && rows[i].hidden) clearFilter();
    if (!source.contains(control)) {
        previous = control;
        id('return').hidden = false;
        const box = source.getBoundingClientRect();
        if (box.top < 0 || box.top > innerHeight * .4 || matchMedia('(max-width:900px)').matches)
            source.scrollIntoView({block:'start'});
    }
    manualUntil = 0;
    if (audioEvidence) {
        const audio = players.find(p => p.localName === 'audio' && !p.error);
        if (audio && audio !== player) switchTo(audio);
        select(-1, false);
        playAt(Number(control.dataset.audioTime), true);
        return;
    }
    select(i, true);
    playAt(refs[i].sec, true);
});
id('return').addEventListener('click', () => {
    if (previous) { previous.focus({preventScroll:true}); previous.scrollIntoView({block:'center'}); }
});
id('all-text').addEventListener('change', ev => {
    document.body.classList.toggle('full-print', ev.target.checked);
});
let savedCount;
window.addEventListener('beforeprint', () => {
    savedCount = id('matches').textContent;
    id('matches').textContent = rows.length + ' 段';
});
window.addEventListener('afterprint', () => { if (savedCount) id('matches').textContent = savedCount; });
id('print').addEventListener('click', () => window.print());
