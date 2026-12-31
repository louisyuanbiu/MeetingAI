//! Offline ASR for app audio plus microphone, or a single room microphone.
mod native;
mod ort;
mod publish;
mod speakers;
mod whisper;
pub use whisper::whisper_worker;

use crate::Session;
use anyhow::{ensure, Context, Result};
use native::{Engine, Recognizer, Vad, WINDOW};
use speakers::{Diarizer, Evidence};
use std::{
    fs,
    path::Path,
    thread,
    time::{Duration, Instant},
};
use whisper::Reviewer;

const RATE: usize = 16_000;
type Key = (&'static str, usize, usize);
pub struct ReviewLine {
    pub time: String,
    pub raw: String,
    pub second: Option<String>,
    pub missing: bool,
}

fn stamp(samples: usize) -> String {
    let t = samples / RATE;
    format!("{:02}:{:02}:{:02}", t / 3600, t / 60 % 60, t % 60)
}
fn normalized(text: &str) -> String {
    text.to_lowercase()
        .chars()
        .filter(|x| x.is_alphanumeric())
        .collect()
}
fn label(source: &str) -> &'static str {
    match source {
        "out" => "会议声",
        "room" => "现场发言",
        _ => "我",
    }
}
fn envelope(samples: &[f32]) -> Vec<f32> {
    let frame = RATE / 50;
    samples
        .chunks_exact(frame)
        .map(|w| w.iter().map(|x| x.abs()).sum::<f32>() / frame as f32)
        .collect()
}
struct Segment {
    source: &'static str,
    start: usize,
    end: usize,
    text: String,
    energy: Vec<f32>,
    speaker: Option<usize>,
    missing: bool,
}
impl Segment {
    fn key(&self) -> Key {
        (self.source, self.start, self.end)
    }
    fn line(&self, text: &str) -> String {
        let tag = match self.speaker {
            Some(id) => format!("发言人{id}"),
            None => format!("**{}**", label(self.source)),
        };
        let mut safe = String::new();
        for c in text.chars() {
            if r"\*[]<>_~".contains(c) {
                safe.push('\\')
            }
            safe.push(c);
        }
        format!("- [{}] {tag}　{safe}", stamp(self.start))
    }
}

// A shared phrase alone is never enough to suppress a microphone reply.
// Require both temporal overlap and a correlated 20 ms energy envelope.
fn is_echo(mic: &Segment, remote: &Segment) -> bool {
    let overlap = mic
        .end
        .min(remote.end)
        .saturating_sub(mic.start.max(remote.start));
    let longest = (mic.end - mic.start).max(remote.end - remote.start);
    if overlap * 100 < longest * 65 || mic.start.abs_diff(remote.start) > RATE {
        return false;
    }
    let a = normalized(&mic.text);
    let b = normalized(&remote.text);
    if a.chars().count().min(b.chars().count()) < 4 {
        return false;
    }
    let similarity = crate::local::similarity(&a, &b);
    if similarity < 0.68 {
        return false;
    }
    fn centered(values: &[f32]) -> (Vec<f32>, f32) {
        let mean = values.iter().sum::<f32>() / values.len().max(1) as f32;
        let energy: Vec<f32> = values.iter().map(|x| x - mean).collect();
        let norm = energy.iter().map(|x| x * x).sum::<f32>().sqrt();
        (energy, norm)
    }
    let (x, nx) = centered(&mic.energy);
    let (y, ny) = centered(&remote.energy);
    if nx * ny <= 0. {
        return false;
    }
    let threshold = nx * ny * if similarity >= 0.87 { 0.55 } else { 0.82 };
    // Full cross-correlation, early exit as soon as any lag qualifies.
    let exceeds = |a: &[f32], b: &[f32]| {
        (0..a.len()).any(|i| a[i..].iter().zip(b).map(|(u, v)| u * v).sum::<f32>() > threshold)
    };
    exceeds(&x, &y) || exceeds(&y, &x)
}

struct Track<'a> {
    source: &'static str,
    vad: Vad<'a>,
    tail: Vec<f32>,
    duration: usize,
    peak: f32,
    segments: Vec<Segment>,
    unheard: Vec<Segment>,
    diarizer: Option<Diarizer<'a>>,
    speaker_enabled: bool,
    evidence: Vec<Option<Evidence>>,
    warning: String,
}
impl<'a> Track<'a> {
    fn new(engine: &'a Engine, root: &Path, source: &'static str) -> Result<Self> {
        let mut warning = String::new();
        let diarizer = if source == "mic" {
            None
        } else {
            Diarizer::load(engine, root).unwrap_or_else(|_| {
                warning = format!(
                    "说话人模型未能载入，已保留未区分发言人的{}。",
                    label(source)
                );
                None
            })
        };
        Ok(Self {
            source,
            vad: Vad::new(engine)?,
            tail: Vec::new(),
            duration: 0,
            peak: 0.,
            segments: vec![],
            unheard: vec![],
            speaker_enabled: diarizer.is_some(),
            diarizer,
            evidence: vec![],
            warning,
        })
    }

    fn feed(
        &mut self,
        path: &Path,
        recognizer: &Recognizer<'_>,
        reviewer: &mut Reviewer,
    ) -> Result<()> {
        let mut wav = hound::WavReader::open(path)
            .with_context(|| format!("无法读取录音 {}", path.display()))?;
        let spec = wav.spec();
        ensure!(
            spec.channels == 1
                && spec.sample_rate == RATE as u32
                && spec.bits_per_sample == 16
                && spec.sample_format == hound::SampleFormat::Int,
            "需要单声道 16 kHz 16 位 PCM"
        );
        let count = wav.duration() as usize;
        let mut samples = std::mem::take(&mut self.tail);
        let mut read = 0;
        // Stream longer legacy WAVs through the same rolling detector as
        // normal 30 s chunks. Never hold an entire meeting in memory.
        for sample in wav.samples::<i16>() {
            let value = sample? as f32 / 32768.;
            read += 1;
            self.duration += 1;
            self.peak = self.peak.max(value.abs());
            samples.push(value);
            if samples.len() == WINDOW {
                self.vad.accept(&samples);
                samples.clear();
                if read % (30 * RATE) < WINDOW {
                    self.decode(recognizer, reviewer)?;
                }
            }
        }
        ensure!(read == count, "录音文件不完整");
        self.tail = samples;
        self.decode(recognizer, reviewer)
    }

    fn finish(&mut self, recognizer: &Recognizer<'_>, reviewer: &mut Reviewer) -> Result<()> {
        if !self.tail.is_empty() {
            self.tail.resize(WINDOW, 0.);
            self.vad.accept(&self.tail);
        }
        self.vad.finish();
        self.decode(recognizer, reviewer)
    }

    fn decode(&mut self, recognizer: &Recognizer<'_>, reviewer: &mut Reviewer) -> Result<()> {
        while let Some((start, mut samples)) = self.vad.next()? {
            samples.truncate(self.duration.saturating_sub(start));
            if samples.is_empty() {
                continue;
            }
            let turns = match self.diarizer.as_ref().map(|d| d.turns(&samples)) {
                Some(Ok(turns)) => turns,
                result => {
                    if result.is_some() {
                        self.warning =
                            format!("部分发言未能区分说话人，已保留为{}。", label(self.source));
                        self.diarizer = None;
                    }
                    vec![(0, samples.len(), None)]
                }
            };
            for (left, right, evidence) in turns {
                let clip = &samples[left..right];
                let text = recognizer.decode(clip, RATE / 5)?;
                let missing = normalized(&text).is_empty();
                if missing && clip.len() < RATE / 2 {
                    continue;
                }
                let seg = Segment {
                    source: self.source,
                    start: start + left,
                    end: start + right,
                    text: if missing {
                        "（首轮无文字）".into()
                    } else {
                        text
                    },
                    energy: if missing { vec![] } else { envelope(clip) },
                    speaker: None,
                    missing,
                };
                reviewer.submit(seg.key(), clip);
                if missing {
                    self.unheard.push(seg)
                } else {
                    self.segments.push(seg);
                    if self.source != "mic" {
                        self.evidence.push(evidence)
                    }
                }
            }
        }
        Ok(())
    }
    fn identify(&mut self) {
        let ids = speakers::assign(&self.evidence, self.source == "room");
        for (seg, id) in self.segments.iter_mut().zip(ids) {
            seg.speaker = id
        }
        self.evidence.clear();
        self.diarizer = None;
    }
}

pub fn run(s: &Session, follow: bool) -> Result<()> {
    let result = transcribe(s, follow);
    if let Err(err) = &result {
        let detail = format!("{err:#}")
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        let _ = s.write(
            "asr.txt",
            &format!(
                "转写失败 · {}",
                detail.chars().take(240).collect::<String>()
            ),
        );
    }
    result
}

fn transcribe(s: &Session, follow: bool) -> Result<()> {
    s.write("asr.txt", "转写中 · 正在载入本地模型")?;
    let audio = s.dir.join("audio");
    ensure!(audio.is_dir(), "找不到录音目录 audio");
    for name in ["model.int8.onnx", "tokens.txt", "silero_vad.onnx"] {
        ensure!(
            s.root.join("models").join(name).is_file(),
            "缺少本地模型文件 {name}"
        );
    }
    let engine = Engine::load(&s.root)?;
    let recognizer = Recognizer::new(&engine, false)?;
    let room = s.read("audio-mode.txt") == "room";
    let mut group = Track::new(&engine, &s.root, if room { "room" } else { "out" })?;
    let mut mic = if room {
        None
    } else {
        Some(Track::new(&engine, &s.root, "mic")?)
    };
    let mut reviewer = Reviewer::new(&s.root);
    let mut warnings = Vec::new();
    let mut index = 0usize;
    let mut last = Instant::now();
    s.write("asr.txt", "转写中 · 等待首段录音")?;
    loop {
        // The recorder writes STOP after the final ready marker. Checking
        // STOP first avoids losing the last committed chunk during shutdown.
        let finished = !follow || s.dir.join("STOP").is_file();
        if audio.join(format!("{index:06}.ready")).is_file() {
            let wav = |track: &str| audio.join(format!("{index:06}.{track}.wav"));
            group.feed(
                &wav(if room { "mic" } else { "out" }),
                &recognizer,
                &mut reviewer,
            )?;
            if let Some(track) = &mut mic {
                track.feed(&wav("mic"), &recognizer, &mut reviewer)?;
                ensure!(
                    group.duration == track.duration,
                    "第 {} 段两路录音时长不一致",
                    index + 1
                );
            }
            index += 1;
            last = Instant::now();
            s.write(
                "asr.txt",
                &format!("转写中 · 已处理 {}", stamp(group.duration)),
            )?;
            continue;
        }
        if finished {
            break;
        }
        if last.elapsed() > Duration::from_secs(240) {
            warnings.push("超过四分钟未收到新录音，仅处理了已保存的片段。".to_owned());
            break;
        }
        thread::sleep(Duration::from_millis(400));
    }
    let mut incomplete = false;
    for item in fs::read_dir(audio)? {
        let file = item?.path();
        match file.extension().and_then(|x| x.to_str()) {
            Some("ready") => {
                let n = file
                    .file_stem()
                    .and_then(|x| x.to_str())
                    .and_then(|x| x.parse::<usize>().ok());
                ensure!(
                    !n.is_some_and(|n| n > index),
                    "缺少片段 {index:06}，请检查录音目录"
                );
            }
            Some("part") => incomplete = true,
            _ => {}
        }
    }
    if incomplete {
        warnings.push("有录音片段尚未完成保存，未纳入本次转写。".into())
    }
    group.finish(&recognizer, &mut reviewer)?;
    if let Some(track) = &mut mic {
        track.finish(&recognizer, &mut reviewer)?;
    }
    if !group.segments.is_empty() {
        let which = if room { "现场" } else { "远端" };
        s.write("asr.txt", &format!("转写中 · 正在区分{which}发言人"))?;
        group.identify();
    }
    drop(recognizer);
    let checks = reviewer.finish(s)?;
    publish::write(s, &group, mic.as_ref(), warnings, &checks)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn seg(start: usize, text: &str) -> Segment {
        Segment {
            start,
            end: start + 2 * RATE,
            text: text.into(),
            source: "mic",
            energy: vec![0.1, 0.3, 0.2, 0.5],
            speaker: None,
            missing: false,
        }
    }
    #[test]
    fn echo_needs_overlap_and_energy() {
        let remote = seg(0, "周五提交。");
        assert!(is_echo(&seg(0, "周五提交"), &remote));
        assert!(!is_echo(&seg(RATE, "周五提交"), &remote));
        assert!(!is_echo(&seg(0, "提交"), &remote));
        let mut quiet = seg(0, "周五提交");
        quiet.energy = vec![0.; 4];
        assert!(!is_echo(&quiet, &remote));
    }
    #[test]
    fn timestamp_and_escape() {
        assert_eq!(stamp(3661 * RATE), "01:01:01");
        assert_eq!(
            seg(RATE, "[test]_a").line("[test]_a"),
            r"- [00:00:01] **我**　\[test\]\_a"
        );
    }
}
