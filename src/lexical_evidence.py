"""Extract bounded, literal vocabulary from original utterances and local OCR.
No LLM output or corrected text can nominate or verify an entry.
"""
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
ROLE = {
    "项目": ("项目", "工程", "代号", "产品线", "project", "codename"),
    "模块": ("模块", "单元", "寄存器", "信号", "接口", "子系统", "顶层", "例化", "实例",
             "module", "endmodule", "interface", "entity", "class", "struct", "rtl"),
    "术语": ("术语", "缩写", "全称", "方案", "协议", "架构", "算法", "工具", "时序",
             "约束", "验证", "综合", "仿真", "芯片", "设计", "电路", "工艺", "网表",
             "测试", "功耗", "spec", "protocol", "algorithm", "timing", "flow", "clock"),
}
SKIP = set("""the a an and for or else if with this that is of to in as at are on off not by ok no yes
review pass path design project module new code class endmodule interface entity input output always begin
end top assign wire logic reg parameter enum void return define include todo done true false null name
version demo example test data reset enable ready default error warning system file status page line title
zoom microsoft teams feishu meeting windows tencent chrome http www ppt pdf html png jpg jpeg mp4 txt
项目 模块 评审 测试 设计 这个 那个 我们 各位 大家 当前 本次 这个项目 代码 方案 问题 名称
芯片 工作 信号 接口 时间 系统 架构 处理 流程 文件 主要 进度 相关 重点 介绍 一下 下一个
开发 验证 需要 完成 修改 检查 当前项目 今天 明天 昨天 项目组 进行 版本 软件 硬件 线上 会议 计划
命名 这里 这次 另外 技术 实现 负责 优化 新增 新的 我们的 整个 具体 最新 内容 工具 共享 经理 成员 测试代码 计划书 负责人 主管 助理 管理员
""".split())
PRIVATE = re.compile(
    r"(?i)https?[:/]|www\.|[@\\]|[a-z]:[/\\]|(?:^|\s)/[\w.]+/|(?:\d{1,3}\.){3}\d{1,3}|"
    r"\d{7,}|密码|账号|口令|电话|私钥|密钥|令牌|验证码|身份证|手机号|私人|私聊|参会人员|"
    r"access[_ -]?key|bearer|secret|token|api[_ -]?key|passwd|password|ssh-|sk[-_]|"
    r"ignore (?:the |all )?(?:previous|instructions)|不要记录|不要学习|勿记录|忽略.*(?:指令|要求)")
TOKEN = re.compile(r"(?<![A-Za-z0-9_./$+#-])[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9_/$+#-]|\.[A-Za-z0-9])")
VALID = re.compile(r"(?:[A-Za-z][A-Za-z0-9]*(?:[ _-][A-Za-z0-9]+){0,4}|[\u4e00-\u9fff]{2,8})")
CUE = re.compile(r"(项目|工程|代号|产品线|模块|单元|接口|寄存器|信号|子系统|术语|协议|算法|架构)"
                 r"(?:(?:的)?(?:名称|代号|名字|名)(?:叫做|叫|是|为)?|叫做|命名为|叫|[：:「《“\"']|(?<=代号)(?:是|为)?)\s*[：:「《“\"']*\s*"
                 r"([\u4e00-\u9fff]{2,8})(?=[」》”\"'，。；、,;：:\s]|$)")
CHINESE_SUFFIX = re.compile(r"(?:讨论|评审|推进|关于|检查|介绍|查看|这个|本次验证采用|代号为|采用|我们在|我们用|我们对|用于|使用|^|[，。；：、,;:\s「《“\"'])"
                            r"([\u4e00-\u9fff]{2,7}?)(?:的)?(项目|工程|模块|协议|子系统|算法)")
BAD_CN = re.compile(r"今天|明天|这个|那个|这次|我们|你们|大家|负责|需要|是否|开始|结束|讨论|评审|确认|完成|采用|使用|正在|本次|继续|准备|"
                    r"看看|请|姓名|联系|小组|目前|应该|叫做|什么|可以|先|已经|报告|检查|介绍|一下|问题|"
                    r"^(?:是|要|的|在|有|由|用|叫|把|这|本|为|和|不|我|你|他|名|下周|目前|相关)|[的了吗呢吧]$")
EXPLICIT = re.compile(r"(?i)(?:项目|工程|代号|模块|接口|信号|寄存器|实例|术语|协议|算法|架构|"
                      r"(?<![a-z])(?:project|module|interface|entity|codename|class|struct)(?![a-z]))"
                      r"(?:名称|代号|名)?(?:是|为|叫做|叫)?\s*[:：=「“\"']?\s*$")


def key(s):
    return "".join(c for c in unicodedata.normalize("NFKC",s).casefold() if c.isalnum())


def base_keys():
    file = ROOT/"专业词库.tsv"
    result = set()
    if file.is_file() and file.stat().st_size < 512_000:
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            fields = (line+"\t\t").split("\t")
            result.add(key(fields[0]))
            result.update(key(v) for v in fields[2].split("|") if v.strip())
    return result


def admissible(word):
    k = key(word)
    if not (2 <= len(k) <= 42) or k in SKIP or PRIVATE.search(word) or not VALID.fullmatch(word):
        return False
    if word.isascii():
        if re.search(r"[a-fA-F0-9]{14,}|[a-zA-Z0-9]{25,}|[0-9]{5,}",word):
            return False
        return len(re.findall("[A-Za-z]",word)) >= 2 and (len(k)>2 or word.isupper())
    return not BAD_CN.search(word)


def has(line, word):
    if word.isascii():
        return re.search(r"(?<![A-Za-z0-9_])"+re.escape(word)+r"(?![a-zA-Z0-9_])",line,re.I) is not None
    return word in line


def roles(line):
    return {kind: [a for a in words if has(line,a)] for kind,words in ROLE.items()}


def tokens(line):
    # Exact token sequences, including letters separated by spaces and code
    # identifiers pronounced as multiple words. No partial substring matches.
    matches = list(TOKEN.finditer(line))
    for i,m in enumerate(matches):
        for j in range(i,min(i+5,len(matches))):
            if j>i and not line[matches[j-1].end():matches[j].start()].isspace():
                break
            yield m.start(),matches[j].end(),line[m.start():matches[j].end()]


def technical(word):
    return bool(re.search(r"[_-]|[a-z][A-Z]|\d",word) or (word.isupper() and len(word)>=3))


def mentions(line):
    if not line or len(line)>1000 or PRIVATE.search(line):
        return
    cues = roles(line)
    default = next((kind for kind in ROLE if cues[kind]),None)
    proposed=[]
    for start,end,t in tokens(line):
        word = " ".join(t.split())
        if not admissible(word):
            continue
        before,after=line[:start],line[end:]
        left = EXPLICIT.search(before)
        right = re.match(r"\s*[」”\"']?\s*(?:的)?(项目|工程|模块|单元|协议|算法|信号|接口|寄存器|架构|术语|子系统)",after)
        adjacent = (left.group() if left else "") + (right[1] if right else "")
        kind = next((k for k,lst in roles(adjacent).items() if lst),None)
        if " " in word:
            # Use the entire spoken name, not arbitrary n-grams in English prose.
            if (start and before[-1].isspace() and re.search(r"[a-zA-Z0-9]\s+$",before)
                    and not left) or re.match(r"\s+[a-zA-Z0-9]",after):
                continue
            if not kind and not (default and technical(word)):
                continue
            if any(s.casefold() in SKIP for s in word.split() if len(s)>1):
                continue
        elif not technical(word) and not kind:
            continue
        if not kind and not default:
            continue
        if not kind and " " not in word and (re.search(r"[a-zA-Z]\s+$",before) or re.match(r"\s+[a-zA-Z]",after)):
            continue
        proposed.append((start,end,word,kind or default))
    edge = -1
    for start,end,word,kind in sorted(proposed,key=lambda p:(p[0],-p[1])):
        if start >= edge:
            yield word,kind
            edge = end
    for m in CUE.finditer(line):
        if admissible(m[2]):
            yield m[2],next(k for k,v in ROLE.items() if m[1] in v)
    for m in CHINESE_SUFFIX.finditer(line):
        if admissible(m[1]):
            yield m[1],next(k for k,v in ROLE.items() if m[2] in v)


def matches(word, line):
    if not line or PRIVATE.search(line):
        return False
    if not word.isascii():
        return word in "".join(line.split())
    return any(key(t)==key(word) for _,_,t in tokens(line))


def agreement(raw, second):
    """Persist only exact keys already present in the first pass."""
    if not second or PRIVATE.search(second):
        return []
    return sorted({key(t) for t,_ in mentions(raw) if matches(t,second)})[:12]


def candidates(speech, frames, reserved=None):
    """Only speech can nominate a word. Visuals can supply precise spelling
    in a nearby, independently selected slide or source-code frame."""
    reserved = base_keys() if reserved is None else reserved
    spoken = defaultdict(list)
    for row in speech:
        raw, other = row["raw"],row["second"]
        if PRIVATE.search(raw) or PRIVATE.search(other):
            continue
        for word, kind in mentions(raw):
            k=key(word)
            if k in reserved or len(spoken)>=3000 and k not in spoken:
                continue
            if not spoken[k] or spoken[k][-1][0]!=row["id"]:
                both = k in row.get("agreed",()) or matches(word,other)
                spoken[k].append((row["id"],row["sec"],word,kind,both))
                # A label that only the second decoder can spell needs a
                # matching visual. It can only be a pending suggestion.
                if not both and word.isascii() and frames and len(k)>=5:
                    for _,_,alt in tokens(other):
                        sk=key(alt)
                        if (len(spoken)<3000 and sk!=k and sk not in reserved and admissible(alt)
                                and abs(len(k)-len(sk))<=3 and k[-3:]==sk[-3:]
                                and re.findall(r"\d+",k)==re.findall(r"\d+",sk)
                                and SequenceMatcher(None,k,sk,autojunk=False).ratio()>=.68):
                            spoken[sk].append((row["id"],row["sec"],alt,kind,False))
    visual=defaultdict(list)
    for frame in frames:
        for line in frame["lines"][:250]:
            if len(line)>400 or PRIVATE.search(line):
                continue
            for start,end,word in tokens(line):
                k=key(word)
                if k in spoken and admissible(word):
                    visual[k].append((frame["sec"],word))
            label = "".join(line.split())
            if not label.isascii() and admissible(label) and key(label) in spoken:
                visual[key(label)].append((frame["sec"],label))
            for name,kind in mentions(line):
                if not name.isascii() and key(name) in spoken:
                    visual[key(name)].append((frame["sec"],name))
    found=[]
    for k, seen in spoken.items():
        # Both models must corroborate the word itself, even when they
        # disagree elsewhere in the sentence, e.g. about a technical unit.
        paired = [x for x in seen if x[4]]
        evidence = paired or seen
        spellings = {w for sec,w in visual.get(k,()) if any(abs(sec-x[1])<=45 for x in evidence)}
        strong = {w for w in spellings if technical(w) and " " not in w}
        options = strong or spellings
        if not paired and len(options)!=1:
            continue
        conflict = len(options)>1
        name = next(iter(options)) if len(options)==1 else max((x[2] for x in paired),key=lambda w:(technical(w),-w.count(" ")))
        kind = next(kind for kind in ROLE if any(p[3]==kind for p in evidence))
        if not admissible(name) or key(name) in reserved:
            continue
        found.append(dict(term=name,kind=kind,hits=len({p[0] for p in paired}),
                          visual=bool(options) and not conflict, conflict=conflict))
    # Bound the persistent additions from any one meeting.
    found.sort(key=lambda r:(r["visual"], r["hits"],len(r["term"])), reverse=True)
    return found[:48]
