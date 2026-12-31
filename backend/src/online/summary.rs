//! Join speech and screen evidence without ever asking the model to select paths,
//! times, identities or a citation outside the current batch.
use super::*;
use super::{client::Client, frames::Picture, prompts::*};

const INPUT: usize = 48_000;
pub(super) fn transcript(s: &Session) -> Vec<Record> {
    let mut rows: Vec<_> = crate::report::transcript(s)
        .into_iter()
        .map(|(clock, speaker, text)| Record {
            clock,
            speaker,
            text: text.replace('\0', ""),
            uncertain: false,
        })
        .collect();
    // A review entry must still match the current transcript, including the
    // 900-character split used for long turns. Never send the alternate text.
    let Ok(raw) = bytes(&s.dir.join("asr-review.json"), 16 * 1024 * 1024) else {
        return rows;
    };
    let Ok(review) =
        serde_json::from_slice::<Value>(raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&raw))
    else {
        return rows;
    };
    if review["version"] != 1 || !matches!(review["status"].as_str(), Some("ok" | "partial")) {
        return rows;
    }
    let Some(entries) = review["items"].as_array() else {
        return rows;
    };
    let line=Regex::new(r"^- \[[0-9]{2,4}:[0-5][0-9]:[0-5][0-9]\] (\*\*)?(?:我|会议声|现场发言|发言人[1-9][0-9]*)(\*\*)?\s+(.+)$").unwrap();
    let escaped = Regex::new(r"\\([\\*\[\]<>_~\x60])").unwrap();
    let mut cursor = 0;
    let groups: Vec<_> = s
        .read("transcript.md")
        .lines()
        .filter_map(|l| line.captures(l))
        .filter(|m| m.get(1).is_some() == m.get(2).is_some())
        .map(|m| {
            let start = cursor;
            cursor += escaped
                .replace_all(&m[3], "$1")
                .chars()
                .count()
                .div_ceil(900);
            start..cursor
        })
        .collect();
    let mut seen = Ids::new();
    for e in entries {
        let Some(n) = e["id"]
            .as_u64()
            .and_then(|v| v.checked_sub(1))
            .map(|v| v as usize)
        else {
            continue;
        };
        let Some(range) = groups.get(n) else { continue };
        let Some(parts) = rows.get_mut(range.clone()) else {
            continue;
        };
        let first = seen.insert(n);
        if parts.is_empty() {
            continue;
        }
        let matched = first
            && e["uncertain"] == true
            && e["raw"].as_str().is_some_and(|s| !s.trim().is_empty())
            && e["time"] == parts[0].clock
            && e["text"] == parts.iter().map(|p| p.text.as_str()).collect::<String>();
        for part in parts {
            part.uncertain = matched;
        }
    }
    rows
}
fn schema(visual: bool, merge: bool, charts: bool) -> Value {
    let string = json!({"type":"string"});
    let integer = json!({"type":"integer"});
    let refs = list(integer.clone());
    let mut props = json!({"title":string,"overview":string});
    for (group, fields) in GROUPS {
        let mut row = json!({"refs":refs});
        for &field in fields {
            row[field] = string.clone();
        }
        if visual {
            row["frames"] = refs.clone();
        }
        props[group] = list(object(row));
    }
    if visual && !merge {
        props["visuals"] = list(object(
            json!({"id":integer,"title":string,"caption":string,"discussion":string,"refs":refs}),
        ));
    }
    if charts {
        let row = object(json!({"label":string,"value":string,"hint":string,"refs":refs}));
        props["figures"] = list(object(
            json!({"topic":integer,"kind":{"type":"string","enum":["bars","flow","compare","timeline"]},"title":string,"unit":string,"items":list(row)}),
        ));
    }
    object(props)
}
pub(super) fn links(input: &Value, allowed: &Ids) -> Result<Vec<usize>> {
    let mut refs = vec![];
    for item in array(input)? {
        let n = num(item)?;
        ensure!(allowed.contains(&n), BAD);
        if refs.len() < 5 && !refs.contains(&n) {
            refs.push(n);
        }
    }
    Ok(refs)
}
fn speakers(doc: &Value, sources: &BTreeSet<&str>) -> Result<()> {
    for m in Regex::new(r"发言人[0-9]+")?.find_iter(&doc.to_string()) {
        ensure!(sources.contains(m.as_str()), BAD);
    }
    Ok(())
}
fn validate(
    input: &Value,
    allowed: &Ids,
    screen: Option<&Ids>,
    uncertain: &Ids,
    sources: &BTreeSet<&str>,
) -> Result<Value> {
    let mut doc = json!({"title":text(&input["title"],4096)?,"overview":text(&input["overview"],INPUT)?,"decisions":[],"topics":[],"actions":[],"questions":[]});
    for (group, fields) in GROUPS {
        for item in array(&input[group])? {
            let refs = links(&item["refs"], allowed)?;
            let mut row = json!({"refs":refs});
            for &f in fields {
                row[f] = json!(text(&item[f], INPUT)?);
            }
            let commitment = matches!(group, "decisions" | "actions");
            let frames = if let Some(ids) = screen {
                let ids = links(&item["frames"], ids)?;
                row["frames"] = json!(ids);
                ids
            } else {
                vec![]
            };
            ensure!(!refs.is_empty() || (!frames.is_empty() && !commitment), BAD);
            if !refs.is_empty() && refs.iter().all(|n| uncertain.contains(n)) {
                if commitment {
                    let question = if group == "actions" {
                        format!(
                            "需核实“{}”是否已分工，以及负责人和期限。",
                            row["task"].as_str().unwrap()
                        )
                    } else {
                        format!("需核实“{}”是否为最终决定。", row["text"].as_str().unwrap())
                    };
                    let mut pending = json!({"text":format!("【{REVIEW}】{question}"),"refs":refs});
                    if screen.is_some() {
                        pending["frames"] = json!(frames);
                    }
                    doc["questions"].as_array_mut().unwrap().push(pending);
                    continue;
                }
                let field = if group == "topics" { "summary" } else { "text" };
                let t = row[field].as_str().unwrap();
                if !t.contains(REVIEW) {
                    row[field] = json!(format!("【{REVIEW}】{t}"));
                }
            }
            doc[group].as_array_mut().unwrap().push(row);
        }
    }
    speakers(&doc, sources)?;
    Ok(doc)
}
#[derive(Default)]
struct Batch {
    turns: Ids,
    pictures: Vec<usize>,
}
fn partition(lines: &[String], rows: &[Record], pics: &[Picture]) -> Vec<Batch> {
    let times: Vec<_> = rows.iter().map(|r| seconds(&r.clock) as f64).collect();
    let mut events: Vec<_> = times
        .iter()
        .enumerate()
        .map(|(i, t)| (*t, false, i))
        .collect();
    events.extend(pics.iter().enumerate().map(|(i, p)| (p.sec, true, i)));
    events.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
    let budget = if pics.iter().any(|p| p.prior.is_some()) {
        INPUT * 85 / 100
    } else {
        INPUT
    };
    let mut chunks = Vec::new();
    let mut current = Batch::default();
    let (mut chars, mut count, mut size) = (0, 0, 0);
    for (_, visual, i) in events {
        let (add, images, jpeg) = if !visual {
            (lines[i].chars().count() + 1, 0, 0)
        } else if let Some(info) = &pics[i].prior {
            (info.to_string().chars().count() + 1, 0, 0)
        } else {
            (0, 1, pics[i].len)
        };
        if (chars + add > budget || count + images > 8 || size + jpeg > 14 * 1024 * 1024)
            && (!current.pictures.is_empty() || !current.turns.is_empty())
        {
            chunks.push(std::mem::take(&mut current));
            (chars, count, size) = (0, 0, 0);
        }
        if visual {
            current.pictures.push(i);
        } else {
            current.turns.insert(i + 1);
        }
        chars += add;
        count += images;
        size += jpeg;
    }
    if !current.pictures.is_empty() || !current.turns.is_empty() {
        chunks.push(current);
    }
    for chunk in &mut chunks {
        for &idx in &chunk.pictures {
            let pic = &pics[idx];
            if let Some(meta) = &pic.prior {
                chunk.turns.extend(
                    meta["refs"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(|x| num(x).ok())
                        .filter(|&n| n > 0 && n <= rows.len()),
                );
            }
            let pos = times.partition_point(|&t| t <= pic.sec);
            let begin = pos
                .saturating_sub(4)
                .max(times.partition_point(|&t| t < pic.sec - 28.));
            let end = (pos + 4).min(times.partition_point(|&t| t <= pic.sec + 28.));
            chunk.turns.extend(begin + 1..=end);
        }
    }
    chunks
}
fn visuals(
    input: &Value,
    batch: &Batch,
    pics: &[Picture],
    uncertain: &Ids,
    sources: &BTreeSet<&str>,
) -> Result<BTreeMap<usize, Value>> {
    let allowed: BTreeMap<_, _> = batch
        .pictures
        .iter()
        .map(|&i| (pics[i].id, &pics[i]))
        .collect();
    let mut out = BTreeMap::new();
    let prior = allowed
        .values()
        .filter_map(|p| p.prior.as_ref())
        .collect::<Vec<_>>();
    for group in [prior, array(&input["visuals"])?.iter().collect()] {
        let mut seen = Ids::new();
        for row in group {
            let id = num(&row["id"])?;
            let pic = allowed.get(&id).context(BAD)?;
            ensure!(seen.insert(id), BAD);
            let refs = links(&row["refs"], &batch.turns)?;
            let mut discussion = row["discussion"]
                .as_str()
                .context(BAD)?
                .lines()
                .collect::<Vec<_>>()
                .join(" ")
                .trim()
                .to_owned();
            if refs.is_empty() {
                discussion.clear();
            } else if refs.iter().all(|id| uncertain.contains(id))
                && !discussion.is_empty()
                && !discussion.contains(REVIEW)
            {
                discussion = format!("【{REVIEW}】{discussion}");
            }
            speakers(&json!(discussion), sources)?;
            out.insert(id,json!({"id":id,"sec":pic.sec,"title":text(&row["title"],4096)?,"caption":text(&row["caption"],INPUT)?,"discussion":discussion,"refs":refs}));
        }
    }
    Ok(out)
}
fn references(doc: &Value, visuals: bool) -> Ids {
    let mut refs = Ids::new();
    for k in GROUPS
        .iter()
        .map(|g| g.0)
        .chain(visuals.then_some("visuals"))
    {
        for row in doc[k].as_array().into_iter().flatten() {
            refs.extend(
                row["refs"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|v| num(v).ok()),
            );
        }
    }
    refs
}
fn for_merge(doc: &Value, uncertain: &Ids) -> Value {
    let mut input = doc.clone();
    let flagged = references(doc, true)
        .intersection(uncertain)
        .copied()
        .collect::<Vec<_>>();
    if !flagged.is_empty() {
        input[REVIEW] = json!(flagged);
    }
    if let Some(pics) = doc["visuals"].as_array() {
        if pics.len() > 8 && doc["visuals"].to_string().chars().count() > INPUT / 4 {
            let mut cited = Ids::new();
            for (k, _) in GROUPS {
                for row in doc[k].as_array().into_iter().flatten() {
                    cited.extend(
                        row["frames"]
                            .as_array()
                            .into_iter()
                            .flatten()
                            .filter_map(|x| num(x).ok()),
                    );
                }
            }
            let budget = (INPUT / 4 / cited.len().max(1)).saturating_sub(180);
            input["visuals"]=Value::Array(pics.iter().filter(|v|cited.contains(&v["id"].as_u64().map_or(0,|x|x as usize))).map(|pic|{
                let cut=|field:&str,n|pic[field].as_str().unwrap_or("").chars().take(n).collect::<String>();
                json!({"id":pic["id"],"sec":pic["sec"],"refs":pic["refs"],"title":cut("title",120),"caption":cut("caption",budget)})
            }).collect());
        }
    }
    input
}
fn rules(audio: bool, visual: bool, room: bool, merge: bool, final_pass: bool) -> String {
    let mut parts = vec![match (audio, visual, room) {
        (true, true, _) => AUDIO_RULES,
        (true, false, _) => SUMMARIZE,
        (false, _, true) => ROOM_RULES,
        _ => RULES,
    }];
    if visual {
        parts.push(VISUAL_RULES);
        if room {
            parts.push(ROOM_HINT);
        }
        parts.push(if merge { MERGE_RULES } else { FRAME_RULES });
    } else if merge {
        parts.push("合并各阶段纪要，保留原始 refs，注意前后更正和不同人的分工。");
    }
    if !merge {
        parts.push(if audio {
            "每行依次是原音依据序号、录音时间、来源、原音要点。"
        } else {
            "每行依次是原始发言序号、录音时间、发言标签、发言内容和可选的听写标记。"
        });
    }
    if final_pass && audio {
        if visual {
            parts.push(AUDIO_FINAL);
        }
        parts.push(GUIDE);
    }
    parts.join("\n")
}
pub(super) fn summarize(
    s: &Session,
    client: &Client,
    records: &[Record],
    pics: &[Picture],
    audio: bool,
    models: &mut ModelNames,
    check: &dyn Fn() -> Result<()>,
) -> Result<Value> {
    let room = s.read("audio-mode.txt") == "room";
    let visual = !pics.is_empty();
    let sources = records.iter().map(|r| r.speaker.as_str()).collect();
    let uncertain = records
        .iter()
        .enumerate()
        .filter_map(|(i, r)| r.uncertain.then_some(i + 1))
        .collect();
    let lines: Vec<_> = records
        .iter()
        .enumerate()
        .map(|(i, r)| {
            let mut line = json!([i + 1, r.clock, r.speaker, r.text]);
            if r.uncertain {
                line.as_array_mut().unwrap().push(json!(REVIEW));
            }
            line.to_string()
        })
        .collect();
    let batches = partition(&lines, records, pics);
    ensure!(!batches.is_empty(), "未找到可用于整理的资料。");
    let progress = |step: &str, n: usize, total: usize| {
        let msg = format!("正在整理 · {} {step} {}/{total}", client.name, n + 1);
        if audio {
            status(s, &msg)
        } else {
            s.write("minutes.txt", &msg)
        }
    };
    let invoke = |prompt: String, images: &[Vec<u8>], merge: bool, last: bool| {
        let spec = schema(visual, merge, audio && last);
        if audio && !visual {
            client.ask(&prompt, &spec, &[], &[], 540, check)
        } else {
            client.invoke(&prompt, &spec, images, check)
        }
    };
    let mut docs = vec![];
    let mut final_data = Value::Null;
    for (n, batch) in batches.iter().enumerate() {
        progress(
            if visual {
                "对照画面和发言"
            } else if audio {
                "核对原音要点"
            } else {
                "整理逐字稿"
            },
            n,
            batches.len(),
        )?;
        check()?;
        let mut prompt = rules(audio, visual, room, false, batches.len() == 1);
        let mut images = vec![];
        if visual {
            let mut reviewed = vec![];
            let mut order = vec![];
            for &idx in &batch.pictures {
                let pic = &pics[idx];
                if let Some(row) = &pic.prior {
                    reviewed.push(row);
                } else {
                    images.push(pic.load()?);
                    order.push(json!({"attachment":images.len(),"id":pic.id,"clock":clock(pic.sec as usize)}));
                }
            }
            prompt.push_str(&format!("\n图片顺序表\n{}", json!(order)));
            if !reviewed.is_empty() {
                prompt.push_str(&format!("\n已核对的画面已入选，原图不再附送。可按原始 id 引用，只需输出新增或修正的图注。\n已核对画面表\n{}",json!(reviewed)));
            }
            if batch.pictures.is_empty() {
                prompt.push_str("\n本段没有图片，所有 frames 和 visuals 填 []。");
            }
        }
        prompt.push('\n');
        prompt.push_str(
            &batch
                .turns
                .iter()
                .map(|i| lines[*i - 1].as_str())
                .collect::<Vec<_>>()
                .join("\n"),
        );
        if batch.turns.is_empty() {
            prompt.push_str("本段没有可用的发言。");
        }
        let (data, model) = invoke(prompt, &images, false, batches.len() == 1)?;
        let selected = if visual {
            visuals(&data, batch, pics, &uncertain, &sources)?
        } else {
            BTreeMap::new()
        };
        let ids = selected.keys().copied().collect();
        let mut doc = validate(
            &data,
            &batch.turns,
            visual.then_some(&ids),
            &uncertain,
            &sources,
        )?;
        if visual {
            doc["visuals"] = Value::Array(selected.into_values().collect());
        }
        models.insert(model);
        docs.push(doc);
        if batches.len() == 1 {
            final_data = data;
        }
    }
    while docs.len() > 1 {
        // Merge only reviewed captions. Carry the full gallery independently, even
        // when many images force a shorter textual representation for this turn.
        let inputs: Vec<_> = docs.iter().map(|d| for_merge(d, &uncertain)).collect();
        let mut groups = Vec::new();
        let (mut start, mut size) = (0, 0);
        for (i, item) in inputs.iter().enumerate() {
            let len = item.to_string().chars().count() + 1;
            if i - start >= 2 && size + len > INPUT {
                groups.push(start..i);
                start = i;
                size = 0;
            }
            size += len;
        }
        groups.push(start..docs.len());
        let mut merged = vec![];
        for (n, range) in groups.iter().enumerate() {
            if range.len() == 1 {
                merged.push(docs[range.start].clone());
                continue;
            }
            progress("核对各段结论", n, groups.len())?;
            let mut turns = Ids::new();
            let mut ids = Ids::new();
            let mut gallery = vec![];
            let mut prompt = rules(audio, visual, room, true, groups.len() == 1);
            for i in range.clone() {
                turns.extend(references(&inputs[i], true));
                ids.extend(
                    inputs[i]["visuals"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(|v| num(&v["id"]).ok()),
                );
                gallery.extend(docs[i]["visuals"].as_array().into_iter().flatten().cloned());
                prompt.push('\n');
                prompt.push_str(&inputs[i].to_string());
            }
            let (result, model) = invoke(prompt, &[], true, groups.len() == 1)?;
            let mut doc = validate(
                &result,
                &turns,
                visual.then_some(&ids),
                &uncertain,
                &sources,
            )?;
            if visual {
                doc["visuals"] = Value::Array(gallery);
            }
            if groups.len() == 1 {
                final_data = result;
            }
            merged.push(doc);
            models.insert(model);
        }
        docs = merged;
    }
    let mut result = docs.pop().context(BAD)?;
    if let Some(gallery) = result["visuals"].as_array_mut() {
        gallery.sort_by(|a, b| {
            a["sec"]
                .as_f64()
                .unwrap()
                .total_cmp(&b["sec"].as_f64().unwrap())
        });
        ensure!(
            !records.is_empty() || !gallery.is_empty(),
            "没有可用的发言或画面证据。"
        );
    }
    if audio {
        let refs = references(&result, false);
        ensure!(!refs.is_empty(), "没有得到带原音依据的有效纪要。");
        ensure!(
            records.len() < 40
                || (*refs.first().unwrap() <= records.len() / 2
                    && *refs.last().unwrap() > records.len() / 2),
            "长会议的引用只覆盖一部分发言，未通过完整性检查。"
        );
        let charts = figures::clean(&final_data, &result, records);
        if !charts.is_empty() {
            result["figures"] = json!(charts);
        }
        result["audio_evidence"] = Value::Array(records.iter().map(Record::evidence).collect());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn citations_are_scoped() {
        let mut doc = json!({"title":"会议","overview":"复核","topics":[],"actions":[],"decisions":[{"text":"确认","refs":[1],"frames":[3]}],"questions":[]});
        let allowed = Ids::from([1]);
        let pics = Ids::from([3]);
        let fixed = validate(&doc, &allowed, Some(&pics), &allowed, &BTreeSet::new()).unwrap();
        assert_eq!(fixed["decisions"], json!([]));
        assert_eq!(fixed["questions"][0]["frames"], json!([3]));
        for invalid in [json!([]), json!([true]), json!([2]), json!([0])] {
            doc["decisions"][0]["refs"] = invalid;
            assert!(validate(&doc, &allowed, Some(&pics), &allowed, &BTreeSet::new()).is_err());
        }
    }
    #[test]
    fn separate_speech_and_visual_ids() {
        let doc = json!({"title":"会议","overview":"复核","topics":[{"title":"演示","summary":"新版","refs":[],"frames":[2]}],"actions":[],"decisions":[],"questions":[]});
        assert!(validate(
            &doc,
            &Ids::new(),
            Some(&Ids::from([2])),
            &Ids::new(),
            &BTreeSet::new()
        )
        .is_ok());
        assert!(validate(
            &doc,
            &Ids::from([2]),
            Some(&Ids::new()),
            &Ids::new(),
            &BTreeSet::new()
        )
        .is_err());
    }
}
