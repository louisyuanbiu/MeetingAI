//! Anonymous, meeting-local speaker labels. No embeddings are persisted.
use super::{
    native::{Engine, Speaker},
    ort::Segmentation,
    RATE,
};
use anyhow::Result;
use std::{
    collections::{BTreeMap, HashMap},
    path::Path,
};

const WINDOW: usize = 10 * RATE;
const STEP: usize = 270;
const OFFSET: usize = 495;
const MAX_ANCHORS: usize = 1536;

pub struct Evidence {
    vector: Vec<f32>,
    seconds: f32,
}
pub struct Diarizer<'a> {
    model: Segmentation<'a>,
    speaker: Speaker<'a>,
}
pub type Turn = (usize, usize, Option<Evidence>);

fn dot(a: &[f32], b: &[f32]) -> f32 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}
fn normalize(v: &mut [f32]) -> bool {
    let n = dot(v, v).sqrt();
    if !n.is_finite() || n < 1e-6 {
        return false;
    }
    for x in v {
        *x /= n
    }
    true
}

impl<'a> Diarizer<'a> {
    pub fn load(engine: &'a Engine, root: &Path) -> Result<Option<Self>> {
        let models = root.join("models");
        let model = models.join("sherpa-onnx-pyannote-segmentation-3-0/model.onnx");
        if !model.is_file()
            || !models
                .join("3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx")
                .is_file()
        {
            return Ok(None);
        }
        Ok(Some(Self {
            model: Segmentation::new(engine, &model)?,
            speaker: Speaker::new(engine)?,
        }))
    }
    fn cuts(&self, samples: &[f32]) -> Result<Vec<usize>> {
        if samples.len() < RATE * 115 / 100 {
            return Ok(vec![]);
        }
        let span = samples.len().saturating_sub(WINDOW);
        let steps = span.div_ceil(4 * RATE);
        let mut candidates = vec![];
        for i in 0..=steps {
            let offset = i * span / steps.max(1);
            let window = &samples[offset..samples.len().min(offset + WINDOW)];
            let labels = self.model.labels(window)?;
            // Pyannote's local 1..3 are single voices. Exclude silence and
            // overlap from run lengths and never compare labels across windows.
            let active: Vec<_> = labels
                .iter()
                .enumerate()
                .filter(|(_, id)| (1..=3).contains(*id))
                .collect();
            let mut runs: Vec<(usize, usize, usize)> = vec![];
            for group in active.chunk_by(|a, b| a.1 == b.1) {
                if group.len() * STEP < RATE / 4 {
                    continue;
                }
                let who = *group[0].1;
                let start = group[0].0 * STEP + OFFSET;
                let end = group[group.len() - 1].0 * STEP + OFFSET;
                if let Some(last) = runs.last_mut().filter(|prev| prev.0 == who) {
                    last.2 = end;
                } else {
                    runs.push((who, start, end))
                }
            }
            for pair in runs.windows(2) {
                let cut = (pair[0].2 + pair[1].1) / 2;
                if cut >= RATE * 45 / 100 && cut + RATE * 45 / 100 <= window.len() {
                    candidates.push((cut.abs_diff(window.len() / 2), offset + cut));
                }
            }
        }
        candidates.sort_unstable();
        let mut chosen: Vec<usize> = vec![];
        for (_, cut) in candidates {
            if chosen.iter().all(|x| x.abs_diff(cut) > RATE * 55 / 100) {
                chosen.push(cut)
            }
        }
        chosen.sort_unstable();
        Ok(chosen)
    }
    fn vector(&self, samples: &[f32]) -> Result<Option<Evidence>> {
        let frame = RATE / 50;
        let energy = super::envelope(samples);
        let threshold = (energy.iter().copied().fold(0.0f32, f32::max) * 0.024).max(0.00012);
        let active: Vec<_> = energy
            .iter()
            .enumerate()
            .filter_map(|(i, &x)| (x > threshold).then_some(i))
            .collect();
        let seconds = active.len() as f32 / 50.0;
        if seconds < 0.32 {
            return Ok(None);
        }
        let start = active[0].saturating_sub(3) * frame;
        let end = samples.len().min((active[active.len() - 1] + 4) * frame);
        let mut clip = &samples[start..end];
        let mut short = vec![];
        if clip.len() > RATE * 9 {
            let span = clip.len() - RATE * 3;
            for i in [0, span / 2, span] {
                short.extend_from_slice(&clip[i..i + RATE * 3])
            }
            clip = &short;
        }
        let Some(mut vector) = self.speaker.vector(clip)? else {
            return Ok(None);
        };
        Ok(normalize(&mut vector).then_some(Evidence { vector, seconds }))
    }
    pub fn turns(&self, samples: &[f32]) -> Result<Vec<Turn>> {
        let mut turns: Vec<Turn> = Vec::new();
        let mut start = 0;
        for end in self.cuts(samples)?.into_iter().chain([samples.len()]) {
            let mut evidence = self.vector(&samples[start..end])?;
            if let (Some((prev, _, Some(earlier))), Some(current)) = (turns.last(), &evidence) {
                if dot(&earlier.vector, &current.vector) >= 0.48 {
                    start = *prev;
                    turns.pop();
                    evidence = self.vector(&samples[start..end])?;
                }
            }
            turns.push((start, end, evidence));
            start = end;
        }
        Ok(turns)
    }
}

// Complete-linkage clustering of unit vectors with cosine dissimilarity.
// Cache the closest neighbor per row. A merge only increases distances, so
// rows not pointing at either merged cluster remain valid.
fn cluster(vectors: &[&[f32]], threshold: f32) -> Vec<usize> {
    let n = vectors.len();
    let mut distances = vec![f32::INFINITY; n * n];
    for i in 0..n {
        for j in 0..i {
            let d = 1.0 - dot(vectors[i], vectors[j]);
            distances[i * n + j] = d;
            distances[j * n + i] = d;
        }
    }
    fn nearest(row: &[f32]) -> usize {
        (1..row.len()).fold(0, |a, b| if row[b] < row[a] { b } else { a })
    }
    let mut labels: Vec<_> = (0..n).collect();
    if n < 2 {
        return labels;
    }
    let mut closest: Vec<_> = distances.chunks_exact(n).map(nearest).collect();
    loop {
        let mut pair = None;
        let mut best = threshold;
        for (i, &j) in closest.iter().enumerate() {
            let d = distances[i * n + j];
            if d < best {
                pair = Some((i, j));
                best = d
            }
        }
        let Some((a, b)) = pair else { break };
        for i in 0..n {
            if labels[i] == b {
                labels[i] = a
            }
            let d = distances[i * n + a].max(distances[i * n + b]);
            distances[i * n + a] = d;
            distances[a * n + i] = d;
            distances[i * n + b] = f32::INFINITY;
            distances[b * n + i] = f32::INFINITY;
        }
        for (i, x) in closest.iter_mut().enumerate() {
            if i == a || *x == a || *x == b {
                *x = nearest(&distances[i * n..(i + 1) * n]);
            }
        }
    }
    labels
}

fn refine(vectors: &[&[f32]], labels: &mut [usize]) {
    let mut groups = BTreeMap::<usize, Vec<usize>>::new();
    for (i, &id) in labels.iter().enumerate() {
        groups.entry(id).or_default().push(i)
    }
    let mut next = labels.len();
    for indices in groups.values().filter(|g| g.len() >= 4) {
        let samples: Vec<_> = indices.iter().map(|&i| vectors[i]).collect();
        let proposed = cluster(&samples, 0.60);
        let mut parts = BTreeMap::<usize, Vec<usize>>::new();
        for (i, &label) in proposed.iter().enumerate() {
            parts.entry(label).or_default().push(indices[i]);
        }
        if parts.len() < 2 || parts.values().any(|p| p.len() < 2) {
            continue;
        }
        let mut within = 1f32;
        let mut between = -1f32;
        for i in 0..samples.len() {
            for j in 0..i {
                let sim = dot(samples[i], samples[j]);
                if proposed[i] == proposed[j] {
                    within = within.min(sim)
                } else {
                    between = between.max(sim)
                }
            }
        }
        if within < 0.60 || between > 0.55 || within - between < 0.20 {
            continue;
        }
        for part in parts.values().skip(1) {
            for &i in part {
                labels[i] = next
            }
            next += 1;
        }
    }
}

pub fn assign(items: &[Option<Evidence>], room: bool) -> Vec<Option<usize>> {
    let mut raw = vec![None; items.len()];
    let valid: Vec<_> = items
        .iter()
        .enumerate()
        .filter_map(|(i, item)| item.as_ref().map(|x| (i, x)))
        .collect();
    let select = |min| {
        valid
            .iter()
            .copied()
            .filter(|(_, item)| item.seconds >= min)
            .collect::<Vec<_>>()
    };
    let mut anchors = select(0.85);
    if anchors.is_empty() {
        anchors = select(0.50)
    }
    if anchors.is_empty() {
        return raw;
    }
    if anchors.len() > MAX_ANCHORS {
        anchors = (0..MAX_ANCHORS)
            .map(|i| anchors[i * (anchors.len() - 1) / (MAX_ANCHORS - 1)])
            .collect();
    }
    let vectors: Vec<_> = anchors
        .iter()
        .map(|(_, item)| item.vector.as_slice())
        .collect();
    let mut labels = cluster(&vectors, 0.78);
    if room && anchors.len() >= 4 && anchors.iter().all(|(_, item)| item.seconds >= 0.85) {
        refine(&vectors, &mut labels);
    }
    let mut centers = BTreeMap::new();
    for ((i, item), label) in anchors.into_iter().zip(labels) {
        raw[i] = Some(label);
        let center = centers
            .entry(label)
            .or_insert_with(|| vec![0f32; item.vector.len()]);
        for (x, y) in center.iter_mut().zip(&item.vector) {
            *x += y * item.seconds.min(3.0)
        }
    }
    for center in centers.values_mut() {
        normalize(center);
    }
    for (i, item) in valid {
        if raw[i].is_some() {
            continue;
        }
        let mut best = (-2f32, 0);
        let mut second = -2f32;
        for (&id, center) in &centers {
            let score = dot(center, &item.vector);
            if score > best.0 {
                second = best.0;
                best = (score, id)
            } else {
                second = second.max(score)
            }
        }
        if best.0 >= 0.24 && best.0 - second >= 0.045 {
            raw[i] = Some(best.1)
        }
    }
    // Stable numbers follow the first appearance, including a short reply
    // preceding the first strong anchor. A short reply never creates a voice.
    let mut names = HashMap::new();
    for id in raw.iter_mut().flatten() {
        let next = names.len() + 1;
        *id = *names.entry(*id).or_insert(next)
    }
    raw
}

#[cfg(test)]
mod tests {
    use super::*;
    fn e(v: [f32; 3], seconds: f32) -> Option<Evidence> {
        Some(Evidence {
            vector: v.to_vec(),
            seconds,
        })
    }
    #[test]
    fn repeated_room_voices() {
        let x = [1., 0., 0.];
        let y = [0.32, (1f32 - 0.32 * 0.32).sqrt(), 0.];
        let turns = [e(x, 2.), e(x, 2.), e(y, 2.), e(x, 2.), e(y, 2.)];
        assert_eq!(assign(&turns, false), vec![Some(1); 5]);
        assert_eq!(assign(&turns, true), [1, 1, 2, 1, 2].map(Some));
        assert_eq!(assign(&turns[..4], true), vec![Some(1); 4]);
    }
    #[test]
    fn short_replies_need_an_anchor() {
        let x = [1., 0., 0.];
        let y = [0., 1., 0.];
        let z = [0., 0., 1.];
        let turns = [
            e(y, 0.4),
            e(x, 3.),
            e(y, 3.),
            e(z, 0.4),
            None,
            e(x, 0.6),
            e(x, 3.),
        ];
        assert_eq!(
            assign(&turns, false),
            [Some(1), Some(2), Some(1), None, None, Some(2), Some(2)]
        );
        assert_eq!(assign(&[None, e(y, 0.34)], true), vec![None, None]);
    }
}
