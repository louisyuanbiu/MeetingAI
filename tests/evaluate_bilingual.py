r"""Offline, fixed-reference regression check for the two synthetic ASR recordings.

runtime\python.exe -I -X utf8 tests\evaluate_bilingual.py --baseline
runtime\python.exe -I -X utf8 tests\evaluate_bilingual.py --run --report
"""
from __future__ import annotations

import argparse
import base64
import bisect
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
import wave

TESTS = Path(__file__).resolve().parent
PROJECT = TESTS.parent
SOURCE = TESTS / "mixed-probe-ac58bd9f248745e7b0cf345649c5ad32"
OUTPUT = TESTS / "bilingual_eval"
BASE_HASH = "9950c963256221fafcfc05a93af29ff02ecd518f5cc85802dbd0ac651779db30"

# Fixed before running the new recognizer. These are the original SAPI inputs,
# not a reconstruction from the ASR hypothesis. Only SAPI receives this text.
FIRST = [
    ("今天评审的结论是，先不要合并这个版本，等回归测试通过再提交。", ()),
    ("请检查一下 U P F 文件，还有这个模块的 R T L 代码。", ("UPF", "RTL")),
    ("这个路径的 setup timing 还有问题，hold 已经通过了。", ("setup timing", "hold")),
    ("时钟周期是零点八纳秒，不是八纳秒。", ()),
    ("把版本从一点二改到一点三，周五之前完成 review。", ("review",)),
]
PAIRS = [
    ("这条 false path 先别加进 S D C，等检查完再说。", ("false path", "SDC")),
    ("请把 reset sync 模块的 enable 信号拉低。", ("reset sync", "enable")),
    ("这个 corner 的 worst negative slack 是负零点零五纳秒。", ("corner", "worst negative slack")),
    ("我们下周三之前只做 review，先不做 sign off。", ("review", "sign off")),
]
REF = FIRST + PAIRS + PAIRS
GROUPS = ("base", "compare")
RATE_LABELS = ["默认"]*9 + ["加快"]*4
STAMPS = ((1, 9, 16, 23, 29), (1, 7, 13, 19, 25, 30, 34, 38))
CHUNKS = tuple(f"{n:06d}.{end}" for n in range(2) for end in ("mic.wav", "out.wav", "ready"))
ROW = re.compile(r"^- \[(\d\d):(\d\d):(\d\d)]\s+\S+\s+(.*)$")


def validate_source():
    checksum = hashlib.sha256()
    for folder in [SOURCE, SOURCE / "compare"]:
        for path in [folder / "transcript.md", *(folder / "audio" / name for name in CHUNKS)]:
            if not path.is_file() or path.is_symlink() or path.resolve() != path:
                raise ValueError(f"原始测试文件缺失或重定向 {path}")
            key = path.relative_to(SOURCE).as_posix().encode()
            checksum.update(key + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    if checksum.hexdigest() != BASE_HASH:
        raise ValueError("合成录音或原始的两份转写已变化，拒绝替换基线。")
    table = (SOURCE / "中英文转写对照.md").read_text(encoding="utf-8-sig")
    if not all("| " + text + " |" in table for text, _ in PAIRS):
        raise ValueError("对照表中的合成原文已变化，请检查。")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\s+", "", text)
    # Normalize the decimal readings, isolated digits and weekdays in this
    # fixture. Do not remove a minus or a decimal point as punctuation.
    text = text.translate(str.maketrans("〇零一二三四五六七八九", "00123456789"))
    text = re.sub(r"(?<=\d)[点.](?=\d)", ".", text)
    text = re.sub(r"[负−–﹣－](?=\d)", "-", text)
    return "".join(re.findall(r"[^\W_]|(?<=\d)\.(?=\d)|-(?=\d)", text))


def distance(a, b):
    prev = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        line = [i]
        for j, y in enumerate(b, 1):
            line.append(min(prev[j]+1, line[-1]+1, prev[j-1]+(x != y)))
        prev = line
    return prev[-1]


@dataclass(frozen=True)
class Score:
    missing: tuple[str, ...]
    terms: int
    errors: int
    size: int


def score(refs, hypotheses):
    scores = []
    for (truth, terms), text in zip(refs, hypotheses, strict=True):
        ref, hyp = normalize(truth), normalize(text)
        missing = tuple(term for term in terms if not re.search(
            r"(?<![a-z])" + re.escape(normalize(term)) + r"(?![a-z])", hyp))
        scores.append(Score(missing, len(terms), distance(ref, hyp), len(ref)))
    return scores


def totals(scores):
    terms = sum(s.terms for s in scores)
    return (terms-sum(len(s.missing) for s in scores), terms,
            sum(s.errors == 0 for s in scores), len(scores),
            sum(s.errors for s in scores), sum(s.size for s in scores))


def metrics(scores):
    a, b, c, d, e, f = totals(scores)
    return " | ".join(f"{n}/{m}（{n/m:.2%}）" if m else "—" for n, m in [(a,b),(c,d),(e,f)])


def utterances(path, starts):
    # Match only the published speech lines. Never use the reference text,
    # model alternatives or review suggestions to choose the best hypothesis.
    groups = [[] for _ in starts]
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = ROW.fullmatch(line)
        if not match:
            if line.startswith("- ["):
                raise ValueError(f"无法解析逐字稿行 {path}")
            continue
        h, m, s, text = match.groups()
        second = int(h)*3600 + int(m)*60 + int(s)
        index = max(0, bisect.bisect_right(starts, second+1)-1)
        groups[index].append(text.strip())
    return [" ".join(parts) for parts in groups]


def read_pair(paths, name="transcript.md"):
    return [s for folder, times in zip(paths, STAMPS, strict=True)
            for s in utterances(folder / name, times)]


def baseline():
    validate_source()
    old = read_pair([SOURCE, SOURCE / "compare"])
    values = totals(score(REF, old))
    if values != (16,21,8,13,11,333):
        raise ValueError(f"基线不一致 {values}")
    if normalize("负零点零五") != normalize("-0.05") or normalize("-0.05") in {normalize("0.05"), normalize("-005")}:
        raise AssertionError("小数点或负号丢失")
    return old


def holdout_references():
    # Independent controls. A recognizer never sees the text, the labels or
    # references: the test worker is launched on its own copied WAV folder.
    return [
        ("这个测试出现了 false pass，实际结果不合格。", ("false pass",)),
        ("不要把 pass 改成 path，保留原来的英文拼写。", ("pass", "path")),
        ("请先 review 这个模块，暂时不要改接口。", ("review",)),
        ("检查 false path 约束以后，再导出 S D C 文件。", ("false path", "SDC")),
        ("今天只看 hold，明天再核对 setup timing。", ("hold", "setup timing")),
        ("上一次是负零点零五纳秒，这一次是零点零五纳秒。", ()),
    ]


def synthesise(folder):
    """Offline SAPI only. Set the file stream before speaking, never a speaker."""
    script = r"""
$ErrorActionPreference='Stop'
$voice=New-Object -ComObject SAPI.SpVoice
$token=$voice.GetVoices() | Where-Object { $_.GetDescription() -like '*Huihui*' } | Select-Object -First 1
if(!$token){throw 'No local Huihui SAPI voice'}
$voice.Voice=$token
$voice.Rate=0
$sentences=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd())) | ConvertFrom-Json
$i=0
foreach($s in $sentences){
    $file=New-Object -ComObject SAPI.SpFileStream
    $file.Format.Type=18
    $file.Open((Join-Path $PWD "sample-$i.wav"),3,$false)
    try {
        $voice.AudioOutputStream=$file
        $null=$voice.Speak([string]$s,0)
    } finally { $file.Close() }
    $i++
}
"""
    # Standard input is only used by this isolated local speech synthesizer.
    command = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    payload = json.dumps([s for s, _ in holdout_references()], ensure_ascii=False).encode()
    subprocess.run([str(command), "-NoProfile", "-NonInteractive", "-Command", script],
                   cwd=folder, check=True, timeout=100, input=base64.b64encode(payload),
                   creationflags=subprocess.CREATE_NO_WINDOW)
    audio = folder / "audio"
    audio.mkdir()
    starts, pcm = [], bytearray()
    for i in range(len(holdout_references())):
        pcm.extend(bytes(48000))  # 1.5 s of silence between utterances
        starts.append(len(pcm)//32000)
        with wave.open(str(folder / f"sample-{i}.wav"), "rb") as src:
            if src.getparams()[:3] != (1,2,16000):
                raise ValueError("SAPI 未返回 16 kHz 16 位单声道语音")
            pcm.extend(src.readframes(src.getnframes()))
    pcm.extend(bytes(32000))
    for order, start in enumerate(range(0, len(pcm), 960000)):
        part = pcm[start:start+960000]
        for tag, content in [("mic",part), ("out",bytes(len(part)))]:
            with wave.open(str(audio / f"{order:06d}.{tag}.wav"),"wb") as dest:
                dest.setparams((1,2,16000,0,"NONE","not compressed"))
                dest.writeframes(content)
        (audio / f"{order:06d}.ready").touch()
    return starts


def output_folder():
    if OUTPUT.resolve() != OUTPUT or OUTPUT.is_symlink() or OUTPUT.is_junction():
        raise ValueError("输出位置不可重定向。")
    OUTPUT.mkdir(exist_ok=True)


def copy_tracks(group, dest):
    src = SOURCE / ("compare" if group == "compare" else "") / "audio"
    (dest / "audio").mkdir()
    for name in CHUNKS:
        shutil.copyfile(src / name, dest / "audio" / name)


def check_tracks(group, dest):
    src = SOURCE / ("compare" if group == "compare" else "") / "audio"
    for name in CHUNKS:
        if (dest / "audio" / name).read_bytes() != (src / name).read_bytes():
            raise ValueError(f"复测与基线的音频不相同 {group}/{name}")


def run(include_holdout):
    output_folder()
    folder = OUTPUT / datetime.now().strftime("run-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    print("复测目录", folder, flush=True)
    meta = {"baseline":BASE_HASH, "holdout":[]}
    for group in (*GROUPS, *(["holdout"] if include_holdout else [])):
        dest = folder / group
        dest.mkdir()
        if group == "holdout":
            meta["holdout"] = synthesise(dest)
        else:
            copy_tracks(group, dest)
            check_tracks(group, dest)
        print("正在本机转写", group, flush=True)
        subprocess.run([str(PROJECT / "runtime/python.exe"), "-B", "-I", "-X", "utf8",
                        str(PROJECT / "src/transcribe.py"), str(dest)],
                       cwd=PROJECT, stdin=subprocess.DEVNULL, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        if not (dest / "transcript.md").is_file():
            raise ValueError(f"{group} 未生成逐字稿")
    validate_source()
    (folder/"completed.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def latest():
    output_folder()
    for folder in sorted(OUTPUT.glob("run-*"), reverse=True):
        if (re.fullmatch(r"run-\d{8}-\d{6}-\d{6}", folder.name) and
                folder.resolve()==folder and (folder/"completed.json").is_file()):
            return folder
    raise FileNotFoundError("请先执行 --run。")


def esc(text):
    return (str(text).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
            .replace("|","&#124;").replace("\n"," ").strip()) or "（无转写）"


def audit(folder):
    path = folder / "asr-review.json"
    if not path.is_file():
        return "未产生审核文件，无法确认是否执行复核。", []
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    statuses = {"ok":"完成", "partial":"部分完成", "unavailable":"不可用", "disabled":"已关闭"}
    state = data["status"]
    items = data["items"]
    changed = sum(i["raw"]!=i["text"] for i in items)
    uncertain = sum(bool(i["uncertain"]) for i in items)
    line = (f"复核{statuses.get(state, state)}，模型 {esc(data.get('model') or '未注明')}，"
            f"已检查 {data['checked']}/{data['total']} 段，改写 {changed} 段，标记待核对 {uncertain} 段。")
    review = [f"| {folder.name} | {i['time']} | {esc(i['raw'])} | {esc(i['text'])} | "
              f"{'是' if i['uncertain'] else '否'} | {esc(i['reason'])} |"
              for i in items if i["uncertain"] or i["raw"]!=i["text"]]
    return line, review


def detail(refs, left, right, labels, old_name, new_name):
    before, after = score(refs, left), score(refs, right)
    rows = [f"| 样本 | 合成原文 | {old_name} | {new_name} | 字符编辑数 | 复测漏掉的术语 |",
            "| --- | --- | --- | --- | --- | --- |"]
    for i, ((truth,_), a, b, x, y, label) in enumerate(
            zip(refs,left,right,before,after,labels,strict=True),1):
        rows.append(f"| {i} · {label} | {esc(truth)} | {esc(a)} | {esc(b)} | "
                    f"{x.errors} → {y.errors} | {'、'.join(y.missing) or '—'} |")
    return rows


def impact(refs, raw, text):
    pairs = list(zip(score(refs,raw),score(refs,text),strict=True))
    improved = sum(a.errors>b.errors for a,b in pairs)
    worsened = sum(a.errors<b.errors for a,b in pairs)
    spoiled = sum(a.errors==0 and b.errors>0 for a,b in pairs)
    lost = sum(len(set(b.missing)-set(a.missing)) for a,b in pairs)
    return (f"按字符编辑数，{improved} 句减少，{worsened} 句增加，其中原本全对却被改错的有 {spoiled} 句。"
            f"原本命中、复核后遗漏的术语有 {lost} 次。")


def report(folder, old):
    meta = json.loads((folder/"completed.json").read_text(encoding="utf-8"))
    if meta.get("baseline") != BASE_HASH:
        raise ValueError("复测与当前基线的输入不一致。")
    pair = [folder / name for name in GROUPS]
    for group, path in zip(GROUPS,pair):
        check_tracks(group,path)
    final = read_pair(pair)
    raw = (read_pair(pair,"transcript.raw.md") if all((p/"transcript.raw.md").is_file() for p in pair)
           else None)
    print("正式逐字稿 | " + metrics(score(REF, final)))
    table = ["| 版本 | 术语命中 | 整句全对 | 字符错误率（越低越好） |", "| --- | --- | --- | --- |"]
    header = ["# 中英文技术会议转写复测", "",
              "本机 Windows 慧慧合成语音。使用相同的两组双轨 WAV，麦克风轨为合成语音，会议声轨静音。"
              "默认语速 9 条，另有 4 条加速重读同样的句子，共 13 条，只有 9 条不同文本。"
              "它们是已知的回归样本，结果不能推算为真人会议或其他口音的识别准确率。", "",
              "## 同一批录音的结果", "", *table,
              "| 上次保留的原始逐字稿 | "+metrics(score(REF,old))+" |"]
    if raw is not None:
        header.append("| 本次复核前 | "+metrics(score(REF,raw))+" |")
    header += ["| 本次正式逐字稿 | "+metrics(score(REF,final))+" |","",
               impact(REF,raw,final) if raw is not None else "缺少复核前的逐字稿，无法单独判断复核的影响。","",
               "### 分语速比较","",*table]
    for title, sub in [("默认",slice(0,9)),("加快",slice(9,13))]:
        for version, text in [("基线",old),("复测",final)]:
            header.append(f"| {title} · {version} | {metrics(score(REF[sub], text[sub]))} |")
    header += ["","## 逐句核对","","第 10 至 13 条分别是第 6 至 9 条的加速复读。", "",
               *detail(REF,old,final,RATE_LABELS,"基线","正式逐字稿")]
    folders = pair[:]
    if meta.get("holdout"):
        controls, starts = holdout_references(), meta["holdout"]
        dest = folder/"holdout"
        folders.append(dest)
        text = utterances(dest/"transcript.md",starts)
        header += ["", "## 新增独立对照", "",
                   "以下为另行合成的混淆词、保留原词及数字对照，不计入前 13 条。"
                   "只对照同次转写复核前后的文本，不存在这组录音的历史基线。","",*table]
        if (dest/"transcript.raw.md").is_file():
            initial = utterances(dest/"transcript.raw.md",starts)
            header += ["| 本次复核前 | " + metrics(score(controls,initial)) + " |",
                       "| 正式逐字稿 | " + metrics(score(controls,text)) + " |","",
                       impact(controls,initial,text),"",
                       *detail(controls,initial,text,["默认"]*len(controls),"本次复核前","正式逐字稿")]
        else:
            header += ["| 正式逐字稿 | " + metrics(score(controls,text)) + " |","",
                       "缺少复核前逐字稿，不作误改归因。"]
    header += ["","## 复核过程","",
               "按转写片段统计。待核对建议不当作命中，正式评分只读取逐字稿中的已发布文字。",""]
    review = []
    for dest in folders:
        summary, records = audit(dest)
        review.extend(records)
        location = dest.relative_to(OUTPUT).as_posix()
        links = " · ".join(f"[{label}]({location}/{file})" for file,label in
                           [("transcript.md","正式逐字稿"),("transcript.raw.md","复核前"),
                            ("asr-review.json","审核记录")] if (dest/file).is_file())
        name = {"base":"前五句", "compare":"双语速八句", "holdout":"独立对照"}[dest.name]
        header.append(f"- **{name}**　{summary} {links}")
    if review:
        header += ["","| 录音组 | 时间 | 复核前 | 正式文字 | 待核对 | 说明 |",
                   "| --- | --- | --- | --- | --- | --- |",*review]
    terms = list(dict.fromkeys(t for _, group in REF for t in group))
    header += ["","## 评分规则","",
               "- 固定输入是旧版逐字稿与原双轨录音。重跑只处理副本，以校验和检查原文和 WAV 未变化。"
               "新、旧逐字稿按原录音中每句的起始秒划分。允许下一句提前 1 秒起读，同一时间段内按序合并，缺句记为空。",
               "- 统一全半角和大小写，移除空格和普通标点。逐位统一中文数码和阿拉伯数字，保留数字间的小数点和数字前的负号。"
               "例如 set up timing 与 setup timing 等价，负零点零五与 -0.05 等价，与 0.05 不等价。",
               "- 术语按每个样本预先指定的完整词组逐次统计。相邻英文字母不能视为词边界。共 12 种、21 次，分别为"
               " "+"、".join(terms)+"。",
               "- 规范化后整句文字完全一致才算全对。字符错误率为各句最少插入、删除、替换的总次数除以参考文本总字符数。"
               "一个汉字、一个英文字母、一个数字、小数点和负号各算一个字符。",
               f"- [旧版前五句](../{SOURCE.name}/transcript.md) · [旧版双语速八句](../{SOURCE.name}/compare/transcript.md)"
               f" · [原对照记录](../{SOURCE.name}/中英文转写对照.md)", ""]
    path = OUTPUT / "中英文转写复测.md"
    if path.exists() and (path.resolve()!=path or path.stat().st_nlink!=1):
        raise ValueError("报告路径不是独立文件。")
    path.write_text("\n".join(header),encoding="utf-8")
    print("对比报告", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="只读核验旧录音、旧转写和基线指标")
    parser.add_argument("--run", action="store_true", help="在新的副本目录执行本地转写")
    parser.add_argument("--holdout", action="store_true", help="另合成独立对照并转写，须和 --run 一起使用")
    parser.add_argument("--report", action="store_true", help="从最近一次完整复测的逐字稿生成文档")
    args = parser.parse_args()
    if args.holdout and not args.run:
        parser.error("--holdout 需要 --run")
    if args.baseline and (args.run or args.report):
        parser.error("--baseline 是单独的只读核验")
    old = baseline()
    print("样本 | 按次术语命中 | 全对句 | 字符错误率")
    print("固定基线 | " + metrics(score(REF, old)))
    folder = run(args.holdout) if args.run else None
    if args.report:
        report(folder or latest(),old)


if __name__ == "__main__":
    main()
