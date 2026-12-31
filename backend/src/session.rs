use anyhow::{ensure, Context, Result};
use regex::Regex;
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
    os::windows::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
};
#[derive(Clone, Debug)]
pub struct Session {
    pub root: PathBuf,
    pub dir: PathBuf,
    pub public: PathBuf,
}
pub fn regular(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok_and(|m| m.is_file() && m.file_attributes() & 0x400 == 0)
}
fn normal_dir(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok_and(|m| m.is_dir() && m.file_attributes() & 0x400 == 0)
}
pub fn lock(p: &Path) -> io::Result<File> {
    OpenOptions::new()
        .create(true)
        .read(true)
        .write(true)
        .truncate(false)
        .share_mode(0)
        .open(p)
}
pub fn store(p: &Path, data: &[u8]) -> Result<()> {
    let mut tmp = tempfile::NamedTempFile::new_in(p.parent().context("缺少目录")?)?;
    tmp.write_all(data)?;
    tmp.persist(p)?;
    Ok(())
}
pub fn read(p: &Path) -> String {
    if !regular(p) {
        return String::new();
    }
    fs::read_to_string(p)
        .unwrap_or_default()
        .trim_start_matches('\u{feff}')
        .trim()
        .to_owned()
}
impl Session {
    pub fn open(root: &Path, path: &Path) -> Result<Self> {
        let lib = root.join("录音记录");
        let public = if path.ends_with("会议数据") {
            path.parent().context("目录无效")?
        } else {
            path
        };
        let name = public
            .file_name()
            .context("缺少会议名称")?
            .to_string_lossy();
        ensure!(
            Regex::new(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}(?:_[0-9]+)?$")?
                .is_match(&name),
            "会议名称无效"
        );
        ensure!(
            normal_dir(&lib)
                && normal_dir(public)
                && public.canonicalize()? == lib.canonicalize()?.join(name.as_ref()),
            "会议目录不在本地录音库中"
        );
        let work = public.join("会议数据");
        let dir = if fs::symlink_metadata(&work).is_ok() {
            let marker = work.join(".layout-v1");
            ensure!(
                normal_dir(&work) && regular(&marker) && fs::read(&marker)? == b"MeetingAI/1",
                "会议目录标记无效"
            );
            work
        } else {
            public.to_owned()
        };
        ensure!(
            normal_dir(&dir) && (!path.ends_with("会议数据") || dir != public),
            "无效的会议数据"
        );
        Ok(Self {
            root: root.to_owned(),
            dir,
            public: public.to_owned(),
        })
    }
    pub fn path(&self, name: &str) -> PathBuf {
        if self.dir != self.public {
            match name {
                "transcript.md" => return self.public.join("逐字稿.md"),
                "会议纪要.html" | "会议录音.m4a" | "会议录像.mp4" => {
                    return self.public.join(name)
                }
                _ => {}
            }
        }
        self.dir.join(name)
    }
    pub fn read(&self, name: &str) -> String {
        read(&self.path(name))
    }
    pub fn write(&self, name: &str, text: &str) -> Result<()> {
        store(&self.path(name), text.as_bytes())
    }
    pub fn video_allowed(&self) -> bool {
        let setting = |key: &str| -> Option<String> {
            let p = self.path(key);
            if !p.try_exists().ok()? {
                return Some(String::new());
            }
            if !regular(&p) || fs::metadata(&p).ok()?.len() > 32 {
                return None;
            }
            Some(
                fs::read_to_string(p)
                    .ok()?
                    .trim_start_matches('\u{feff}')
                    .trim()
                    .to_owned(),
            )
        };
        let (Some(audio), Some(video), Some(room)) = (
            setting("audio-mode.txt"),
            setting("video-mode.txt"),
            setting("room-video.txt"),
        ) else {
            return false;
        };
        if matches!(video.as_str(), "" | "off") {
            return false;
        }
        if audio == "room" {
            return video == room
                && (matches!(
                    video.as_str(),
                    "window" | "desktop" | "zoom" | "teams" | "tencent" | "feishu"
                ) || video
                    .strip_prefix(r"\\.\DISPLAY")
                    .is_some_and(|n| !n.is_empty() && n.bytes().all(|c| c.is_ascii_digit())));
        }
        !matches!(video.as_str(), "window" | "desktop") && !self.path("room-video.txt").exists()
    }
}
