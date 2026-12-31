//! Offline OCR only for frames already selected for this meeting.
use super::evidence::Picture;
use super::*;
const MAX_JPEG: u64 = 5 << 20;

#[cfg(windows)]
fn local_drive(path: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    use std::path::{Component, Prefix};
    let Some(Component::Prefix(prefix)) = path.components().next() else {
        return false;
    };
    if !matches!(prefix.kind(), Prefix::Disk(_)) {
        return false;
    }
    let root: Vec<_> = prefix
        .as_os_str()
        .encode_wide()
        .chain([b'\\' as u16, 0])
        .collect();
    #[link(name = "kernel32")]
    extern "system" {
        fn GetDriveTypeW(root: *const u16) -> u32;
    }
    matches!(unsafe { GetDriveTypeW(root.as_ptr()) }, 2 | 3 | 6)
}
#[cfg(not(windows))]
fn local_drive(_: &Path) -> bool {
    false
}

fn packet(batch: &[(PathBuf, f64)]) -> Result<Vec<u8>> {
    let mut data = (batch.len() as u32).to_le_bytes().to_vec();
    for (path, _) in batch {
        let f = open_regular(path, MAX_JPEG)?;
        let size = f.metadata()?.len();
        data.extend_from_slice(&(size as u32).to_le_bytes());
        let start = data.len();
        let n = f.take(size + 1).read_to_end(&mut data)?;
        ensure!(
            n >= 16
                && n as u64 == size
                && data[start..].starts_with(&[0xff, 0xd8, 0xff])
                && data.ends_with(&[0xff, 0xd9]),
            "无效截图"
        );
    }
    Ok(data)
}

pub(super) fn read_frames(s: &Session, frames: &[(PathBuf, f64)]) -> Result<Vec<Picture>> {
    let dir = s.dir.join("frames");
    ensure!(local_drive(&dir) && local_dir(&dir), "无效截图目录");
    let mut seen = HashSet::new();
    let mut selected = vec![];
    for (path, sec) in frames {
        let id = path
            .file_name()
            .and_then(|n| n.to_str())
            .and_then(|n| n.strip_prefix("frame-"))
            .and_then(|n| n.strip_suffix(".jpg"))
            .and_then(|n| n.parse::<u32>().ok())
            .unwrap_or_default();
        let expected = dir.join(format!("frame-{id:04}.jpg"));
        ensure!(
            id > 0 && seen.insert(id) && sec.is_finite() && *sec >= 0. && &expected == path,
            "无效截图选择"
        );
        let f = open_regular(&expected, MAX_JPEG)?;
        ensure!(f.metadata()?.len() >= 16, "无效截图");
        selected.push((expected, *sec));
    }
    let bin = s.root.join("bin");
    let mut result = vec![];
    let mut failures = 0;
    for batch in selected.chunks(8) {
        let mut cmd = Command::new(bin.join("FrameWords.exe"));
        cmd.current_dir(&bin);
        let input = packet(batch)?;
        let bytes = match run_helper(&mut cmd, Some(input), 4 + batch.len() as u64 * 3) {
            Ok((0, bytes)) => bytes,
            Ok((3, _)) => break,
            _ => {
                failures += 1;
                if failures >= 2 {
                    break;
                }
                continue;
            }
        };
        failures = 0;
        let pages: Vec<Vec<String>> = serde_json::from_slice(&bytes)?;
        ensure!(pages.len() == batch.len(), "截图数量不匹配");
        for ((_, sec), lines) in batch.iter().zip(pages) {
            result.push(Picture { sec: *sec, lines });
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frame_bytes_are_little_endian_bounded_and_never_follow_hardlinks() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let image = dir.path().join("frame-0001.jpg");
        let mut jpeg = vec![0xff, 0xd8, 0xff];
        jpeg.extend([1; 14]);
        jpeg.extend([0xff, 0xd9]);
        fs::write(&image, &jpeg)?;
        let batch = [(image.clone(), 9.)];
        let out = packet(&batch)?;
        assert_eq!(out[..8], [1, 0, 0, 0, 19, 0, 0, 0]);
        assert_eq!(out[8..], jpeg);
        fs::write(&image, &jpeg[..17])?;
        assert!(packet(&batch).is_err());
        fs::write(&image, &jpeg)?;
        fs::hard_link(&image, dir.path().join("other.jpg"))?;
        assert!(packet(&batch).is_err());
        Ok(())
    }
}
