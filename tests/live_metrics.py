"""Summarize a discard-only meeting probe. No waveforms, frames or UI text."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
import sys
D = Path(__file__).resolve().parent / 'live-verify'
def rows(tag):
    for line in (D / (tag + '.log')).read_text(encoding='utf-8-sig').splitlines():
        if not line.startswith('utc='):
            continue
        row = dict(token.split('=', 1) for token in line.split() if '=' in token)
        yield row

def summarize(tag, tone, hwnd):
    data = list(rows(tag))
    txt=(D/(tone+'-tone.log')).read_text(encoding='utf-8-sig').splitlines()
    def moment(term):
        t=next(x.split(' ')[0] for x in txt if term in x)
        return datetime.fromisoformat(t).astimezone(timezone.utc).replace(tzinfo=None)
    begin, end=moment('Playback started'), moment('Playback stopped')
    assert any("complete=True" in line for line in txt)
    def instant(row):
        return datetime.combine(begin.date(),datetime.strptime(row["utc"],"%H:%M:%S.%f").time())
    # Only complete one-second test-tone windows with the external app in front.
    overlap=[r for r in data if begin+timedelta(seconds=1)<=instant(r)<=end
             and r['foreground']==str(hwnd) and r["background"]=="1"]
    print(tag,len(data),'samples')
    groups=[]
    for row in data:
        key=row['gate'],row['micStarts'],row['micStops']
        if not groups or key!=groups[-1][0]:
            groups.append((key,[]))
        groups[-1][1].append(row)
    for key,grp in groups:
        print(grp[0]['utc'],len(grp),'s gate/starts/stops','/'.join(key),
            'micPackets',grp[0]['micPackets'],'to',grp[-1]['micPackets'])
    print('peak across session',max(float(r['peak']) for r in data))
    print('full seconds in foreground test window',len(overlap))
    if overlap:
        print('audio status',set(r["audio"] for r in overlap),'min packets',min(int(r['packets']) for r in overlap),
              'outside tone max',max(float(r['tone']) for r in overlap))
        print('video status',set(r["video"] for r in overlap),'min nonblack %',min(float(r.get('nonblankPct',0)) for r in overlap),
              'max magenta %',max(float(r.get('magentaPct',100)) for r in overlap),
              'frame changes',overlap[0].get('changes'),overlap[-1].get('changes'))
    return overlap

def verify_sessions():
    runs = [
        ("zoom-e", "zoom-realtek", 593850, "zoom-e"),
        ("teams-a", "teams", 200828, "teams-speaker"),
        ("tencent-h", "tencent-default", 265390, "tencent-a"),
        ("feishu-c", "feishu", 1446022, "feishu-c"),
    ]
    for tag, tone, hwnd, positive in runs:
        data = list(rows(tag))
        overlap = summarize(tag, tone, hwnd)
        assert len(overlap) >= 4, tag
        for r in overlap:
            assert r['audio'] == r['video'] == 'ok', tag
            assert float(r['tone']) < 0.0001 and int(r['packets']) >= 90, tag
            assert float(r['magentaPct']) == 0 and float(r['nonblankPct']) > 50, tag
            assert r['gate'] == '-1', tag
        start = next(i for i,r in enumerate(data) if r['gate'] == '1')
        stop = next(i for i,r in enumerate(data) if i>start and r['gate'] == '-1')
        assert any(r['gate']=='-1' for r in data[:start]), tag
        assert all(int(r['micPackets'])==0 for r in data[:start]), tag
        assert int(data[stop-1]['micPackets']) > int(data[start]['micPackets']), tag
        assert len(data)-stop >= 10, tag
        assert all((r['gate']!='1' and r['micStops']=='1' and
                    r['micPackets']==data[stop]['micPackets']) for r in data[stop:]), tag
        assert max(float(r['peak']) for r in rows(positive)) > 0.1, positive
    print("All four live measurement sets verified.")

if __name__ == '__main__':
    if sys.argv[1:] == ['--verify']:
        verify_sessions()
    else:
        summarize(*sys.argv[1:])
