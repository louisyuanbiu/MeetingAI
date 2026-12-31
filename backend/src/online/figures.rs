//! Optional charts must cite a topic's own speech. Reject an entire chart on
//! an unverifiable quantity or step so a partial diagram cannot mislead.
use super::*;
use unicode_normalization::UnicodeNormalization;

fn short(v: &Value, max: usize, optional: bool) -> Result<String> {
    let s = v.as_str().context(BAD)?;
    ensure!(
        s.chars().count() <= max
            && (optional || !s.trim().is_empty())
            && !Regex::new(r"[\x00-\x1f<>]|://|听写待核对|发言人[0-9０-９]")?.is_match(s),
        BAD
    );
    Ok(s.trim().to_owned())
}
fn fold(s: &str) -> String {
    s.nfkc().filter(|c| !c.is_whitespace()).collect()
}
fn numbers(s: &str) -> BTreeSet<String> {
    Regex::new(r"\d+(?:\.\d+)?%?")
        .unwrap()
        .find_iter(&fold(s))
        .map(|m| m.as_str().to_owned())
        .collect()
}
fn current(s: &str) -> String {
    let revised =
        Regex::new("改为|改到|改成|改至|更正为|调整[至到为]|变更为|推迟到|延期至").unwrap();
    let ignore = Regex::new("原定|原计划|取消|作废|尚未确认|听写待核对|听不清|存疑").unwrap();
    s.split(['。', '！', '？', '\n', '，', '；', ',', ';'])
        .filter_map(|part| revised.split(part).last())
        .filter(|part| !ignore.is_match(part))
        .map(fold)
        .collect::<Vec<_>>()
        .join("，")
}
fn quantity(label: &str, value: &str, unit: &str, source: &str) -> Result<()> {
    ensure!(
        Regex::new(r"^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?$")?.is_match(value),
        BAD
    );
    let label = regex::escape(&fold(label));
    let amount = regex::escape(&format!("{value}{}", fold(unit)));
    let pair = Regex::new(&format!(
        r"(?:^|[^\d.+\-负])(?:{label}(?:[:为有共计]|数量|总数)*{amount}|{amount}{label})(?:$|[^a-zA-Z\d])"
    ))?;
    let uncertain = Regex::new(
        "大约|约|接近|超过|至少|至多|不足|多于|少于|最低|最高|估计|预计|可能|大概|左右|[<>±≤≥]",
    )?;
    ensure!(
        source
            .split('，')
            .any(|part| !uncertain.is_match(part) && pair.is_match(part)),
        BAD
    );
    Ok(())
}
fn item(raw: &Value, kind: &str, unit: &str, allowed: &Ids, records: &[Record]) -> Result<Value> {
    ensure!((1..=5).contains(&array(&raw["refs"])?.len()), BAD);
    let refs = summary::links(&raw["refs"], allowed)?;
    let label = short(&raw["label"], 24, false)?;
    let value = short(&raw["value"], 54, false)?;
    let hint = short(&raw["hint"], 60, true)?;
    let mut quotes = vec![];
    for &id in &refs {
        quotes.push(
            records
                .get(id.checked_sub(1).context(BAD)?)
                .context(BAD)?
                .text
                .as_str(),
        );
    }
    let source = current(&quotes.join("\n"));
    let valid = numbers(&source);
    ensure!(
        !source.is_empty() && numbers(&label).is_subset(&valid) && numbers(&hint).is_subset(&valid),
        BAD
    );
    if kind != "bars" {
        ensure!(numbers(&value).is_subset(&valid), BAD);
    }
    match kind {
        "bars" => quantity(&label, &value, unit, &source)?,
        "timeline" => {
            let when = fold(&label);
            ensure!(
                source.contains(&when)
                    && Regex::new(r"[年月日号周天点时分季期]|节前|节后|礼拜|星期|\d:\d")?
                        .is_match(&when),
                BAD
            );
        }
        _ => {
            let words = fold(&format!("{label}{value}"))
                .to_lowercase()
                .chars()
                .collect::<Vec<_>>();
            let evidence = source.to_lowercase();
            ensure!(
                words
                    .windows(2)
                    .any(|w| w.iter().all(|c| c.is_alphanumeric() || *c == '_')
                        && evidence.contains(&w.iter().collect::<String>())),
                BAD
            );
        }
    }
    Ok(json!({"label":label,"value":value,"hint":hint,"refs":refs}))
}
fn chart(fig: &Value, topic: &Value, records: &[Record]) -> Result<Value> {
    let kind = fig["kind"].as_str().context(BAD)?;
    ensure!(
        matches!(kind, "bars" | "timeline" | "compare" | "flow"),
        BAD
    );
    let title = short(&fig["title"], 32, false)?;
    let unit = short(&fig["unit"], 12, true)?;
    ensure!((kind == "bars") != unit.is_empty(), BAD);
    let summary = topic["summary"].as_str().context(BAD)?;
    ensure!(
        numbers(&title).is_subset(&numbers(&format!(
            "{} {summary}",
            topic["title"].as_str().context(BAD)?
        ))),
        BAD
    );
    let allowed = array(&topic["refs"])?
        .iter()
        .map(num)
        .collect::<Result<Ids>>()?;
    let rows = array(&fig["items"])?;
    ensure!((2..=6).contains(&rows.len()), BAD);
    let items = rows
        .iter()
        .map(|r| item(r, kind, &unit, &allowed, records))
        .collect::<Result<Vec<_>>>()?;
    if kind == "bars" {
        ensure!(
            items.iter().any(|r| r["value"]
                .as_str()
                .unwrap()
                .parse::<f64>()
                .is_ok_and(|v| v > 0.)),
            BAD
        );
        ensure!(
            items
                .iter()
                .map(|r| fold(r["label"].as_str().unwrap()))
                .collect::<BTreeSet<_>>()
                .len()
                == items.len(),
            BAD
        );
    }
    if matches!(kind, "bars" | "timeline") {
        let all = fold(summary);
        let latest = current(summary);
        for r in &items {
            let key = if kind == "bars" {
                fold(&format!("{}{unit}", r["value"].as_str().unwrap()))
            } else {
                fold(r["label"].as_str().unwrap())
            };
            ensure!(!all.contains(&key) || latest.contains(&key), BAD);
        }
    }
    Ok(json!({"topic":fig["topic"],"kind":kind,"title":title,"unit":unit,"items":items}))
}
pub(super) fn clean(input: &Value, doc: &Value, records: &[Record]) -> Vec<Value> {
    let mut output = vec![];
    let mut seen = Ids::new();
    for fig in input["figures"].as_array().into_iter().flatten().take(6) {
        let Ok(n) = num(&fig["topic"]) else { continue };
        if n == 0 || seen.contains(&n) {
            continue;
        }
        let Some(topic) = doc["topics"].get(n - 1) else {
            continue;
        };
        if let Ok(checked) = chart(fig, topic, records) {
            seen.insert(n);
            output.push(checked);
        }
    }
    output
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bind_label_to_exact_supported_quantity() {
        assert!(quantity("甲", "5", "项", "甲5项，乙3项").is_ok());
        for bad in [
            "甲3项，乙5项",
            "甲约5项",
            "甲5项左右",
            "甲15项",
            "甲5项改为3项",
        ] {
            assert!(quantity("甲", "5", "项", &current(bad)).is_err());
        }
    }
}
