
const viewer = id('viewer'), canvas = id('canvas'), ratio = id('ratio');
let picture = null, factor = 1, fitted = false, opener = null;
function zoom(value, location) {
    if (!picture || !picture.naturalWidth) return;
    const w = picture.naturalWidth, h = picture.naturalHeight;
    fitted = value === 'fit';
    const next = fitted ? Math.min(1, canvas.clientWidth / w, canvas.clientHeight / h)
                        : Math.min(5, Math.max(.05, value));
    const rect = picture.getBoundingClientRect(), box = canvas.getBoundingClientRect();
    const x = location ? location.clientX : box.left + canvas.clientWidth / 2;
    const y = location ? location.clientY : box.top + canvas.clientHeight / 2;
    const rx = fitted || !rect.width ? .5 : (x - rect.left) / rect.width;
    const ry = fitted || !rect.height ? .5 : (y - rect.top) / rect.height;
    picture.width = Math.max(1, Math.floor(w*next));
    picture.height = Math.max(1, Math.floor(h*next));
    factor = next;
    ratio.textContent = Math.round(factor*100) + '%';
    canvas.scrollLeft = rx*picture.width - canvas.clientWidth/2;
    canvas.scrollTop = ry*picture.height - canvas.clientHeight/2;
}
for (const button of document.querySelectorAll('.shot')) button.addEventListener('click', () => {
    opener = button;
    const shot = button.querySelector('img');
    id('viewer-label').textContent = shot.alt;
    picture = shot.cloneNode(false);
    canvas.replaceChildren(picture);
    viewer.showModal();
    if (picture.complete) zoom('fit');
    else picture.addEventListener('load', () => zoom('fit'), {once:true});
});
id('more').addEventListener('click', () => zoom(factor*1.5));
id('less').addEventListener('click', () => zoom(factor/1.5));
id('actual').addEventListener('click', () => zoom(1));
id('fit').addEventListener('click', () => zoom('fit'));
canvas.addEventListener('click', e => {
    if (picture && e.target === picture) zoom(factor >= 2 ? 'fit' : Math.max(1,factor*2), e);
});
viewer.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === '+' || e.key === '=') zoom(factor*1.5);
    if (e.key === '-') zoom(factor/1.5);
    if (e.key === '0') zoom('fit');
});
window.addEventListener('resize', () => { if (viewer.open && fitted) zoom('fit'); });
id('close').addEventListener('click', () => viewer.close());
viewer.addEventListener('close', () => {
    canvas.replaceChildren();
    picture = null;
    if (opener) opener.focus({preventScroll:true});
});
for (const link of document.querySelectorAll('[data-frame-time]')) link.addEventListener('click', e => {
    e.preventDefault();
    previous = link;
    id('return').hidden = false;
    const video = players.find(p => p.localName === 'video' && !p.error);
    if (video && video !== player) switchTo(video);
    const box = source.getBoundingClientRect();
    if (box.top < 0 || box.top > innerHeight*.4 || matchMedia('(max-width:900px)').matches)
        source.scrollIntoView({block:'start'});
    manualUntil = 0;
    playAt(Number(link.dataset.frameTime), true);
});
