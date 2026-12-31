use super::*;

const WORDS: &str =
    r##"(?<![A-Za-z0-9_./\\$@+#-])[A-Za-z]+(?![A-Za-z0-9_/\\$@+#-]|\.[A-Za-z0-9])"##;
const IDENT: &str = r##"[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|[A-Za-z]+\d+[A-Za-z0-9]*"##;
const NUMBER: &str = r##"[+-]?\d+(?:\.\d+)*"##;
const UNIT: &str = r##"(?<=\d)(?:毫秒|微秒|纳秒|皮秒|飞秒|秒|分钟|小时|天|年|月|日|号|点|万元|元|毫伏|伏|兆赫兹|吉赫兹|%|[a-zμ]+)"##;
const NEG: &str = r##"禁止|取消|不要|不能|不做|不|先别|无需|没有|没|未|拒绝|否决|不用|(?<![a-z])(?:no|not|never|without|cancel|[a-z]+n't)(?![a-z])"##;
const DAY: &str =
    r##"(?:上|本|下|这)?(?:周|星期|礼拜)[一二三四五六日天1-7]|今天|明天|后天|昨天|下月|月底|月初"##;
const PROTECTED: &str = r##"disable down enable high low max min negative never no not off on positive read up without write"##;
const DEADLINE: &str =
    r##"(?i)负责|截止|交付|最迟|期限|指派|上线|提交|负责人|deadline|assigned|due\b"##;

use crate::asr::ReviewLine;

#[derive(Default)]
pub(super) struct Glossary {
    entries: HashMap<String, Term>,
    aliases: HashMap<String, Vec<String>>,
    phrases: HashMap<(usize, u8), Vec<String>>,
    pub reserved: HashSet<String>,
}
struct Term {
    name: String,
    words: Vec<String>,
    anchors: Vec<String>,
    aliases: Vec<String>,
}
impl Glossary {
    pub fn load(root: &Path) -> Result<Self> {
        let data = read_small(&root.join("专业词库.tsv"), 512_000)?;
        let mut book = Self::default();
        for line in data
            .lines()
            .filter(|s| !s.trim().is_empty() && !s.trim_start().starts_with('#'))
        {
            let mut cols = line.split('\t');
            let name = normalize(cols.next().unwrap_or_default());
            let anchors = cols
                .next()
                .unwrap_or_default()
                .split('|')
                .map(key)
                .filter(|v| (2..=60).contains(&v.chars().count()))
                .collect();
            let aliases: Vec<_> = cols
                .next()
                .unwrap_or_default()
                .split('|')
                .filter(|s| !s.trim().is_empty())
                .collect();
            book.reserved.insert(key(&name));
            book.reserved.extend(aliases.iter().map(|s| key(s)));
            if book.entries.len() >= 2500
                || !re!(r"^[a-zA-Z]{1,36}(?: [a-zA-Z]{1,36}){0,4}$").is_match(&name)
            {
                continue;
            }
            let aliases = aliases
                .into_iter()
                .filter(|s| re!(r"^[a-zA-Z ]{3,65}$").is_match(s))
                .map(key)
                .collect();
            let words = name
                .split_whitespace()
                .map(str::to_ascii_lowercase)
                .collect();
            book.entries.insert(
                key(&name),
                Term {
                    name,
                    words,
                    anchors,
                    aliases,
                },
            );
        }
        for (k, t) in &book.entries {
            for a in &t.aliases {
                book.aliases.entry(a.clone()).or_default().push(k.clone())
            }
            if t.words.len() >= 2 {
                book.phrases
                    .entry((t.words.len(), k.as_bytes()[0]))
                    .or_default()
                    .push(k.clone());
            }
        }
        Ok(book)
    }

    fn align(&self, text: &str, second: &str) -> (String, Vec<String>, bool) {
        let acoustic: HashSet<_> = groups(second)
            .into_iter()
            .map(|(_, _, p)| p.concat())
            .collect();
        let context = key(text);
        let mut possible = vec![];
        let mut ambiguous = false;
        for (start, end, parts) in groups(text) {
            let k = parts.concat();
            if let Some(t) = self.entries.get(&k) {
                if t.words.len() != 1
                    || t.anchors.is_empty()
                    || t.anchors.iter().any(|a| context.contains(a))
                {
                    possible.push((start, end, &t.name, false));
                }
                continue;
            }
            let alts = self.aliases.get(&k).into_iter().flatten();
            let partial = self
                .phrases
                .get(&(parts.len(), k.as_bytes()[0]))
                .into_iter()
                .flatten()
                .filter(|id| close(&parts, &self.entries[*id].words));
            let mut options = HashSet::new();
            for id in alts.chain(partial) {
                let t = &self.entries[id];
                if !t
                    .anchors
                    .iter()
                    .any(|a| context.replace(&k, "").contains(a))
                {
                    continue;
                }
                let near = id.len() >= 8
                    && t.aliases.contains(&k)
                    && acoustic.iter().any(|s| {
                        s.len() == id.len()
                            && !t.aliases.contains(s)
                            && s.ends_with(t.words.last().unwrap())
                            && s.bytes().zip(id.bytes()).filter(|(x, y)| x != y).count() == 1
                    });
                if acoustic.contains(id) || near {
                    options.insert(&t.name);
                } else {
                    ambiguous = true;
                }
            }
            if options.len() == 1 {
                possible.push((start, end, *options.iter().next().unwrap(), true));
            }
            if options.len() > 1 {
                ambiguous = true;
            }
        }
        possible.sort_by_key(|(a, b, _, _)| (*a, std::cmp::Reverse(*b)));
        let mut pos = 0;
        let mut out = String::new();
        let mut edits = vec![];
        for (a, b, name, semantic) in possible {
            if a < pos {
                continue;
            }
            out.push_str(&text[pos..a]);
            out.push_str(name);
            pos = b;
            if &text[a..b] != name {
                let reason = if semantic {
                    "词库、上下文和第二次听写支持"
                } else {
                    "统一写法"
                };
                edits.push(format!("{reason} {name}"));
            }
        }
        out.push_str(&text[pos..]);
        (out, edits, ambiguous)
    }
}

fn groups(text: &str) -> Vec<(usize, usize, Vec<String>)> {
    let words: Vec<_> = fancy!(WORDS).find_iter(text).flatten().collect();
    let mut all = Vec::new();
    for (i, m) in words.iter().enumerate() {
        let mut parts = vec![];
        for j in i..words.len().min(i + 6) {
            let next = words[j];
            if j > i {
                let space = &text[words[j - 1].end()..next.start()];
                if space.is_empty() || !space.trim().is_empty() {
                    break;
                }
            }
            parts.push(next.as_str().to_ascii_lowercase());
            all.push((m.start(), next.end(), parts.clone()));
        }
    }
    all
}
fn close(parts: &[String], target: &[String]) -> bool {
    if parts.len() < 2 || parts.len() != target.len() {
        return false;
    }
    let mut different = parts.iter().zip(target).filter(|(a, b)| a != b);
    let Some((a, b)) = different.next() else {
        return false;
    };
    different.next().is_none()
        && !PROTECTED.split_whitespace().any(|s| s == a || s == b)
        && b.starts_with(a)
        && b.len() - a.len() <= 4
        && (a.len() >= 3 || (parts.len() >= 3 && parts.concat().len() >= 10))
}

fn facts(text: &str) -> [Vec<String>; 5] {
    let s = text
        .nfkc()
        .collect::<String>()
        .to_lowercase()
        .replace('−', "-");
    let s = fancy!(r"负\s*(?=\d)").replace_all(&s, "-");
    let s = fancy!(r"(?<=\d)\s+(?=[a-zμ%毫微纳皮飞秒分钟小时天年月日号点万伏兆吉元])")
        .replace_all(&s, "");
    let units = fancy!(UNIT)
        .find_iter(&s)
        .flatten()
        .map(|m| {
            match m.as_str() {
                "纳秒" => "ns",
                "毫秒" => "ms",
                "微秒" | "μs" => "us",
                "皮秒" => "ps",
                "秒" => "s",
                "吉赫兹" => "ghz",
                "兆赫兹" => "mhz",
                "毫伏" => "mv",
                "伏" => "v",
                v => v,
            }
            .to_owned()
        })
        .collect();
    [
        re!(NUMBER)
            .find_iter(&s)
            .map(|m| m.as_str().to_owned())
            .collect(),
        units,
        re!(DAY)
            .find_iter(&s)
            .map(|m| m.as_str().to_owned())
            .collect(),
        vec![fancy!(NEG).find_iter(&s).flatten().count().to_string()],
        re!(IDENT)
            .find_iter(text)
            .map(|m| m.as_str().to_owned())
            .collect(),
    ]
}

fn discrepancies(text: &str, second: &str, doubts: &mut Vec<String>) {
    let labels = ["数字或正负号", "单位", "日期", "否定或取消", "代码标识符"];
    for (label, (a, b)) in labels
        .into_iter()
        .zip(facts(text).into_iter().zip(facts(second)))
    {
        if a != b {
            doubts.push(format!("{label}不一致"));
        }
    }
    let (x, y) = (key(text), key(second));
    if x == y {
        return;
    }
    let ratio = similarity(&x, &y);
    if (re!(DEADLINE).is_match(text) || re!(DEADLINE).is_match(second))
        && (ratio < 0.95 || text.contains("负责") || second.contains("负责"))
    {
        doubts.push("分工或行动安排附近有不同听法".into());
    } else if ratio < 0.75 {
        doubts.push("两次听写差异较大".into());
    }
    let english = |s: &str| {
        s.chars()
            .filter(|c| c.is_ascii_alphabetic())
            .collect::<String>()
            .to_ascii_lowercase()
    };
    let words = |s: &str| {
        let mut w: Vec<_> = fancy!(WORDS)
            .find_iter(s)
            .flatten()
            .map(|m| m.as_str().to_ascii_lowercase())
            .collect();
        w.sort();
        w
    };
    if english(text) != english(second) && words(text) != words(second) {
        doubts.push("英文词或缩写有分歧".into());
    }
}

pub fn review(s: &Session, lines: &[ReviewLine]) -> Result<(Value, Vec<String>)> {
    let loaded = Glossary::load(&s.root);
    let learned = if let Ok(book) = &loaded {
        learned::Prepared::new(db::active(s).unwrap_or_default(), &book.reserved)
    } else {
        learned::Prepared::default()
    };
    let terms = loaded.unwrap_or_default();
    let mut agreed = vec![];
    let mut names = serde_json::Map::new();
    let mut items = vec![];
    let mut texts = vec![];
    let mut checked = 0;
    for (index, seg) in lines.iter().enumerate() {
        let id = index + 1;
        let raw = &seg.raw;
        let mut second = seg.second.as_deref().unwrap_or_default();
        if seg.second.is_some() {
            checked += 1;
        }
        if seg.missing {
            let text = "检测到语音，首轮未能识别，请回听。";
            texts.push(text.to_owned());
            items.push(json!({"id":id,"time":seg.time,"raw":raw,"second":second.chars().take(500).collect::<String>(),"text":text,
                "uncertain":true,"reason":"只有第二次听写获得文字，未作为原话引用"}));
            continue;
        }
        let (text, mut edits, ambiguous) = terms.align(raw, second);
        let mut doubts = Vec::new();
        // Only original decoder output may corroborate a name.
        if !second.is_empty() && second.chars().count() <= 1000 {
            if !key(raw).is_empty() && key(second) == key(raw) {
                agreed.push(id);
            } else {
                let shared = evidence::agreement(raw, second);
                if !shared.is_empty() {
                    names.insert(id.to_string(), json!(shared));
                }
            }
        }
        let (text, changes, unclear) = learned.apply(&text, second);
        edits.extend(changes);
        if unclear {
            doubts.push("学习词的拼写或语境不确定，保留原文".to_owned());
        }
        if seg.second.is_some() {
            if key(second).is_empty() || second.chars().count() > 300.max(3 * raw.chars().count()) {
                second = "";
                doubts.push("第二次听写没有得到可用文字".into());
            } else {
                discrepancies(&text, second, &mut doubts);
            }
        }
        if ambiguous {
            doubts.push("疑似专业词，证据不足，保留原文".into());
        }
        if !edits.is_empty() || !doubts.is_empty() {
            let uncertain = !doubts.is_empty();
            let mut seen = HashSet::new();
            doubts.extend(edits);
            doubts.retain(|d| seen.insert(d.clone()));
            items.push(json!({"id":id,"time":seg.time,"raw":raw,"second":second,"text":text,"uncertain":uncertain,"reason":doubts.join("。")}));
        }
        texts.push(text);
    }
    let status = if lines.is_empty() {
        "disabled"
    } else if checked == lines.len() {
        "ok"
    } else if checked > 0 {
        "partial"
    } else {
        "unavailable"
    };
    Ok((
        json!({"version":1,"model":"Whisper Turbo INT8","status":status,"total":lines.len(),"checked":checked,"items":items,"terms":terms.entries.len(),"agreed":agreed,"agreed_names":names}),
        texts,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn manual_terms_need_context_and_independent_support() -> Result<()> {
        let folder = tempfile::tempdir()?;
        let root = folder.path().to_owned();
        let s = Session {
            root: root.clone(),
            public: root.clone(),
            dir: root.clone(),
        };
        fs::write(
            root.join("专业词库.tsv"),
            "\u{feff}false path\tSDC|约束\tfalse pass\nSignalLab\t项目\n.*\t.*\n",
        )?;
        let check = |raw: &str, second: Option<&str>| {
            review(
                &s,
                &[ReviewLine {
                    time: "00:00:01".into(),
                    raw: raw.into(),
                    second: second.map(str::to_string),
                    missing: false,
                }],
            )
        };
        let raw = "检查 SDC 的 false pass 约束";
        for second in [None, Some("先查 SDC 的 false pass 约束"), Some("")] {
            let (data, text) = check(raw, second)?;
            assert_eq!(text, [raw]);
            assert_eq!(data["items"][0]["uncertain"], true);
        }
        let second = "检查 SDC 的 false path 约束";
        assert_eq!(check(raw, Some(second))?.1, [second]);
        let raw = "这个测试的 false pass 率升高了";
        assert_eq!(check(raw, Some(&raw.replace("pass", "path")))?.1, [raw]);
        assert_eq!(
            check("项目中的 Signal Lab", None)?.1,
            ["项目中的 SignalLab"]
        );
        for (a, b) in [
            ("先不要合并。", "先合并。"),
            ("间隔 1.2 纳秒。", "间隔 1.2 秒。"),
            ("余量是 -0.3 ns。", "余量是 0.3 ns。"),
            ("周四交付", "周五交付"),
            ("小李负责审核", "小王负责审核"),
            ("检查 top_rst", "检查 top_set"),
            ("检查 reset async 模块", "检查 reset sync 模块"),
        ] {
            let (stats, text) = check(a, Some(b))?;
            assert_eq!(text, [a]);
            assert_eq!(stats["items"][0]["uncertain"], true, "{a}");
        }
        assert_eq!(
            check(
                "请检查 PacerCore 模块的信号。",
                Some("检查 PacerCore 模块。")
            )?
            .0["agreed_names"]["1"],
            json!(["pacercore"])
        );
        Ok(())
    }
}
