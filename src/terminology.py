"""Local term alignment. The first pass owns the transcript and its timestamps.

The secondary transcript is evidence, not a replacement. A semantic correction
must be supported by the glossary, local context AND a second decoding.
"""
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from functools import lru_cache
import re
import unicodedata

from whisper_local import MODEL

LEXICON = Path(__file__).resolve().parents[1] / "专业词库.tsv"
# Don't rewrite identifiers, paths, command flags, or a prefix of a larger word.
WORDS = re.compile(r"(?<![A-Za-z0-9_./\\$@+#-])[A-Za-z]+(?![A-Za-z0-9_/\\$@+#-]|\.[A-Za-z0-9])")
IDENT = re.compile(r"[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|[A-Za-z]+\d+[A-Za-z0-9]*")
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)*")
UNIT = re.compile(r"(?<=\d)(?:毫秒|微秒|纳秒|皮秒|飞秒|秒|分钟|小时|天|年|月|日|号|点|万元|元|毫伏|伏|兆赫兹|吉赫兹|%|[a-zμ]+)")
NEG = re.compile(r"禁止|取消|不要|不能|不做|不|先别|无需|没有|没|未|拒绝|否决|不用|(?<![a-z])(?:no|not|never|without|cancel|[a-z]+n't)(?![a-z])")
DAY = re.compile(r"(?:上|本|下|这)?(?:周|星期|礼拜)[一二三四五六日天1-7]|今天|明天|后天|昨天|下月|月底|月初")
PROTECTED = {"no","not","never","disable","enable","without","positive","negative","min","max","high","low","on","off","up","down","read","write"}
DEADLINE = re.compile(r"负责|截止|交付|最迟|期限|指派|上线|提交|负责人|deadline|assigned|due\b", re.I)


def fold(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


@dataclass(frozen=True)
class Term:
    name: str
    words: tuple
    anchors: tuple
    aliases: tuple


def load_terms(path=LEXICON):
    # Literal fields only. Never execute user patterns or treat them as prompts.
    try:
        if path.stat().st_size > 512_000:
            return ()
        data = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ()
    terms = {}
    for line in data.splitlines():
        if line.lstrip().startswith("#") or not line.strip():
            continue
        columns = (line + "\t\t").split("\t")
        name = " ".join(columns[0].split())
        if not re.fullmatch(r"[a-zA-Z]{1,36}(?: [a-zA-Z]{1,36}){0,4}", name):
            continue
        anchors = tuple(fold(v) for v in columns[1].split("|") if 1 < len(fold(v)) <= 60)
        aliases = tuple(fold(v) for v in columns[2].split("|") if re.fullmatch("[a-zA-Z ]{3,65}", v))
        terms[fold(name)] = Term(name, tuple(name.lower().split()), anchors, aliases)
        if len(terms) >= 2500:
            break
    return tuple(terms.values())


def word_groups(text):
    words = list(WORDS.finditer(text))
    for i, m in enumerate(words):
        parts = []
        for j in range(i, min(i+6, len(words))):
            if j != i and not text[words[j-1].end():words[j].start()].isspace():
                break
            parts.append(words[j].group().lower())
            yield m.start(), words[j].end(), tuple(parts)


def close_fragment(src, dest):
    # Only one truncated word in a multi-word technical phrase. Never infer
    # opposites, a different identifier, a number, or a missing whole word.
    if len(src) < 2 or len(src) != len(dest):
        return False
    diff = [(s,d) for s,d in zip(src,dest) if s != d]
    if len(diff) != 1:
        return False
    a,b = diff[0]
    return (a not in PROTECTED and b not in PROTECTED and b.startswith(a)
            and len(b)-len(a) <= 4 and (len(a)>=3 or (len(src)>=3 and len("".join(src))>=10)))


def supports(second_groups, term, allow_near):
    desired = "".join(term.words)
    if desired in second_groups:
        return True
    if not allow_near:
        return False
    # E.g. a misheard initial consonant but an intact distinguishing final
    # word. Never accept the same error in both transcripts as corroboration.
    for key in second_groups:
        if len(key) != len(desired) or key in term.aliases or len(desired)<8:
            continue
        if key.endswith(term.words[-1]) and sum(a != b for a,b in zip(key,desired)) == 1:
            return True
    return False


@lru_cache(maxsize=2)
def index(terms):
    exact, alternate, phrases = {}, {}, {}
    for t in terms:
        exact["".join(t.words)] = t
        for key in t.aliases:
            alternate.setdefault(key, []).append(t)
        if len(t.words)>=2:
            phrases.setdefault((len(t.words), t.words[0][0]), []).append(t)
    return exact, alternate, phrases


def align(text, second, terms):
    exact, alt, phrases = index(terms)
    acoustic = {"".join(words) for _,_,words in word_groups(second)}
    context = fold(text)
    possible = []
    ambiguous = False
    for start,end,parts in word_groups(text):
        key = "".join(parts)
        if key in exact:
            t = exact[key]
            # Avoid converting common words to an acronym without context.
            if len(t.words)==1 and t.anchors and not any(a in context for a in t.anchors):
                continue
            possible.append((start,end,t.name,False))
            continue
        options = []
        for t in alt.get(key, []) + [t for t in phrases.get((len(parts),parts[0][0]),())
                                     if close_fragment(parts,t.words)]:
            if not t.anchors or not any(a in context.replace(key,"") for a in t.anchors):
                continue
            if supports(acoustic,t,key in t.aliases):
                options.append(t.name)
            else:
                ambiguous = True
        if len(set(options)) == 1:
            possible.append((start,end,options[0],True))
        elif options:
            ambiguous = True
    out, pos, edits = [],0,[]
    for start,end,name,semantic in sorted(possible, key=lambda p:(p[0],-p[1])):
        if start<pos:
            continue
        out.extend((text[pos:start],name))
        pos=end
        if text[start:end] != name:
            edits.append("词库、上下文和第二次听写支持 "+name if semantic else "统一写法 "+name)
    return "".join(out)+text[pos:], edits, ambiguous


def facts(text):
    s = unicodedata.normalize("NFKC", text).lower().replace("−","-")
    s = re.sub(r"负\s*(?=\d)", "-", s)
    s = re.sub(r"(?<=\d)\s+(?=[a-zμ%毫微纳皮飞秒分钟小时天年月日号点万伏兆吉元])", "", s)
    units = {"纳秒":"ns","毫秒":"ms","微秒":"us","μs":"us","皮秒":"ps",
             "秒":"s","吉赫兹":"ghz","兆赫兹":"mhz","毫伏":"mv","伏":"v"}
    return (NUMBER.findall(s), [units.get(u,u) for u in UNIT.findall(s)],
            DAY.findall(s), len(NEG.findall(s)), IDENT.findall(text))


def discrepancies(text, second):
    reasons = []
    for name, a, b in zip(("数字或正负号","单位","日期","否定或取消","代码标识符"),
                          facts(text),facts(second)):
        if a != b:
            reasons.append(name+"不一致")
    x,y = fold(text),fold(second)
    if x != y:
        ratio = SequenceMatcher(None,x,y,autojunk=False).ratio()
        if (DEADLINE.search(text) or DEADLINE.search(second)) and (ratio < .95 or "负责" in text or "负责" in second):
            reasons.append("分工或行动安排附近有不同听法")
        elif ratio < .75:
            reasons.append("两次听写差异较大")
        left = Counter(w.group().casefold() for w in WORDS.finditer(text))
        right = Counter(w.group().casefold() for w in WORDS.finditer(second))
        # If one model only inserted English word breaks, don't flag a
        # spelling conflict just because Chinese filler words differed.
        if left != right and "".join(re.findall("[a-z]+",text.lower())) != "".join(re.findall("[a-z]+",second.lower())):
            reasons.append("英文词或缩写有分歧")
    return reasons


def review(lines, results, timestamp, path=LEXICON, learned=()):
    terms = load_terms(path)
    prepared = None
    if learned:
        try:
            from learned_match import prepare, apply
            prepared = prepare(learned)
        except Exception:
            prepared = None
    agreed, shared_names = [], {}
    checked = 0
    items, texts = [], []
    for i,seg in enumerate(lines,1):
        key = (seg.source,seg.start,seg.end)
        raw = seg.text
        second = results.get(key,"")
        if getattr(seg, "missing", False):
            text = "检测到语音，首轮未能识别，请回听。"
            checked += int(key in results)
            items.append(dict(id=i, time=timestamp(seg.start), raw=raw, second=second[:500],
                              text=text, uncertain=True, reason="只有第二次听写获得文字，未作为原话引用"))
            texts.append(text)
            continue
        text, edits, ambiguous = align(raw,second,terms)
        doubts = []
        # Only the unedited readings can corroborate one another. Record
        # indices, not a second full transcript, for later local collection.
        if second and fold(raw) and fold(second)==fold(raw) and len(second)<=1000:
            agreed.append(i)
        elif second and len(second)<=1000:
            try:
                from lexical_evidence import agreement
                shared = agreement(raw,second)
                if shared:
                    shared_names[str(i)] = shared
            except Exception:
                pass
        if prepared:
            try:
                revised, changes, unclear = apply(text, second, prepared)
                text = revised
                edits.extend(changes)
                if unclear:
                    doubts.append("学习词的拼写或语境不确定，保留原文")
            except Exception:
                prepared = None
        if key in results:
            checked += 1
            if not fold(second) or len(second)>max(300, 3*len(raw)):
                second = ""
                doubts.append("第二次听写没有得到可用文字")
            else:
                doubts.extend(discrepancies(text,second))
        if ambiguous:
            doubts.append("疑似专业词，证据不足，保留原文")
        texts.append(text)
        if edits or doubts:
            items.append(dict(id=i, time=timestamp(seg.start), raw=raw, second=second, text=text,
                              uncertain=bool(doubts), reason="。".join(dict.fromkeys(doubts+edits))))
    status = ("disabled" if not lines else "ok" if checked==len(lines)
              else "partial" if checked else "unavailable")
    return dict(version=1, model=MODEL, status=status, total=len(lines),
                checked=checked, items=items, terms=len(terms), agreed=agreed, agreed_names=shared_names), texts
