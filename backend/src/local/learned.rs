use super::*;

const ENGLISH: &str =
    r##"^(?:[A-Za-z][A-Za-z0-9]*(?:[ _][A-Za-z0-9]+|-[A-Za-z][A-Za-z0-9]*){0,6}(?:\.\d+)*)$"##;
const CHINESE: &str = r##"^(?:[\u3400-\u9fff]{2,16})$"##;
const TOKEN: &str = r##"[A-Za-z0-9]+(?:\.\d+)*|[\u3400-\u9fff]"##;
const SPLIT_CASE: &str = r##"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|[ _-]"##;
const CLAUSE: &str = r##"[\r\n，,。！？!?；;]|(?<!\d)\.(?!\d)"##;
const NUMBER: &str = r##"[+−-]?\d+(?:\.\d+)*"##;
const POLARITY: &str = r##"(?i)不要|不能|禁止|没有|取消|拒绝|否决|无需|不|未|没|别|负|正|(?<![a-z])(?:no|not|never|none|without|cancel|minus|plus|negative|positive|[a-z]+n't)(?![a-z])"##;
const RISK: &str = r##"(?i)密码|口令|密钥|私钥|凭证|令牌|验证码|身份证|银行卡|手机号|登录名|账号|password|passwd|bearer|api[ _-]?key|secret|credential|access[ _-]?token|(?:^|[^a-z])(?:token|sk|ghp|github_pat|akia|ssh)[ _-]"##;
const PROTECTED: &str = r##"(?i)\x60[^\x60\n]*(?:\x60|$)|(?:https?://|www\.|[A-Za-z]:[\\/]|[~/\\]|\.\.?[\\/])[^，,。！？!?；;\n]*|[a-z0-9_.%+-]+@[a-z0-9_.-]+|[a-z0-9_]+(?:[./\\][a-z][a-z0-9_-]*)+|[a-z0-9_]+(?:\[[^\]\n]*\]|\([^)\n]*\))"##;
const SYNTAX: &str = r##"_/@\#$+−-=<>{}[]()~%:|&*'""##;
const UNSAFE_WORDS: &str = r##"no non none nor not never without cannot cancel positive negative plus minus on off high low up down min max enable disable true false read write"##;

use super::evidence::{admissible, role};

fn parts(name: &str) -> Vec<String> {
    fancy!(SPLIT_CASE)
        .split(name)
        .flatten()
        .map(str::to_lowercase)
        .collect()
}
fn unsafe_word(word: &str) -> bool {
    UNSAFE_WORDS.split_whitespace().any(|w| w == word)
}
fn polarity(s: &str) -> Vec<String> {
    fancy!(POLARITY)
        .find_iter(s)
        .flatten()
        .map(|m| m.as_str().to_lowercase())
        .collect()
}
fn conflict(a: &str, b: &str) -> bool {
    !re!(NUMBER)
        .find_iter(a)
        .map(|m| m.as_str())
        .eq(re!(NUMBER).find_iter(b).map(|m| m.as_str()))
        || polarity(a) != polarity(b)
}

pub(super) fn usable(name: &str, kind: &str) -> bool {
    if role(kind).is_none()
        || !admissible(name)
        || re!(RISK).is_match(name)
        || !polarity(name).is_empty()
    {
        return false;
    }
    if re!(CHINESE).is_match(name) {
        return true;
    }
    let k = key(name);
    re!(ENGLISH).is_match(name)
        && k.len() >= 3
        && !re!(r"\d{6,}|[a-f0-9]{16,}").is_match(&k)
        && (!name.contains('-')
            || re!(r"^[A-Za-z]{3,}(?:-[A-Za-z][A-Za-z0-9]*){1,3}$").is_match(name))
        && !parts(name).iter().any(|s| unsafe_word(s))
}

#[derive(Default)]
pub(super) struct Prepared {
    groups: HashMap<String, Vec<Entry>>,
    longest: usize,
}
#[derive(Clone)]
struct Entry {
    name: String,
    kind: String,
    repair: bool,
}

fn near(text: &str, start: usize, end: usize) -> String {
    let left: String = text[..start]
        .chars()
        .rev()
        .take(24)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect();
    let right: String = text[end..].chars().take(24).collect();
    let a = fancy!(CLAUSE)
        .split(&left)
        .flatten()
        .last()
        .unwrap_or_default();
    let b = fancy!(CLAUSE)
        .split(&right)
        .flatten()
        .next()
        .unwrap_or_default();
    re!(PROTECTED)
        .replace_all(&format!("{a} {b}"), " ")
        .to_lowercase()
}

impl Prepared {
    pub fn new(entries: Vec<(String, String)>, reserved: &HashSet<String>) -> Self {
        let mut p = Self::default();
        for (name, kind) in entries {
            let k = key(&name);
            if reserved.contains(&k) || !usable(&name, &kind) {
                continue;
            }
            let entry = Entry {
                name,
                kind,
                repair: false,
            };
            p.groups.entry(k.clone()).or_default().push(entry.clone());
            p.longest = p.longest.max(k.len());
            let target = parts(&entry.name);
            if entry.kind != "项目"
                && target.len() >= 2
                && k.len() >= 8
                && k.bytes().all(|c| c.is_ascii_alphabetic())
            {
                for n in [1, 2] {
                    let prefix = &k[..k.len() - n];
                    if target.last().unwrap().len() >= n + 3 && !reserved.contains(prefix) {
                        p.groups.entry(prefix.into()).or_default().push(Entry {
                            repair: true,
                            ..entry.clone()
                        });
                    }
                }
            }
        }
        p
    }
    fn find(&self, text: &str, evidence: bool) -> Vec<(usize, usize, String)> {
        let spans: Vec<_> = re!(PROTECTED).find_iter(text).collect();
        let tokens: Vec<_> = re!(TOKEN).find_iter(text).collect();
        let mut out = vec![];
        for (i, first) in tokens.iter().enumerate() {
            let a = first.start();
            let before = &text[..a];
            if before.ends_with(|ch| ch == '.' || SYNTAX.contains(ch)) {
                continue;
            }
            let mut k = String::new();
            let mut b = a;
            let chinese = !first.as_str().is_ascii();
            for m in tokens.iter().skip(i).take(20) {
                let w = m.as_str();
                if w.is_ascii() == chinese {
                    break;
                }
                let gap = &text[b..m.start()];
                if !(gap.trim_matches([' ', '\t', '\u{3000}']).is_empty()
                    || evidence && matches!(gap, "_" | "-"))
                {
                    break;
                }
                if !evidence
                    && !chinese
                    && (re!(r"[a-z][A-Z]|[A-Z]{2}[a-z]").is_match(w)
                        || !re!(r"^(?:[A-Za-z]+|[A-Za-z]?\d+(?:\.\d+)*)$").is_match(w))
                {
                    break;
                }
                k.push_str(&w.to_lowercase());
                b = m.end();
                if k.len() > self.longest {
                    break;
                }
                if !self.groups.contains_key(&k) {
                    continue;
                }
                let after = &text[b..];
                if after.starts_with(|ch: char| SYNTAX.contains(ch))
                    || re!(r"^\.[a-zA-Z0-9]").is_match(after)
                {
                    continue;
                }
                if !chinese
                    && (re!(r"^[ \t\u3000]+[vVxX]?[+−-]?\d").is_match(after)
                        || before.trim_end().ends_with(['=', '+', '-', '−', '*', '/'])
                        || after
                            .trim_start()
                            .starts_with(['=', '+', '-', '−', '*', '/']))
                {
                    continue;
                }
                if !spans.iter().any(|p| p.start() < b && a < p.end()) {
                    out.push((a, b, k.clone()));
                }
            }
        }
        out
    }

    pub fn apply(&self, text: &str, second: &str) -> (String, Vec<String>, bool) {
        if self.groups.is_empty()
            || text.is_empty()
            || text.chars().count() > 4096
            || re!(RISK).is_match(text)
        {
            return (text.to_string(), vec![], false);
        }
        let evidence: HashSet<_> = if second.chars().count() <= 4096 {
            self.find(second, true)
                .into_iter()
                .map(|(_, _, k)| k)
                .collect()
        } else {
            HashSet::new()
        };
        let differs = !second.is_empty() && (conflict(text, second) || re!(RISK).is_match(second));
        let mut candidates = vec![];
        let mut uncertain = false;
        for (a, b, k) in self.find(text, false) {
            let raw = &text[a..b];
            let group = &self.groups[&k];
            if group.iter().any(|e| e.name == raw) {
                continue;
            }
            let context = near(text, a, b);
            let Some(entry) = group.iter().find(|e| {
                role(&e.kind).is_some_and(|words| words.iter().any(|w| contains(&context, w)))
            }) else {
                continue;
            };
            if group.iter().any(|e| e.name != entry.name) {
                uncertain = true;
                continue;
            }
            if entry.repair {
                let heard: Vec<_> = raw.split_whitespace().map(str::to_lowercase).collect();
                let target = parts(&entry.name);
                if heard.len() != target.len()
                    || heard.last().is_none_or(|s| s.len() < 3)
                    || heard[..heard.len() - 1] != target[..target.len() - 1]
                {
                    continue;
                }
            }
            if differs
                || conflict(raw, &entry.name)
                || (entry.repair && raw.to_lowercase().split_whitespace().any(unsafe_word))
                || ((!second.is_empty() || entry.repair) && !evidence.contains(&key(&entry.name)))
            {
                uncertain = true;
                continue;
            }
            candidates.push((a, b, entry));
        }
        let mut out = String::new();
        let mut pos = 0;
        let mut edits = vec![];
        for (i, &(a, b, e)) in candidates.iter().enumerate() {
            if (i > 0 && candidates[i - 1].1 > a)
                || candidates.get(i + 1).is_some_and(|next| next.0 < b)
            {
                uncertain = true;
                continue;
            }
            out.push_str(&text[pos..a]);
            out.push_str(&e.name);
            pos = b;
            let what = if e.repair {
                "根据二次转写补全"
            } else {
                "统一"
            };
            let kind = match e.kind.as_str() {
                "模块" => "模块名",
                "项目" => "项目名",
                _ => "专业术语",
            };
            edits.push(format!("{what}已学习的{kind}写法"));
        }
        out.push_str(&text[pos..]);
        if conflict(text, &out) {
            return (text.into(), vec![], true);
        }
        (out, edits, uncertain)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn learned_words_require_nearby_anchors_and_preserve_uncertain_syntax() {
        let entries = vec![
            ("BlueSky".to_string(), "项目".to_string()),
            ("BridgeControl".into(), "模块".into()),
        ];
        let p = Prepared::new(entries.clone(), &HashSet::new());
        let raw = "打开blue sky项目的文件。";
        let (text, _, uncertain) = p.apply(raw, "打开Blue Sky目的文件");
        assert_eq!(text, "打开BlueSky项目的文件。");
        assert!(!uncertain);
        let (text, _, uncertain) = p.apply(raw, "不要打开Blue Sky项目的文件");
        assert_eq!(text, raw);
        assert!(uncertain);
        assert_eq!(
            p.apply("检查 bridge contr 模块", "检查 BridgeControl 模块")
                .0,
            "检查 BridgeControl 模块"
        );
        for text in [
            "打开blue sky。项目文件。",
            "请打开 blue sky v2 项目。",
            "项目目录 C:\\blue sky\\bin",
            "检查 bridge contr 模块",
            "检查 blue sky 模块",
            "项目 \x60blue sky\x60",
        ] {
            assert_eq!(p.apply(text, "").0, text);
        }
        let reserved = Prepared::new(entries, &HashSet::from(["bluesky".into()]));
        assert_eq!(reserved.apply(raw, raw).0, raw);
    }
}
