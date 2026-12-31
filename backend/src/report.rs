use crate::{
    session::{read, regular, store},
    Session,
};
use anyhow::Result;
use base64::{engine::general_purpose::STANDARD as B64, Engine};
use regex::Regex;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write as _,
    fs,
    io::Read,
    path::Path,
    time::Duration,
};

type Turn = (String, String, String);
const ALERTS: [&str; 7] = [
    "warning.txt",
    "audio-warning.txt",
    "mic-warning.txt",
    "screen-warning.txt",
    "media-warning.txt",
    "summary-warning.txt",
    "visual-warning.txt",
];
fn h(t: &str) -> String {
    t.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
fn field(t: &Value, key: &str) -> String {
    h(t[key].as_str().unwrap_or(""))
}
fn array<'a>(t: &'a Value, key: &str) -> &'a [Value] {
    t[key].as_array().map_or(&[], Vec::as_slice)
}
fn seconds(c: &str) -> u64 {
    c.split(':').fold(0u64, |a, b| {
        a.saturating_mul(60)
            .saturating_add(b.parse().unwrap_or_default())
    })
}
fn clock(sec: u64) -> String {
    format!("{:02}:{:02}:{:02}", sec / 3600, sec / 60 % 60, sec % 60)
}
fn unmark(t: &str) -> String {
    let mut out = String::new();
    let mut chars = t.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '\\' && chars.peek().is_some_and(|c| "\\*[]<>_~\x60".contains(*c)) {
            out.push(chars.next().unwrap())
        } else {
            out.push(c)
        }
    }
    out
}
fn lines(raw: &str) -> Vec<Turn> {
    let pattern=Regex::new(r"^- \[([0-9]{2,4}:[0-5][0-9]:[0-5][0-9])\] (\*\*)?(我|会议声|现场发言|发言人[1-9][0-9]*)(\*\*)?\s+(.+)$").unwrap();
    raw.lines()
        .filter_map(|line| {
            let m = pattern.captures(line)?;
            if m.get(2).is_some() != m.get(4).is_some() {
                return None;
            }
            Some((m[1].into(), m[3].into(), unmark(&m[5])))
        })
        .collect()
}
fn split(rows: &[Turn]) -> Vec<Turn> {
    let mut turns = Vec::new();
    for (time, who, text) in rows {
        for chunk in text.chars().collect::<Vec<_>>().chunks(900) {
            turns.push((time.clone(), who.clone(), chunk.iter().collect()));
        }
    }
    turns
}
pub fn transcript(s: &Session) -> Vec<Turn> {
    split(&lines(&s.read("transcript.md")))
}
fn player(s: &Session) -> String {
    let video = s.video_allowed()
        || (!s.path("video-mode.txt").exists()
            && !s.path("room-video.txt").exists()
            && s.read("audio-mode.txt") != "room");
    let (mut controls, mut players) = (String::new(), String::new());
    let mut count = 0;
    for (tag, file, label) in [
        ("video", "会议录像.mp4", "录像"),
        ("audio", "会议录音.m4a", "录音"),
    ] {
        if (tag == "video" && !video)
            || !regular(&s.path(file))
            || !s.path(file).metadata().is_ok_and(|m| m.len() > 0)
        {
            continue;
        }
        let hidden = if count == 0 { "" } else { " hidden" };
        controls += &format!(
            r#"<button type="button" aria-pressed="{}" data-media="{tag}">{label}</button>"#,
            count == 0
        );
        players += &format!(
            r#"<{tag} controls preload="metadata" playsinline src="{file}" aria-label="会议{label}"{hidden}></{tag}>"#
        );
        count += 1;
    }
    if count == 0 {
        return String::new();
    }
    let switch = if count == 2 {
        format!(
            r#"<div class="switch interactive" role="group" aria-label="切换回放来源">{controls}</div>"#
        )
    } else {
        String::new()
    };
    format!(
        r#"<div class="media"><div class="bar"><h2>会议回放</h2>{switch}</div>{players}<p id="media-msg" role="status" hidden></p></div>"#
    )
}
fn cue(i: usize, t: &Turn, audio: bool) -> String {
    let (time, who, text) = t;
    let description = h(&text.chars().take(130).collect::<String>());
    if audio {
        format!(
            r##"<a class="cue" href="#source" data-audio-time="{}" title="原音片段 · {description}">▶ {}</a>"##,
            seconds(time),
            h(time)
        )
    } else {
        format!(
            r##"<a class="cue" href="#turn-{i}" data-turn="{i}" title="{}　{description}">▶ {}</a>"##,
            h(who),
            h(time)
        )
    }
}
fn sidebar(s: &Session, raw: &[Turn], turns: &[Turn], media: &str, audio: bool) -> String {
    let mut reviews = BTreeMap::<u64, &Value>::new();
    let review: Value = if s
        .path("asr-review.json")
        .metadata()
        .is_ok_and(|m| m.len() < 16777216)
    {
        serde_json::from_str(&s.read("asr-review.json")).unwrap_or_default()
    } else {
        Value::Null
    };
    if review["version"] == 1 {
        let mut seen = BTreeSet::new();
        for item in array(&review, "items") {
            let Some(id) = item["id"].as_u64().filter(|i| *i > 0) else {
                continue;
            };
            if !seen.insert(id) {
                reviews.remove(&id);
                continue;
            }
            if let Some(t) = raw.get((id - 1) as usize) {
                if item["time"] == t.0
                    && item["text"] == t.2
                    && item["uncertain"].is_boolean()
                    && item["raw"].is_string()
                {
                    reviews.insert(id, item);
                }
            }
        }
    }
    let mut out = String::from(r#"<aside id="source" aria-label="回放与逐字稿">"#);
    if audio {
        out += r#"<button id="close-source" type="button" class="interactive" aria-label="关闭原文与回放">×</button>"#;
    }
    out += media;
    if audio {
        out += r#"<div id="audio-excerpt" class="interactive" hidden><b></b><p></p></div>"#
    }
    out += &format!(
        r#"<div class="bar"><h2>逐字稿 <small id="matches" aria-live="polite">{} 段</small></h2><button id="return" type="button" hidden>返回纪要</button></div>"#,
        turns.len()
    );
    if !turns.is_empty() {
        out += r#"<div class="filters interactive"><label><input type="search" id="query" placeholder="搜索逐字稿" aria-label="搜索逐字稿"></label><select id="who" aria-label="发言人"><option value="">全部发言人</option>"#;
        let mut shown = BTreeSet::new();
        for (_, speaker, _) in turns {
            if shown.insert(speaker) {
                out += &format!("<option>{}</option>", h(speaker))
            }
        }
        out += "</select></div>";
        if reviews.values().any(|v| v["uncertain"] == true) {
            out += r#"<div class="review-filter interactive"><label><input id="only-uncertain" type="checkbox">只看存疑</label><span>点击时间回听，展开对照转写</span></div>"#;
        }
    }
    out += r#"<div id="scroll" tabindex="0" aria-label="逐字稿内容"><ol id="turns">"#;
    let mut n = 0;
    for (row, (_, _, text)) in raw.iter().enumerate() {
        let item = reviews.get(&(row as u64 + 1));
        for j in 0..text.chars().count().div_ceil(900) {
            let t = &turns[n];
            n += 1;
            let uncertain = item.is_some_and(|v| v["uncertain"] == true);
            let class = if uncertain {
                " class=\"uncertain\""
            } else {
                ""
            };
            let badge = if uncertain {
                r#"<span class="review-flag">存疑</span>"#
            } else {
                ""
            };
            let color = if t.1 == "我" {
                "mine".into()
            } else if let Some(id) = t.1.strip_prefix("发言人") {
                format!("person{}", id.parse::<usize>().unwrap_or(0) % 4)
            } else {
                "mixed".into()
            };
            let message = if uncertain {
                format!("<mark>{}</mark>", h(&t.2))
            } else {
                h(&t.2)
            };
            out += &format!(
                r#"<li id="turn-{n}" data-sec="{}"{class}><div><b class="{color}">{}</b>{}{badge}</div><p>{message}</p>"#,
                seconds(&t.0),
                h(&t.1),
                cue(n, t, false)
            );
            if let Some(v) = item.filter(|_| j == 0) {
                out += &format!(
                    r#"<details class="review-detail"><summary>对照转写</summary><p>初次听写　{}</p><p>第二次听写　{}</p><p>{}</p></details>"#,
                    field(v, "raw"),
                    field(v, "second"),
                    field(v, "reason")
                );
            }
            out += "</li>";
        }
    }
    out += if turns.is_empty() {
        r#"</ol><div id="empty">本场未识别出发言。</div></div></aside>"#
    } else {
        r#"</ol><div id="empty" hidden>没有匹配的发言。<button id="clear" type="button">清除筛选</button></div></div></aside>"#
    };
    out
}
fn citations(row: &Value, evidence: &[Turn], audio: bool) -> String {
    let mut links = String::new();
    for i in array(row, "refs")
        .iter()
        .filter_map(Value::as_u64)
        .filter(|n| *n > 0)
    {
        if let Some(t) = evidence.get(i as usize - 1) {
            links += &cue(i as usize, t, audio);
        }
    }
    for id in array(row, "frames").iter().filter_map(Value::as_u64) {
        links += &format!(r##"<a class="cue figure-link" href="#frame-{id}">画面 {id}</a>"##);
    }
    format!(r#"<span class="refs">{links}</span>"#)
}
fn local_content(s: &Session, turns: &[Turn]) -> String {
    let mut out = String::new();
    let bullet = Regex::new(r"^- \[([0-9]{2,4}:[0-5][0-9]:[0-5][0-9])\]\s*(.*)$").unwrap();
    let raw = s.read("会议纪要.md");
    let raw = if raw.is_empty() {
        s.read("draft.md")
    } else {
        raw
    };
    let mut group = 0;
    for line in raw.lines().map(str::trim) {
        if line.is_empty()
            || line.starts_with("# ")
            || line.starts_with("> ")
            || line.contains("· 现场讨论")
            || line.contains("· 会议声")
        {
            continue;
        }
        if let Some(title) = line.strip_prefix("## ") {
            if group > 0 {
                out += "</section>"
            }
            group += 1;
            out += &format!(
                r#"<section id="part-{group}" class="fallback"><h2>{}</h2>"#,
                h(title)
            );
        } else if let Some(m) = bullet.captures(line) {
            let text = unmark(&m[2]).replace("**", "");
            let clock = &m[1];
            let mut candidates = turns.iter().enumerate().filter(|(_, t)| t.0 == clock);
            let link = candidates
                .clone()
                .find(|(_, t)| text.starts_with(&t.1))
                .or_else(|| candidates.next())
                .map_or_else(
                    || format!("<time>{clock}</time>"),
                    |(idx, t)| cue(idx + 1, t, false),
                );
            out += &format!(r#"<p class="quote">{link}<span>{}</span></p>"#, h(&text));
        } else {
            out += &format!("<p>{}</p>", h(&unmark(line)));
        }
    }
    if group > 0 {
        out += "</section>"
    }
    out
}

fn chart(fig: &Value, ev: &[Turn]) -> String {
    let items = array(fig, "items");
    let kind = fig["kind"].as_str().unwrap_or("");
    if !matches!(kind, "bars" | "timeline" | "compare" | "flow") {
        return String::new();
    }
    let mut out = format!(
        r#"<figure data-figure="{kind}"><figcaption>{}</figcaption>"#,
        field(fig, "title")
    );
    let number = |v: &Value| {
        v["value"]
            .as_str()
            .unwrap_or("")
            .replace(',', "")
            .parse::<f64>()
            .unwrap_or_default()
    };
    let max = items
        .iter()
        .map(number)
        .filter(|f| f.is_finite())
        .fold(0., f64::max);
    if kind != "bars" {
        out += &format!(r#"<ol class="n{}">"#, items.len())
    }
    for (i, item) in items.iter().enumerate() {
        let label = field(item, "label");
        let value = field(item, "value");
        let hint = field(item, "hint");
        let refs = citations(item, ev, true);
        if kind == "bars" && max > 0. {
            out += &format!(
                r##"<div class="measure"><div><strong>{label}</strong><small>{hint}</small><b>{value} {}</b></div><svg aria-hidden="true" viewBox="0 0 100 5" preserveAspectRatio="none"><rect width="100" height="5" fill="#e9eff6"/><rect width="{:.4}" height="5" fill="currentColor"/></svg>{refs}</div>"##,
                field(fig, "unit"),
                (number(item) * 100. / max).clamp(0., 100.)
            )
        } else {
            let dot = if kind == "flow" {
                format!(r#"<span class="step-num">{:02}</span>"#, i + 1)
            } else {
                String::new()
            };
            out += &format!(
                r#"<li>{dot}<div><strong>{label}</strong><span>{value}</span><small>{hint}</small>{refs}</div></li>"#
            );
        }
    }
    if kind != "bars" {
        out += "</ol>"
    }
    out + "</figure>"
}
fn structured(doc: &Value, ev: &[Turn], audio: bool) -> (String, String) {
    let mut nav = String::new();
    let mut out = String::new();
    for (key, title) in [
        ("decisions", "已定事项"),
        ("topics", "讨论要点"),
        ("actions", "后续行动"),
        ("questions", "待确认事项"),
    ] {
        let rows = array(doc, key);
        if rows.is_empty() {
            continue;
        }
        nav += &format!(r##"<a href="#{key}"><span>{title}</span></a>"##);
        out += &format!(
            r#"<section id="{key}"><h2>{title}<small>{}</small></h2>"#,
            rows.len()
        );
        if key == "actions" {
            out+="<table><thead><tr><th>行动项</th><th>负责人</th><th>期限</th><th>依据</th></tr></thead><tbody>"
        }
        for (i, row) in rows.iter().enumerate() {
            let refs = citations(row, ev, audio);
            match key {
                "topics" => {
                    let n = i + 1;
                    let topic = field(row, "title");
                    if audio {
                        nav += &format!(
                            r##"<a href="#topic-{n}"><span>{n:02}</span><span>{topic}</span></a>"##
                        )
                    }
                    out += &format!(
                        r#"<div id="topic-{n}" class="topic"><h3>{topic}</h3><p>{}</p>{refs}"#,
                        field(row, "summary")
                    );
                    for fig in array(doc, "figures").iter().filter(|v| v["topic"] == n) {
                        out += &chart(fig, ev)
                    }
                    out += "</div>";
                }
                "actions" => {
                    out += &format!(
                        r#"<tr><td data-label="行动项">{}</td><td data-label="负责人">{}</td><td data-label="期限">{}</td><td data-label="依据">{refs}</td></tr>"#,
                        field(row, "task"),
                        field(row, "owner"),
                        field(row, "due")
                    )
                }
                _ => out += &format!("<p>{}{refs}</p>", field(row, "text")),
            }
        }
        if key == "actions" {
            out += "</tbody></table>"
        }
        out += "</section>";
    }
    (nav, out)
}
fn gallery(s: &Session, doc: &Value, ev: &[Turn], audio: bool) -> String {
    if !s.video_allowed() {
        return String::new();
    }
    let mut images = String::new();
    let mut used = BTreeSet::new();
    let Ok(parent) = s.dir.canonicalize() else {
        return images;
    };
    for v in array(doc, "visuals") {
        let (Some(id), Some(sec)) = (v["id"].as_u64(), v["sec"].as_f64()) else {
            continue;
        };
        if !(0.0..36000000.).contains(&sec) || !used.insert(id) {
            continue;
        }
        let file = s.dir.join(format!("frames/frame-{id:04}.jpg"));
        if !regular(&file)
            || !file
                .canonicalize()
                .is_ok_and(|p| p.parent() == Some(parent.join("frames").as_path()))
            || !file.metadata().is_ok_and(|m| m.len() < 16777216)
        {
            continue;
        }
        let Ok(bytes) = fs::read(file) else { continue };
        if !bytes.starts_with(&[255, 216]) || !bytes.ends_with(&[255, 217]) {
            continue;
        }
        let title = field(v, "title");
        images += &format!(
            r##"<figure id="frame-{id}"><figcaption><div class="figure-title"><span>图 {id}</span><h3>{title}</h3><a class="cue" href="#source" data-frame-time="{sec:.3}">▶ {}</a></div></figcaption><button class="shot" type="button" aria-haspopup="dialog"><img alt="{title}" src="data:image/jpeg;base64,"##,
            clock(sec as u64)
        );
        B64.encode_string(bytes, &mut images);
        images += &format!(
            r#"" loading="lazy" decoding="async"><span class="interactive">放大</span></button><p>{}</p><p>{}</p>{}</figure>"#,
            field(v, "caption"),
            field(v, "discussion"),
            citations(v, ev, audio)
        );
    }
    if images.is_empty() {
        return images;
    }
    format!(r#"<section id="visuals"><h2>关键画面</h2>{images}</section>"#)
}
const VIEWER: &str = r#"<dialog id="viewer" aria-labelledby="viewer-label"><div class="viewer-bar"><h2 id="viewer-label">查看画面</h2><div class="zoom-controls"><button type="button" id="less" aria-label="缩小">−</button><output id="ratio" aria-live="polite"></output><button type="button" id="more" aria-label="放大">+</button><button type="button" id="actual">原图</button><button type="button" id="fit">适应窗口</button><button type="button" id="close" autofocus>关闭</button></div></div><div id="canvas" tabindex="0" aria-label="放大后可滑动或用方向键查看细节"></div></dialog>"#;
fn digest(s: &str) -> String {
    format!("sha256-{}", B64.encode(Sha256::digest(s.as_bytes())))
}
fn origin(s: &Session) -> &'static str {
    match s.read("audio-mode.txt").as_str() {
        "room" => "现场讨论",
        "zoom" => "Zoom",
        "teams" => "Teams",
        "tencent" => "腾讯会议",
        "feishu" => "飞书会议",
        "device" => "设备录音",
        _ => "会议录音",
    }
}
fn mode_name(source: &str) -> &'static str {
    match source {
        "audio" => "Codex 原音整理",
        "codex" => "Codex 在线整理",
        "workbuddy" => "WorkBuddy",
        "claude" => "Claude Code",
        "extract" => "逐字摘录",
        "recorded" => "未转写",
        _ => "本机模型整理",
    }
}
pub fn render(s: &Session, doc: &Value, source: &str) -> Result<()> {
    render_to(s, doc, source, &s.path("会议纪要.html"))
}
pub fn render_to(s: &Session, doc: &Value, source: &str, path: &Path) -> Result<()> {
    let stage = if path == s.path("会议纪要.html") {
        &s.dir
    } else {
        path.parent().unwrap()
    };
    let media = player(s);
    let recorded = source == "recorded";
    let audio = source == "audio";
    let text = s.read("transcript.md");
    let raw = lines(&text);
    let turns = split(&raw);
    let ev = if audio {
        array(doc, "audio_evidence")
            .iter()
            .map(|item| {
                let val = |k: &str| item[k].as_str().unwrap_or("").to_owned();
                (val("clock"), val("speaker"), val("text"))
            })
            .collect()
    } else {
        turns.clone()
    };
    let title = h(doc["title"].as_str().unwrap_or(match source {
        "extract" => "会议发言摘录",
        "recorded" => "会议回放",
        _ => "会议纪要",
    }));
    let overview = field(doc, "overview");
    let name = s.public.file_name().unwrap().to_string_lossy();
    let stamp = name.get(..19).unwrap_or(&name).replace('_', " ");
    let meta = format!(
        r#"<div class="meta"><span>{}</span><span>{}</span><span>{}</span><span class="mode">{}</span></div>"#,
        h(&stamp),
        h(&s.read("duration.txt")),
        origin(s),
        mode_name(source)
    );
    let mut warnings = String::new();
    for key in ALERTS {
        if (recorded || source == "audio") && key == "summary-warning.txt" {
            continue;
        }
        if recorded && key == "visual-warning.txt" {
            continue;
        }
        let warning = if matches!(key, "summary-warning.txt" | "visual-warning.txt") {
            read(&stage.join(key))
        } else {
            s.read(key)
        };
        if !warning.is_empty() {
            warnings += &format!("<p>{}</p>", h(&warning))
        }
    }
    if !warnings.is_empty() {
        warnings = format!(r#"<div class="notice">{warnings}</div>"#)
    }
    let mut style = String::from(include_str!("../assets/report-css.css"));
    let mut script = String::new();
    let brand = r#"<div class="brand"><div class="logo" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>会议录音笔</div>"#;
    let body = if recorded {
        style += "\nmain.wrap{display:block;max-width:860px}#source video{max-height:58vh}";
        script += "'use strict';document.documentElement.classList.add('js');\n";
        script += include_str!("../assets/report-player_script.js");
        format!(
            r#"<header><div class="wrap">{brand}</div></header><main class="wrap"><article id="source">{meta}<h1>{title}</h1>{warnings}{media}<p class="overview">需要逐字稿时，请运行“模型下载管理器.exe”安装语音转写和语音引擎，再从“全部记录”选择本场，点击“重新整理”。</p><p class="note">请保留本场原始录音。</p></article></main>"#
        )
    } else {
        style += include_str!("../assets/report-review_css.css");
        script += include_str!("../assets/report-script.js");
        let (mut links, mut cards) = if doc.is_object() {
            structured(doc, &ev, audio)
        } else {
            (String::new(), local_content(s, &turns))
        };
        let images = gallery(s, doc, &ev, audio);
        let viewer = if images.is_empty() {
            ""
        } else {
            script += include_str!("../assets/report-viewer_js.js");
            style += include_str!("../assets/report-gallery_css.css");
            links += r##"<a href="#visuals"><span>关键画面</span></a>"##;
            cards += &images;
            VIEWER
        };
        let (drawer, left, right, shade) = if audio {
            style += include_str!("../assets/audio_style-css.css");
            script += include_str!("../assets/audio_style-script.js");
            (
                r#"<button id="open-source" type="button" aria-expanded="false" aria-controls="source">原文与回放</button>"#,
                format!(
                    r##"<nav class="outline"><details open><summary>本场目录</summary><div><a href="#brief"><span>会议概览</span></a>{links}</div></details></nav>"##
                ),
                String::new(),
                r#"<button class="shade interactive" type="button" aria-label="收起回放" tabindex="-1"></button>"#,
            )
        } else {
            (
                "",
                String::new(),
                format!(
                    r##"<nav>{links}<a class="jump-source" href="#source">回放与逐字稿</a></nav>"##
                ),
                "",
            )
        };
        let sources = sidebar(s, &raw, &turns, &media, audio);
        let mut notes = String::new();
        let model = read(&stage.join("summary-model.txt"));
        if !model.is_empty() && doc.is_object() {
            notes += &format!("<p>整理模型　{}</p>", h(&model));
        }
        let learning: Value = serde_json::from_str(&s.read("learning.json")).unwrap_or_default();
        if learning["status"] == "ok" {
            notes += &format!(
                "<p>本场词库学习　已启用 {}　待确认 {}　复核 {}</p>",
                learning["activated"].as_u64().unwrap_or(0),
                learning["pending"].as_u64().unwrap_or(0),
                learning["review"].as_u64().unwrap_or(0)
            );
        }
        let check: Value = serde_json::from_str(&s.read("asr-review.json")).unwrap_or_default();
        if check["checked"].as_u64().unwrap_or(0) > 0 {
            notes += &format!(
                "<p>本机校对模型　{}　已复核 {} / {} 段</p>",
                field(&check, "model"),
                check["checked"],
                check["total"]
            );
        }
        let extra: String = text
            .lines()
            .filter_map(|line| line.strip_prefix("> "))
            .map(|line| format!("<p>{}</p>", h(line)))
            .collect();
        if !extra.is_empty() {
            notes += &format!("<details><summary>转写说明</summary>{extra}</details>");
        }
        format!(
            r#"<header><div class="wrap">{brand}<div class="tools interactive"><label><input type="checkbox" id="all-text">打印含逐字稿</label>{drawer}<button id="print" class="print" type="button">打印 / PDF</button></div></div></header><main class="wrap">{left}<article><div id="brief">{meta}<h1>{title}</h1><p class="overview">{overview}</p>{warnings}</div>{right}{cards}<div class="note">人名、数字、分工和期限请对照原始记录核实。{notes}</div></article>{shade}{sources}</main>{viewer}"#
        )
    };
    if !media.is_empty() {
        script.push('\n');
        script += include_str!("../../src/playback_seek.js");
    }
    let style = style.replace("\r\n", "\n");
    let script = script.replace("\r\n", "\n");
    let policy=format!("default-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'; script-src '{}'; style-src '{}'; media-src 'self' file:; img-src data:; connect-src 'none'",digest(&script),digest(&style));
    let page = format!(
        r#"<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · 会议录音笔</title><style>{style}</style></head><body>{body}<script>{script}</script></body></html>"#
    );
    for i in 0..12 {
        match store(path, page.as_bytes()) {
            Ok(()) => break,
            Err(e) if i == 11 => return Err(e),
            _ => std::thread::sleep(Duration::from_millis(50)),
        }
    }
    Ok(())
}

pub fn index(s: &Session) -> Result<()> {
    use chrono::{Datelike, NaiveDateTime};
    let library = s.root.join("录音记录");
    let mut guard = None;
    for _ in 0..100 {
        if let Ok(file) = crate::session::lock(&library.join(".index.lock")) {
            guard = Some(file);
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    anyhow::ensure!(guard.is_some(), "录音库正忙");
    let mut sessions = fs::read_dir(&library)?
        .filter_map(Result::ok)
        .map(|e| e.path())
        .collect::<Vec<_>>();
    sessions.sort();
    let mut groups = BTreeMap::new();
    let mut months = BTreeSet::new();
    let mut sources = BTreeSet::new();
    let mut count = 0;
    for path in sessions.into_iter().rev() {
        let Ok(entry) = Session::open(&s.root, &path) else {
            continue;
        };
        let name = entry.public.file_name().unwrap().to_string_lossy();
        let Some(prefix) = name.get(..19) else {
            continue;
        };
        let Ok(date) = NaiveDateTime::parse_from_str(prefix, "%Y-%m-%d_%H-%M-%S") else {
            continue;
        };
        let page = entry.path("会议纪要.html");
        if !regular(&page)
            || ((entry.path("session.txt").exists() || entry.dir != entry.public)
                && !regular(&entry.path("STOP")))
        {
            continue;
        }
        let source = entry.read("summary-source.txt");
        let kind = match source.as_str() {
            "recorded" => "会议回放",
            "extract" => "发言摘录",
            _ => "会议纪要",
        };
        let doc: Value = if !matches!(source.as_str(), "recorded" | "extract")
            && entry
                .path("summary.json")
                .metadata()
                .is_ok_and(|m| m.len() <= 16777216)
        {
            serde_json::from_str(&entry.read("summary.json")).unwrap_or_default()
        } else {
            Value::Null
        };
        let mut title = field(&doc, "title");
        if title.is_empty() {
            let mut bytes = Vec::new();
            if let Ok(f) = fs::File::open(&page) {
                let _ = f.take(8192).read_to_end(&mut bytes);
            }
            let head = String::from_utf8_lossy(&bytes);
            title = head
                .split_once("<title>")
                .and_then(|(_, v)| v.split_once("</title>"))
                .map(|(t, _)| h(t.trim_end_matches(" · 会议录音笔")).replace("&amp;", "&"))
                .unwrap_or_else(|| kind.into());
        }
        let month = date.format("%Y-%m").to_string();
        months.insert(month.clone());
        let label = origin(&entry);
        sources.insert(label);
        let duration = entry.read("duration.txt");
        let secs = seconds(&duration);
        let intro = field(&doc, "overview");
        let intro = if intro.is_empty() {
            String::new()
        } else {
            format!(
                r#"<p class="intro" id="p-{name}">{intro}</p><button class="expand" aria-expanded="false" aria-controls="p-{name}" hidden>展开摘要</button>"#
            )
        };
        let mut facts = String::new();
        for (key, text) in [
            ("decisions", "决定"),
            ("actions", "行动"),
            ("topics", "议题"),
            ("questions", "待确认"),
        ] {
            let n = array(&doc, key).len();
            if n > 0 {
                facts += &format!("<span>{text} <b>{n}</b></span>");
            }
        }
        if regular(&entry.path("会议录像.mp4")) && entry.video_allowed() {
            facts += "<span>录屏</span>"
        }
        if regular(&entry.path("会议录音.m4a")) {
            facts += "<span>录音</span>"
        }
        if !source.is_empty() {
            facts += &format!("<span>{}</span>", mode_name(&source));
        }
        let day = date.date();
        let row = format!(
            r#"<article data-source="{label}" data-month="{month}" data-date="{day}" data-seconds="{secs}"><div class="stamp"><time datetime="{}">{}</time><span class="duration">{}</span></div><div class="main"><h3><a href="./{name}/会议纪要.html">{title}<span class="go">查看{kind}</span></a><span class="origin">{label}</span></h3>{intro}<div class="facts">{facts}</div></div></article>"#,
            date.format("%FT%T"),
            date.format("%H:%M"),
            h(&duration)
        );
        groups.entry(day).or_insert_with(Vec::new).push(row);
        count += 1;
    }
    let mut days = String::new();
    for (date, rows) in groups.iter().rev() {
        let wk = ["一", "二", "三", "四", "五", "六", "日"]
            [date.weekday().num_days_from_monday() as usize];
        write!(
            days,
            r#"<section class="day"><h2><time datetime="{date}">{}</time><span>周{wk}</span><i></i><small>{} 场</small></h2><div class="meetings">{}</div></section>"#,
            date.format("%Y 年 %m 月 %d 日"),
            rows.len(),
            rows.join("")
        )?;
    }
    let dates = groups.len().to_string();
    let months: String = months
        .iter()
        .rev()
        .map(|m| format!(r#"<option value="{m}">{m}</option>"#))
        .collect();
    let sources: String = sources
        .iter()
        .map(|v| format!("<option>{v}</option>"))
        .collect();
    let template = include_str!("../../src/library_index.html");
    let body = template
        .replace("@@count@@", &count.to_string())
        .replace("@@dates@@", &dates)
        .replace(
            "@@updated@@",
            &chrono::Local::now().format("%Y-%m-%d %H:%M").to_string(),
        )
        .replace("@@months@@", &months)
        .replace("@@sources@@", &sources)
        .replace("@@days@@", &days);
    const SIGNATURE: &str = "<!doctype html>\n<!-- MeetingAI:library-index:v1 -->";
    let target = library.join("会议纪要总览.html");
    if target.exists() {
        let mut header = [0; 128];
        let len = fs::File::open(&target)?.read(&mut header)?;
        anyhow::ensure!(
            String::from_utf8_lossy(&header[..len])
                .replace("\r\n", "\n")
                .starts_with(SIGNATURE),
            "保留用户自建总览"
        );
    }
    store(&target, format!("{SIGNATURE}\n{body}").as_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn turns_keep_same_second_and_split_correctly() {
        let parsed = lines(&format!(
            "- [00:00:01] **我**　{}\n- [00:00:01] 会议声　防止 <script>",
            "文".repeat(901)
        ));
        let chunks = split(&parsed);
        assert_eq!(chunks.len(), 3);
        assert!(cue(3, &chunks[2], false).contains("&lt;script&gt;"));
    }
}
