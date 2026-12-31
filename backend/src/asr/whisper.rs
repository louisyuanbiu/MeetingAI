//! Optional second pass. A native failure or a stalled decoder must not
//! destroy the first transcript. Only bounded, already-gated PCM crosses
//! the private pipes to a separate instance of this executable.
use super::{
    native::{Engine, Recognizer},
    Key, RATE,
};
use crate::Session;
use anyhow::{ensure, Result};
use std::{
    collections::HashMap,
    io::{self, BufRead, BufReader, Read, Write},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, SyncSender},
    thread::{self, JoinHandle},
    time::Duration,
};

const MAX_SAMPLES: usize = RATE * 28;
const FILES: [&str; 3] = [
    "turbo-encoder.int8.onnx",
    "turbo-decoder.int8.onnx",
    "turbo-tokens.txt",
];
pub type Checks = HashMap<Key, String>;

fn available(root: &Path) -> bool {
    let dir = root.join("models/sherpa-onnx-whisper-turbo");
    FILES.iter().all(|f| dir.join(f).is_file())
}

pub fn whisper_worker() -> Result<()> {
    let root = std::env::current_dir()?;
    ensure!(available(&root), "缺少本机复核模型");
    let engine = Engine::load(&root)?;
    let model = Recognizer::new(&engine, true)?;
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    loop {
        let mut prefix = [0; 4];
        if input.read(&mut prefix[..1])? == 0 {
            break;
        }
        input.read_exact(&mut prefix[1..])?;
        let n = u32::from_le_bytes(prefix) as usize;
        ensure!(
            n > 0 && n <= MAX_SAMPLES * 2 && n % 2 == 0,
            "复核音频长度无效"
        );
        let mut pcm = vec![0; n];
        input.read_exact(&mut pcm)?;
        let samples: Vec<_> = pcm
            .chunks_exact(2)
            .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.)
            .collect();
        let text = model.decode(&samples, RATE / 8)?;
        serde_json::to_writer(&mut output, &text)?;
        output.write_all(b"\n")?;
        output.flush()?;
    }
    Ok(())
}

type Job = (Key, Vec<u8>);
enum Event {
    Start,
    Done(Key, String),
    Stop,
}

fn exchange(
    input: impl Write,
    output: impl Read,
    jobs: Receiver<Job>,
    events: Sender<Event>,
) -> Result<()> {
    let mut from_worker = BufReader::new(output);
    let mut to_worker = input;
    for (key, pcm) in jobs {
        events.send(Event::Start)?;
        to_worker.write_all(&(pcm.len() as u32).to_le_bytes())?;
        to_worker.write_all(&pcm)?;
        to_worker.flush()?;
        let mut line = String::new();
        (&mut from_worker).take(65536).read_line(&mut line)?;
        ensure!(line.ends_with('\n'), "复核进程已终止");
        events.send(Event::Done(key, serde_json::from_str(&line)?))?;
    }
    Ok(())
}

fn supervise(root: PathBuf, jobs: Receiver<Job>, results: Sender<(Key, String)>) -> Result<()> {
    let mut child = Command::new(std::env::current_exe()?)
        .arg("--whisper-worker")
        .current_dir(root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(0x08000000 | 0x00004000) // CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
        .spawn()?;
    let (send, recv) = mpsc::channel();
    let input = child.stdin.take().expect("piped stdin");
    let output = child.stdout.take().expect("piped stdout");
    let io = thread::spawn(move || {
        let _ = exchange(input, output, jobs, send.clone());
        let _ = send.send(Event::Stop);
    });
    let mut timeout = 60;
    let mut active = false;
    loop {
        let event = if active {
            recv.recv_timeout(Duration::from_secs(timeout)).ok()
        } else {
            recv.recv().ok()
        };
        match event {
            Some(Event::Start) => active = true,
            Some(Event::Done(key, text)) => {
                active = false;
                timeout = 35;
                if results.send((key, text)).is_err() {
                    break;
                }
            }
            _ => break,
        }
    }
    // All results are consumed. Closing both pipes also interrupts a blocked
    // write when model initialization fails or exceeds the watchdog timeout.
    let _ = child.kill();
    let _ = child.wait();
    let _ = io.join();
    Ok(())
}

struct Worker {
    queue: SyncSender<Job>,
    results: Receiver<(Key, String)>,
    thread: JoinHandle<()>,
}
pub struct Reviewer {
    root: PathBuf,
    enabled: bool,
    submitted: usize,
    worker: Option<Worker>,
}
impl Reviewer {
    pub fn new(root: &Path) -> Self {
        Self {
            root: root.to_path_buf(),
            enabled: available(root),
            submitted: 0,
            worker: None,
        }
    }
    pub fn submit(&mut self, key: Key, clip: &[f32]) {
        if !self.enabled || clip.is_empty() || clip.len() > MAX_SAMPLES {
            return;
        }
        let w = self.worker.get_or_insert_with(|| {
            let (queue, jobs) = mpsc::sync_channel(32);
            let (send, results) = mpsc::channel();
            let root = self.root.clone();
            let thread = thread::spawn(move || {
                let _ = supervise(root, jobs, send);
            });
            Worker {
                queue,
                results,
                thread,
            }
        });
        let pcm = clip
            .iter()
            .flat_map(|x| ((*x * 32768.) as i16).to_le_bytes())
            .collect();
        if w.queue.send((key, pcm)).is_ok() {
            self.submitted += 1
        } else {
            self.enabled = false
        }
    }
    pub fn finish(mut self, s: &Session) -> Result<Checks> {
        let mut checks = Checks::new();
        if let Some(w) = self.worker.take() {
            drop(w.queue);
            loop {
                match w.results.recv_timeout(Duration::from_millis(700)) {
                    Ok((key, text)) => {
                        checks.insert(key, text);
                    }
                    Err(RecvTimeoutError::Disconnected) => break,
                    Err(RecvTimeoutError::Timeout) => {
                        s.write(
                            "asr.txt",
                            &format!("本机双模型复核 · {}/{} 段", checks.len(), self.submitted),
                        )?;
                    }
                }
            }
            let _ = w.thread.join();
        }
        Ok(checks)
    }
}
