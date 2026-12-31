//! Local screen evidence selection. Never take a fresh desktop capture. During
//! recording, the decoder receives only complete clusters in a bounded time window.
use super::*;
use std::{
    io::{Seek, SeekFrom},
    process::{Command, Output},
};
const W: usize = 256;
const H: usize = 144;
const PIXELS: usize = W * H;
const FRAME: usize = PIXELS * 3 / 2;
const MAX_JPEG: usize = 5 * 1024 * 1024;
const CLUSTER: &[u8] = b"\x1f\x43\xb6\x75";
const FRAME_ERROR: &str = "录像画面或时间戳无法核对。";
const LIMIT: usize = 112 * 1024 * 1024;
pub(super) fn jpeg(blob: &[u8]) -> bool {
    blob.len() <= MAX_JPEG && blob.starts_with(b"\xff\xd8\xff") && blob.ends_with(b"\xff\xd9")
}
fn digest(b: &[u8]) -> [u8; 32] {
    Sha256::digest(b).into()
}
pub(super) struct Picture {
    pub id: usize,
    pub sec: f64,
    pub path: PathBuf,
    pub len: usize,
    pub prior: Option<Value>,
    digest: [u8; 32],
}
impl Picture {
    pub fn load(&self) -> Result<Vec<u8>> {
        directory(self.path.parent().context(INVALID)?)?;
        let b = bytes(&self.path, MAX_JPEG as u64)?;
        ensure!(
            self.len == b.len() && jpeg(&b) && digest(&b) == self.digest,
            CHANGED
        );
        Ok(b)
    }
}
pub(super) struct Shot {
    sec: f64,
    path: PathBuf,
    digest: [u8; 32],
    prior: Option<Value>,
    // Keep post-meeting decodes private until all target names have been checked.
    _scratch: Option<tempfile::TempPath>,
}
impl Shot {
    fn load(&self) -> Result<Vec<u8>> {
        directory(self.path.parent().context(INVALID)?)?;
        let b = bytes(&self.path, MAX_JPEG as u64)?;
        ensure!(jpeg(&b) && digest(&b) == self.digest, CHANGED);
        Ok(b)
    }
    pub fn verified(&self) -> bool {
        self.load().is_ok()
    }
}
fn folder(s: &Session, name: &str) -> Result<PathBuf> {
    let dir = s.dir.join(name);
    if !exists(&dir) {
        fs::create_dir(&dir)?;
    }
    directory(&dir)?;
    Ok(dir)
}
pub(super) fn save_live(
    s: &Session,
    id: usize,
    sec: f64,
    blob: &[u8],
    meta: &Value,
) -> Result<Shot> {
    ensure!(jpeg(blob) && sec.is_finite() && sec >= 0., FRAME_ERROR);
    let dir = folder(s, "live-frames")?;
    let path = dir.join(format!("frame-{id:04}.jpg"));
    let mut file = tempfile::NamedTempFile::new_in(&dir)?;
    file.write_all(blob)?;
    file.persist_noclobber(&path)?;
    Ok(Shot {
        sec,
        path,
        digest: digest(blob),
        prior: Some(meta.clone()),
        _scratch: None,
    })
}
pub(super) fn publish(s: &Session, mut shots: Vec<Shot>) -> Result<Vec<Picture>> {
    if shots.is_empty() {
        return Ok(vec![]);
    }
    ensure!(scope(s).is_some(), CHANGED);
    shots.sort_by(|a, b| a.sec.total_cmp(&b.sec));
    let dir = folder(s, "frames")?;
    let index = dir.join(".meetingai-frames.json");
    let mut previous: BTreeMap<String, String> = if exists(&index) {
        serde_json::from_slice(&bytes(
            &index,
            256_000 + 128 * fs::read_dir(&dir)?.count() as u64,
        )?)?
    } else {
        BTreeMap::new()
    };
    let mut pictures = vec![];
    for (i, shot) in shots.iter().enumerate() {
        let id = i + 1;
        let name = format!("frame-{id:04}.jpg");
        let path = dir.join(&name);
        let b = shot.load()?;
        let hash = format!("{:x}", Sha256::digest(&b));
        if exists(&path) {
            let old = format!("{:x}", Sha256::digest(bytes(&path, 32 * 1024 * 1024)?));
            ensure!(
                old == hash || previous.get(&name) == Some(&old),
                "已有同名截图已修改，已保留原文件。"
            );
        }
        previous.insert(name, hash);
        let mut prior = shot.prior.clone();
        if let Some(row) = prior.as_mut() {
            row["id"] = json!(id);
            row["sec"] = json!(shot.sec);
        }
        pictures.push(Picture {
            id,
            sec: shot.sec,
            path,
            len: b.len(),
            digest: shot.digest,
            prior,
        });
    }
    for (pic, shot) in pictures.iter().zip(shots) {
        directory(&dir)?;
        crate::session::store(&pic.path, &shot.load()?)?;
    }
    crate::session::store(&index, &serde_json::to_vec(&previous)?)?;
    Ok(pictures)
}

#[derive(Clone)]
pub(super) struct Sample {
    pts: i64,
    light: Vec<u8>,
    color: Vec<u8>,
    detail: usize,
    recorder: bool,
}
pub(super) struct Preview {
    pub sec: f64,
    pub jpeg: Vec<u8>,
    pub signature: Sample,
}
fn tile(i: usize) -> usize {
    i / 512 * 32 + i % 128 / 4
}
fn sample(b: &[u8], pts: i64) -> Option<Sample> {
    if b.len() != FRAME {
        return None;
    }
    let mut y = vec![0; PIXELS / 4];
    for (i, mean) in y.iter_mut().enumerate() {
        let k = i / 128 * W * 2 + i % 128 * 2;
        *mean = ((b[k] as u16 + b[k + 1] as u16 + b[k + W] as u16 + b[k + W + 1] as u16) / 4) as u8;
    }
    let light = y[2 * 128..66 * 128].to_vec();
    let mut edges = [0u8; 512];
    for (i, v) in light.iter().enumerate() {
        let up = light[(i + light.len() - 128) % light.len()];
        let left = light[i / 128 * 128 + (i + 127) % 128];
        if v.abs_diff(up).max(v.abs_diff(left)) >= 6 {
            edges[tile(i)] += 1;
        }
    }
    let used: Vec<_> = edges
        .iter()
        .enumerate()
        .filter_map(|(i, c)| (*c >= 2).then_some(i))
        .collect();
    if used.len() < 5 || light.iter().max()? - light.iter().min()? < 14 {
        return None;
    }
    if used.len() < 20
        && used.last()? / 32 - used.first()? / 32 < 5
        && used.iter().map(|i| i % 32).max()? - used.iter().map(|i| i % 32).min()? < 7
    {
        return None;
    }
    let uv = &b[PIXELS..];
    let mut color = vec![0; 18 * 32 * 2];
    for (i, value) in color.iter_mut().enumerate() {
        let mut total = 0u16;
        for r in 0..4 {
            let k = (i / 32 * 4 + r) * 128 + i % 32 * 4;
            for &pixel in &uv[k..k + 4] {
                total += pixel as u16;
            }
        }
        *value = (total / 16) as u8;
    }
    // The recorder has a large red button on a bright panel. Avoid selecting it.
    let recorder = (11..68).any(|r| {
        let red: Vec<_> = (0..128)
            .filter(|&c| {
                let n = r * 128 + c;
                (102..137).contains(&uv[n]) && uv[n + PIXELS / 4] > 167 && y[n] < 143
            })
            .collect();
        let bright = |from: usize, to: usize, threshold: usize| {
            let sum: usize = (from..to)
                .map(|row| red.iter().map(|c| y[row * 128 + c] as usize).sum::<usize>())
                .sum();
            sum > threshold * red.len() * (to - from)
        };
        red.len() > 19 && bright(r - 8, r - 4, 197) && bright(r + 3, (r + 9).min(72), 173)
    });
    Some(Sample {
        pts,
        light,
        color,
        detail: used.len().min(100),
        recorder,
    })
}
fn motion(frames: &[Option<Sample>]) -> [bool; 512] {
    let mut changes = [0usize; 512];
    let mut pairs = 0;
    if frames.len() < 24 {
        return [false; 512];
    }
    for pair in frames.windows(2) {
        if let (Some(a), Some(b)) = (&pair[0], &pair[1]) {
            let mut count = [0u8; 512];
            for (i, (&x, &y)) in a.light.iter().zip(&b.light).enumerate() {
                if x.abs_diff(y) > 7 {
                    count[tile(i)] += 1;
                }
            }
            for (n, &v) in count.iter().enumerate() {
                if v >= 3 {
                    changes[n] += 1;
                }
            }
            pairs += 1;
        }
    }
    let mask = changes.map(|n| n * 100 > pairs * 32);
    if pairs >= 20 && (3..=65).contains(&mask.iter().filter(|x| **x).count()) {
        mask
    } else {
        [false; 512]
    }
}
fn same(a: &Sample, b: &Sample, mask: &[bool; 512]) -> bool {
    let mut different = 0;
    let mut blocks = [0u8; 512];
    for (n, (&x, &y)) in a.light.iter().zip(&b.light).enumerate() {
        if x.abs_diff(y) > 7 && !mask[tile(n)] {
            different += 1;
            if different > 44 {
                return false;
            }
            blocks[tile(n)] += 1;
        }
    }
    if different > 10 && blocks.iter().filter(|c| **c >= 2).count() >= 3 {
        return false;
    }
    let mut delta = 0;
    for (n, (&x, &y)) in a.color.iter().zip(&b.color).enumerate() {
        let i = n % (18 * 32);
        if x.abs_diff(y) > 11 && (!(32..544).contains(&i) || !mask[i - 32]) {
            delta += 1;
            if delta > 4 {
                return false;
            }
        }
    }
    true
}
fn candidates(
    previews: &[Option<Sample>],
    times: &[i64],
    end: f64,
    prior: &[Sample],
    live: bool,
) -> (Vec<Sample>, Vec<usize>) {
    let mask = motion(previews);
    let mut seen = vec![];
    let mut ranked = vec![];
    let mut index = 0;
    while index < previews.len() {
        let mut stop = index + 1;
        if let Some(first) = &previews[index] {
            while stop < previews.len()
                && previews[stop]
                    .as_ref()
                    .is_some_and(|s| same(first, s, &mask))
            {
                stop += 1;
            }
            let finish = if live {
                times[stop - 1] as f64 / 1e6
            } else {
                times.get(stop).map_or(end, |t| *t as f64 / 1e6)
            };
            let count = stop - index;
            let hold = finish - times[index] as f64 / 1e6;
            if count >= 2 && hold >= 0.65_f64.min(end * 0.15) && !first.recorder {
                let step = ((times[index + 1] - times[index]) as f64 / 1e6).max(0.01);
                let offset = (count / 2).min((3. / step).max(1.) as usize);
                let f = previews[index + offset].as_ref().unwrap();
                if !f.recorder {
                    if let Some(i) = prior.iter().rposition(|p| same(f, p, &mask)) {
                        if !seen.contains(&i) {
                            seen.push(i);
                        }
                    } else {
                        ranked.push((count.min(9) * 100 + f.detail * 3, f));
                    }
                }
            }
        }
        index = stop;
    }
    if live {
        ranked.sort_by_key(|x| std::cmp::Reverse(x.0));
    }
    let mut selected = vec![];
    for (_, f) in ranked {
        if !selected.iter().rev().any(|old| same(f, old, &mask)) {
            selected.push(f.clone());
        }
        if live && selected.len() >= 8 {
            break;
        }
    }
    selected.sort_by_key(|f| f.pts);
    (selected, seen)
}

fn decode(
    s: &Session,
    blob: Option<&[u8]>,
    options: &[&str],
    output: &[&str],
    timeout: u64,
) -> Result<Output> {
    let mut cmd = Command::new(s.root.join("bin/ffmpeg.exe"));
    cmd.args([
        "-hide_banner",
        "-nostdin",
        "-nostats",
        "-n",
        "-copyts",
        "-threads",
        "3",
        "-filter_threads",
        "1",
        "-protocol_whitelist",
    ]);
    if blob.is_some() {
        cmd.args(["pipe", "-f", "matroska", "-i", "pipe:0"]);
    } else {
        cmd.arg("file")
            .args(options)
            .args(["-f", "mov", "-i"])
            .arg(s.path("会议录像.mp4"));
    }
    cmd.args(["-map", "0:v:0", "-an", "-sn", "-dn"])
        .args(output);
    let out = client::run(&mut cmd, blob.unwrap_or_default().to_vec(), timeout)?;
    ensure!(out.status.success(), FRAME_ERROR);
    Ok(out)
}
fn timestamps(out: &Output) -> Vec<i64> {
    let pattern =
        Regex::new(r"(?m)^\[Parsed_showinfo_\d+ @ [^\]]+\] n:\s*\d+\s+pts:\s*(-?\d+) ").unwrap();
    pattern
        .captures_iter(&String::from_utf8_lossy(&out.stderr))
        .filter_map(|m| m[1].parse().ok())
        .collect()
}
fn scan(
    s: &Session,
    blob: Option<&[u8]>,
    begin: f64,
    end: f64,
    step: f64,
    sparse: bool,
) -> Result<(Vec<Option<Sample>>, Vec<i64>)> {
    let vf=format!("select='gte(t,{begin:.6})*lt(t,{end:.6})*(isnan(prev_selected_t)+gte(t-prev_selected_t,{:.6}))',scale={W}:{H}:flags=area,format=yuv420p,settb=1/1000000,showinfo=checksum=0",step-0.00001);
    let seek = format!("{begin:.6}");
    let length = format!("{:.6}", end - begin);
    let mut options = vec![];
    if sparse {
        options.extend(["-skip_frame", "nokey"]);
    }
    if begin > 0. {
        options.extend(["-ss", &seek]);
    }
    options.extend(["-t", &length]);
    let live = blob.is_some();
    let out = decode(
        s,
        blob,
        &options,
        &[
            "-vf",
            &vf,
            "-fps_mode",
            "passthrough",
            "-threads:v",
            "1",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        if live { 12 } else { 1800 },
    )?;
    let times = timestamps(&out);
    ensure!(times.len() * FRAME == out.stdout.len(), FRAME_ERROR);
    let frames = out
        .stdout
        .chunks_exact(FRAME)
        .zip(&times)
        .map(|(b, &t)| sample(b, t))
        .collect();
    Ok((frames, times))
}
fn render(s: &Session, blob: Option<&[u8]>, frames: &[Sample]) -> Result<Vec<Option<Vec<u8>>>> {
    ensure!(!frames.is_empty(), FRAME_ERROR);
    let live = blob.is_some();
    let expr = frames
        .iter()
        .map(|f| format!("eq(pts,{})", f.pts))
        .collect::<Vec<_>>()
        .join("+");
    let sharp = if live {
        "blurdetect=radius=20,metadata=print:key=lavfi.blur,format=yuvj420p,"
    } else {
        "format=yuvj444p,"
    };
    let vf = format!("settb=1/1000000,select='{expr}',{sharp}showinfo=checksum=0");
    let count = frames.len().to_string();
    let begin = (frames[0].pts as f64 / 1e6 - 2.5).max(0.);
    let seek = format!("{begin:.6}");
    let length = format!(
        "{:.6}",
        frames.last().unwrap().pts as f64 / 1e6 - begin + 1.
    );
    let out = decode(
        s,
        blob,
        &["-ss", &seek, "-t", &length],
        &[
            "-vf",
            &vf,
            "-frames:v",
            &count,
            "-fps_mode",
            "passthrough",
            "-threads:v",
            "1",
            "-c:v",
            "mjpeg",
            "-q:v",
            "2",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        if live { 12 } else { 90 },
    )?;
    ensure!(
        timestamps(&out) == frames.iter().map(|f| f.pts).collect::<Vec<_>>(),
        FRAME_ERROR
    );
    let blur: Vec<f64> = Regex::new(r"lavfi\.blur=(\S+)")?
        .captures_iter(&String::from_utf8_lossy(&out.stderr))
        .filter_map(|m| m[1].parse().ok())
        .collect();
    ensure!(!live || blur.len() == frames.len(), FRAME_ERROR);
    let mut remaining = out.stdout.as_slice();
    let mut images = vec![];
    for i in 0..frames.len() {
        let len = remaining
            .windows(2)
            .position(|w| w == b"\xff\xd9")
            .context(FRAME_ERROR)?
            + 2;
        let (b, tail) = remaining.split_at(len);
        remaining = tail;
        let valid = jpeg(b) && (!live || (blur[i] > 0. && blur[i] <= 9.));
        images.push(valid.then(|| b.to_vec()));
    }
    ensure!(remaining.is_empty(), FRAME_ERROR);
    Ok(images)
}
pub(super) fn extract(s: &Session, prior: &[Sample]) -> Result<Vec<Shot>> {
    let source = scope(s).context(CHANGED)?;
    let video = s.path("会议录像.mp4");
    let info = stamp(&video)?;
    let check = || -> Result<()> {
        ensure!(
            scope(s).as_ref() == Some(&source)
                && stamp(&video)? == info
                && regular(&s.dir.join("STOP")),
            CHANGED
        );
        Ok(())
    };
    check()?;
    let out = decode(
        s,
        None,
        &[],
        &["-frames:v", "0", "-c:v", "copy", "-f", "null", "-"],
        30,
    )?;
    let log = String::from_utf8_lossy(&out.stderr);
    let m = Regex::new(r"(?m)^  Duration: (\d+):(\d+):(\d+\.\d+)")?
        .captures(&log)
        .context(FRAME_ERROR)?;
    let duration =
        m[1].parse::<f64>()? * 3600. + m[2].parse::<f64>()? * 60. + m[3].parse::<f64>()?;
    ensure!(duration.is_finite() && duration > 0., FRAME_ERROR);
    let mut seen = prior.to_vec();
    let mut selected = vec![];
    let mut offset = 0_f64;
    while offset < duration {
        check()?;
        let begin = (offset - 4.).max(0.);
        let end = (offset + 304.).min(duration);
        let step = if duration < 180. { 0.29 } else { 0.59 };
        let sparse = duration > 600.;
        let (mut samples, mut times) = scan(s, None, begin, end, step, sparse)?;
        if sparse && (times.len() as f64) < (end - begin) / 3.5 {
            (samples, times) = scan(s, None, begin, end, step, false)?;
        }
        let (mut found, _) = candidates(&samples, &times, end, &seen, false);
        seen.extend(found.iter().cloned());
        selected.append(&mut found);
        offset += 300.;
    }
    selected.sort_by_key(|f| f.pts);
    let mut shots = vec![];
    let mut start = 0;
    while start < selected.len() {
        check()?;
        let count = selected[start..]
            .iter()
            .take(24)
            .take_while(|x| x.pts - selected[start].pts <= 60_000_000)
            .count();
        let batch = &selected[start..start + count];
        let images = render(s, None, batch).or_else(|_| {
            batch
                .iter()
                .map(|f| render(s, None, std::slice::from_ref(f)).map(|mut r| r.remove(0)))
                .collect::<Result<Vec<_>>>()
        })?;
        for (f, b) in batch.iter().zip(images) {
            let Some(b) = b else { continue };
            let mut temp = tempfile::NamedTempFile::new_in(&s.dir)?;
            temp.write_all(&b)?;
            let path = temp.into_temp_path();
            shots.push(Shot {
                sec: (f.pts as f64 / 1000.).round() / 1000.,
                path: path.to_path_buf(),
                digest: digest(&b),
                prior: None,
                _scratch: Some(path),
            });
        }
        start += count;
    }
    check()?;
    Ok(shots)
}
fn cluster(data: &[u8]) -> Option<(f64, usize)> {
    if data.len() < 12 || !data.starts_with(CLUSTER) || data[4] == 0 {
        return None;
    }
    let width = 1 + data[4].leading_zeros() as usize;
    let be = |b: &[u8]| b.iter().fold(0u64, |a, &v| a << 8 | v as u64);
    let size = be(data.get(4..4 + width)?) as usize - (1usize << (7 * width));
    let end = 4 + width + size;
    let mut p = 4 + width;
    if data.get(p..p + 2) == Some(b"\xbf\x84") {
        p += 6;
    }
    if data.get(p) != Some(&0xe7) {
        return None;
    }
    let n = data.get(p + 1)?.checked_sub(128)? as usize;
    if !(1..=8).contains(&n) || p + 2 + n > end {
        return None;
    }
    Some((be(data.get(p + 2..p + 2 + n)?) as f64 / 1000., end))
}
// Incomplete Matroska files lack a seek index. Carry only a validated
// position, never screen data or a handle, between live batches.
#[derive(Clone, Copy)]
struct SeekHint {
    id: u128,
    size: u64,
    begin: f64,
    pos: usize,
    cluster: (f64, usize),
}
thread_local! {
    static CURSOR:std::cell::Cell<Option<SeekHint>>=const {std::cell::Cell::new(None)};
}
fn snapshot(path: &Path, begin: f64, end: f64) -> Result<(Vec<u8>, u128)> {
    let (mut file, info) = open(path)?;
    let mut prefix = vec![0; info.len.min(16384) as usize];
    file.read_exact(&mut prefix)?;
    ensure!(prefix.starts_with(b"\x1aE\xdf\xa3"), FRAME_ERROR);
    let mut pos = prefix
        .windows(4)
        .position(|w| w == CLUSTER)
        .context(FRAME_ERROR)?;
    let head = pos;
    prefix.truncate(head);
    if let Some(hint) = CURSOR
        .get()
        .filter(|h| h.id == info.id && h.size <= info.len && h.begin <= begin && h.pos >= head)
    {
        file.seek(SeekFrom::Start(hint.pos as u64))?;
        let mut probe = [0; 32];
        let n = file.read(&mut probe)?;
        if cluster(&probe[..n]) == Some(hint.cluster) {
            pos = hint.pos;
        }
    }
    let mut first = None;
    let mut last = 0;
    while pos + 12 <= info.len as usize {
        file.seek(SeekFrom::Start(pos as u64))?;
        let mut buffer = [0; 32];
        let n = file.read(&mut buffer)?;
        let Some((time, len)) = cluster(&buffer[..n]) else {
            break;
        };
        if time >= end || pos + len > info.len as usize {
            break;
        }
        if time >= begin - 6. {
            first.get_or_insert(pos);
            last = pos + len;
        }
        pos += len;
    }
    let from = first.context(FRAME_ERROR)?;
    ensure!((1..=LIMIT).contains(&(last - from)), FRAME_ERROR);
    file.seek(SeekFrom::Start(from as u64))?;
    prefix.resize(head + last - from, 0);
    file.read_exact(&mut prefix[head..])?;
    let current = identity(&file)?;
    ensure!(current.id == info.id && current.len >= info.len, CHANGED);
    if let Some(first) = cluster(&prefix[head..]) {
        CURSOR.set(Some(SeekHint {
            id: info.id,
            size: info.len,
            begin,
            pos: from,
            cluster: first,
        }));
    }
    Ok((prefix, info.id))
}
pub(super) fn sample_live(
    s: &Session,
    start: usize,
    end: usize,
    prior: &[Sample],
) -> Result<(Vec<Preview>, Vec<usize>)> {
    ensure!(start < end && end - start <= 120, FRAME_ERROR);
    let (audio, video) = scope(s).context(CHANGED)?;
    ensure!(
        audio == "room"
            || (audio != "device" && audio == video)
            || Regex::new(r"(?i)^\\\\\.\\DISPLAY[0-9]+$")?.is_match(&video),
        CHANGED
    );
    let offset = setting(s, "screen-offset.txt")?.parse::<f64>()?;
    ensure!((0.0..10.).contains(&offset), FRAME_ERROR);
    let check = || -> Result<()> {
        directory(&s.dir)?;
        ensure!(
            !exists(&s.dir.join("STOP"))
                && !exists(&s.dir.join("warning.txt"))
                && setting(s, "summary-mode.txt")? == "combined"
                && setting(s, "live-visual.txt")? == "on"
                && scope(s) == Some((audio.clone(), video.clone()))
                && setting(s, "screen-offset.txt")?.parse::<f64>()? == offset,
            CHANGED
        );
        Ok(())
    };
    check()?;
    let begin = (start as f64 - offset).max(0.);
    let finish = end as f64 - offset;
    let path = s.dir.join("screen.mkv");
    let (blob, id) = snapshot(&path, begin, finish)?;
    let (samples, times) = scan(s, Some(&blob), begin, finish, 0.7, false)?;
    let (candidates, matched) = candidates(&samples, &times, finish, prior, true);
    let mut screens = vec![];
    if !candidates.is_empty() {
        let images = render(s, Some(&blob), &candidates)?;
        for (signature, jpeg) in candidates.into_iter().zip(images) {
            let sec = ((offset + signature.pts as f64 / 1e6) * 1000.).round() / 1000.;
            if let Some(jpeg) = jpeg.filter(|_| sec >= start as f64 && sec < end as f64) {
                screens.push(Preview {
                    sec,
                    jpeg,
                    signature,
                });
            }
        }
    }
    check()?;
    ensure!(stamp(&path)?.id == id, CHANGED);
    Ok((screens, matched))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[ignore = "requires the project's local FFmpeg binary"]
    fn synthetic_video_and_room_consent() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_owned();
        let s = Session {
            root,
            dir: tmp.path().into(),
            public: tmp.path().into(),
        };
        s.write("audio-mode.txt", "room")?;
        s.write("video-mode.txt", "window")?;
        s.write("screen-offset.txt", "0.2")?;
        s.write("summary-mode.txt", "combined")?;
        s.write("live-visual.txt", "on")?;
        let mut raw = vec![128; FRAME];
        for i in 0..PIXELS {
            let (x, y) = (i % W, i / W);
            raw[i] = if ((12..130).contains(&y) && x > 12 && x < 240) && (x % 21 < 5 || y % 14 < 3)
            {
                30
            } else {
                218
            };
        }
        let mut encode = Command::new(s.root.join("bin/ffmpeg.exe"));
        encode.current_dir(&s.dir).args([
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-s",
            "256x144",
            "-r",
            "4",
            "-i",
            "pipe:0",
            "-c:v",
            "libx264",
            "-g",
            "8",
            "-bf",
            "0",
            "-cluster_time_limit",
            "1000",
            "screen.mkv",
        ]);
        ensure!(
            client::run(&mut encode, raw.repeat(32), 30)?
                .status
                .success(),
            "failed to encode synthetic slide"
        );
        assert!(sample_live(&s, 0, 30, &[]).is_err());
        s.write("room-video.txt", "window")?;
        let (live, _) = sample_live(&s, 0, 30, &[])?;
        assert_eq!(live.len(), 1);
        assert!(live[0].sec >= 0.2 && live[0].sec < 8.2);
        s.write("STOP", "")?;
        assert!(sample_live(&s, 0, 30, &[]).is_err());
        let mut mux = Command::new(s.root.join("bin/ffmpeg.exe"));
        mux.current_dir(&s.dir).args([
            "-v",
            "error",
            "-i",
            "screen.mkv",
            "-c",
            "copy",
            "会议录像.mp4",
        ]);
        ensure!(
            client::run(&mut mux, vec![], 30)?.status.success(),
            "failed to mux synthetic slide"
        );
        let pics = publish(&s, extract(&s, &[])?)?;
        assert_eq!(pics.len(), 1);
        assert!(jpeg(&pics[0].load()?));
        assert!(extract(&s, &[live[0].signature.clone()])?.is_empty());
        fs::write(&pics[0].path, b"private file")?;
        assert!(pics[0].load().is_err());
        assert!(publish(&s, extract(&s, &[])?).is_err());
        assert_eq!(fs::read(&pics[0].path)?, b"private file");
        Ok(())
    }
    #[test]
    fn reject_blank_page_and_single_frame() {
        let mut b = vec![128u8; FRAME];
        assert!(sample(&b, 0).is_none());
        for (i, v) in b[..PIXELS].iter_mut().enumerate() {
            if i / 256 % 6 < 3 && i % 256 < 180 {
                *v = 20;
            }
        }
        let page = sample(&b, 0).unwrap();
        let mut scenes = vec![Some(page.clone()), None];
        assert!(candidates(&scenes, &[0, 800000], 1.6, &[], true)
            .0
            .is_empty());
        scenes[1] = Some(page.clone());
        assert_eq!(candidates(&scenes, &[0, 800000], 1.6, &[], true).0.len(), 1);
        let (fresh, seen) = candidates(&scenes, &[0, 800000], 1.6, &[page], true);
        assert!(fresh.is_empty());
        assert_eq!(seen, vec![0]);
    }
    #[test]
    fn reject_partial_cluster() {
        let b = b"\x1f\x43\xb6\x75\x8a\xe7\x82\x03\xe8\x00\x00\x00\x00\x00\x00";
        assert_eq!(cluster(b), Some((1., 15)));
        for n in 0..9 {
            assert!(cluster(&b[..n]).is_none());
        }
    }
}
