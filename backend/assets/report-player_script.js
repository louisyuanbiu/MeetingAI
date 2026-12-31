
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
