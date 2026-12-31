use super::*;
use crate::report;

const FILES: [&str; 10] = [
    "summary.json",
    "summary-model.txt",
    "summary-source.txt",
    "summary-warning.txt",
    "visual-count.txt",
    "visual-warning.txt",
    "minutes.txt",
    "会议纪要.md",
    "会议纪要.html",
    "state.txt",
];
const DOCS: [&str; 2] = ["会议纪要.md", "会议纪要.html"];
fn hash_file(path: &Path) -> Result<String> {
    let (mut f, _) = open(path)?;
    let mut hash = Sha256::new();
    std::io::copy(&mut f, &mut hash)?;
    Ok(format!("{:x}", hash.finalize()))
}
fn replace(source: &Path, dest: &Path) -> Result<()> {
    if exists(source) {
        let (mut file, _) = open(source)?;
        let mut temp = tempfile::NamedTempFile::new_in(dest.parent().context(INVALID)?)?;
        std::io::copy(&mut file, &mut temp)?;
        temp.persist(dest)?;
    } else if exists(dest) {
        ensure!(regular(dest), INVALID);
        fs::remove_file(dest)?;
    }
    Ok(())
}

// Back up all files, including playback HTML in the public folder, before replacing any.
// Only these documents change. Never move or delete the transcript or raw tracks.
pub fn commit(s: &Session, stage: &Path, prior_status: Option<(&str, &str)>) -> Result<()> {
    metadata(stage, true)?;
    let archive = s.dir.join("纪要备份");
    if !exists(&archive) {
        fs::create_dir(&archive)?
    }
    metadata(&archive, true)?;
    let mut previous = stage.join("previous");
    fs::create_dir(&previous)?;
    let mut hashes = BTreeMap::new();
    for name in FILES {
        let current = s.path(name);
        let next = stage.join(name);
        if exists(&next) {
            ensure!(regular(&next), INVALID);
        }
        if !exists(&current) {
            continue;
        }
        ensure!(regular(&current), INVALID);
        let backup = previous.join(name);
        match (prior_status, name) {
            (Some((state, _)), "state.txt") => fs::write(&backup, state)?,
            (Some((_, status)), "minutes.txt") => fs::write(&backup, status)?,
            _ => {
                fs::copy(&current, &backup)?;
            }
        }
        hashes.insert(name, hash_file(&backup)?);
    }
    fs::write(previous.join("manifest.json"), serde_json::to_vec(&hashes)?)?;
    if DOCS.iter().any(|n| hashes.contains_key(n)) {
        let snapshot = archive.join(chrono::Local::now().format("%Y%m%d-%H%M%S-%6f").to_string());
        fs::rename(&previous, &snapshot)?;
        previous = snapshot;
    }
    for (idx, name) in FILES.iter().enumerate() {
        if let Err(err) = replace(&stage.join(name), &s.path(name)) {
            for changed in FILES[..idx].iter().rev() {
                replace(&previous.join(changed), &s.path(changed))?;
            }
            if previous.parent() == Some(archive.as_path()) {
                fs::rename(&previous, stage.join("previous"))?;
            }
            return Err(err);
        }
    }
    Ok(())
}
pub(super) fn restore(s: &Session) -> Result<()> {
    let archive = s.dir.join("纪要备份");
    metadata(&archive, true)?;
    let valid = Regex::new(r"^[0-9]{8}-[0-9]{6}-[0-9]{6}$")?;
    let src = fs::read_dir(archive)?
        .filter_map(Result::ok)
        .filter(|e| valid.is_match(&e.file_name().to_string_lossy()))
        .map(|e| e.path())
        .max()
        .context("尚无可恢复的纪要")?;
    metadata(&src, true)?;
    let checks: BTreeMap<String, String> =
        serde_json::from_slice(&bytes(&src.join("manifest.json"), 8192)?)?;
    ensure!(DOCS.iter().any(|n| checks.contains_key(*n)), "备份清单无效");
    let tmp = tempfile::tempdir_in(&s.dir)?;
    for (name, digest) in checks {
        ensure!(
            FILES.contains(&name.as_str()) && regular(&src.join(&name)),
            INVALID
        );
        let next = tmp.path().join(&name);
        fs::copy(src.join(name), &next)?;
        ensure!(hash_file(&next)? == digest, "备份内容已变化，未恢复");
    }
    commit(s, tmp.path(), None)
}
fn md(t: &str) -> String {
    let mut out = String::new();
    for c in t.chars() {
        if "\\*[]<>_~\x60".contains(c) {
            out.push('\\')
        }
        out.push(c);
    }
    out
}
pub fn markdown(s: &Session, doc: &Value, source: &str, model: &str) -> Result<String> {
    let rows = |key: &str| doc[key].as_array().map(Vec::as_slice).unwrap_or_default();
    let visuals = rows("visuals");
    let audio = source == "audio";
    let name = match source {
        "workbuddy" => "WorkBuddy",
        "claude" => "Claude Code",
        _ => "Codex",
    };
    let mut out = format!(
        "# {}\n\n{}\n\n{} {}{} · {}\n\n{}\n\n",
        md(doc["title"].as_str().unwrap_or("会议纪要")),
        s.public.file_name().context(INVALID)?.to_string_lossy(),
        name,
        if audio { "原音" } else { "" },
        if visuals.is_empty() {
            "整理"
        } else {
            "图文整理"
        },
        md(model),
        md(doc["overview"].as_str().unwrap_or(""))
    );
    let turns = report::transcript(s);
    for (key, title) in [
        ("decisions", "已定事项"),
        ("actions", "后续行动"),
        ("topics", "讨论要点"),
        ("questions", "待确认事项"),
    ] {
        if rows(key).is_empty() {
            continue;
        }
        out.push_str(&format!("## {title}\n\n"));
        for item in rows(key) {
            let mut refs = Vec::new();
            for id in item["refs"].as_array().into_iter().flatten() {
                let idx = num(id)?.checked_sub(1).context(BAD)?;
                if audio {
                    let a = rows("audio_evidence").get(idx).context(BAD)?;
                    refs.push(format!(
                        "[{}] {}",
                        a["clock"].as_str().context(BAD)?,
                        a["speaker"].as_str().context(BAD)?
                    ));
                } else {
                    let (time, speaker, _) = turns.get(idx).context(BAD)?;
                    refs.push(format!("[{time}] {speaker}"));
                }
            }
            for id in item["frames"].as_array().into_iter().flatten() {
                if let Some((i, v)) = visuals.iter().enumerate().find(|(_, v)| v["id"] == *id) {
                    refs.push(format!(
                        "[{}] 画面{}",
                        clock(v["sec"].as_f64().unwrap_or_default() as usize),
                        i + 1
                    ));
                }
            }
            let field = |k: &str| item[k].as_str().unwrap_or("");
            let desc = match key {
                "topics" => format!("{}　{}", field("title"), field("summary")),
                "actions" => format!(
                    "{}　负责人 {}　期限 {}",
                    field("task"),
                    field("owner"),
                    field("due")
                ),
                _ => field("text").to_string(),
            };
            out.push_str(&format!("- {}　{}\n", refs.join("  "), md(&desc)));
        }
        out.push('\n');
    }
    if !visuals.is_empty() {
        out.push_str("## 关键画面\n\n");
    }
    for (i, v) in visuals.iter().enumerate() {
        out.push_str(&format!(
            "- [{}] 画面{}　{}　{}\n",
            clock(v["sec"].as_f64().unwrap_or_default() as usize),
            i + 1,
            md(v["title"].as_str().unwrap_or("")),
            md(v["caption"].as_str().unwrap_or(""))
        ));
        if let Some(t) = v["discussion"].as_str().filter(|x| !x.is_empty()) {
            out.push_str(&format!("  相关发言　{}\n", md(t)));
        }
    }
    for key in [
        "warning.txt",
        "audio-warning.txt",
        "mic-warning.txt",
        "screen-warning.txt",
        "media-warning.txt",
    ] {
        let w = s.read(key);
        if !w.is_empty() {
            out.push_str(&format!("\n> {}\n", md(&w)));
        }
    }
    Ok(out)
}
pub(super) fn publish(s: &Session, doc: &Value, model: &str, warning: &str) -> Result<()> {
    ensure!(
        !model.trim().is_empty()
            && !array(&doc["audio_evidence"])?.is_empty()
            && GROUPS
                .iter()
                .any(|(k, _)| doc[*k].as_array().is_some_and(|a| !a.is_empty())),
        BAD
    );
    edition(s, doc, "audio", model, warning, None)
}
pub fn edition(
    s: &Session,
    doc: &Value,
    source: &str,
    model: &str,
    warning: &str,
    prior: Option<(&str, &str)>,
) -> Result<()> {
    let tmp = tempfile::tempdir_in(&s.dir)?;
    let stage = tmp.path();
    let count = doc["visuals"].as_array().map_or(0, Vec::len);
    let mut content = markdown(s, doc, source, model)?;
    if !warning.is_empty() {
        content.push_str(&format!("\n> {}\n", md(warning)))
    }
    let name = match source {
        "audio" => "Codex 原音",
        "codex" => "Codex",
        "workbuddy" => "WorkBuddy",
        "claude" => "Claude Code",
        _ => bail!(BAD),
    };
    let status = format!(
        "纪要完成 · {}{}整理",
        name,
        if count > 0 { "图文" } else { "" }
    );
    for (file, text) in [
        ("会议纪要.md", content.as_str()),
        ("summary-source.txt", source),
        ("summary-model.txt", model),
        ("visual-warning.txt", warning),
        ("summary-warning.txt", ""),
        ("minutes.txt", &status),
        ("state.txt", "done"),
    ] {
        fs::write(stage.join(file), text)?;
    }
    fs::write(stage.join("summary.json"), serde_json::to_vec_pretty(doc)?)?;
    fs::write(stage.join("visual-count.txt"), count.to_string())?;
    report::render_to(s, doc, source, &stage.join("会议纪要.html"))?;
    for n in FILES {
        ensure!(
            regular(&stage.join(n))
                && (n.ends_with("-warning.txt") || stage.join(n).metadata()?.len() > 0),
            "纪要文件不完整"
        );
    }
    commit(s, stage, prior)
}
