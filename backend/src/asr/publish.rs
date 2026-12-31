//! The original transcript is the evidence. A second reading can suggest
//! edits but never supplies a new quotation to minutes or online services.
use super::{is_echo, label, normalized, stamp, whisper::Checks, ReviewLine, Segment, Track};
use crate::{session, Session};
use anyhow::{ensure, Result};
use chrono::Local;
use regex::Regex;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs,
};

fn app(mode: &str) -> Option<&'static str> {
    match mode {
        "zoom" => Some("Zoom"),
        "teams" => Some("Teams"),
        "feishu" => Some("飞书会议"),
        "tencent" => Some("腾讯会议"),
        _ => None,
    }
}

fn merge<'a>(
    group: &'a Track<'_>,
    mic: Option<&'a Track<'_>>,
    checks: &Checks,
) -> (Vec<&'a Segment>, usize) {
    let mut lines: Vec<_> = group.segments.iter().collect();
    let mut echoes = 0;
    if let Some(local) = mic {
        let mut first = 0;
        let remote = &group.segments;
        for seg in &local.segments {
            while first < remote.len() && remote[first].end <= seg.start {
                first += 1
            }
            if remote[first..]
                .iter()
                .take_while(|other| other.start < seg.end)
                .any(|other| is_echo(seg, other))
            {
                echoes += 1;
            } else {
                lines.push(seg)
            }
        }
    }
    for track in std::iter::once(group).chain(mic) {
        for seg in &track.unheard {
            if checks
                .get(&seg.key())
                .is_some_and(|x| normalized(x).chars().count() >= 2)
            {
                lines.push(seg)
            }
        }
    }
    lines.sort_by_key(|seg| seg.start);
    (lines, echoes)
}

fn introductions(lines: &[&Segment]) -> Vec<String> {
    let intro = Regex::new(concat!(
        r"(?i)^(?P<phrase>(?:(?:大家好|各位好|你好|您好)[ ，,。！!]*|(?:hello|hi)[ ,.!]+)?",
        r"(?:我叫|我的名字(?:叫|是)|my name is +)",
        r"(?P<name>[\u4e00-\u9fff]{2,4}|[A-Za-z][A-Za-z'-]{1,19}(?: [A-Za-z][A-Za-z'-]{1,19})?))",
        r"(?:$|[，,。.!！])"
    ))
    .unwrap();
    let exclude =
        Regex::new(r"(?i)一下|一声|过来|开会|负责|帮忙|进来|参加|他们|大家|我们| and$").unwrap();
    let mut seen = BTreeMap::<usize, HashMap<String, String>>::new();
    for seg in lines {
        if let (Some(id), Some(c)) = (seg.speaker, intro.captures(seg.text.trim())) {
            if exclude.is_match(&c["name"]) {
                continue;
            }
            seen.entry(id)
                .or_default()
                .entry(c["name"].to_lowercase())
                .or_insert_with(|| {
                    format!(
                        "自我介绍（转写待核对）　发言人{id} [{}] “{}”",
                        stamp(seg.start),
                        &c["phrase"]
                    )
                });
        }
    }
    seen.into_values()
        .filter(|values| values.len() == 1)
        .flat_map(HashMap::into_values)
        .collect()
}

fn highlights(texts: &[String]) -> [Vec<usize>; 4] {
    let question = Regex::new(concat!(
        r"(?i)[?？]|待确认|未定|没定|待定|还不确定|暂无定论|是否|能否|怎么办|哪个|有待|待讨论|",
        r"\b(?:unclear|undecided|open question|to be confirmed|tbd)\b"
    ))
    .unwrap();
    let decision = Regex::new(concat!(
        r"(?i)决定|敲定|拍板|就这么定|定下来|达成一致|一致同意|确定(?:了|要|用|为|按|选择)|",
        r"最终(?:按|选|用|采用|确认|方案)|确认采用|同意(?:了|用|按)|结论|已通过|改为|",
        r"\b(?:agreed|decided|approved|decision|settled on|go with)\b"
    ))
    .unwrap();
    let action = Regex::new(concat!(
        r"(?i)负责|跟进|安排|我来|我会|麻烦|请.{1,15}(?:做|把|发|看|确认|检查|联系|处理|提供)|",
        r"需要|记得|计划|下[一]?步|待办|截止|提交|交付|完成|发给|之前|今天|明天|后天|",
        r"(?:本|这|下)(?:个?星期|周|月)|(?:星期|周)[一二三四五六日天]|[0-9]+[月号日点时]|",
        r"\b(?:follow[ -]?up|by (?:the|next|[a-z]+day)|please|tomorrow|deadline|",
        r"action item|responsible|(?:i|we)(?: will|['’]ll)|next (?:week|steps?))\b"
    ))
    .unwrap();
    let term = Regex::new(r"[\u4e00-\u9fff]{2}|[a-z0-9]{3,}").unwrap();
    let mut groups: [Vec<usize>; 4] = Default::default();
    let mut rest = vec![];
    let mut counts = HashMap::<String, usize>::new();
    for (i, t) in texts.iter().enumerate() {
        if question.is_match(t) {
            groups[2].push(i)
        } else if decision.is_match(t) {
            groups[0].push(i)
        } else if action.is_match(t) {
            groups[1].push(i)
        } else {
            let len = normalized(t).chars().count();
            if len < 6 {
                continue;
            }
            let terms: HashSet<_> = term
                .find_iter(&t.to_lowercase())
                .map(|m| m.as_str().to_owned())
                .collect();
            for t in &terms {
                *counts.entry(t.clone()).or_default() += 1
            }
            rest.push((i, len.min(40), terms));
        }
    }
    // Select representative quotations from across the entire meeting,
    // resolving ties in favor of the earliest statement within each window.
    let n = rest.len().min(10);
    for i in 0..n {
        let range = i * rest.len() / n..(i + 1) * rest.len() / n;
        let best = rest[range]
            .iter()
            .rev()
            .max_by_key(|(_, base, terms)| {
                *base + terms.iter().map(|t| counts[t].min(5)).sum::<usize>()
            })
            .unwrap();
        groups[3].push(best.0);
    }
    if groups.iter().all(Vec::is_empty) {
        groups[3].extend(0..texts.len().min(3))
    }
    groups
}

fn header(
    s: &Session,
    group: &Track<'_>,
    mic: Option<&Track<'_>>,
    lines: &[&Segment],
    echoes: usize,
    speakers: usize,
    mut notes: Vec<String>,
) -> Vec<String> {
    let mode = s.read("audio-mode.txt");
    let mic_mode = s.read("mic-mode.txt");
    let room = mic.is_none();
    let app_name = app(&mode);
    let sync = mic_mode.strip_suffix("-sync").and_then(app);
    let message = s
        .read("mic-warning.txt")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if !message.is_empty() {
        notes.push(message)
    }
    let count = lines.iter().filter(|x| x.source == group.source).count();
    let unassigned = lines
        .iter()
        .filter(|x| x.source == group.source && x.speaker.is_none())
        .count();
    let name = label(group.source);
    if !group.warning.is_empty() && count > 0 {
        notes.push(group.warning.clone())
    } else if unassigned > 0 && group.speaker_enabled {
        notes.push(format!(
            "{unassigned} 段{name}过短或难以辨别，保留“{name}”标签。"
        ))
    }
    if group.duration == 0 {
        notes.push("没有已保存的完整录音。请检查录音设备和保存目录。".into())
    } else if room {
        if lines.is_empty() {
            notes.push("未识别出现场发言。请检查麦克风、音量和与会者到麦克风的距离。".into())
        }
    } else if lines.is_empty() {
        let check = app_name
            .map(|name| format!("{name} 的音频连接"))
            .unwrap_or_else(|| "播放设备".into());
        let end = if let Some(app) = sync {
            format!("，并核对 {app} 静音状态。")
        } else if mic_mode == "manual" {
            "和录音工具的麦克风开关。".into()
        } else {
            "、麦克风和音量，必要时试听原始录音。".into()
        };
        notes.push(format!("两路均未识别出发言。请检查{check}{end}"));
    } else if let Some(mic) = mic {
        for (track, title) in [(group, "会议声"), (mic, "麦克风")] {
            if !track.segments.is_empty() {
                continue;
            }
            if track.source == "mic" && sync.is_some() {
                notes.push(
                    "本场没有麦克风发言。静音或无法确认麦克风状态时，这条音轨会保持无声。".into(),
                );
            } else if track.source == "mic" && mic_mode == "manual" {
                notes.push(
                    "本场没有麦克风发言。录音工具未开启麦克风时，这条音轨会保持无声。".into(),
                );
            } else {
                let reason = if track.peak < 0.001 {
                    "几乎没有音频信号"
                } else {
                    "未识别出发言"
                };
                let check = app_name
                    .filter(|_| track.source == "out")
                    .map(|app| format!("请检查 {app} 是否已连接会议音频。"))
                    .unwrap_or_else(|| "请核对该路设备和音量。".into());
                notes.push(format!("{title}{reason}，{check}"));
            }
        }
    }
    if echoes > 0 {
        notes.push(format!(
            "已略去 {echoes} 段与会议声高度相似的同步麦克风转写，可能是回声。"
        ))
    }
    let folder = s.public.file_name().unwrap_or_default().to_string_lossy();
    let when = Regex::new(r"^(\d{4}-\d\d-\d\d)_(\d\d)-(\d\d)-(\d\d)(?:_\d+)?$")
        .unwrap()
        .replace(&folder, "$1 $2:$3:$4");
    let mut text = format!(
        "{when}　·　{}　·　{} {count} 段",
        stamp(group.duration),
        if room { "现场讨论" } else { "会议声" }
    );
    if speakers > 0 {
        text.push_str(&format!("（约 {speakers} 位发言人）"))
    }
    if !room {
        text.push_str(&format!("　·　我 {} 段", lines.len() - count))
    }
    let mut info = vec![text, String::new()];
    if room {
        info.push(
            "> 现场讨论仅采集麦克风。所有参与者共用同一音轨，无法从编号判断谁是录音者。".into(),
        );
        if s.video_allowed() {
            let screen = match s.read("room-video.txt").as_str() {
                "window" => "指定应用窗口".into(),
                "desktop" => "整个桌面".into(),
                mode => app(mode)
                    .map(|app| format!("{app} 窗口"))
                    .unwrap_or_else(|| "所选显示器".into()),
            };
            info.push(format!("> 录屏范围为{screen}。会议软件内静音时仍录现场声音，不能根据画面上的姓名或静音状态判断谁在发言。"))
        }
    } else {
        info.push(if let Some(app) = app_name {
            format!("> 会议声仅采集所选 {app} 进程及其子进程的输出，可能包含 {app} 自身的提示音。")
        } else {
            "> 会议声来自所选播放设备，也可能含其他应用声音。".into()
        });
        info.push(if let Some(app)=sync{
            format!("> “我”表示本机麦克风。仅在确认 {app} 已取消静音时保留麦克风声音，此时也可能收进扬声器播放的声音。静音或状态不明时，麦克风音轨保持无声。")
        }else if mic_mode=="manual"{
            "> “我”表示本机麦克风。仅在录音工具中手动开启时保留声音，不自动跟随会议静音，也可能收进扬声器播放的声音。".into()
        }else if let Some(app)=app_name{
            format!("> “我”表示本机麦克风。即使在 {app} 中静音，麦克风仍会录音，也可能收进扬声器播放的声音。")
        }else{"> “我”表示本机麦克风。".into()});
    }
    if speakers > 0 {
        info.push(
            "> 发言人编号按本场首次识别的顺序分配。相似声音、插话或多人同时说话时可能分错。".into(),
        );
        notes.splice(0..0, introductions(lines));
    }
    info.extend(notes.into_iter().map(|x| format!("> {x}")));
    info
}

fn backup(s: &Session) -> Result<()> {
    let history = s.dir.join("校对历史");
    let name = Local::now().format("%Y%m%d-%H%M%S-%f").to_string();
    let folder = history.join(name);
    for file in ["transcript.raw.md", "asr-review.json"] {
        let old = s.dir.join(file);
        if session::regular(&old) {
            if !history.try_exists()? {
                fs::create_dir(&history)?;
            }
            let meta = fs::symlink_metadata(&history)?;
            use std::os::windows::fs::MetadataExt;
            ensure!(
                meta.is_dir() && meta.file_attributes() & 0x400 == 0,
                "校对历史目录无效"
            );
            if !folder.try_exists()? {
                fs::create_dir(&folder)?;
            }
            session::store(&folder.join(file), &fs::read(old)?)?;
        }
    }
    Ok(())
}

pub(super) fn write(
    s: &Session,
    group: &Track<'_>,
    mic: Option<&Track<'_>>,
    warnings: Vec<String>,
    checks: &Checks,
) -> Result<()> {
    let (lines, echoes) = merge(group, mic, checks);
    let speakers = lines
        .iter()
        .filter_map(|x| x.speaker)
        .collect::<HashSet<_>>()
        .len();
    let incomplete = !warnings.is_empty();
    let header = header(s, group, mic, &lines, echoes, speakers, warnings).join("\n");
    let readings: Vec<_> = lines
        .iter()
        .map(|seg| ReviewLine {
            time: stamp(seg.start),
            raw: seg.text.clone(),
            missing: seg.missing,
            second: checks.get(&seg.key()).cloned(),
        })
        .collect();
    let mut transcript = format!("# 会议逐字稿\n\n{header}\n\n");
    let mut raw = transcript.clone();
    for seg in &lines {
        raw.push_str(&seg.line(&seg.text));
        raw.push('\n');
    }
    let (review,texts)=crate::local::review(s,&readings).ok().filter(|(_,texts)|texts.len()==lines.len())
        .unwrap_or_else(||(
            serde_json::json!({"version":1,"model":"","status":"unavailable","checked":0,"total":lines.len(),"items":[]}),
            lines.iter().map(|seg|seg.text.clone()).collect()
        ));
    backup(s)?;
    s.write("transcript.raw.md", &raw)?;
    s.write(
        "asr-review.json",
        &(serde_json::to_string_pretty(&review)? + "\n"),
    )?;
    for (seg, text) in lines.iter().zip(&texts) {
        transcript.push_str(&seg.line(text));
        transcript.push('\n');
    }
    let link = if s.dir == s.public {
        "transcript.md"
    } else {
        "../逐字稿.md"
    };
    let mut draft=format!("# 会议纪要草稿\n\n{header}\n\n以下按关键词归类摘录，可能包含提议和未确认的内容。请对照[逐字稿]({link})或录音核实人名、数字和承诺。\n\n");
    if !lines.is_empty() {
        for (title, items) in ["决策线索", "分工和期限", "待确认事项", "讨论摘录"]
            .into_iter()
            .zip(highlights(&texts))
        {
            if items.is_empty() && title == "讨论摘录" {
                continue;
            }
            draft.push_str(&format!("## {title}\n\n"));
            if items.is_empty() {
                draft.push_str("未提取到明确线索。\n")
            }
            for i in items {
                draft.push_str(&lines[i].line(&texts[i]));
                draft.push('\n');
            }
            draft.push('\n');
        }
    }
    s.write("transcript.md", &transcript)?;
    s.write("draft.md", &draft)?;
    let mut detail = if lines.is_empty() {
        "未识别出发言，请检查设备".into()
    } else {
        format!("{} 段", lines.len())
    };
    if speakers > 0 {
        detail.push_str(&format!(
            " · 约 {speakers} 位{}发言人",
            if mic.is_none() { "现场" } else { "远端" }
        ));
    }
    if !lines.is_empty() {
        if group.segments.is_empty() && mic.is_some() {
            detail.push_str(" · 无会议声发言")
        } else if mic.is_some_and(|m| m.segments.is_empty()) {
            detail.push_str(" · 无麦克风发言")
        }
        detail.push_str(&format!(
            " · 双模型复核 {}/{} 段",
            review["checked"].as_u64().unwrap_or(0),
            lines.len()
        ));
    }
    if incomplete {
        detail.push_str(" · 录音可能不完整")
    }
    s.write(
        "asr.txt",
        &format!("转写完成 · {} · {detail}", stamp(group.duration)),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names_require_a_unique_explicit_introduction() {
        let say = |id, text: &str| Segment {
            start: 32000,
            end: 64000,
            source: "out",
            text: text.into(),
            energy: vec![],
            speaker: Some(id),
            missing: false,
        };
        let lines = [
            say(1, "大家好，我叫周明。"),
            say(2, "周明负责本次测试。"),
            say(3, "我叫小林。"),
            say(3, "我叫张凯。"),
            say(4, "Hi, my name is Alex."),
            say(5, "我叫大家参加会议。"),
        ];
        let refs = introductions(&lines.iter().collect::<Vec<_>>());
        assert_eq!(refs.len(), 2);
        assert!(refs[0].contains("发言人1 [00:00:02] “大家好，我叫周明”"));
        assert!(refs[1].contains("发言人4"));
    }
    #[test]
    fn draft_classification() {
        let groups = highlights(
            &[
                "决定明天执行",
                "周一交付",
                "是否已完成？",
                "Reference discussion",
            ]
            .map(str::to_string),
        );
        assert_eq!(groups, [vec![0], vec![1], vec![2], vec![3]]);
    }
}
