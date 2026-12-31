use crate::{
    asr, local, media, online, report,
    session::{lock, regular},
    Session,
};
use anyhow::{bail, ensure, Result};
use serde_json::Value;
use std::{
    fs,
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

pub fn has_engine(root: &std::path::Path) -> bool {
    [
        "engine/onnxruntime.dll",
        "engine/sherpa-onnx-c-api.dll",
        "models/model.int8.onnx",
        "models/silero_vad.onnx",
        "models/tokens.txt",
    ]
    .iter()
    .all(|n| regular(&root.join(n)))
}
fn wait_for_stop(s: &Session) -> Result<()> {
    let mut last = Instant::now();
    let mut i = 0;
    while !regular(&s.path("STOP")) {
        if regular(&s.dir.join(format!("audio/{i:06}.ready"))) {
            i += 1;
            last = Instant::now();
            continue;
        }
        ensure!(
            last.elapsed() < Duration::from_secs(240),
            "录制进程未确认结束"
        );
        thread::sleep(Duration::from_millis(300));
    }
    Ok(())
}
fn no_asr(s: &Session) -> Result<u8> {
    s.write("asr.txt", "未安装语音转写组件 · 录音已保存")?;
    for key in ["AUTO_AGENT", "AUTO_AUDIO"] {
        let p = s.path(key);
        if regular(&p) {
            fs::remove_file(p)?;
        }
    }
    s.write("summary-mode.txt", "local")?;
    if !s.path("会议纪要.html").exists() && !s.path("会议纪要.md").exists() {
        report::render(s, &Value::Null, "recorded")?;
        s.write("summary-source.txt", "recorded")?;
        s.write("minutes.txt", "录音已保存 · 安装语音转写组件后可重新整理")?;
    }
    s.write("state.txt", "recorded")?;
    let _ = report::index(s);
    Ok(0)
}
fn open(s: &Session) {
    if regular(&s.path("会议纪要.html")) {
        let _ = Command::new(s.root.join("bin/MeetingAI.exe"))
            .arg("--report")
            .arg(s.public.file_name().unwrap())
            .creation_flags(0x08000000)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();
    }
}
fn offline(s: &Session) -> Result<u8> {
    let mode = match local::minutes(s) {
        Ok(mode) => mode,
        Err(_) => {
            s.write("state.txt", "minutes_failed")?;
            return Ok(1);
        }
    };
    s.write("state.txt", "html")?;
    let _ = local::finish(s, &[]);
    report::render(s, &Value::Null, &mode)?;
    s.write("summary-source.txt", &mode)?;
    for name in ["summary.json", "summary-model.txt"] {
        if regular(&s.path(name)) {
            fs::remove_file(s.path(name))?
        }
    }
    let extract = mode == "extract";
    s.write("state.txt", if extract { "fallback" } else { "done" })?;
    Ok(if extract { 2 } else { 0 })
}
fn remote(s: &Session, mode: &str, require_clean_stop: bool) -> Result<()> {
    let mut doc = online::generate(s, mode, require_clean_stop)?;
    let model = doc["_model"].as_str().unwrap_or("默认模型").to_owned();
    let warning = doc["_visual_warning"].as_str().unwrap_or("").to_owned();
    if let Some(map) = doc.as_object_mut() {
        map.remove("_model");
        map.remove("_visual_warning");
    }
    let mut frames = Vec::new();
    if s.video_allowed() {
        for image in doc["visuals"].as_array().into_iter().flatten() {
            if let (Some(id), Some(t)) = (image["id"].as_u64(), image["sec"].as_f64()) {
                let p = s.dir.join(format!("frames/frame-{id:04}.jpg"));
                if regular(&p) {
                    frames.push((p, t))
                }
            }
        }
    }
    let _ = local::finish_timed(s, &frames);
    s.write("state.txt", "html")?;
    let source = match mode {
        "visual" | "codex" => "codex",
        m => m.trim_end_matches("-visual"),
    };
    let previous = match s.read("summary-source.txt").as_str() {
        "extract" => "fallback",
        "recorded" => "recorded",
        _ => "done",
    };
    online::edition(
        s,
        &doc,
        source,
        &model,
        &warning,
        Some((previous, "已恢复上一版纪要")),
    )
}
pub fn run(s: &Session, follow: bool, live_flag: bool, auto_open: bool) -> Result<u8> {
    let mode = s.read("summary-mode.txt");
    let agent = matches!(
        mode.as_str(),
        "claude" | "claude-visual" | "workbuddy" | "workbuddy-visual"
    );
    let voice = matches!(mode.as_str(), "audio" | "combined");
    let previous = s.read("state.txt");
    if s.path("STOP").exists()
        && ((agent && !s.path("AUTO_AGENT").exists())
            || (voice && follow && !s.path("AUTO_AUDIO").exists()))
        && matches!(
            previous.as_str(),
            "done" | "audio_failed" | "audio_waiting" | "agent_waiting"
        )
    {
        return Ok(if previous == "done" { 0 } else { 1 });
    }
    s.write("state.txt", "asr")?;
    let live = if follow && live_flag && voice && regular(&s.path("live-mode.txt")) {
        let c = s.clone();
        Some(thread::spawn(move || online::live(&c)))
    } else {
        None
    };
    let available = has_engine(&s.root);
    let transcription = if available {
        asr::run(s, follow)
    } else {
        s.write("asr.txt", "正在录音 · 未安装语音转写组件")?;
        Ok(())
    };
    if follow {
        wait_for_stop(s)?
    }
    if let Some(worker) = live {
        let _ = worker.join();
    }
    let ended = regular(&s.path("STOP"));
    let grant = if agent {
        online::consume_agent(s)
    } else {
        String::new()
    };
    s.write("state.txt", "media")?;
    let _ = media::assemble(s);
    if voice && follow && mode == s.read("summary-mode.txt") {
        let asr_ok = available && transcription.is_ok() && regular(&s.path("transcript.md"));
        let result = online::finish_audio(s, asr_ok);
        if asr_ok && result.is_err() {
            let _ = local::finish(s, &[]);
        }
        let _ = report::index(s);
        if result.is_ok() && auto_open && s.read("state.txt") == "done" {
            open(s)
        }
        if result.is_err() && matches!(s.read("state.txt").as_str(), "media" | "minutes" | "html") {
            s.write("state.txt", "audio_waiting")?;
            s.write("minutes.txt", "录音已保留，请手动重新整理。")?;
        }
        return Ok(if result.is_ok() { 0 } else { 1 });
    }
    if !available {
        return no_asr(s);
    }
    let wait = |why: &str| -> Result<u8> {
        s.write("minutes.txt", &format!("{why} 已保存录音，请手动重试。"))?;
        s.write("state.txt", "agent_waiting")?;
        Ok(1)
    };
    if agent
        && (!ended
            || grant != mode
            || (follow && s.path("warning.txt").exists())
            || s.read("summary-mode.txt") != mode)
    {
        return wait("未确认本次整理方式，未发送会议内容。");
    }
    if transcription.is_err() || !regular(&s.path("transcript.md")) {
        if agent {
            return wait("本机转写未完成，未发送会议内容。");
        }
        s.write("state.txt", "asr_failed")?;
        return Ok(1);
    }
    // A one-shot assistant request belongs to this recording. It must not
    // wait behind a different meeting's local model or fall back to it.
    if agent {
        s.write("state.txt", "minutes")?;
        s.write("minutes.txt", "正在调用所选助手整理")?;
        if remote(s, &mode, follow).is_err() {
            return wait("助手整理未完成，请检查整理范围、登录状态、返回结果及引用。");
        }
        let _ = report::index(s);
        if auto_open {
            open(s);
        }
        return Ok(0);
    }
    s.write("state.txt", "queue")?;
    let start = Instant::now();
    let _gate = loop {
        match lock(&s.root.join("models/summarizer.lock")) {
            Ok(g) => break g,
            Err(_) if start.elapsed() < Duration::from_secs(7200) => {
                thread::sleep(Duration::from_secs(1))
            }
            _ => bail!("等待上一个会议整理超时"),
        }
    };
    s.write("state.txt", "minutes")?;
    let mut online_ok = false;
    let mut fallback = "";
    if ended && mode == s.read("summary-mode.txt") && matches!(mode.as_str(), "visual" | "codex") {
        match remote(s, &mode, false) {
            Ok(()) => online_ok = true,
            Err(_) => fallback = "Codex 在线整理未完成，已尝试本机整理。",
        }
    }
    let code = if online_ok {
        0
    } else {
        s.write("summary-warning.txt", fallback)?;
        s.write("visual-count.txt", "0")?;
        s.write("visual-warning.txt", "")?;
        offline(s)?
    };
    let _ = report::index(s);
    if auto_open && code == 0 {
        open(s)
    }
    Ok(code)
}
