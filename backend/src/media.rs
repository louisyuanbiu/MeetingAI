use crate::{session::regular, Session};
use anyhow::{bail, ensure, Context, Result};
use std::{
    fs,
    io::Write,
    os::windows::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant, SystemTime},
};
const AUDIO: &str = "会议录音.m4a";
const VIDEO: &str = "会议录像.mp4";
fn ffmpeg(s: &Session, cwd: &Path, args: &[&str]) -> Result<(f64, usize)> {
    let mut cmd = Command::new(s.root.join("bin/ffmpeg.exe"));
    cmd.current_dir(cwd)
        .creation_flags(0x08004000)
        .args([
            "-hide_banner",
            "-nostdin",
            "-nostats",
            "-loglevel",
            "error",
            "-xerror",
            "-n",
            "-progress",
            "pipe:1",
        ])
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let mut child = cmd.spawn().context("无法启动 FFmpeg")?;
    let pipe = child.stdout.take().unwrap();
    let reader = std::thread::spawn(move || {
        use std::io::{BufRead, BufReader};
        let (mut secs, mut frames, mut end) = (0., 0, false);
        for line in BufReader::new(pipe).lines().map_while(Result::ok) {
            if let Some(n) = line.strip_prefix("out_time_us=") {
                secs = n.parse::<f64>().unwrap_or_default() / 1e6;
            }
            if let Some(n) = line.strip_prefix("frame=") {
                frames = n.trim().parse().unwrap_or_default();
            }
            end = line == "progress=end";
        }
        (secs, frames, end)
    });
    let start = Instant::now();
    let status = loop {
        if let Some(status) = child.try_wait()? {
            break status;
        }
        if start.elapsed() > Duration::from_secs(7200) {
            let _ = child.kill();
            let _ = child.wait();
            bail!("合成超时")
        }
        std::thread::sleep(Duration::from_millis(45));
    };
    let (secs, frames, end) = reader
        .join()
        .map_err(|_| anyhow::anyhow!("读取媒体进度失败"))?;
    ensure!(
        status.success() && end,
        "合成异常，请检查录音文件与磁盘空间"
    );
    Ok((secs, frames))
}
fn validate(s: &Session, p: &Path, duration: f64, frames: usize) -> Result<f64> {
    ensure!(regular(p) && p.metadata()?.len() > 0, "没有生成可播放文件");
    let run = |map: &str| {
        ffmpeg(
            s,
            p.parent().unwrap(),
            &[
                "-f",
                "mov",
                "-i",
                &p.file_name().unwrap().to_string_lossy(),
                "-map",
                map,
                "-c",
                "copy",
                "-f",
                "null",
                "-",
            ],
        )
    };
    let (end, _) = run("0:a:0")?;
    ensure!(end > 0. && end >= duration - 0.15, "合成后录音时长不足");
    if frames > 0 {
        let (end, n) = run("0:v:0")?;
        ensure!(n >= frames, "合成后录像帧数不足");
        return Ok(end);
    }
    Ok(end)
}
fn mix(s: &Session) -> Result<f64> {
    let room = s.read("audio-mode.txt") == "room";
    let tracks: &[&str] = if room { &["mic"] } else { &["out", "mic"] };
    let folder = s.dir.join("audio");
    let count = fs::read_dir(&folder)?
        .filter_map(Result::ok)
        .filter(|p| p.path().extension().is_some_and(|x| x == "ready"))
        .count();
    ensure!(count > 0, "尚无完整录音");
    let mut samples = 0u64;
    let mut newest = SystemTime::UNIX_EPOCH;
    for i in 0..count {
        ensure!(
            regular(&folder.join(format!("{i:06}.ready"))),
            "缺少录音片段"
        );
        let mut n = 0;
        for t in tracks {
            let file = folder.join(format!("{i:06}.{t}.wav"));
            ensure!(regular(&file), "缺少第 {} 个录音片段", i + 1);
            newest = newest.max(file.metadata()?.modified()?);
            let mut wav = hound::WavReader::open(file)?;
            let spec = wav.spec();
            ensure!(
                spec.bits_per_sample == 16
                    && spec.channels == 1
                    && spec.sample_rate == 16000
                    && (1..=480000).contains(&wav.duration()),
                "录音格式或时长异常"
            );
            ensure!(n == 0 || n == wav.duration(), "双轨时长不一致");
            n = wav.duration();
            wav.seek(n - 1)?;
            wav.samples::<i16>().next().context("录音片段不完整")??;
        }
        samples += n as u64;
    }
    let duration = samples as f64 / 16000.;
    let target = s.path(AUDIO);
    if target
        .metadata()
        .and_then(|m| m.modified())
        .is_ok_and(|time| time >= newest)
        && validate(s, &target, duration, 0).is_ok()
    {
        return Ok(duration);
    }
    let mut lists = Vec::new();
    for t in tracks {
        let mut list = tempfile::Builder::new()
            .prefix("mix")
            .suffix(".ffconcat")
            .tempfile_in(&s.dir)?;
        for i in 0..count {
            writeln!(list, "file audio/{i:06}.{t}.wav")?
        }
        lists.push(list.into_temp_path());
    }
    let staging = tempfile::Builder::new().prefix("mix").tempdir_in(&s.dir)?;
    let temp = staging.path().join("audio.m4a");
    let mut args = Vec::new();
    for list in &lists {
        args.extend([
            "-protocol_whitelist",
            "file",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            list.file_name().unwrap().to_str().unwrap(),
        ]);
    }
    let route = if room {
        "[0:a]"
    } else {
        "[0:a][1:a]amix=inputs=2:normalize=0,"
    };
    let filter = format!("{route}alimiter=limit=0.93:level=0:latency=1[mix]");
    let file = temp.to_string_lossy();
    args.extend([
        "-filter_complex",
        &filter,
        "-map",
        "[mix]",
        "-c:a",
        "aac",
        "-b:a",
        "56k",
        "-ar",
        "16000",
        "-movflags",
        "+faststart",
        &file,
    ]);
    ffmpeg(s, &s.dir, &args)?;
    validate(s, &temp, duration, 0)?;
    fs::rename(temp, target)?;
    Ok(duration)
}
fn movie(s: &Session, duration: f64, warnings: &mut Vec<String>) -> Result<()> {
    let original = s.path("screen.mkv");
    if !regular(&original) {
        return Ok(());
    }
    let before = original.metadata()?;
    let audio = s.path(AUDIO);
    let target = s.path(VIDEO);
    let mut latest = before.modified()?.max(audio.metadata()?.modified()?);
    let mut offset = 0.;
    if let Ok(meta) = s.path("screen-offset.txt").metadata() {
        latest = latest.max(meta.modified()?);
        match s.read("screen-offset.txt").parse::<f64>() {
            Ok(n) if n.abs() < duration => offset = n,
            _ => warnings.push("录屏起点异常，无法精确同步，已保留原始录屏。".into()),
        }
    }
    let early = "录屏提前结束，已保存现有画面和完整录音。";
    if target
        .metadata()
        .and_then(|m| m.modified())
        .is_ok_and(|time| time >= latest)
    {
        if let Ok(end) = validate(s, &target, duration, 1) {
            if end + offset.max(0.) < duration - 1. {
                warnings.push(early.into())
            }
            return Ok(());
        }
    }
    let staging = tempfile::tempdir_in(&s.dir)?;
    let temp = staging.path().join("video.mp4");
    let (end, n) = ffmpeg(
        s,
        &s.dir,
        &[
            "-itsoffset",
            &format!("{offset:.6}"),
            "-f",
            "matroska",
            "-i",
            "screen.mkv",
            "-f",
            "mov",
            "-i",
            &audio.to_string_lossy(),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "disabled",
            "-use_editlist",
            "1",
            "-movflags",
            "+faststart",
            &temp.to_string_lossy(),
        ],
    )?;
    ensure!(n > 0, "录屏中没有可用画面");
    validate(s, &temp, duration, n)?;
    let after = original.metadata()?;
    ensure!(
        before.len() == after.len() && before.modified()? == after.modified()?,
        "录屏仍在写入"
    );
    fs::rename(temp, target)?;
    if end < duration - 1. {
        warnings.push(early.into())
    }
    if warnings.is_empty() && fs::remove_file(original).is_err() {
        warnings.push("已另外保留原始录屏。".into())
    }
    Ok(())
}
pub fn assemble(s: &Session) -> Result<()> {
    let mut warnings = vec![];
    let res = mix(s).and_then(|duration| {
        if s.video_allowed()
            || (!s.path("video-mode.txt").exists()
                && s.read("audio-mode.txt") != "room"
                && !s.path("room-video.txt").exists())
        {
            movie(s, duration, &mut warnings)?;
        }
        Ok(())
    });
    if let Err(e) = &res {
        warnings.push(format!("媒体合成未完成，已保留原始文件。{e}"))
    }
    s.write("media-warning.txt", &warnings.join("\n"))?;
    res
}
