//! Offline minutes and vocabulary. SQLite never holds transcripts, photos or prompts.
use crate::Session;
use anyhow::{bail, ensure, Result};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};
use unicode_normalization::UnicodeNormalization;

macro_rules! re {
    ($pattern:expr) => {{
        static PATTERN: std::sync::LazyLock<regex::Regex> =
            std::sync::LazyLock::new(|| regex::Regex::new($pattern).expect("static regex"));
        &*PATTERN
    }};
}
macro_rules! fancy {
    ($pattern:expr) => {{
        static PATTERN: std::sync::LazyLock<fancy_regex::Regex> =
            std::sync::LazyLock::new(|| fancy_regex::Regex::new($pattern).expect("static regex"));
        &*PATTERN
    }};
}

mod db;
mod evidence;
mod learned;
mod minutes;
mod ocr;
mod terms;
pub use db::{finish, finish_timed, lexicon};
pub use minutes::minutes;
pub use terms::review;

fn key(text: &str) -> String {
    text.nfkc()
        .flat_map(char::to_lowercase)
        .filter(|c| c.is_alphanumeric())
        .collect()
}
fn normalize(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn contains(line: &str, word: &str) -> bool {
    if !word.is_ascii() {
        return line.contains(word);
    }
    let is_part = |b: &u8| b.is_ascii_alphanumeric() || *b == b'_';
    let line = line.to_ascii_lowercase();
    line.match_indices(word).any(|(i, w)| {
        !line[..i].as_bytes().last().is_some_and(is_part)
            && !line.as_bytes().get(i + w.len()).is_some_and(is_part)
    })
}

// Ratcliff/Obershelp matching with earliest equal-length ties, like the
// previous local comparison. Only bounded, single utterances are compared.
pub(crate) fn similarity(a: &str, b: &str) -> f64 {
    let a: Vec<_> = a.chars().collect();
    let b: Vec<_> = b.chars().collect();
    let size = a.len() + b.len();
    if size == 0 {
        return 1.;
    }
    if size > 8192 {
        return if a == b { 1. } else { 0. };
    }
    let mut pending = vec![(&a[..], &b[..])];
    let mut score = 0;
    while let Some((a, b)) = pending.pop() {
        if a.is_empty() || b.is_empty() {
            continue;
        }
        let mut row = vec![0; b.len() + 1];
        let (mut x, mut y, mut len) = (0, 0, 0);
        for (i, c) in a.iter().enumerate() {
            let mut last = 0;
            for (j, d) in b.iter().enumerate() {
                let n = if c == d { last + 1 } else { 0 };
                last = std::mem::replace(&mut row[j + 1], n);
                if n > len {
                    (x, y, len) = (i + 1, j + 1, n);
                }
            }
        }
        if len > 0 {
            score += len;
            pending.push((&a[..x - len], &b[..y - len]));
            pending.push((&a[x..], &b[y..]));
        }
    }
    (2 * score) as f64 / size as f64
}

fn plain(metadata: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 == 0
    }
    #[cfg(not(windows))]
    {
        !metadata.is_symlink()
    }
}

fn local_dir(path: &Path) -> bool {
    path.ancestors()
        .filter(|p| !p.as_os_str().is_empty())
        .all(|p| fs::symlink_metadata(p).is_ok_and(|m| m.is_dir() && plain(&m)))
}

fn open_regular(path: &Path, limit: u64) -> Result<File> {
    let info = fs::symlink_metadata(path)?;
    ensure!(
        info.is_file() && plain(&info) && info.len() <= limit,
        "无效的文件"
    );
    let mut opts = File::options();
    opts.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        opts.custom_flags(0x00200000); // FILE_FLAG_OPEN_REPARSE_POINT
    }
    let f = opts.open(path)?;
    let now = f.metadata()?;
    ensure!(
        now.is_file()
            && plain(&now)
            && info.len() == now.len()
            && info.modified()? == now.modified()?,
        "文件已变化"
    );
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        // BY_HANDLE_FILE_INFORMATION is thirteen 32-bit fields. Rust's
        // MetadataExt::number_of_links is still unstable on Windows.
        #[link(name = "kernel32")]
        extern "system" {
            fn GetFileInformationByHandle(file: *mut std::ffi::c_void, info: *mut [u32; 13])
                -> i32;
        }
        let mut fields = [0u32; 13];
        ensure!(
            unsafe { GetFileInformationByHandle(f.as_raw_handle(), &mut fields) } != 0
                && fields[10] == 1,
            "不支持硬链接"
        );
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        ensure!(
            now.nlink() == 1 && info.ino() == now.ino() && info.dev() == now.dev(),
            "不支持硬链接"
        );
    }
    Ok(f)
}

fn read_small(path: &Path, limit: u64) -> Result<String> {
    let mut text = String::new();
    open_regular(path, limit)?
        .take(limit + 1)
        .read_to_string(&mut text)?;
    ensure!(text.len() as u64 <= limit, "文件过大");
    Ok(text.trim_start_matches('\u{feff}').to_owned())
}

fn evidence_json(s: &Session) -> Option<Value> {
    let data = read_small(&s.dir.join("asr-review.json"), 16 << 20).ok()?;
    let v: Value = serde_json::from_str(&data).ok()?;
    (v["version"].as_u64() == Some(1)
        && matches!(v["status"].as_str(), Some("ok" | "partial"))
        && v["items"].is_array())
    .then_some(v)
}

struct Turn {
    id: usize,
    clock: String,
    speaker: String,
    text: String,
}
fn seconds(clock: &str) -> u32 {
    clock
        .split(':')
        .fold(0, |t, v| t * 60 + v.parse::<u32>().unwrap_or_default())
}
fn turns(raw: &str) -> Vec<Turn> {
    raw.lines().filter_map(|line|{
        let m=re!(r"^- \[([0-9]{2,4}:[0-5][0-9]:[0-5][0-9])\] (\*\*)?(我|会议声|现场发言|发言人[1-9][0-9]*)(\*\*)?\s+(.+)$").captures(line)?;
        if m.get(2).is_some()!=m.get(4).is_some(){return None;}
        let text=re!(r"\\([\\*\[\]<>_~\x60])").replace_all(&m[5],"$1").into_owned();
        Some(Turn{id:0,clock:m[1].to_owned(),speaker:m[3].to_owned(),text})
    }).enumerate().map(|(i,mut t)|{t.id=i+1;t}).collect()
}

// Drain stdout concurrently with writing the JPEG batch to keep the deadline
// effective even if a local helper stops reading or writing a pipe.
fn run_helper(cmd: &mut Command, input: Option<Vec<u8>>, timeout: u64) -> Result<(i32, Vec<u8>)> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08004000);
    }
    cmd.stdin(if input.is_some() {
        Stdio::piped()
    } else {
        Stdio::null()
    })
    .stdout(Stdio::piped())
    .stderr(Stdio::null());
    let mut child = cmd
        .spawn()
        .map_err(|_| anyhow::anyhow!("无法启动本地程序"))?;
    let stdout = child.stdout.take().unwrap();
    let reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        stdout
            .take((8 << 20) + 1)
            .read_to_end(&mut buf)
            .map(|_| buf)
    });
    let writer = child
        .stdin
        .take()
        .zip(input)
        .map(|(mut stdin, data)| std::thread::spawn(move || stdin.write_all(&data)));
    let start = Instant::now();
    let code = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.code().unwrap_or(-1),
            Ok(None) if start.elapsed() < Duration::from_secs(timeout) => {
                std::thread::sleep(Duration::from_millis(40))
            }
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                bail!("本地模型运行超时")
            }
        }
    };
    if let Some(writer) = writer {
        let result = writer.join().map_err(|_| anyhow::anyhow!("写入失败"))?;
        if code == 0 {
            result?;
        }
    }
    let buf = reader.join().map_err(|_| anyhow::anyhow!("读取失败"))??;
    ensure!(buf.len() <= 8 << 20, "本地程序返回过多数据");
    Ok((code, buf))
}
