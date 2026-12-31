use super::*;
use super::{
    evidence::{self, Finding, Speech},
    terms::Glossary,
};
use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};
use sha2::{Digest, Sha256};

const SESSION: &str = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}(?:_[0-9]+)?$";
const ID: &str = r"^[a-f0-9]{16}$";
const MAX_WORDS: usize = 3000;
const MAX_ACTIVE: usize = 1000;

fn session_name(s: &Session) -> Option<&str> {
    let name = s.public.file_name()?.to_str()?;
    (re!(SESSION).is_match(name)
        && s.public.parent()? == s.root.join("录音记录")
        && (s.dir == s.public || s.dir == s.public.join("会议数据"))
        && local_dir(&s.dir)
        && open_regular(&s.dir.join("session.txt"), u64::MAX).is_ok())
    .then_some(name)
}
fn dbfile(root: &Path) -> PathBuf {
    root.join("词库数据/vocabulary.sqlite3")
}

fn transaction<T>(root: &Path, run: impl FnOnce(&Connection) -> Result<T>) -> Result<T> {
    let dbpath = dbfile(root);
    let parent = dbpath.parent().unwrap();
    if !parent.exists() {
        fs::create_dir_all(parent)?;
    }
    ensure!(local_dir(parent), "无效的词库目录");
    for suffix in ["", "-journal", "-wal", "-shm"] {
        let file = parent.join(format!("vocabulary.sqlite3{suffix}"));
        match fs::symlink_metadata(&file) {
            Ok(_) => {
                open_regular(&file, u64::MAX)?;
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e.into()),
        }
    }
    let mut db = Connection::open(dbpath)?;
    db.busy_timeout(Duration::from_secs(5))?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON;")?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(
        "
        CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL);
        INSERT OR IGNORE INTO config VALUES (1,1);
        CREATE TABLE IF NOT EXISTS words(
            id TEXT PRIMARY KEY, term TEXT NOT NULL, kind TEXT NOT NULL,
            state TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS votes(
            word TEXT REFERENCES words(id) ON DELETE CASCADE, meeting TEXT NOT NULL,
            term TEXT NOT NULL, kind TEXT NOT NULL, visual INTEGER NOT NULL,
            hits INTEGER NOT NULL, conflict INTEGER NOT NULL, PRIMARY KEY(word,meeting));",
    )?;
    let value = run(&tx)?;
    tx.commit()?;
    Ok(value)
}
fn enabled(db: &Connection) -> Result<bool> {
    Ok(db.query_row("SELECT enabled FROM config WHERE id=1", [], |r| r.get(0))?)
}
fn identifier(term: &str) -> String {
    format!("{:x}", Sha256::digest(key(term).as_bytes()))[..16].to_owned()
}

pub(super) fn active(s: &Session) -> Result<Vec<(String, String)>> {
    let Some(session) = session_name(s) else {
        return Ok(vec![]);
    };
    if !dbfile(&s.root).exists() {
        return Ok(vec![]);
    }
    transaction(&s.root, |db| {
        let mut st = db.prepare(
            "SELECT w.id,w.term,w.kind FROM words w WHERE w.state='active'
            AND (w.manual=1 OR EXISTS (SELECT 1 FROM votes v WHERE v.word=w.id AND v.meeting<>?))
            ORDER BY w.updated DESC LIMIT ?",
        )?;
        let mut rows = st.query(params![session, MAX_ACTIVE])?;
        let mut output = vec![];
        while let Some(row) = rows.next()? {
            let term: String = row.get(1)?;
            let kind: String = row.get(2)?;
            if identifier(&term) == row.get::<_, String>(0)? && learned::usable(&term, &kind) {
                output.push((term, kind));
            }
        }
        Ok(output)
    })
}

fn view(db: &Connection) -> Result<Value> {
    let mut st = db.prepare(
        "SELECT w.id,w.term,w.kind,w.state,w.manual,w.updated,count(v.meeting),
        coalesce(max(v.visual),0), coalesce(max(v.hits),0), coalesce(max(v.conflict),0)
        FROM words w LEFT JOIN votes v ON w.id=v.word
        GROUP BY w.id ORDER BY w.updated DESC,w.term LIMIT ?",
    )?;
    let mut rows = st.query([MAX_WORDS])?;
    let mut items = vec![];
    while let Some(r) = rows.next()? {
        let id: String = r.get(0)?;
        let term: String = r.get(1)?;
        let kind: String = r.get(2)?;
        let state: String = r.get(3)?;
        if !re!(ID).is_match(&id) || !evidence::admissible(&term) || evidence::role(&kind).is_none()
        {
            continue;
        }
        let last = r.get::<_, String>(5)?.chars().take(10).collect::<String>();
        let meetings: usize = r.get(6)?;
        let visual: bool = r.get(7)?;
        let why = if state == "blocked" {
            "已停用"
        } else if r.get::<_, bool>(4)? {
            "手动确认"
        } else if r.get::<_, bool>(9)? {
            "拼写有分歧"
        } else if visual && !r.get::<_, bool>(8)? {
            "画面与单路听写"
        } else if visual {
            "双模型与共享画面"
        } else if meetings > 0 {
            "双模型发言"
        } else {
            "等待新证据"
        };
        items.push(json!({"id":id,"term":term,"kind":kind,"state":state,"meetings":meetings,"evidence":why,"last":last}));
    }
    Ok(json!({"enabled":enabled(db)?,"items":items}))
}

struct Existing {
    term: String,
    kind: String,
    state: String,
    manual: bool,
}
fn previous(db: &Connection, id: &str) -> Result<Option<Existing>> {
    Ok(db
        .query_row(
            "SELECT term,kind,state,manual FROM words WHERE id=?",
            [id],
            |r| {
                Ok(Existing {
                    term: r.get(0)?,
                    kind: r.get(1)?,
                    state: r.get(2)?,
                    manual: r.get(3)?,
                })
            },
        )
        .optional()?)
}
fn count_active(db: &Connection) -> Result<usize> {
    Ok(
        db.query_row("SELECT count(*) FROM words WHERE state='active'", [], |r| {
            r.get(0)
        })?,
    )
}

fn manage(root: &Path, args: &[String]) -> Result<Value> {
    if args == ["list"] && !dbfile(root).exists() {
        return Ok(json!({"enabled":true,"items":[]}));
    }
    transaction(root, |db| {
        match args {
            [cmd] if cmd == "list" => {}
            [cmd] if matches!(cmd.as_str(), "enable" | "disable") => {
                db.execute("UPDATE config SET enabled=? WHERE id=1", [cmd == "enable"])?;
            }
            [cmd, id]
                if matches!(cmd.as_str(), "approve" | "block" | "restore")
                    && re!(ID).is_match(id) =>
            {
                let old = previous(db, id)?.ok_or_else(|| anyhow::anyhow!("词条已变化"))?;
                if cmd == "approve" {
                    ensure!(
                        old.state == "pending"
                            && learned::usable(&old.term, &old.kind)
                            && identifier(&old.term) == *id
                            && !Glossary::load(root)?.reserved.contains(&key(&old.term)),
                        "不能启用此词条"
                    );
                    ensure!(count_active(db)? < MAX_ACTIVE, "已达到启用上限");
                    db.execute("UPDATE words SET state='active',manual=1 WHERE id=?", [id])?;
                } else {
                    ensure!(
                        cmd != "restore" || old.state == "blocked",
                        "仅可恢复已停用的词条"
                    );
                    db.execute("DELETE FROM votes WHERE word=?", [id])?;
                    let state = if cmd == "block" { "blocked" } else { "pending" };
                    db.execute(
                        "UPDATE words SET state=?,manual=0 WHERE id=?",
                        params![state, id],
                    )?;
                }
            }
            _ => bail!("无效操作"),
        }
        view(db)
    })
}

pub fn lexicon(root: &Path, args: &[String]) -> Result<()> {
    match manage(root, args) {
        Ok(data) => {
            println!("{data}");
            Ok(())
        }
        Err(_) => {
            let msg = "词库操作未完成，请刷新后重试";
            println!("{}", json!({"error":msg}));
            bail!(msg)
        }
    }
}

fn status(name: &str) -> Value {
    json!({"status":name,"activated":0,"pending":0,"review":0,"images":0})
}
fn record(db: &Connection, session: &str, findings: &[Finding]) -> Result<Value> {
    ensure!(re!(SESSION).is_match(session), "无效的会议目录");
    if !enabled(db)? {
        return Ok(status("disabled"));
    }
    let mut count = count_active(db)?;
    let mut total: usize = db.query_row("SELECT count(*) FROM words", [], |r| r.get(0))?;
    let mut seen = HashSet::new();
    let (mut activated, mut pending, mut review) = (0, 0, 0);
    for f in findings.iter().take(48) {
        let uid = identifier(&f.term);
        if !learned::usable(&f.term, &f.kind) || !seen.insert(uid.clone()) {
            continue;
        }
        let old = previous(db, &uid)?;
        let was = old.as_ref().is_some_and(|w| w.state == "active");
        if old
            .as_ref()
            .is_some_and(|w| w.manual || w.state == "blocked")
            || was && f.hits == 0
        {
            continue;
        }
        if old.is_none() {
            if total >= MAX_WORDS {
                continue;
            }
            db.execute(
                "INSERT INTO words VALUES (?,?,?,'pending',0,?)",
                params![uid, f.term, f.kind, session],
            )?;
            total += 1;
        }
        // A retry is still one meeting. Never replace strong evidence by a
        // single decoder, and never resurrect a blocked or manual term.
        db.execute("INSERT INTO votes VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(word,meeting) DO UPDATE SET
            term=excluded.term,kind=excluded.kind,visual=excluded.visual,hits=excluded.hits,conflict=excluded.conflict
            WHERE excluded.hits>0 AND (votes.hits=0 OR excluded.visual>=votes.visual OR excluded.conflict=1)",
            params![uid,session,f.term,f.kind,f.visual,f.hits,f.conflict])?;
        let mut st=db.prepare("SELECT meeting,term,kind,visual,hits,conflict FROM votes WHERE word=? ORDER BY meeting DESC")?;
        let mut rows = st.query([&uid])?;
        let mut updated = String::new();
        let (mut frames, mut variants, mut weak, mut roles) = (
            HashSet::new(),
            HashSet::new(),
            HashSet::new(),
            HashSet::new(),
        );
        let mut strong = 0;
        let mut conflict = false;
        while let Some(r) = rows.next()? {
            if updated.is_empty() {
                updated = r.get(0)?;
            }
            let term: String = r.get(1)?;
            if r.get::<_, usize>(4)? > 0 {
                strong += 1;
                if r.get::<_, bool>(3)? {
                    frames.insert(term.clone());
                }
                variants.insert(term);
                roles.insert(r.get::<_, String>(2)?);
                conflict |= r.get::<_, bool>(5)?;
            } else {
                weak.insert(term);
            }
        }
        let names = if !frames.is_empty() {
            &frames
        } else if strong > 0 {
            &variants
        } else {
            &weak
        };
        conflict |= names.len() > 1 || roles.len() > 1;
        let now = !conflict && (!frames.is_empty() || strong >= 2) && (was || count < MAX_ACTIVE);
        let term = if conflict {
            old.as_ref().map_or(&f.term, |o| &o.term)
        } else {
            names.iter().next().unwrap_or(&f.term)
        };
        let state = if now { "active" } else { "pending" };
        db.execute(
            "UPDATE words SET state=?,term=?,updated=? WHERE id=?",
            params![state, term, updated, uid],
        )?;
        count = count + usize::from(now) - usize::from(was);
        activated += i32::from(now && !was);
        pending += i32::from(!now);
        review += i32::from(conflict);
    }
    Ok(json!({"status":"ok","activated":activated,"pending":pending,"review":review}))
}

fn utterances(s: &Session) -> Vec<Speech> {
    let Some(review) = evidence_json(s) else {
        return vec![];
    };
    let raw = read_small(&s.dir.join("transcript.raw.md"), 16 << 20).unwrap_or_default();
    let matched: HashSet<_> = review["agreed"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_u64)
        .collect();
    let items: HashMap<_, _> = review["items"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|r| Some((r["id"].as_u64()?, r)))
        .collect();
    let mut rows = vec![];
    for t in turns(&raw) {
        let id = t.id as u64;
        let agreed: HashSet<_> = review["agreed_names"][id.to_string()]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str().map(str::to_string))
            .collect();
        let second = if matched.contains(&id) {
            t.text.as_str()
        } else {
            items
                .get(&id)
                .filter(|r| r["time"] == t.clock && r["raw"] == t.text)
                .and_then(|r| r["second"].as_str())
                .unwrap_or_default()
        };
        if second.chars().count() > 1000 || second.is_empty() && agreed.is_empty() {
            continue;
        }
        rows.push(Speech {
            id: t.id,
            sec: seconds(&t.clock) as f64,
            second: second.into(),
            raw: t.text,
            agreed,
        });
    }
    rows
}

fn learn(s: &Session, session: &str, frames: &[(PathBuf, f64)]) -> Result<Value> {
    if dbfile(&s.root).exists() && !transaction(&s.root, enabled)? {
        return Ok(status("disabled"));
    }
    let speech = utterances(s);
    if speech.is_empty() {
        return Ok(status("no_evidence"));
    }
    let pictures = if !frames.is_empty()
        && s.video_allowed()
        && matches!(
            read_small(&s.dir.join("summary-mode.txt"), 1024)
                .unwrap_or_default()
                .trim(),
            "visual" | "combined" | "workbuddy-visual" | "claude-visual"
        ) {
        ocr::read_frames(s, frames).unwrap_or_default()
    } else {
        vec![]
    };
    let reserved = Glossary::load(&s.root)?.reserved;
    let findings = evidence::candidates(&speech, &pictures, &reserved);
    let mut data = transaction(&s.root, |db| record(db, session, &findings))?;
    data["images"] = json!(pictures.len());
    Ok(data)
}

pub fn finish_timed(s: &Session, frames: &[(PathBuf, f64)]) -> Result<()> {
    let Some(session) = session_name(s) else {
        return Ok(());
    };
    if open_regular(&s.dir.join("STOP"), u64::MAX).is_err() {
        return Ok(());
    }
    let data = learn(s, session, frames).unwrap_or_else(|_| status("failed"));
    s.write("learning.json", &data.to_string())
}

pub fn finish(s: &Session, frames: &[PathBuf]) -> Result<()> {
    if frames.is_empty() {
        return finish_timed(s, &[]);
    }
    let summary: Value = serde_json::from_str(&s.read("summary.json")).unwrap_or_default();
    let selected: Vec<_> = summary["visuals"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| {
            let id = row["id"].as_u64()?;
            let path = s.dir.join(format!("frames/frame-{id:04}.jpg"));
            if !frames.contains(&path) {
                return None;
            }
            Some((path, row["sec"].as_f64()?))
        })
        .collect();
    finish_timed(s, &selected)
}

#[cfg(test)]
mod tests {
    use super::super::evidence::Picture;
    use super::*;
    use crate::asr::ReviewLine;
    fn session(root: &Path, day: u8) -> Result<Session> {
        let public = root.join(format!("录音记录/2026-12-{day:02}_09-00-00"));
        let dir = public.join("会议数据");
        fs::create_dir_all(&dir)?;
        let s = Session {
            root: root.into(),
            public,
            dir,
        };
        s.write("session.txt", "合成")?;
        s.write("STOP", "")?;
        Ok(s)
    }

    fn turns_for(s: &Session, lines: &[&str]) -> Result<(Value, Vec<String>)> {
        let rows: Vec<_> = lines
            .iter()
            .enumerate()
            .map(|(i, line)| ReviewLine {
                time: format!("00:00:{:02}", i + 1),
                raw: line.to_string(),
                second: Some(line.to_string()),
                missing: false,
            })
            .collect();
        let (data, corrected) = review(s, &rows)?;
        let raw = rows
            .iter()
            .map(|r| format!("- [{}] **会议声**　{}", r.time, r.raw))
            .collect::<Vec<_>>()
            .join("\n");
        s.write("transcript.raw.md", &raw)?;
        s.write("asr-review.json", &data.to_string())?;
        Ok((data, corrected))
    }

    #[test]
    fn only_independent_meetings_count_and_block_is_sticky() -> Result<()> {
        let folder = tempfile::tempdir()?;
        let root = folder.path();
        fs::write(root.join("专业词库.tsv"), "# Local glossary")?;
        let a = session(root, 1)?;
        let b = session(root, 2)?;
        let list = || manage(root, &["list".into()]);
        assert!(list()?["items"].as_array().unwrap().is_empty());
        assert!(!dbfile(root).exists());
        for s in [&a, &b] {
            turns_for(
                s,
                &[
                    "今天分析 RotorPad 项目。",
                    "打开 TestMail 项目 联系 demo@example.invalid",
                ],
            )?;
            s.write(
                "transcript.md",
                "- [00:00:01] **我**　打开 InjectedName 项目。",
            )?;
            finish_timed(s, &[])?;
            finish_timed(s, &[])?;
            assert_eq!(list()?["items"].as_array().unwrap().len(), 1);
            assert_eq!(list()?["items"][0]["term"], "RotorPad");
            if s.dir == a.dir {
                assert_eq!(list()?["items"][0]["meetings"], 1);
                assert_eq!(list()?["items"][0]["state"], "pending");
            }
        }
        assert_eq!(list()?["items"][0]["meetings"], 2);
        assert_eq!(list()?["items"][0]["state"], "active");
        assert_eq!(active(&a)?.len(), 1);
        manage(root, &["disable".into()])?;
        finish_timed(&b, &[])?;
        assert_eq!(
            serde_json::from_str::<Value>(&b.read("learning.json"))?["status"],
            "disabled"
        );
        assert_eq!(active(&b)?.len(), 1);
        manage(root, &["enable".into()])?;
        let id = identifier("RotorPad");
        let cmd = |name: &str| manage(root, &[name.into(), id.clone()]);
        cmd("block")?;
        finish_timed(&b, &[])?;
        assert_eq!(list()?["items"][0]["state"], "blocked");
        assert!(active(&a)?.is_empty());
        assert_eq!(cmd("restore")?["items"][0]["meetings"], 0);
        assert!(active(&a)?.is_empty());
        cmd("approve")?;
        assert_eq!(active(&a)?.len(), 1);
        assert!(manage(root, &["block".into(), "../unsafe".into()]).is_err());
        assert!(!String::from_utf8_lossy(&fs::read(dbfile(root))?).contains("今天分析"));
        Ok(())
    }

    #[test]
    fn selected_visual_spelling_requires_original_speech_and_not_same_meeting() -> Result<()> {
        let folder = tempfile::tempdir()?;
        let root = folder.path();
        fs::write(root.join("专业词库.tsv"), "RTL\t设计\t")?;
        let a = session(root, 1)?;
        let b = session(root, 2)?;
        turns_for(
            &a,
            &[
                "评审 Aurora Chip 项目。",
                "检查 dma bridge v2 模块。",
                "今天讨论星河芯片项目。",
                "验证 RTL 模块。",
            ],
        )?;
        let page = Picture {
            sec: 10.,
            lines: [
                "AuroraChip",
                "星河芯片项目",
                "module dma_bridge_v2",
                "仅在屏幕的 OtherCode",
            ]
            .map(str::to_owned)
            .to_vec(),
        };
        let findings =
            evidence::candidates(&utterances(&a), &[page], &Glossary::load(root)?.reserved);
        assert_eq!(findings.len(), 3);
        let stats = transaction(root, |db| record(db, session_name(&a).unwrap(), &findings))?;
        assert_eq!(stats["activated"], 3);
        assert!(active(&a)?.is_empty());
        let (data, texts) = turns_for(
            &b,
            &[
                "请核对 aurora chip 项目。",
                "请检查 dma bridge v2 模块。",
                "检查 dma bridge v3 模块。",
                "明天交付。",
            ],
        )?;
        assert_eq!(
            texts,
            [
                "请核对 AuroraChip 项目。",
                "请检查 dma_bridge_v2 模块。",
                "检查 dma bridge v3 模块。",
                "明天交付。"
            ]
        );
        assert!(!data.to_string().contains("星河芯片"));
        Ok(())
    }
}
