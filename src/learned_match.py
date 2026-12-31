"""Local, literal alignment of previously accepted names.

An anchor is evidence only outside the candidate, within its own short clause.
No proposed name appears in an uncertainty message. No meeting-specific index
is cached, and callers pass only entries that are enabled for this meeting.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re


LEXICON = Path(__file__).resolve().parents[1] / "专业词库.tsv"
KINDS = {"模块": "模块名", "项目": "项目名", "术语": "专业术语"}
ENGLISH = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[ _][A-Za-z0-9]+|-[A-Za-z][A-Za-z0-9]*){0,6}(?:\.\d+)*")
CHINESE = re.compile(r"[\u3400-\u9fff]{2,16}")
TOKEN = re.compile(r"[A-Za-z0-9]+(?:\.\d+)*|[\u3400-\u9fff]")
SPLIT_CASE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|[ _-]")
CLAUSE = re.compile(r"[\r\n，,。！？!?；;]|(?<!\d)\.(?!\d)")
NUMBER = re.compile(r"[+−-]?\d+(?:\.\d+)*")
POLARITY = re.compile(r"不要|不能|禁止|没有|取消|拒绝|否决|无需|不|未|没|别|负|正|"
                      r"(?<![a-z])(?:no|not|never|none|without|cancel|minus|plus|negative|positive|[a-z]+n't)(?![a-z])", re.I)
RISK = re.compile(r"密码|口令|密钥|私钥|凭证|令牌|验证码|身份证|银行卡|手机号|登录名|账号|"
                  r"password|passwd|bearer|api[ _-]?key|secret|credential|access[ _-]?token|"
                  r"(?:^|[^a-z])(?:token|sk|ghp|github_pat|akia|ssh)[ _-]", re.I)
# Only simple pronoun-free, context-bearing phrases. Operators and case-sensitive
# syntax delimit protected spans, even when the words inside are separated.
PROTECTED = re.compile(
    r"\x60[^\x60\n]*(?:\x60|$)|(?:https?://|www\.|[A-Za-z]:[\\/]|[~/\\]|\.\.?[\\/])[^，,。！？!?；;\n]*"
    r"|[a-z0-9_.%+-]+@[a-z0-9_.-]+|[a-z0-9_]+(?:[./\\][a-z][a-z0-9_-]*)+"
    r"|[a-z0-9_]+(?:\[[^\]\n]*\]|\([^)\n]*\))", re.I)
SYNTAX = frozenset("_/@\\#$+−-=<>{}[]()~%:|&*'\"")
UNSAFE_WORDS = frozenset(
    "no non none nor not never without cannot cancel positive negative plus minus on off high low "
    "up down min max enable disable true false read write".split())
GENERIC = frozenset("这个 那个 会议 大家 今天 现在 我们 进行 关于 讨论 这是 一下 需要 检查 the this and".split())


def _key(text):
    return text.lower().replace("_","").replace(" ","").replace("-","")


@lru_cache(maxsize=1)
def _reserved(path, stamp, length):
    keys = set()
    if length > 512000:
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, _, aliases = (line+"\t\t").split("\t")[:3]
        keys.update(_key(s.strip()) for s in [name, *aliases.split("|")] if s.strip())
    return keys


@dataclass(frozen=True)
class Prepared:
    groups: dict
    longest: int

    def __bool__(self):
        return bool(self.groups)


def prepare(entries) -> Prepared:
    """Build once per meeting. Only the caller owns this vocabulary snapshot."""
    if isinstance(entries, Prepared):
        return entries
    if not isinstance(entries,(list,tuple)) or not entries:
        return Prepared({},0)
    try:
        info = LEXICON.stat()
        reserved = _reserved(LEXICON,info.st_mtime_ns,info.st_size)
    except (OSError, UnicodeError):
        reserved = None
    groups = defaultdict(list)
    if reserved is None:
        return Prepared({},0)  # A broken local lexicon must not change precedence.
    for entry in entries[:1000]:
        if not isinstance(entry,dict) or entry.get("enabled",True) not in (True,1):
            continue
        name, kind, anchors = (entry.get(k) for k in ("term","kind","anchors"))
        if (not isinstance(name,str) or not isinstance(kind,str) or kind not in KINDS
                or not 2<=len(name)<=60 or not isinstance(anchors,(list,tuple)) or RISK.search(name)):
            continue
        chinese = bool(CHINESE.fullmatch(name))
        if not chinese and not ENGLISH.fullmatch(name):
            continue
        key = _key(name)
        if (key in reserved or re.search(r"\d{6,}|[a-f0-9]{16,}",key)
                or ("-" in name and not re.fullmatch(r"[A-Za-z]{3,}(?:-[A-Za-z][A-Za-z0-9]*){1,3}",name))):
            continue
        parts = [s.lower() for s in SPLIT_CASE.split(name)]
        if (not chinese and (len(key)<3 or UNSAFE_WORDS.intersection(parts) or POLARITY.search(name))
                or (chinese and POLARITY.search(name))):
            continue
        valid = tuple(a.lower() for a in anchors[:32] if isinstance(a,str) and
                      2<=len(a)<=24 and a.isalnum() and a.lower() not in GENERIC)
        if not valid:
            continue
        groups[key].append((name,kind,valid,False))
        # Only repair a missing ending on an already long, multi-word term.
        # Never guess a name, number, whole word, alternative sound or prefix.
        if (kind!="项目" and len(parts)>=2 and len(key)>=8 and key.isalpha()
                and not chinese and parts[-1].isalpha()):
            for n in (1,2):
                if len(parts[-1])-n>=3 and key[:-n] not in reserved:
                    groups[key[:-n]].append((name,kind,valid,True))
    return Prepared(dict(groups),max(map(len,groups),default=0))


def valid_entry(entry) -> bool:
    """Check an individual candidate before enabling it in the application."""
    return isinstance(entry,dict) and bool(prepare([dict(entry,enabled=True)]))


def _find(text, prepared, evidence=False):
    """Return literal contiguous word runs. Only the second pass may show code."""
    spans = list(PROTECTED.finditer(text))
    groups, max_length = prepared.groups, prepared.longest
    tokens = list(TOKEN.finditer(text))
    for i,first in enumerate(tokens):
        start = first.start()
        left = text[start-1] if start else ""
        if left in SYNTAX or left==".":
            continue
        key, end = "", start
        chinese = not first.group().isascii()
        for j in range(i,min(i+20,len(tokens))):
            match = tokens[j]
            word = match.group()
            if chinese != (not word.isascii()):
                break
            gap = text[end:match.start()]
            if j!=i and not (gap.strip(" \t\u3000")=="" or (evidence and gap in ("_","-"))):
                break
            if not evidence and not chinese:
                # Never rewrite existing camelCase, dotted names or arbitrary
                # alphanumeric identifiers. A suffix such as X2 or v2 is
                # allowed only when exactly reproduced, including the digits.
                if (re.search(r"[a-z][A-Z]|[A-Z]{2}[a-z]", word) or
                        (not word.isalpha() and not re.fullmatch(r"[A-Za-z]?\d+(?:\.\d+)*",word))):
                    break
            key += word.lower()
            end = match.end()
            if len(key)>max_length:
                break
            if key not in groups:
                continue
            right = text[end:end+1]
            if right in SYNTAX or (right=="." and text[end+1:end+2].isascii() and text[end+1:end+2].isalnum()):
                continue
            if not chinese and re.match(r"[ \t\u3000]+[vVxX]?[+−-]?\d",text[end:end+16]):
                continue
            if not chinese and (text[:start].rstrip().endswith(("=", "+", "-", "−", "*","/")) or
                                text[end:].lstrip().startswith(("=", "+", "-", "−", "*","/"))):
                continue
            if any(p.start()<end and start<p.end() for p in spans):
                continue
            yield start,end,key


def _near(text,start,end):
    left = CLAUSE.split(text[max(0,start-24):start])[-1]
    right = CLAUSE.split(text[end:end+24])[0]
    return PROTECTED.sub(" ",left+" "+right).lower()


def _context(anchors, near):
    return any((a in near if not a.isascii() else
                re.search(r"(?<![a-z0-9_])"+re.escape(a)+r"(?![a-z0-9_])",near))
               for a in anchors)


def apply(text: str, second: str, entries: list[dict] | Prepared) -> tuple[str,list[str],bool]:
    """Return edited text, public audit reasons and a non-identifying review flag."""
    if not entries or not text or len(text)>4096 or RISK.search(text):
        return text,[],False
    prepared = prepare(entries)
    groups = prepared.groups
    if not groups:
        return text,[],False
    second = second or ""
    evidence = {key for _,_,key in _find(second,prepared,True)} if len(second)<=4096 else set()
    conflict = second and (NUMBER.findall(text)!=NUMBER.findall(second) or
                           POLARITY.findall(text.lower())!=POLARITY.findall(second.lower()) or RISK.search(second))
    candidates, uncertain = [],False
    for start,end,key in _find(text,prepared):
        raw = text[start:end]
        if any(name==raw for name,_,_,_ in groups[key]):
            continue
        near = _near(text,start,end)
        options = {(name,kind,repair) for name,kind,anchors,repair in groups[key]
                   if _context(anchors,near)}
        if not options:
            continue
        # A homograph with another formatting or an overlapping extraction is
        # safer to review than to silently resolve by the dictionary order.
        if len({name for name,_,_,_ in groups[key]})!=1:
            uncertain=True
            continue
        name,kind,repair=min(options)
        if repair:
            heard=raw.lower().split()
            target=[part.lower() for part in SPLIT_CASE.split(name)]
            if len(heard)!=len(target) or heard[:-1]!=target[:-1] or len(heard[-1])<3:
                continue
        if (NUMBER.findall(raw)!=NUMBER.findall(name) or
                POLARITY.findall(raw.lower())!=POLARITY.findall(name.lower()) or
                (repair and UNSAFE_WORDS.intersection(raw.lower().split())) or
                conflict or ((second or repair) and _key(name) not in evidence)):
            uncertain=True
            continue
        candidates.append((start,end,name,kind,repair))
    pieces, reasons, pos = [],[],0
    for i,(start,end,name,kind,repair) in enumerate(candidates):
        if ((i and candidates[i-1][1]>start) or
                (i+1<len(candidates) and candidates[i+1][0]<end)):
            uncertain=True
            continue
        pieces.extend([text[pos:start],name])
        pos=end
        reasons.append(("根据二次转写补全" if repair else "统一")+"已学习的"+KINDS[kind]+"写法")
    result="".join(pieces)+text[pos:]
    if (NUMBER.findall(result)!=NUMBER.findall(text) or
            POLARITY.findall(result.lower())!=POLARITY.findall(text.lower())):
        return text,[],True
    return result,list(dict.fromkeys(reasons)),uncertain
