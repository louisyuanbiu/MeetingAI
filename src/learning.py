"""Offline cross-meeting vocabulary. SQLite stores terms and aggregate votes,
never images, audio, complete utterances, model prompts, or speaker identities.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys

from lexical_evidence import ROLE, admissible, base_keys, candidates, key
from session_layout import SESSION, public_dir, session_name, video_allowed

ROOT = Path(__file__).resolve().parents[1]
ID = re.compile("[a-f0-9]{16}")
MAX_WORDS = 3000
MAX_ACTIVE = 1000


def regular(path):
    try:
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def in_library(folder, root):
    try:
        outer = public_dir(folder)
        return bool(SESSION.fullmatch(outer.name) and outer.absolute().parent == root / "录音记录"
                    and folder.resolve(strict=True) == folder.absolute() and regular(folder/"session.txt"))
    except (OSError, ValueError, RuntimeError):
        return False


def read(path, limit=1024):
    if not regular(path) or path.stat().st_size > limit:
        return ""
    return path.read_text(encoding="utf-8-sig").strip()


def dbfile(root):
    return root/"词库数据"/"vocabulary.sqlite3"


@contextmanager
def connect(root):
    path = dbfile(root)
    path.parent.mkdir(exist_ok=True)
    if path.parent.resolve()!=path.parent or (path.exists() and not regular(path)) or path.is_symlink():
        raise ValueError("无效的词库目录")
    db=sqlite3.connect(path, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)")
        db.execute("INSERT OR IGNORE INTO config VALUES (1,1)")
        db.execute("""CREATE TABLE IF NOT EXISTS words(
            id TEXT PRIMARY KEY, term TEXT NOT NULL, kind TEXT NOT NULL,
            state TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS votes(
            word TEXT REFERENCES words(id) ON DELETE CASCADE, meeting TEXT NOT NULL,
            term TEXT NOT NULL, kind TEXT NOT NULL, visual INTEGER NOT NULL,
            hits INTEGER NOT NULL, conflict INTEGER NOT NULL, PRIMARY KEY(word,meeting))""")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def enabled(db):
    return bool(db.execute("SELECT enabled FROM config WHERE id=1").fetchone()[0])


def identifier(term):
    return hashlib.sha256(key(term).encode("utf-8")).hexdigest()[:16]


def entry(name,kind):
    return {"term":name,"kind":kind,"anchors":list(ROLE[kind])}


def usable(row):
    if row["kind"] not in ROLE or not admissible(row["term"]):
        return False
    from learned_match import valid_entry
    return valid_entry(entry(row["term"],row["kind"]))


def active(folder, root=ROOT):
    if not in_library(folder,root) or not dbfile(root).exists():
        return []
    with connect(root) as db:
        # A re-run may use other meetings but never cite its own previous
        # automatic vote as independent confirmation.
        rows = db.execute("""SELECT w.* FROM words w WHERE w.state='active'
             AND (w.manual=1 OR EXISTS (SELECT 1 FROM votes v WHERE v.word=w.id AND v.meeting<>?))
             ORDER BY w.updated DESC LIMIT ?""", (session_name(folder), MAX_ACTIVE))
        return [entry(r["term"],r["kind"]) for r in rows
                if r["kind"] in ROLE and identifier(r["term"])==r["id"] and admissible(r["term"])]


def view(db):
    items=[]
    for r in db.execute("""SELECT w.*,count(v.meeting) AS n, max(v.visual) AS image,
           max(v.hits) AS paired, max(v.conflict) AS conflict FROM words w LEFT JOIN votes v ON w.id=v.word
           GROUP BY w.id ORDER BY w.updated DESC,w.term LIMIT ?""",(MAX_WORDS,)):
        if not ID.fullmatch(r["id"]) or not admissible(r["term"]) or r["kind"] not in ROLE:
            continue
        why = ("已停用" if r["state"]=="blocked" else "手动确认" if r["manual"] else
               "拼写有分歧" if r["conflict"] else "画面与单路听写" if r["image"] and not r["paired"] else
               "双模型与共享画面" if r["image"] else
               "双模型发言" if r["n"] else "等待新证据")
        items.append(dict(id=r["id"],term=r["term"],kind=r["kind"],state=r["state"],
                          meetings=r["n"],evidence=why,last=r["updated"][:10]))
    return {"enabled":enabled(db),"items":items}


def manage(args, root=ROOT):
    cmd = args[0] if args else ""
    if args==["list"] and not dbfile(root).exists():
        return dict(enabled=True,items=[])
    with connect(root) as db:
        if cmd in ("enable","disable") and len(args)==1:
            db.execute("UPDATE config SET enabled=? WHERE id=1",(int(cmd=="enable"),))
        elif cmd in ("approve","block","restore") and len(args)==2 and ID.fullmatch(args[1]):
            uid=args[1]
            old=db.execute("SELECT * FROM words WHERE id=?",(uid,)).fetchone()
            if old is None:
                raise ValueError("词条已变化")
            if cmd=="approve":
                if old["state"]!="pending" or not usable(old) or key(old["term"]) in base_keys():
                    raise ValueError("不能启用此词条")
                if db.execute("SELECT count(*) FROM words WHERE state='active'").fetchone()[0]>=MAX_ACTIVE:
                    raise ValueError("已达到启用上限")
                db.execute("UPDATE words SET state='active',manual=1 WHERE id=?",(uid,))
            else:
                if cmd=="restore" and old["state"]!="blocked":
                    raise ValueError("仅可恢复已停用的词条")
                # Keep a tombstone on block. Restoring never resurrects old votes.
                db.execute("DELETE FROM votes WHERE word=?",(uid,))
                db.execute("UPDATE words SET state=?,manual=0 WHERE id=?",
                           ("blocked" if cmd=="block" else "pending",uid))
        elif args!=["list"]:
            raise ValueError("无效操作")
        return view(db)


def record(db, session, findings):
    if not SESSION.fullmatch(session):
        raise ValueError("无效的会议目录")
    output=dict(status="ok",activated=0,pending=0,review=0)
    if not enabled(db):
        return dict(output,status="disabled")
    active_count=db.execute("SELECT count(*) FROM words WHERE state='active'").fetchone()[0]
    total=db.execute("SELECT count(*) FROM words").fetchone()[0]
    seen=set()
    for f in findings[:48]:
        if not usable(f):
            continue
        uid=identifier(f["term"])
        if uid in seen:
            continue
        seen.add(uid)
        old=db.execute("SELECT * FROM words WHERE id=?",(uid,)).fetchone()
        if old and (old["state"]=="blocked" or old["manual"]):
            continue
        if old and not f["hits"] and old["state"]=="active":
            continue
        if old is None:
            if total>=MAX_WORDS:
                continue
            db.execute("INSERT INTO words VALUES (?,?,?,'pending',0,?)",
                       (uid,f["term"],f["kind"],session))
            total+=1
        db.execute("""INSERT INTO votes VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(word,meeting) DO UPDATE SET
            term=excluded.term,kind=excluded.kind,visual=excluded.visual,hits=excluded.hits,conflict=excluded.conflict
            WHERE (excluded.hits>0 AND (votes.hits=0 OR excluded.visual>=votes.visual OR excluded.conflict=1))""",
            (uid,session,f["term"],f["kind"],int(f["visual"]),f["hits"],int(f["conflict"])))
        votes=list(db.execute("SELECT * FROM votes WHERE word=? ORDER BY meeting DESC",(uid,)))
        strong=[r for r in votes if r["hits"]>0]
        frames={r["term"] for r in strong if r["visual"]}
        variants=frames or {r["term"] for r in strong or votes}
        conflict=len(variants)>1 or any(r["conflict"] for r in strong) or len({r["kind"] for r in strong})>1
        allowed=not conflict and (bool(frames) or len(strong)>=2)
        was=bool(old and old["state"]=="active")
        now=allowed and (was or active_count<MAX_ACTIVE)
        name=(old["term"] if old else f["term"]) if conflict else next(iter(variants))
        db.execute("UPDATE words SET state=?,term=?,updated=? WHERE id=?",
                   ("active" if now else "pending",name,votes[0]["meeting"],uid))
        active_count+=int(now)-int(was)
        output["activated"]+=int(now and not was)
        output["pending"]+=int(not now)
        output["review"]+=int(conflict)
    return output


def utterances(folder):
    """Read the pristine first pass. Never learn back our own corrections."""
    from report import parse_transcript
    raw=read(folder/"transcript.raw.md", 16*1024*1024)
    turns,_=parse_transcript(raw)
    review=json.loads(read(folder/"asr-review.json", 16*1024*1024))
    if review.get("version")!=1 or review.get("status") not in ("partial","ok"):
        return []
    matched=set(review.get("agreed",[]))
    items={r["id"]:r for r in review["items"] if type(r.get("id")) is int}
    rows=[]
    for t in turns:
        i=t.utterance
        item=items.get(i,{})
        agreed=review.get("agreed_names",{}).get(str(i),[])
        if i in matched:
            second=t.text
        elif item.get("time")==t.clock and item.get("raw")==t.text:
            second=item["second"]
        else:
            second=""
        if not isinstance(second,str) or len(second)>1000 or not (second or agreed):
            continue
        rows.append(dict(id=i, sec=t.seconds, raw=t.text, second=second, agreed=agreed))
    return rows


def finish(folder, frames=(), root=ROOT):
    """Called only after recording has stopped and summary processing has ended."""
    if not in_library(folder,root) or not regular(folder/"STOP"):
        return None
    if dbfile(root).exists():
        with connect(root) as db:
            if not enabled(db):
                return {"status":"disabled"}
    speech=utterances(folder)
    if not speech:
        return dict(status="no_evidence",activated=0,pending=0,images=0)
    pictures=[]
    if (frames and read(folder/"summary-mode.txt") in ("visual","combined","workbuddy-visual","claude-visual") and
            video_allowed(folder)):
        try:
            from framewords import read_frames
            pictures=read_frames(folder,frames)
        except Exception:
            pictures=[]
    findings=candidates(speech,pictures)
    with connect(root) as db:
        return dict(record(db,session_name(folder),findings),images=len(pictures))


if __name__=="__main__":
    try:
        print(json.dumps(manage(sys.argv[1:]),ensure_ascii=False))
    except Exception:
        print('{"error":"词库操作未完成，请刷新后重试"}')
        sys.exit(1)
