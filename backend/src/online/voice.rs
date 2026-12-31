//! Only the recorder's committed, post-mute PCM tracks may leave this machine.
//! Rebuild a clean mono WAV. Never use recovery media, filenames or container tags.
use super::*;
use std::io::{Seek, SeekFrom};
pub(super) const RATE: usize = 16000;
pub(super) const CHUNK: usize = RATE * 30;
pub(super) const AUDIO_ERROR: &str = "原始音频缺失、损坏或未写完，请检查本场录音。";
pub(super) type Span = (usize, usize); // half-open sample positions

fn header(samples: usize, extended: bool) -> Vec<u8> {
    let size = (samples * 2) as u32;
    let fmt = if extended { 18u32 } else { 16 };
    let mut h = b"RIFF".to_vec();
    h.extend((size + 20 + fmt).to_le_bytes());
    h.extend(b"WAVEfmt ");
    h.extend(fmt.to_le_bytes());
    h.extend([1, 0, 1, 0]);
    h.extend(16000u32.to_le_bytes());
    h.extend(32000u32.to_le_bytes());
    h.extend([2, 0, 16, 0]);
    if extended {
        h.extend([0, 0]);
    }
    h.extend(b"data");
    h.extend(size.to_le_bytes());
    h
}
struct Track {
    path: PathBuf,
    stamp: Stamp,
    offset: usize,
    len: usize,
}
impl Track {
    fn inspect(path: PathBuf) -> Result<Self> {
        let (mut f, stamp) = open(&path)?;
        let n = stamp.len as usize;
        ensure!(
            n % 2 == 0 && (46..=46 + CHUNK * 2).contains(&n),
            AUDIO_ERROR
        );
        let mut head = [0u8; 46];
        f.read_exact(&mut head)?;
        let ext = head[16] == 18;
        let offset = if ext { 46 } else { 44 };
        let len = (n - offset) / 2;
        ensure!(
            (1..=CHUNK).contains(&len)
                && head[..offset] == header(len, ext)
                && identity(&f)? == stamp,
            AUDIO_ERROR
        );
        Ok(Self {
            path,
            stamp,
            offset,
            len,
        })
    }
    fn read(&self, start: usize, end: usize) -> Result<Vec<u8>> {
        ensure!(start < end && end <= self.len, AUDIO_ERROR);
        let (mut f, info) = open(&self.path)?;
        ensure!(info == self.stamp, CHANGED);
        f.seek(SeekFrom::Start((self.offset + start * 2) as u64))?;
        let mut pcm = vec![0; (end - start) * 2];
        f.read_exact(&mut pcm)?;
        ensure!(identity(&f)? == info && stamp(&self.path)? == info, CHANGED);
        Ok(pcm)
    }
}
struct Chunk {
    marker: PathBuf,
    ready: Stamp,
    mic: Track,
    out: Option<Track>,
}
impl Chunk {
    fn inspect(dir: &Path, i: usize, room: bool) -> Result<Self> {
        ensure!(i <= 999999, AUDIO_ERROR);
        let marker = dir.join(format!("{i:06}.ready"));
        let ready = stamp(&marker)?;
        ensure!(ready.len == 0, AUDIO_ERROR);
        let mic = Track::inspect(dir.join(format!("{i:06}.mic.wav")))?;
        let out = if room {
            None
        } else {
            let track = Track::inspect(dir.join(format!("{i:06}.out.wav")))?;
            ensure!(track.len == mic.len, AUDIO_ERROR);
            Some(track)
        };
        Ok(Self {
            marker,
            ready,
            mic,
            out,
        })
    }
    fn pcm(&self, from: usize, to: usize) -> Result<Vec<u8>> {
        ensure!(stamp(&self.marker)? == self.ready, CHANGED);
        let mut pcm = self.mic.read(from, to)?;
        if let Some(track) = &self.out {
            let other = track.read(from, to)?;
            for (a, b) in pcm.chunks_exact_mut(2).zip(other.chunks_exact(2)) {
                let x = i16::from_le_bytes([a[0], a[1]])
                    .saturating_add(i16::from_le_bytes([b[0], b[1]]));
                a.copy_from_slice(&x.to_le_bytes());
            }
        }
        ensure!(stamp(&self.marker)? == self.ready, CHANGED);
        Ok(pcm)
    }
}
pub(super) fn committed(s: &Session, index: usize) -> Result<Option<Vec<u8>>> {
    let dir = s.dir.join("audio");
    if !exists(&dir) {
        return Ok(None);
    }
    directory(&dir)?;
    if !exists(&dir.join(format!("{index:06}.ready"))) {
        return Ok(None);
    }
    let mode = stamp(&s.dir.join("audio-mode.txt"))?;
    let chunk = Chunk::inspect(&dir, index, audio_mode(s)? == "room")?;
    if chunk.mic.len < CHUNK {
        return Ok(None);
    }
    let mut wav = header(CHUNK, false);
    wav.extend(chunk.pcm(0, CHUNK)?);
    directory(&dir)?;
    ensure!(stamp(&s.dir.join("audio-mode.txt"))? == mode, CHANGED);
    Ok(Some(wav))
}
pub(super) struct Source {
    pub len: usize,
    chunks: Vec<Chunk>,
    stop: Stamp,
    mode: Stamp,
    modified: std::time::SystemTime,
}
impl Source {
    pub fn new(s: &Session) -> Result<Self> {
        let dir = s.dir.join("audio");
        directory(&dir)?;
        let modified = dir.metadata()?.modified()?;
        let stop = stamp(&s.dir.join("STOP"))?;
        let mode = stamp(&s.dir.join("audio-mode.txt"))?;
        let room = audio_mode(s)? == "room";
        let mut files = BTreeSet::new();
        for entry in fs::read_dir(&dir)? {
            let p = entry?.path();
            let ext = p
                .extension()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase();
            if matches!(ext.as_str(), "wav" | "part" | "ready") {
                ensure!(regular(&p), AUDIO_ERROR);
                files.insert(
                    p.file_name()
                        .and_then(|n| n.to_str())
                        .context(AUDIO_ERROR)?
                        .to_owned(),
                );
            }
        }
        let count = files.iter().filter(|name| name.ends_with(".ready")).count();
        ensure!((1..=1000000).contains(&count), AUDIO_ERROR);
        let mut chunks = vec![];
        for i in 0..count {
            ensure!(
                files.remove(&format!("{i:06}.ready")) && files.remove(&format!("{i:06}.mic.wav")),
                AUDIO_ERROR
            );
            ensure!(
                files.remove(&format!("{i:06}.out.wav")) || room,
                AUDIO_ERROR
            );
            let chunk = Chunk::inspect(&dir, i, room)?;
            ensure!(i + 1 == count || chunk.mic.len == CHUNK, AUDIO_ERROR);
            chunks.push(chunk);
        }
        ensure!(files.is_empty(), AUDIO_ERROR);
        let len = (count - 1) * CHUNK + chunks.last().unwrap().mic.len;
        let source = Self {
            len,
            chunks,
            stop,
            mode,
            modified,
        };
        source.check(s)?;
        Ok(source)
    }
    pub fn check(&self, s: &Session) -> Result<()> {
        let dir = s.dir.join("audio");
        directory(&dir)?;
        ensure!(
            dir.metadata()?.modified()? == self.modified
                && stamp(&s.dir.join("STOP"))? == self.stop
                && stamp(&s.dir.join("audio-mode.txt"))? == self.mode,
            CHANGED
        );
        Ok(())
    }
    pub fn clip(&self, s: &Session, (start, end): Span) -> Result<Vec<u8>> {
        self.check(s)?;
        ensure!(start < end && end <= self.len, AUDIO_ERROR);
        let mut wav = header(end - start, false);
        for n in start / CHUNK..=(end - 1) / CHUNK {
            wav.extend(self.chunks[n].pcm(
                start.saturating_sub(n * CHUNK),
                (end - n * CHUNK).min(CHUNK),
            )?);
        }
        self.check(s)?;
        Ok(wav)
    }
}
fn spans(start: usize, end: usize) -> Vec<Span> {
    let mut spans = vec![];
    let mut t = start;
    while t < end {
        let mut stop = (t + 60 * RATE).min(end);
        if end - stop < 8 * RATE {
            stop = end;
        }
        spans.push((t, stop));
        t = stop;
    }
    spans
}
pub(super) fn schema(live: bool, visual: bool) -> Value {
    let string = json!({"type":"string"});
    let int = json!({"type":"integer"});
    let note = object(json!({"at":int,"detail":string}));
    let clip = object(
        json!({"index":int,"kind":{"type":"string","enum":["speech","quiet","unclear"]},"notes":list(note)}),
    );
    let mut props = json!({"clips":list(clip)});
    if live {
        let rows = if visual {
            list(object(json!({"text":string,"refs":list(int.clone())})))
        } else {
            list(string.clone())
        };
        let mut brief = json!({"title":string,"summary":string,"decisions":rows,"actions":rows});
        if visual {
            brief["pictures"] = list(object(
                json!({"id":int,"title":string,"caption":string,"discussion":string,"refs":list(int.clone())}),
            ));
        }
        props["brief"] = object(brief);
    }
    object(props)
}
pub(super) fn notes(data: &Value, spans: &[Span]) -> Result<Vec<Record>> {
    let clips = array(&data["clips"])?;
    ensure!(clips.len() == spans.len(), BAD);
    let mut rows = vec![];
    for (n, (clip, &(start, end))) in clips.iter().zip(spans).enumerate() {
        ensure!(num(&clip["index"])? == n + 1, BAD);
        let kind = clip["kind"].as_str().context(BAD)?;
        let notes = array(&clip["notes"])?;
        ensure!(kind != "unclear", "有一整段原音无法辨认，无法完整整理。");
        ensure!(
            matches!(kind, "speech" | "quiet")
                && (kind == "speech") != notes.is_empty()
                && notes.len() <= 60,
            BAD
        );
        for note in notes {
            let t = num(&note["at"])?;
            ensure!(t < (end - start).div_ceil(RATE), BAD);
            let line = text(&note["detail"], 1600)?;
            ensure!(line.chars().count() > 1, BAD);
            rows.push(Record {
                clock: clock(start / RATE + t),
                speaker: "原音".into(),
                text: line.split_whitespace().collect::<Vec<_>>().join(" "),
                uncertain: false,
            });
        }
    }
    rows.sort_by_key(|r| seconds(&r.clock));
    Ok(rows)
}
pub(super) fn listen(
    s: &Session,
    client: &client::Client,
    source: &Source,
    start: usize,
    records: &mut Vec<Record>,
    models: &mut ModelNames,
    check: &dyn Fn() -> Result<()>,
) -> Result<()> {
    let spans = spans(start, source.len);
    for (n, batch) in spans.chunks(4).enumerate() {
        check()?;
        status(
            s,
            &format!("Codex 正在听取原音 {}/{}", n + 1, spans.len().div_ceil(4)),
        )?;
        let buffers = batch
            .iter()
            .map(|&span| source.clip(s, span))
            .collect::<Result<Vec<_>>>()
            .context(AUDIO_ERROR)?;
        let lengths = batch
            .iter()
            .map(|(a, b)| (b - a).div_ceil(RATE).to_string())
            .collect::<Vec<_>>()
            .join("、");
        let prompt = format!(
            "{}\n共 {} 个附件。各段长度向上取整依次为 {lengths} 秒，at 必须小于所在段长度。",
            prompts::LISTEN,
            batch.len()
        );
        let (data, model) =
            client.ask(&prompt, &schema(false, false), &buffers, &[], 540, check)?;
        records.extend(notes(&data, batch)?);
        models.insert(model);
    }
    ensure!(!records.is_empty(), "整场未提取到有效发言。");
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn short_tail_preserved() {
        assert_eq!(spans(0, 61 * RATE), vec![(0, 61 * RATE)]);
        assert_eq!(
            spans(0, 68 * RATE),
            vec![(0, 60 * RATE), (60 * RATE, 68 * RATE)]
        );
        assert_eq!(
            spans(30 * RATE, 30 * RATE + 1),
            vec![(30 * RATE, 30 * RATE + 1)]
        );
    }
    #[test]
    fn reject_misaligned_audio() {
        let a = json!({"clips":[{"index":1,"kind":"speech","notes":[{"at":2,"detail":"测试"}]}]});
        assert!(notes(&a, &[(0, RATE * 2)]).is_err());
        assert!(notes(&a, &[(0, RATE * 3), (RATE * 3, RATE * 4)]).is_err());
        assert_eq!(
            notes(&a, &[(RATE * 30, RATE * 32 + 1)]).unwrap()[0].clock,
            "00:00:32"
        );
    }
    #[test]
    fn room_uses_only_committed_mic() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = tmp.path().to_owned();
        let s = Session {
            root: root.clone(),
            public: root.clone(),
            dir: root,
        };
        let dir = s.dir.join("audio");
        fs::create_dir(&dir)?;
        s.write("audio-mode.txt", "room")?;
        s.write("STOP", "")?;
        let mut mic = header(CHUNK, true);
        mic.resize(46 + CHUNK * 2, 1);
        fs::write(dir.join("000000.mic.wav"), mic)?;
        fs::write(dir.join("000000.out.wav"), [0u8; 10])?;
        assert!(committed(&s, 0)?.is_none());
        fs::write(dir.join("000000.ready"), "")?;
        let src = Source::new(&s)?;
        let wav = src.clip(&s, (0, CHUNK))?;
        assert_eq!(wav, committed(&s, 0)?.unwrap());
        assert!(wav[44..].iter().all(|x| *x == 1));
        s.write("audio-mode.txt", "device")?;
        assert!(src.clip(&s, (0, CHUNK)).is_err());
        assert!(Source::new(&s).is_err());
        Ok(())
    }
}
