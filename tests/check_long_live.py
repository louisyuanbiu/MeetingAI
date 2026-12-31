"""Accelerated three-hour screen timeline. No network, microphone, or desktop."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import wave
from unittest.mock import patch

import numpy as np

import audio_vision
import codex_audio
import keyframes
import live_meeting
import online
import relisten_publish


def chart(number):
    rgb = np.full((180,320,3),245,np.uint8)
    rgb[8:18,22:210] = (22,42,68)
    rng = np.random.default_rng(number)
    for k in range(7):
        y = 33 + 19*k
        rgb[y:y+8,24:24+rng.integers(45,270)] = (12,104,137)
    return rgb.tobytes()


def encode(f, pages):
    args = [keyframes.FFMPEG,"-v","error","-nostdin","-f","rawvideo","-s","320x180",
            "-pix_fmt","rgb24","-framerate","1/30","-i","pipe:0","-vf","fps=1",
            "-threads","3","-c:v","libx264","-preset","ultrafast","-g","2","-crf","14",
            "-pix_fmt","yuv420p","-cluster_time_limit","1000","-flush_packets","1",f/"screen.mkv"]
    subprocess.run(args,input=b"".join(chart(page) for page in pages),check=True,
                   timeout=90,creationflags=keyframes.FLAGS)
    subprocess.run([keyframes.FFMPEG,"-v","error","-nostdin","-i",f/"screen.mkv","-c","copy",
                    f/keyframes.VIDEO],check=True,timeout=25,creationflags=keyframes.FLAGS)


def simulate(root):
    f = root/"录音记录"/"2026-12-29_09-00-00"
    f.mkdir(parents=True)
    for name,value in {"session":"test","summary-mode":"combined","live-mode":"combined",
                       "live-visual":"on","video-mode":"zoom","audio-mode":"zoom","screen-offset":"0.000",
                       "duration":"10800"}.items():
        (f/(name+".txt")).write_text(value)
    pages = []
    for group in range(60):
        n = group*5
        # Revisit a page, sometimes well over an hour after it first appeared.
        pages.extend([n+1,n+2,n+3,1 if group%2 else n+1,n+4,n+5])
    encode(f,pages)
    duration = keyframes._duration(f/keyframes.VIDEO)
    assert duration == 10800, duration
    print("timeline", duration, "seconds,",len(pages),"slots,",len(set(pages)),"unique slides",flush=True)
    wav = io.BytesIO()
    with wave.open(wav,"wb") as w:
        w.setparams((1,2,16000,0,"NONE","not compressed"))
        w.writeframes(bytes(16000*2*30))
    clip = wav.getvalue()
    live = live_meeting.LiveSession(f, root)
    live.owner = os.getpid()
    live.exe = "test"
    indexed = {}
    repeats = 0
    def answer(exe,prompt,schema,clips,*,timeout,images=()):
        nonlocal repeats
        assert len(clips)==1
        brief = dict(title="图表评审",summary=f"第 {page} 页数据核对。",actions=[],decisions=[])
        if page not in indexed:
            assert len(images)==1,(slot,page,len(images),len(indexed))
            entry, = next(json.loads(line) for line in prompt.splitlines() if line.startswith('[{"image":'))
            assert entry["id"]==page
            indexed[page] = slot
            brief["pictures"]=[dict(id=page,title=f"图表 {page}",caption=f"第 {page} 页",
                                    discussion="对照数据。",refs=[1])]
        else:
            assert not images,(slot,page,"repeated")
            assert f"第 {page} 页" in prompt.split("本段再次出现")[-1]
            repeats += 1
        return dict(clips=[dict(index=1,kind="speech",notes=[dict(at=1,detail=f"核对第 {page} 页。")])],
                    brief=brief),"mock"
    start = time.perf_counter()
    with patch.object(live_meeting,"read_committed",new=lambda f,i:clip if i==slot else None), \
         patch.object(codex_audio,"ask",new=answer):
        for slot,page in enumerate(pages):
            live.next_batch()
            if (slot+1)%60==0:
                print("through",live.notes[-1]["end"],"sent",live.pictures.sent,"reused",repeats,
                      "elapsed",round(time.perf_counter()-start,1),flush=True)
    assert live.pictures.sent == len(live.pictures.kept) == 300 and repeats==60
    cards=json.loads((f/"live-notes.json").read_text(encoding="utf-8-sig"))
    assert cards[-1]["end"]=="03:00:00" and cards[-1]["pictures"][0]["id"]==300
    assert not (f/"STOP").exists()
    (f/"STOP").touch()
    errors = []
    def scan(*args,**kwargs):
        try:
            return extract(*args,**kwargs)
        except Exception as exc:
            errors.append(exc)
            raise
    extract = keyframes.extract
    with patch.object(keyframes,"extract",new=scan):
        frames, prior, warning = live.pictures.final_frames(print)
    if errors:
        raise errors[0]
    print("final candidates",len(frames),"already reviewed",len(prior),warning,flush=True)
    assert not warning and len(frames)==len(prior)==300
    calls=[]
    def finish(exe,payload,merge,**kw):
        assert not kw["attachments"]
        calls.append((merge,len(payload)))
        if not merge:
            lines=payload.splitlines()
            pictures=json.loads(lines[lines.index("已核对画面表")+1]) if "已核对画面表" in lines else []
            refs=[json.loads(line)[0] for line in lines if line[:1]=="[" and line[1:2].isdigit()]
            ids=[v["id"] for v in pictures]
            pictures=[]  # Existing pictures are referenced without re-emitting them.
        else:
            chunks=[json.loads(line) for line in payload.splitlines()]
            pictures=[]
            refs=[r for doc in chunks for item in doc["topics"] for r in item["refs"]]
            ids=[idx for doc in chunks for item in doc["topics"] for idx in item["frames"]]
        edge=lambda x:sorted(set([min(x),max(x)])) if x else []
        topic=dict(title="图表",summary="核对各页数据。",refs=edge(refs),frames=edge(ids))
        return dict(title="图表评审",overview="核对数据。",topics=[topic],decisions=[],
                    actions=[],questions=[],figures=[],visuals=pictures),"mock"
    with patch.object(online,"invoke",new=finish):
        doc, model=audio_vision.summarize("mock",f,live.records,live.models,frames,lambda _:None,prior=prior)
    relisten_publish.publish(f,doc,model,live.records,frames=frames)
    html=(f/"会议纪要.html").read_text(encoding="utf-8-sig")
    assert html.count('class="shot"')==300 and 'id="frame-300"' in html
    print("HTML",html.count('class="shot"'),"images; simulated final requests",len(calls),
          "max characters",max(n for merge,n in calls),"no JPEG re-upload")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="synthetic-3h-",dir=Path(__file__).resolve().parent) as tmp:
        simulate(Path(tmp))
