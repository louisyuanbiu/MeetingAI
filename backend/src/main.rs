mod asr;
mod local;
mod media;
mod online;
mod organize;
mod pipeline;
mod report;
mod session;
use anyhow::{bail, Context, Result};
pub use session::Session;
use std::{env, path::PathBuf, process::ExitCode};

fn run() -> Result<u8> {
    let exe = env::current_exe()?;
    let root = exe
        .parent()
        .and_then(|p| p.parent())
        .context("找不到程序目录")?
        .to_owned();
    env::set_current_dir(&root)?;
    let args: Vec<_> = env::args().skip(1).collect();
    let command = args.first().map(String::as_str).unwrap_or("");
    match command {
        "--version" => println!("MeetingAI {}", env!("CARGO_PKG_VERSION")),
        "--whisper-worker" => asr::whisper_worker()?,
        "learning" => local::lexicon(&root, &args[1..])?,
        "organize" => match &args[1..] {
            [] => organize::run(&root, false)?,
            [one] if one == "--apply" => organize::run(&root, true)?,
            _ => bail!("只接受 organize 或 organize --apply"),
        },
        "index" if args.len() == 1 => {
            let dir = root.join("录音记录");
            std::fs::create_dir_all(&dir)?;
            report::index(&Session {
                root: root.clone(),
                dir: dir.clone(),
                public: dir,
            })?;
        }
        "setup" => online::setup(&root, args.get(1).context("缺少助手名称")?)?,
        "pipeline" | "relisten" | "media" | "index" | "transcribe" | "report" | "minutes" => {
            let folder = PathBuf::from(args.get(1).context("缺少会议目录")?);
            let s = Session::open(&root, &folder)?;
            let _guard = match session::lock(&s.dir.join("worker.lock")) {
                Ok(f) => f,
                Err(_) => return Ok(3),
            };
            let flag = |f: &str| args[2..].iter().any(|a| a == f);
            match command {
                "pipeline" => {
                    match pipeline::run(&s, flag("--follow"), flag("--live"), flag("--open-final"))
                    {
                        Ok(code) => return Ok(code),
                        Err(e) => {
                            let _ = s.write("state.txt", "failed");
                            return Err(e);
                        }
                    }
                }
                "transcribe" => asr::run(&s, flag("--follow"))?,
                "minutes" => {
                    return Ok(if local::minutes(&s)? == "extract" {
                        2
                    } else {
                        0
                    })
                }
                "relisten" => {
                    let mode = args.get(2).context("缺少整理方式")?;
                    if matches!(mode.as_str(), "--send-audio" | "--send-combined") {
                        let _ = media::assemble(&s);
                    }
                    online::relisten(&s, mode)?;
                    let _ = report::index(&s);
                }
                "media" => media::assemble(&s)?,
                "index" => report::index(&s)?,
                _ => {
                    let doc = serde_json::from_str(&s.read("summary.json")).unwrap_or_default();
                    report::render(&s, &doc, &s.read("summary-source.txt"))?;
                }
            }
        }
        _ => bail!("未知的会议处理命令"),
    }
    Ok(0)
}
fn main() -> ExitCode {
    match run() {
        Ok(code) => ExitCode::from(code),
        Err(e) => {
            eprintln!("{e:#}");
            ExitCode::FAILURE
        }
    }
}
