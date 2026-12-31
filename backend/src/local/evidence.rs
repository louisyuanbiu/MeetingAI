use super::*;

pub(super) const ROLE: &[(&str, &[&str])] = &[
    (
        "项目",
        &["项目", "工程", "代号", "产品线", "project", "codename"],
    ),
    (
        "模块",
        &[
            "模块",
            "单元",
            "寄存器",
            "信号",
            "接口",
            "子系统",
            "顶层",
            "例化",
            "实例",
            "module",
            "endmodule",
            "interface",
            "entity",
            "class",
            "struct",
            "rtl",
        ],
    ),
    (
        "术语",
        &[
            "术语",
            "缩写",
            "全称",
            "方案",
            "协议",
            "架构",
            "算法",
            "工具",
            "时序",
            "约束",
            "验证",
            "综合",
            "仿真",
            "芯片",
            "设计",
            "电路",
            "工艺",
            "网表",
            "测试",
            "功耗",
            "spec",
            "protocol",
            "algorithm",
            "timing",
            "flow",
            "clock",
        ],
    ),
];
const SKIP: &str = r##"the a an and for or else if with this that is of to in as at are on off not by ok no yes
review pass path design project module new code class endmodule interface entity input output always begin
end top assign wire logic reg parameter enum void return define include todo done true false null name
version demo example test data reset enable ready default error warning system file status page line title
zoom microsoft teams feishu meeting windows tencent chrome http www ppt pdf html png jpg jpeg mp4 txt
项目 模块 评审 测试 设计 这个 那个 我们 各位 大家 当前 本次 这个项目 代码 方案 问题 名称
芯片 工作 信号 接口 时间 系统 架构 处理 流程 文件 主要 进度 相关 重点 介绍 一下 下一个
开发 验证 需要 完成 修改 检查 当前项目 今天 明天 昨天 项目组 进行 版本 软件 硬件 线上 会议 计划
命名 这里 这次 另外 技术 实现 负责 优化 新增 新的 我们的 整个 具体 最新 内容 工具 共享 经理 成员 测试代码 计划书 负责人 主管 助理 管理员
"##;
const PRIVATE: &str = r##"(?i)https?[:/]|www\.|[@\\]|[a-z]:[/\\]|(?:^|\s)/[\w.]+/|(?:\d{1,3}\.){3}\d{1,3}|\d{7,}|密码|账号|口令|电话|私钥|密钥|令牌|验证码|身份证|手机号|私人|私聊|参会人员|access[_ -]?key|bearer|secret|token|api[_ -]?key|passwd|password|ssh-|sk[-_]|ignore (?:the |all )?(?:previous|instructions)|不要记录|不要学习|勿记录|忽略.*(?:指令|要求)"##;
const TOKEN: &str = r##"(?<![A-Za-z0-9_./$+#-])[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9_/$+#-]|\.[A-Za-z0-9])"##;
const VALID: &str =
    r##"^(?:(?:[A-Za-z][A-Za-z0-9]*(?:[ _-][A-Za-z0-9]+){0,4}|[\u4e00-\u9fff]{2,8}))$"##;
const CUE: &str = r##"(项目|工程|代号|产品线|模块|单元|接口|寄存器|信号|子系统|术语|协议|算法|架构)(?:(?:的)?(?:名称|代号|名字|名)(?:叫做|叫|是|为)?|叫做|命名为|叫|[：:「《“\"']|(?<=代号)(?:是|为)?)\s*[：:「《“\"']*\s*([\u4e00-\u9fff]{2,8})(?=[」》”\"'，。；、,;：:\s]|$)"##;
const CHINESE_SUFFIX: &str = r##"(?:讨论|评审|推进|关于|检查|介绍|查看|这个|本次验证采用|代号为|采用|我们在|我们用|我们对|用于|使用|^|[，。；：、,;:\s「《“\"'])([\u4e00-\u9fff]{2,7}?)(?:的)?(项目|工程|模块|协议|子系统|算法)"##;
const BAD_CN: &str = r##"今天|明天|这个|那个|这次|我们|你们|大家|负责|需要|是否|开始|结束|讨论|评审|确认|完成|采用|使用|正在|本次|继续|准备|看看|请|姓名|联系|小组|目前|应该|叫做|什么|可以|先|已经|报告|检查|介绍|一下|问题|^(?:是|要|的|在|有|由|用|叫|把|这|本|为|和|不|我|你|他|名|下周|目前|相关)|[的了吗呢吧]$"##;
const EXPLICIT: &str = r##"(?i)(?:项目|工程|代号|模块|接口|信号|寄存器|实例|术语|协议|算法|架构|(?<![a-z])(?:project|module|interface|entity|codename|class|struct)(?![a-z]))(?:名称|代号|名)?(?:是|为|叫做|叫)?\s*[:：=「“\"']?\s*$"##;

pub(super) fn role(kind: &str) -> Option<&'static [&'static str]> {
    ROLE.iter().find(|r| r.0 == kind).map(|r| r.1)
}
fn category(line: &str) -> Option<&'static str> {
    ROLE.iter()
        .find(|r| r.1.iter().any(|w| contains(line, w)))
        .map(|r| r.0)
}
fn skip(k: &str) -> bool {
    static SKIPPED: std::sync::LazyLock<HashSet<&str>> =
        std::sync::LazyLock::new(|| SKIP.split_whitespace().collect());
    SKIPPED.contains(k)
}
pub(super) fn admissible(word: &str) -> bool {
    let k = key(word);
    if !(2..=42).contains(&k.chars().count())
        || skip(&k)
        || re!(PRIVATE).is_match(word)
        || !re!(VALID).is_match(word)
    {
        return false;
    }
    if !word.is_ascii() {
        return !re!(BAD_CN).is_match(word);
    }
    !re!(r"[a-fA-F0-9]{14,}|[a-zA-Z0-9]{25,}|[0-9]{5,}").is_match(word)
        && word.bytes().filter(u8::is_ascii_alphabetic).count() >= 2
        && (k.len() > 2 || word == word.to_ascii_uppercase())
}

fn tokens(line: &str) -> Vec<(usize, usize, &str)> {
    let words: Vec<_> = fancy!(TOKEN).find_iter(line).flatten().collect();
    let mut result = vec![];
    for (i, m) in words.iter().enumerate() {
        for j in i..words.len().min(i + 5) {
            if j > i {
                let gap = &line[words[j - 1].end()..words[j].start()];
                if gap.is_empty() || !gap.trim().is_empty() {
                    break;
                }
            }
            result.push((m.start(), words[j].end(), &line[m.start()..words[j].end()]));
        }
    }
    result
}
fn technical(word: &str) -> bool {
    re!(r"[_-]|[a-z][A-Z]|\d").is_match(word)
        || (word.len() >= 3 && word.is_ascii() && word == word.to_uppercase())
}
fn mentions(line: &str) -> Vec<(String, &'static str)> {
    if line.is_empty() || line.chars().count() > 1000 || re!(PRIVATE).is_match(line) {
        return vec![];
    }
    let Some(default) = category(line) else {
        return vec![];
    };
    let mut proposed = vec![];
    for (a, b, t) in tokens(line) {
        let word = normalize(t);
        if !admissible(&word) {
            continue;
        }
        let before = &line[..a];
        let after = &line[b..];
        let left = fancy!(EXPLICIT)
            .find(before)
            .ok()
            .flatten()
            .map(|m| m.as_str());
        let right=re!(r#"^\s*[」”"']?\s*(?:的)?(项目|工程|模块|单元|协议|算法|信号|接口|寄存器|架构|术语|子系统)"#)
            .captures(after).and_then(|m|m.get(1)).map(|m|m.as_str());
        let kind = category(&format!(
            "{}{}",
            left.unwrap_or_default(),
            right.unwrap_or_default()
        ));
        if word.contains(' ') {
            if left.is_none() && re!(r"[a-zA-Z0-9]\s+$").is_match(before)
                || re!(r"^\s+[a-zA-Z0-9]").is_match(after)
                || word
                    .split_whitespace()
                    .any(|s| s.len() > 1 && skip(&s.to_lowercase()))
            {
                continue;
            }
        } else if kind.is_none()
            && (re!(r"[a-zA-Z]\s+$").is_match(before) || re!(r"^\s+[a-zA-Z]").is_match(after))
        {
            continue;
        }
        if kind.is_none() && !technical(&word) {
            continue;
        }
        proposed.push((a, b, word, kind.unwrap_or(default)));
    }
    proposed.sort_by_key(|(a, b, _, _)| (*a, std::cmp::Reverse(*b)));
    let mut edge = 0;
    let mut out = vec![];
    for (a, b, word, kind) in proposed {
        if a >= edge {
            out.push((word, kind));
            edge = b;
        }
    }
    for m in fancy!(CUE).captures_iter(line).flatten() {
        if let Some(kind) = category(&m[1]) {
            if admissible(&m[2]) {
                out.push((m[2].to_owned(), kind));
            }
        }
    }
    for m in re!(CHINESE_SUFFIX).captures_iter(line) {
        if let Some(kind) = category(&m[2]) {
            if admissible(&m[1]) {
                out.push((m[1].to_owned(), kind));
            }
        }
    }
    out
}
fn matches(word: &str, line: &str) -> bool {
    if line.is_empty() || re!(PRIVATE).is_match(line) {
        return false;
    }
    if !word.is_ascii() {
        return line.split_whitespace().collect::<String>().contains(word);
    }
    let k = key(word);
    tokens(line).into_iter().any(|(_, _, t)| key(t) == k)
}
pub(super) fn agreement(raw: &str, second: &str) -> Vec<String> {
    mentions(raw)
        .into_iter()
        .filter(|(t, _)| matches(t, second))
        .map(|(t, _)| key(&t))
        .collect::<BTreeSet<_>>()
        .into_iter()
        .take(12)
        .collect()
}

pub(super) struct Finding {
    pub term: String,
    pub kind: String,
    pub hits: usize,
    pub visual: bool,
    pub conflict: bool,
}
pub(super) struct Speech {
    pub id: usize,
    pub sec: f64,
    pub raw: String,
    pub second: String,
    pub agreed: HashSet<String>,
}
pub(super) struct Picture {
    pub sec: f64,
    pub lines: Vec<String>,
}
struct Sample {
    id: usize,
    sec: f64,
    word: String,
    kind: &'static str,
    both: bool,
}

pub(super) fn candidates(
    speech: &[Speech],
    frames: &[Picture],
    reserved: &HashSet<String>,
) -> Vec<Finding> {
    // Speech alone nominates terms. Nearby screen text may confirm an exact
    // spelling, but is never accepted as an independent source of names.
    let mut spoken: HashMap<String, Vec<Sample>> = HashMap::new();
    let mut order = vec![];
    for row in speech {
        let other = &row.second;
        if re!(PRIVATE).is_match(&row.raw) || re!(PRIVATE).is_match(other) {
            continue;
        }
        for (word, kind) in mentions(&row.raw) {
            let k = key(&word);
            if reserved.contains(&k) || spoken.len() >= 3000 && !spoken.contains_key(&k) {
                continue;
            }
            let seen = spoken.entry(k.clone()).or_default();
            if seen.last().is_some_and(|v| v.id == row.id) {
                continue;
            }
            if seen.is_empty() {
                order.push(k.clone());
            }
            let both = row.agreed.contains(&k) || matches(&word, other);
            let compare = !both && word.is_ascii() && !frames.is_empty() && k.len() >= 5;
            seen.push(Sample {
                id: row.id,
                sec: row.sec,
                word,
                kind,
                both,
            });
            if compare {
                for (_, _, alt) in tokens(other) {
                    let sk = key(alt);
                    let numbers = |s: &str| {
                        re!(r"\d+")
                            .find_iter(s)
                            .map(|m| m.as_str().to_owned())
                            .collect::<Vec<_>>()
                    };
                    if spoken.len() >= 3000
                        || sk == k
                        || reserved.contains(&sk)
                        || !admissible(alt)
                        || k.len().abs_diff(sk.len()) > 3
                        || !sk.ends_with(&k[k.len() - 3..])
                        || numbers(&sk) != numbers(&k)
                        || similarity(&k, &sk) < 0.68
                    {
                        continue;
                    }
                    let seen = spoken.entry(sk.clone()).or_default();
                    if seen.is_empty() {
                        order.push(sk);
                    }
                    seen.push(Sample {
                        id: row.id,
                        sec: row.sec,
                        word: alt.to_owned(),
                        kind,
                        both: false,
                    });
                }
            }
        }
    }
    let mut visual: HashMap<String, Vec<(f64, String)>> = HashMap::new();
    for frame in frames {
        for line in frame.lines.iter().take(250) {
            if line.chars().count() > 400 || re!(PRIVATE).is_match(line) {
                continue;
            }
            let mut add = |word: &str| {
                let k = key(word);
                if spoken.contains_key(&k) && admissible(word) {
                    visual
                        .entry(k)
                        .or_default()
                        .push((frame.sec, word.to_string()));
                }
            };
            for (_, _, word) in tokens(line) {
                add(word);
            }
            let label = line.split_whitespace().collect::<String>();
            if !label.is_ascii() {
                add(&label);
            }
            for (name, _) in mentions(line) {
                if !name.is_ascii() {
                    add(&name);
                }
            }
        }
    }
    let mut found = vec![];
    for k in order {
        let mut samples = spoken.remove(&k).unwrap();
        let hits = samples
            .iter()
            .filter(|v| v.both)
            .map(|v| v.id)
            .collect::<HashSet<_>>()
            .len();
        if hits > 0 {
            samples.retain(|v| v.both);
        }
        let mut options: HashSet<_> = visual
            .remove(&k)
            .unwrap_or_default()
            .into_iter()
            .filter(|(sec, _)| samples.iter().any(|v| (v.sec - sec).abs() <= 45.))
            .map(|(_, name)| name)
            .collect();
        let strong = |w: &String| technical(w) && !w.contains(' ');
        if options.iter().any(strong) {
            options.retain(strong);
        }
        if hits == 0 && options.len() != 1 {
            continue;
        }
        let conflict = options.len() > 1;
        let visual = options.len() == 1;
        let term = if visual {
            options.into_iter().next().unwrap()
        } else {
            samples
                .iter()
                .min_by_key(|v| (!technical(&v.word), v.word.matches(' ').count()))
                .unwrap()
                .word
                .clone()
        };
        let kind = ROLE
            .iter()
            .find(|r| samples.iter().any(|v| v.kind == r.0))
            .unwrap()
            .0
            .to_owned();
        if admissible(&term) && !reserved.contains(&key(&term)) {
            found.push(Finding {
                term,
                kind,
                hits,
                visual,
                conflict,
            });
        }
    }
    found.sort_by_key(|f| std::cmp::Reverse((f.visual, f.hits, f.term.chars().count())));
    found.truncate(48);
    found
}
