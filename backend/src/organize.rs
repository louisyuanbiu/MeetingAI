//! Explicit, local-only migration of stopped legacy meetings. Preview by
//! default. Unknown top-level files and public exports always stay in place.
use crate::Session;
use anyhow::{bail, ensure, Context, Result};
use regex::Regex;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    ffi::c_void,
    fs::{self, File, OpenOptions},
    io::{self, Read, Seek, Write},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Component, Path, PathBuf, Prefix},
    sync::LazyLock,
};

const DATA: &str = "会议数据";
const MARKER: &str = ".layout-v1";
const VERSION: &[u8] = b"MeetingAI/1";
const LOCK: &str = "worker.lock";
const FILES: &str = "
asr-review.json asr.txt transcript.md transcript.raw.md draft.md 会议纪要.md
session.txt STOP state.txt worker.lock worker.log summary.json duration.txt
summary-mode.txt summary-model.txt summary-source.txt summary-warning.txt
audio-mode.txt audio-warning.txt video-mode.txt room-video.txt mic-mode.txt mic-warning.txt
media-warning.txt screen-warning.txt screen-offset.txt screen.mkv minutes.txt
warning.txt visual-count.txt visual-warning.txt relisten-status.txt
live-mode.txt live-notes.json live-owner.txt live-state.txt live-status.txt live-visual.txt";
const PUBLIC: [&str; 4] = ["逐字稿.md", "会议纪要.html", "会议录音.m4a", "会议录像.mp4"];
const DIRS: [&str; 5] = ["audio", "frames", "live-frames", "纪要备份", "校对历史"];
static BACKUP: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^备份_[0-9]{8}_[0-9]{6}_[0-9]{3}$").unwrap());
static SESSION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}(?:_[0-9]+)?$").unwrap()
});

const REPARSE: u32 = 0x400;
const HIDDEN: u32 = 2;
const OPEN_REPARSE_POINT: u32 = 0x00200000;
const SHARE_DELETE: u32 = 4;

// BY_HANDLE_FILE_INFORMATION consists of thirteen DWORDs. std's Windows
// MetadataExt::number_of_links is unstable, so check the opened handle.
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetFileInformationByHandle(file: *mut c_void, info: *mut [u32; 13]) -> i32;
    fn MoveFileW(from: *const u16, to: *const u16) -> i32;
    fn SetFileAttributesW(path: *const u16, attrs: u32) -> i32;
}

fn wide(path: &Path) -> Vec<u16> {
    path.as_os_str().encode_wide().chain([0]).collect()
}
fn win(result: i32) -> io::Result<()> {
    if result == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}
fn exists(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(_) => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}
fn validate(path: &Path, dir: bool) -> Result<fs::Metadata> {
    let meta = fs::symlink_metadata(path)?;
    ensure!(
        meta.file_attributes() & REPARSE == 0 && if dir { meta.is_dir() } else { meta.is_file() },
        "目录含链接或异常项目，未整理"
    );
    Ok(meta)
}
fn regular(file: &File) -> Result<()> {
    let mut info = [0u32; 13];
    // SAFETY: file remains open throughout and info has the Win32 ABI layout.
    win(unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) })?;
    ensure!(
        info[10] == 1 && info[0] & REPARSE == 0 && file.metadata()?.is_file(),
        "目录含链接或异常项目，未整理"
    );
    Ok(())
}
fn checked_file(path: &Path) -> Result<File> {
    validate(path, false)?;
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(OPEN_REPARSE_POINT)
        .open(path)?;
    regular(&file)?;
    Ok(file)
}
fn digest(mut file: &File) -> Result<[u8; 32]> {
    file.rewind()?;
    let mut hash = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hash.update(&buf[..n]);
    }
    Ok(hash.finalize().into())
}

type Inventory = BTreeMap<PathBuf, Option<[u8; 32]>>;

fn inventory(item: &Path) -> Result<Inventory> {
    let mut entries = Inventory::new();
    let mut todo = vec![item.to_path_buf()];
    while let Some(path) = todo.pop() {
        let name = path.strip_prefix(item)?.to_path_buf();
        if fs::symlink_metadata(&path)?.is_dir() {
            validate(&path, true)?;
            entries.insert(name, None);
            for child in fs::read_dir(&path)? {
                todo.push(child?.path())
            }
        } else {
            entries.insert(name, Some(digest(&checked_file(&path)?)?));
        }
    }
    Ok(entries)
}

// File rename in Rust can replace an existing file on Windows. MoveFileW
// explicitly refuses replacement, even if a new file appears after preflight.
fn relocate(folder: &Path, src: &Path, dst: &Path) -> Result<()> {
    let data = folder.join(DATA);
    let allowed = |p: &Path| p.parent() == Some(folder) || p.parent() == Some(&data);
    ensure!(allowed(src) && allowed(dst), "文件路径无效");
    validate(folder, true)?;
    validate(&data, true)?;
    let canonical = folder.canonicalize()?;
    let from = src.canonicalize()?;
    let parent = dst.parent().context("目标目录无效")?.canonicalize()?;
    ensure!(
        from.starts_with(&canonical) && parent.starts_with(&canonical) && !exists(dst)?,
        "文件位置冲突，已停止整理"
    );
    let to = parent.join(dst.file_name().context("目标文件无效")?);
    win(unsafe { MoveFileW(wide(&from).as_ptr(), wide(&to).as_ptr()) })?;
    Ok(())
}

struct Entry {
    from: PathBuf,
    to: PathBuf,
    before: Inventory,
}

fn plan(folder: &Path, guard: &File) -> Result<Vec<Entry>> {
    let data = folder.join(DATA);
    let mut result = vec![];
    for child in fs::read_dir(folder)? {
        let path = child?.path();
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if FILES.split_whitespace().any(|n| n == name) || PUBLIC.contains(&name) {
            validate(&path, false)?;
        } else if DIRS.contains(&name) || BACKUP.is_match(name) {
            validate(&path, true)?;
        } else {
            continue;
        }
        let dest = if name == "transcript.md" {
            folder.join("逐字稿.md")
        } else if PUBLIC.contains(&name) {
            path.clone()
        } else {
            data.join(name)
        };
        ensure!(
            dest == path || !exists(&dest)?,
            "已有同名文件，未移动任何项目"
        );
        let before = if name == LOCK {
            BTreeMap::from([(PathBuf::new(), Some(digest(guard)?))])
        } else {
            inventory(&path)?
        };
        result.push(Entry {
            from: path,
            to: dest,
            before,
        });
    }
    let lock = folder.join(LOCK);
    ensure!(result.iter().any(|entry| entry.from == lock), "处理锁缺失");
    result.sort_by_key(|entry| (entry.from == lock, entry.from.clone()));
    Ok(result)
}

fn organize(root: &Path, folder: &Path, apply: bool) -> Result<String> {
    let library = root.join("录音记录");
    ensure!(
        folder.parent() == Some(&library)
            && folder
                .file_name()
                .and_then(|x| x.to_str())
                .is_some_and(|s| SESSION.is_match(s)),
        "不是本机录音库内的会议目录"
    );
    validate(&library, true)?;
    validate(folder, true)?;
    let session = Session::open(root, folder)?;
    let data = folder.join(DATA);
    let marker = data.join(MARKER);
    if session.dir != folder {
        checked_file(&marker)?;
        return Ok("已整理".into());
    }
    for file in ["session.txt", "STOP", LOCK, "state.txt"] {
        let path = folder.join(file);
        if !exists(&path)? {
            return Ok("跳过未结束或不完整的场次".into());
        }
        validate(&path, false)?;
        if file != LOCK {
            checked_file(&path)?;
        }
    }
    // No creation, truncation or write in preview. Deny other readers and
    // writers, including the recorder. Allow our own same-volume rename so
    // the lock can stay held throughout verification and rollback.
    let guard = OpenOptions::new()
        .read(true)
        .write(true)
        .share_mode(SHARE_DELETE)
        .custom_flags(OPEN_REPARSE_POINT)
        .open(folder.join(LOCK))
        .context("会议正在处理或锁文件不可用")?;
    regular(&guard)?;
    guard.try_lock().context("会议正在处理")?;
    if !matches!(
        session.read("state.txt").as_str(),
        "done"
            | "fallback"
            | "recorded"
            | "audio_failed"
            | "audio_waiting"
            | "agent_waiting"
            | "failed"
            | "minutes_failed"
            | "asr_failed"
    ) {
        return Ok("跳过可能仍在处理的场次".into());
    }
    for marker in ["AUTO_AUDIO", "AUTO_AGENT", "LIVE_RESUME"] {
        if exists(&folder.join(marker))? {
            return Ok("跳过可能仍在处理的场次".into());
        }
    }
    let entries = plan(folder, &guard)?;
    let count = entries
        .iter()
        .map(|e| e.before.values().flatten().count())
        .sum::<usize>();
    if !apply {
        return Ok(format!("待整理，{count} 个文件"));
    }
    let mut moved: Vec<&Entry> = vec![];
    let mut marked = false;
    fs::create_dir(&data)?;
    let operation = (|| -> Result<()> {
        let meta = validate(&data, true)?;
        win(unsafe { SetFileAttributesW(wide(&data).as_ptr(), meta.file_attributes() | HIDDEN) })?;
        for entry in &entries {
            if entry.from != entry.to {
                relocate(folder, &entry.from, &entry.to)?;
                moved.push(entry);
            }
        }
        for entry in &entries {
            let after = if entry.from == folder.join(LOCK) {
                regular(&guard)?;
                validate(&entry.to, false)?;
                BTreeMap::from([(PathBuf::new(), Some(digest(&guard)?))])
            } else {
                inventory(&entry.to)?
            };
            ensure!(after == entry.before, "文件核对失败");
        }
        let mut flag = File::create_new(&marker)?;
        marked = true;
        flag.write_all(VERSION)?;
        flag.sync_all()?;
        drop(flag);
        checked_file(&marker)?;
        ensure!(Session::open(root, folder)?.dir == data, "目录标记验证失败");
        Ok(())
    })();
    if let Err(reason) = operation {
        let mut conflicts = 0;
        for entry in moved.into_iter().rev() {
            if relocate(folder, &entry.to, &entry.from).is_err() {
                conflicts += 1
            }
        }
        // Never delete originals or a conflicting file on rollback. Only
        // remove our marker and an empty directory created by this operation.
        if marked && validate(&data, true).is_ok() && checked_file(&marker).is_ok() {
            let _ = fs::remove_file(&marker);
        }
        if validate(&data, true).is_ok() {
            let _ = fs::remove_dir(&data);
        }
        if conflicts > 0 {
            bail!("{reason}。回滚时有 {conflicts} 项冲突，已保留文件，请检查会议数据目录")
        }
        return Err(reason);
    }
    Ok(format!("已整理，{count} 个原文件校验一致"))
}

pub fn run(root: &Path, apply: bool) -> Result<()> {
    ensure!(
        matches!(root.components().next(),Some(Component::Prefix(p)) if matches!(p.kind(),Prefix::Disk(_)|Prefix::VerbatimDisk(_))),
        "仅支持本地录音库"
    );
    validate(root, true)?;
    let library = root.join("录音记录");
    if !exists(&library)? {
        return Ok(());
    }
    validate(&library, true)?;
    let mut folders = vec![];
    for entry in fs::read_dir(library)? {
        let entry = entry?;
        if entry
            .file_name()
            .to_str()
            .is_some_and(|s| SESSION.is_match(s))
            && entry.file_type()?.is_dir()
        {
            folders.push(entry.path());
        }
    }
    folders.sort();
    for folder in folders {
        let name = folder.file_name().unwrap_or_default().to_string_lossy();
        let status = organize(root, &folder, apply).with_context(|| format!("{name} 整理失败"))?;
        println!("{name} {status}");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Result<(tempfile::TempDir, PathBuf)> {
        let root = tempfile::tempdir()?;
        let folder = root.path().join("录音记录/2026-12-29_09-11-59");
        fs::create_dir_all(folder.join("纪要备份/previous"))?;
        for (file, text) in [
            ("session.txt", "test"),
            ("state.txt", "done"),
            ("STOP", ""),
            (LOCK, "lock"),
            ("transcript.md", "合成发言"),
            ("会议纪要.md", "摘录"),
            ("会议纪要.html", "报告"),
            ("会议录音.m4a", "fixture"),
            ("user.txt", "keep"),
            ("纪要备份/previous/manifest.json", "{}"),
        ] {
            fs::write(folder.join(file), text)?;
        }
        Ok((root, folder))
    }
    #[test]
    fn preview_upgrade_and_verify() -> Result<()> {
        let (root, folder) = sample()?;
        let before = inventory(&folder)?;
        run(root.path(), false)?;
        assert_eq!(inventory(&folder)?, before);
        run(root.path(), true)?;
        let data = folder.join(DATA);
        assert_ne!(validate(&data, true)?.file_attributes() & HIDDEN, 0);
        assert_eq!(fs::read_to_string(folder.join("逐字稿.md"))?, "合成发言");
        for name in ["user.txt", "会议纪要.html", "会议录音.m4a"] {
            assert!(folder.join(name).is_file())
        }
        assert_eq!(
            fs::read_to_string(data.join("纪要备份/previous/manifest.json"))?,
            "{}"
        );
        assert_eq!(organize(root.path(), &folder, true)?, "已整理");
        fs::hard_link(data.join(MARKER), folder.join("alias"))?;
        assert!(run(root.path(), true).is_err());
        Ok(())
    }
    #[test]
    fn guard_conflict_and_unfinished() -> Result<()> {
        let (root, folder) = sample()?;
        let path = folder.join("逐字稿.md");
        fs::write(&path, "keep")?;
        assert!(run(root.path(), true).is_err());
        assert_eq!(fs::read_to_string(&path)?, "keep");
        fs::remove_file(path)?;
        let locked = File::open(folder.join(LOCK))?;
        locked.try_lock()?;
        assert!(run(root.path(), true).is_err());
        drop(locked);
        for key in ["AUTO_AUDIO", "AUTO_AGENT", "LIVE_RESUME"] {
            fs::write(folder.join(key), "")?;
            assert!(organize(root.path(), &folder, true)?.starts_with("跳过"));
            fs::remove_file(folder.join(key))?;
        }
        fs::remove_file(folder.join("STOP"))?;
        assert!(organize(root.path(), &folder, true)?.starts_with("跳过"));
        assert!(!folder.join(DATA).exists());
        Ok(())
    }
    #[test]
    fn locked_destination_rolls_back() -> Result<()> {
        let (root, folder) = sample()?;
        let before = inventory(&folder)?;
        // Allow inventory reads but block rename late in the batch.
        let _guard = OpenOptions::new()
            .read(true)
            .share_mode(1)
            .open(folder.join("会议纪要.md"))?;
        assert!(run(root.path(), true).is_err());
        assert_eq!(inventory(&folder)?, before);
        Ok(())
    }
    #[test]
    fn nested_link_rejected_before_first_move() -> Result<()> {
        let (root, folder) = sample()?;
        fs::hard_link(
            folder.join("user.txt"),
            folder.join("纪要备份/previous/alias"),
        )?;
        assert!(run(root.path(), true).is_err());
        assert!(!folder.join(DATA).exists());
        assert!(folder.join("transcript.md").is_file());
        Ok(())
    }
}
