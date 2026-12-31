//! Network boundary. Only the pipeline's consumed text grant or a specific raw-audio
//! operation can create an upload. Never use a previous report as model input.
use crate::Session;
use anyhow::{anyhow, bail, ensure, Context, Result};
use regex::Regex;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File},
    io::{Read, Write},
    path::{Path, PathBuf},
    time::Duration,
};

mod client;
mod figures;
mod frames;
mod live;
mod prompts;
mod publish;
mod summary;
mod voice;

pub use client::setup;
pub use live::{finish_audio, live, relisten};
pub use publish::edition;

type Ids = BTreeSet<usize>;
type ModelNames = BTreeSet<String>;
const REVIEW: &str = "听写待核对";
const BAD: &str = "在线结果的引用或格式未通过核对。";
const CHANGED: &str = "本场录音或整理设置已变化，已停止发送。";
const INVALID: &str = "本场会议目录或文件类型不符合要求。";
const GROUPS: [(&str, &[&str]); 4] = [
    ("topics", &["title", "summary"]),
    ("decisions", &["text"]),
    ("actions", &["task", "owner", "due"]),
    ("questions", &["text"]),
];

#[derive(Debug, Clone, Eq, PartialEq)]
struct Stamp {
    id: u128,
    len: u64,
    modified: std::time::SystemTime,
}
fn metadata(path: &Path, dir: bool) -> Result<fs::Metadata> {
    let m = path.symlink_metadata()?;
    ensure!(if dir { m.is_dir() } else { m.is_file() }, INVALID);
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        ensure!(m.file_attributes() & 0x400 == 0, INVALID);
    }
    Ok(m)
}
fn identity(file: &File) -> Result<Stamp> {
    let m = file.metadata()?;
    #[cfg(windows)]
    let id = {
        use std::os::windows::io::AsRawHandle;
        // BY_HANDLE_FILE_INFORMATION is 13 DWORDs. Use the open handle, not
        // just the directory entry inspected before the file was opened.
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetFileInformationByHandle(h: *mut std::ffi::c_void, info: *mut [u32; 13]) -> i32;
        }
        let mut data = [0u32; 13];
        ensure!(
            unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut data) } != 0,
            INVALID
        );
        ensure!(
            data[0] & 0x400 == 0 && data[10] == 1 && m.is_file(),
            INVALID
        );
        (data[7] as u128) << 64 | (data[11] as u128) << 32 | data[12] as u128
    };
    #[cfg(unix)]
    let id = {
        use std::os::unix::fs::MetadataExt;
        ensure!(m.nlink() == 1 && m.is_file(), INVALID);
        (m.dev() as u128) << 64 | m.ino() as u128
    };
    Ok(Stamp {
        id,
        len: m.len(),
        modified: m.modified()?,
    })
}
fn open(path: &Path) -> Result<(File, Stamp)> {
    metadata(path, false)?;
    let mut options = File::options();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x00200000); // FILE_FLAG_OPEN_REPARSE_POINT
    }
    let f = options.open(path)?;
    let info = identity(&f)?;
    Ok((f, info))
}
fn stamp(p: &Path) -> Result<Stamp> {
    open(p).map(|x| x.1)
}
fn regular(p: &Path) -> bool {
    stamp(p).is_ok()
}
fn exists(p: &Path) -> bool {
    !matches!(p.symlink_metadata(),Err(e) if e.kind()==std::io::ErrorKind::NotFound)
}
fn bytes(p: &Path, max: u64) -> Result<Vec<u8>> {
    let (mut f, info) = open(p)?;
    ensure!(info.len <= max, INVALID);
    let mut b = vec![0; info.len as usize];
    f.read_exact(&mut b)?;
    ensure!(identity(&f)? == info && stamp(p)? == info, CHANGED);
    Ok(b)
}
fn setting(s: &Session, file: &str) -> Result<String> {
    let data = bytes(&s.dir.join(file), 1024)?;
    Ok(std::str::from_utf8(&data)?
        .trim_start_matches('\u{feff}')
        .trim()
        .to_owned())
}
fn directory(p: &Path) -> Result<()> {
    ensure!(
        p.is_absolute()
            && !p
                .components()
                .any(|q| matches!(q, std::path::Component::ParentDir)),
        INVALID
    );
    #[cfg(windows)]
    ensure!(
        !p.to_string_lossy().starts_with(r"\\")
            || p.to_string_lossy().starts_with(r"\\?\")
                && !p.to_string_lossy().starts_with(r"\\?\UNC\"),
        INVALID
    );
    for dir in p.ancestors().collect::<Vec<_>>().iter().rev() {
        metadata(dir, true)?;
    }
    Ok(())
}
fn library(s: &Session) -> Result<()> {
    ensure!(
        s.public.parent() == Some(s.root.join("录音记录").as_path())
            && Regex::new(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}(?:_[0-9]+)?$")?
                .is_match(s.public.file_name().and_then(|x| x.to_str()).unwrap_or("")),
        INVALID
    );
    ensure!(
        s.dir == s.public || s.dir == s.public.join("会议数据"),
        INVALID
    );
    directory(&s.dir)?;
    if s.dir != s.public {
        ensure!(
            bytes(&s.dir.join(".layout-v1"), 11)? == b"MeetingAI/1",
            INVALID
        );
    }
    ensure!(regular(&s.dir.join("session.txt")), INVALID);
    Ok(())
}
fn audio_mode(s: &Session) -> Result<String> {
    let mode = setting(s, "audio-mode.txt")?;
    ensure!(
        matches!(
            mode.as_str(),
            "zoom" | "teams" | "tencent" | "feishu" | "device" | "room"
        ),
        CHANGED
    );
    Ok(mode)
}
fn scope(s: &Session) -> Option<(String, String)> {
    let a = audio_mode(s).ok()?;
    let v = setting(s, "video-mode.txt").ok()?;
    if !s.video_allowed() || v.is_empty() || v == "off" {
        return None;
    }
    if a == "room" {
        if setting(s, "room-video.txt").ok()? != v {
            return None;
        }
    } else if exists(&s.dir.join("room-video.txt")) || matches!(v.as_str(), "window" | "desktop") {
        return None;
    }
    Some((a, v))
}
fn clock(t: usize) -> String {
    format!("{:02}:{:02}:{:02}", t / 3600, t / 60 % 60, t % 60)
}
fn seconds(c: &str) -> usize {
    c.split(':').fold(0usize, |n, x| {
        n.saturating_mul(60).saturating_add(x.parse().unwrap_or(0))
    })
}
fn array(a: &Value) -> Result<&[Value]> {
    a.as_array().map(Vec::as_slice).context(BAD)
}
fn num(x: &Value) -> Result<usize> {
    x.as_u64()
        .and_then(|v| usize::try_from(v).ok())
        .context(BAD)
}
fn text(x: &Value, limit: usize) -> Result<String> {
    let t = x.as_str().context(BAD)?;
    ensure!(!t.trim().is_empty() && t.chars().count() <= limit, BAD);
    Ok(t.lines().collect::<Vec<_>>().join(" ").trim().to_owned())
}
fn object(props: Value) -> Value {
    let keys = props
        .as_object()
        .expect("schema properties")
        .keys()
        .collect::<Vec<_>>();
    json!({"type":"object","required":keys,"properties":props,"additionalProperties":false})
}
fn list(items: Value) -> Value {
    json!({"type":"array","items":items})
}
fn status(s: &Session, msg: &str) -> Result<()> {
    s.write("relisten-status.txt", msg)
}
fn done_names(models: ModelNames) -> String {
    models.into_iter().collect::<Vec<_>>().join(", ")
}
#[derive(Debug, Clone)]
struct Record {
    clock: String,
    speaker: String,
    text: String,
    uncertain: bool,
}
impl Record {
    fn evidence(&self) -> Value {
        json!({"clock":self.clock,"speaker":self.speaker,"text":self.text})
    }
}

/// Even a malformed or oversized marker is consumed. Do not unlink a file
/// that has changed identity between validation and consumption.
fn consume(s: &Session, name: &str) -> Result<String> {
    let path = s.dir.join(name);
    let before = stamp(&path).context(CHANGED)?;
    let result = setting(s, name);
    ensure!(stamp(&path).ok() == Some(before), CHANGED);
    fs::remove_file(path).context(CHANGED)?;
    result.context(CHANGED)
}

/// An interruption may leave STOP, but it does not grant permission to send.
pub fn consume_agent(s: &Session) -> String {
    if library(s).is_err() {
        return String::new();
    }
    let Ok(value) = consume(s, "AUTO_AGENT") else {
        return String::new();
    };
    if !regular(&s.dir.join("STOP"))
        || !matches!(
            value.as_str(),
            "workbuddy" | "workbuddy-visual" | "claude" | "claude-visual"
        )
        || !setting(s, "summary-mode.txt").is_ok_and(|v| v == value)
    {
        return String::new();
    }
    value
}

// Re-check immediately before each turn, including after a slow readiness probe.
// The caller owns worker.lock and consumes AUTO_AGENT before calling generate.
pub fn generate(s: &Session, mode: &str, require_clean_stop: bool) -> Result<Value> {
    let (id, visual) = match mode {
        "codex" | "visual" => ("codex", mode == "visual"),
        "workbuddy" | "claude" => (mode, false),
        "workbuddy-visual" | "claude-visual" => (mode.strip_suffix("-visual").unwrap(), true),
        _ => bail!("未知的在线整理方式。"),
    };
    library(s).context(INVALID)?;
    let stop = stamp(&s.dir.join("STOP")).context(INVALID)?;
    let mode_file = stamp(&s.dir.join("summary-mode.txt")).context(CHANGED)?;
    let transcript = stamp(&s.path("transcript.md")).context("无法读取本场逐字稿。")?;
    let warning_at_start = exists(&s.dir.join("warning.txt"));
    ensure!(!require_clean_stop || !warning_at_start, CHANGED);
    let source = scope(s).filter(|_| visual);
    let check = || -> Result<()> {
        library(s).context(INVALID)?;
        ensure!(
            setting(s, "summary-mode.txt").ok().as_deref() == Some(mode)
                && stamp(&s.dir.join("summary-mode.txt")).ok().as_ref() == Some(&mode_file)
                && stamp(&s.path("transcript.md")).ok().as_ref() == Some(&transcript)
                && stamp(&s.dir.join("STOP")).ok().as_ref() == Some(&stop)
                && warning_at_start == exists(&s.dir.join("warning.txt"))
                && (source.is_none() || scope(s) == source),
            CHANGED
        );
        Ok(())
    };
    check()?;
    let records = summary::transcript(s);
    let mut warning = if visual && source.is_none() {
        "未确认本场录屏范围，本次仅按文字整理。".to_string()
    } else {
        String::new()
    };
    let pictures = if source.is_some() {
        s.write("state.txt", "frames")?;
        s.write("minutes.txt", "正在筛选录屏关键画面")?;
        let shots = frames::extract(s, &[])
            .and_then(|p| frames::publish(s, p))
            .unwrap_or_default();
        if shots.is_empty() {
            warning = "本场未能提取清晰画面，已按文字整理。".into();
        }
        s.write("state.txt", "minutes")?;
        shots
    } else {
        vec![]
    };
    check()?;
    ensure!(
        !records.is_empty() || !pictures.is_empty(),
        "未识别出可用的发言或画面。"
    );
    let client = client::Client::connect(id)?;
    let mut models = ModelNames::new();
    let mut doc =
        match summary::summarize(s, &client, &records, &pictures, false, &mut models, &check) {
            Ok(data) => {
                if !pictures.is_empty() && data["visuals"].as_array().is_some_and(|v| v.is_empty())
                {
                    warning = "已检查候选截图，没有选出适合嵌入的共享画面。".into();
                }
                data
            }
            // Only Codex transcript+image mode has a same-provider fallback for
            // unsupported pictures or invalid image citations. Never retry an
            // external assistant, or re-submit a visual batch or raw recording.
            Err(e)
                if mode == "visual"
                    && !pictures.is_empty()
                    && !records.is_empty()
                    && (e.to_string() == BAD || e.to_string().contains("不支持图片")) =>
            {
                check()?;
                warning = "画面分析未通过核对，已改用逐字稿整理。".into();
                models.clear();
                summary::summarize(s, &client, &records, &[], false, &mut models, &check)?
            }
            Err(e) => return Err(e),
        };
    check()?;
    doc["_model"] = json!(done_names(models));
    doc["_visual_warning"] = json!(warning);
    Ok(doc)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn meeting(root: &Path) -> Result<Session> {
        let public = root.join("录音记录/2026-01-02_03-04-05");
        let dir = public.join("会议数据");
        fs::create_dir_all(&dir)?;
        let s = Session {
            dir,
            public,
            root: root.to_owned(),
        };
        s.write(".layout-v1", "MeetingAI/1")?;
        s.write("session.txt", "synthetic")?;
        s.write("STOP", "")?;
        s.write("audio-mode.txt", "room")?;
        Ok(s)
    }
    #[test]
    fn agent_grant_is_once_and_exact() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let s = meeting(temp.path())?;
        s.write("summary-mode.txt", "claude-visual")?;
        s.write("AUTO_AGENT", "claude")?;
        assert_eq!(consume_agent(&s), "");
        assert!(!s.path("AUTO_AGENT").exists());
        s.write("AUTO_AGENT", "claude-visual")?;
        assert_eq!(consume_agent(&s), "claude-visual");
        assert_eq!(consume_agent(&s), "");
        s.write("AUTO_AGENT", &"a".repeat(1025))?;
        assert_eq!(consume_agent(&s), "");
        assert!(!s.path("AUTO_AGENT").exists());
        fs::remove_file(s.path("STOP"))?;
        s.write("AUTO_AGENT", "claude-visual")?;
        assert_eq!(consume_agent(&s), "");
        Ok(())
    }
    #[test]
    fn interrupted_live_session_waits_for_manual_click() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let s = meeting(temp.path())?;
        s.write("summary-mode.txt", "combined")?;
        s.write("live-mode.txt", "combined")?;
        s.write("live-state.txt", "manual")?;
        s.write("AUTO_AUDIO", "combined")?;
        assert!(finish_audio(&s, false).is_err());
        assert_eq!(s.read("state.txt"), "audio_waiting");
        assert!(!s.path("AUTO_AUDIO").exists());
        assert!(s.read("relisten-status.txt").contains("手动整理"));
        Ok(())
    }
    #[test]
    fn restore_preserves_local_transcript_and_validates_previous_version() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let s = meeting(temp.path())?;
        let original = "- [00:00:00] **现场发言** 逐字稿";
        s.write("transcript.md", original)?;
        s.write("会议纪要.html", "上一版")?;
        s.write("summary-source.txt", "recorded")?;
        s.write("state.txt", "recorded")?;
        let doc = json!({"title":"新纪要","overview":"结论","actions":[],"decisions":[],"questions":[],
            "topics":[{"title":"主题","summary":"核实结果","refs":[1]}],
            "audio_evidence":[{"clock":"00:00:15","speaker":"原音","text":"原音要点"}]});
        publish::publish(&s, &doc, "synthetic", "")?;
        assert_eq!(s.read("summary-source.txt"), "audio");
        assert!(s.read("会议纪要.html").contains("新纪要"));
        assert!(s.read("会议纪要.md").contains("00:00:15"));
        relisten(&s, "--restore")?;
        assert_eq!(s.read("会议纪要.html"), "上一版");
        assert_eq!(s.read("transcript.md"), original);
        assert_eq!(s.read("summary-source.txt"), "recorded");
        assert!(!s.path("summary.json").exists());
        let latest = fs::read_dir(s.path("纪要备份"))?
            .flatten()
            .map(|e| e.path())
            .max()
            .unwrap();
        fs::write(latest.join("会议纪要.html"), "changed")?;
        assert!(relisten(&s, "--restore").is_err());
        assert_eq!(s.read("会议纪要.html"), "上一版");
        Ok(())
    }
    #[test]
    fn review_ids_follow_unescaped_turn_boundaries() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let s = meeting(temp.path())?;
        let escaped = r"\_".repeat(900);
        let long = "乙".repeat(901);
        s.write(
            "transcript.md",
            &format!("- [00:00:01] **我** {escaped}\n- [00:00:01] **发言人2** {long}"),
        )?;
        let review = json!({"version":1,"status":"ok","checked":2,"total":2,
            "items":[{"time":"00:00:01","id":2,"uncertain":true,"raw":"首轮","second":"复听","text":long}]});
        s.write("asr-review.json", &review.to_string())?;
        let rows = summary::transcript(&s);
        assert_eq!(rows.len(), 3);
        assert!(!rows[0].uncertain && rows[1].uncertain && rows[2].uncertain);
        assert!(rows
            .iter()
            .all(|r| !r.text.contains("首轮") && !r.text.contains("复听")));
        Ok(())
    }
}
