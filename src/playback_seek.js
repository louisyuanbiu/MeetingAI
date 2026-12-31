// Included in new HTML reports and supplied by ReportView for older ones.
;(() => {
    const media = document.querySelector('#source .media');
    if (!media || document.getElementById('playback-skip')) return;
    const players = Array.from(media.querySelectorAll('audio[controls],video[controls]'));
    if (!players.length) return;

    const bar = document.createElement('div');
    bar.id = 'playback-skip';
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', '快退和快进');
    const arrow = `<svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24"
        fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M3 4v6h6M3 10a9 9 0 1 1 2 8"/></svg>`;
    bar.innerHTML = `
        <button type="button" id="skip-back">${arrow}快退</button>
        <label>每次<input id="skip-seconds" type="number" min="1" max="600" step="1"
            inputmode="numeric" autocomplete="off" aria-label="每次快进或快退的秒数"
            title="输入 1 到 600 的整数，按回车或点击其他位置保存">秒</label>
        <button type="button" id="skip-forward">快进${arrow}</button>`;
    players[players.length - 1].after(bar);

    // Use the report's own stylesheet so both layouts keep their accent and print styles.
    const sheet = document.querySelector('style')?.sheet;
    if (sheet) {
        for (const rule of [
            '#playback-skip{display:flex;align-items:center;justify-content:center;gap:clamp(6px,2%,12px);margin-top:10px;font-size:13px;line-height:1.4;white-space:nowrap;flex-wrap:wrap}',
            '#playback-skip button{display:flex;align-items:center;justify-content:center;gap:5px;flex:1 0 auto;max-width:112px;padding:0 6px;height:34px;border-radius:8px;background:var(--wash);color:var(--teal);font-weight:600}',
            '#playback-skip button:enabled:hover{background:var(--teal);color:white;text-decoration:none}',
            '#playback-skip button:active{transform:translateY(1px)}',
            '#playback-skip button:disabled{opacity:.5;cursor:default}',
            '#skip-forward svg{transform:scaleX(-1)}',
            '#playback-skip label{display:flex;align-items:center;gap:5px;color:var(--sub)}',
            '#skip-seconds{width:60px;height:34px;padding:0 3px;border:1px solid var(--rule);border-radius:7px;text-align:center;font-size:14px;font-weight:600;color:var(--ink);font-variant-numeric:tabular-nums}',
            '@media print{#playback-skip{display:none}}'
        ]) sheet.insertRule(rule, sheet.cssRules.length);
    }

    const back = bar.querySelector('#skip-back'), forward = bar.querySelector('#skip-forward');
    const input = bar.querySelector('#skip-seconds');
    const key = 'meetingai.playbackStep.v1';
    const min = Number(input.min), max = Number(input.max);
    let seconds = 10;
    try {
        const saved = Number(localStorage.getItem(key));
        if (Number.isInteger(saved) && saved >= min && saved <= max) seconds = saved;
    } catch { /* Some browsers block storage for local files. */ }
    function display() {
        input.value = String(seconds);
        back.title = '快退 ' + seconds + ' 秒';
        forward.title = '快进 ' + seconds + ' 秒';
    }
    function commit() {
        const value = input.valueAsNumber;
        if (Number.isInteger(value)) {
            seconds = Math.min(max, Math.max(min, value));
            try { localStorage.setItem(key, String(seconds)); } catch { /* Keep it for this page. */ }
        }
        display();
    }
    display();
    input.addEventListener('change', commit);
    input.addEventListener('blur', commit);
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); commit(); }
    });

    // Switching sources, including automatic fallback, changes the hidden attribute.
    function current() {
        return players.find(p => !p.hidden && !p.error && p.readyState >= 1 && Number.isFinite(p.duration));
    }
    function refresh() {
        back.disabled = forward.disabled = !current();
    }
    function skip(direction) {
        const p = current();
        if (p) p.currentTime = Math.max(0, Math.min(p.duration, p.currentTime + direction * seconds));
    }
    back.addEventListener('click', () => skip(-1));
    forward.addEventListener('click', () => skip(1));
    const observer = new MutationObserver(refresh);
    for (const p of players) {
        observer.observe(p, {attributes:true, attributeFilter:['hidden']});
        for (const name of ['loadedmetadata', 'durationchange', 'emptied', 'error'])
            p.addEventListener(name, refresh);
    }
    refresh();
})();

// Some saved reports already create the skip bar. Add just the missing selector
// in that case, leaving their event handlers and saved skip interval in place.
;(() => {
    const bar = document.querySelector('#source .media #playback-skip');
    if (!bar || bar.querySelector('#playback-rate')) return;
    const players = bar.parentElement.querySelectorAll('audio[controls],video[controls]');
    if (!players.length) return;

    const label = document.createElement('label');
    label.innerHTML = `<span>倍速</span>
        <select id="playback-rate" aria-label="播放倍速" title="播放倍速" autocomplete="off">
            <option value="0.5">0.5×</option>
            <option value="1" selected>1×</option>
            <option value="1.25">1.25×</option>
            <option value="1.5">1.5×</option>
            <option value="2">2×</option>
        </select>`;
    bar.setAttribute('aria-label', '回放控制');
    bar.append(label);
    const sheet = document.querySelector('style')?.sheet;
    if (sheet) {
        for (const rule of [
            '#playback-skip{container-type:inline-size}',
            '#playback-rate{width:72px;height:34px;padding:0 4px;border:1px solid var(--rule);border-radius:7px;color:var(--teal);background:white;cursor:pointer;font-size:14px;font-weight:600;font-variant-numeric:tabular-nums}',
            '#playback-rate:hover{border-color:var(--teal)}',
            '@container (max-width:360px){#playback-skip label span{display:none}}',
            '@container (max-width:329px){#playback-skip button svg{display:none}}',
            '@container (max-width:280px){#playback-skip button{padding-inline:3px}#skip-seconds{width:54px}}'
        ]) sheet.insertRule(rule, sheet.cssRules.length);
    }

    const menu = label.querySelector('select');
    const key = 'meetingai.playbackRate.v1';
    const rates = new Set(Array.from(menu.options, option => option.value));
    function apply(value) {
        menu.value = rates.has(value) ? value : '1';
        const rate = Number(menu.value);
        for (const p of players) {
            // Retain the speed when a source loads, and update current playback in place.
            p.defaultPlaybackRate = rate;
            p.playbackRate = rate;
        }
    }
    let saved;
    try { saved = localStorage.getItem(key); } catch { /* Local storage may be disabled. */ }
    apply(saved);
    for (const p of players) p.controlsList?.add('noplaybackrate');
    menu.addEventListener('change', () => {
        apply(menu.value);
        try { localStorage.setItem(key, menu.value); } catch { /* Keep it for this page. */ }
    });
})();
