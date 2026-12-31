"""Anonymous diarization for app audio or a room microphone. No speaker database."""
from dataclasses import dataclass

import numpy as np
import sherpa_onnx as sherpa
from model_paths import native_path

RATE = 16000
WINDOW = 10 * RATE
STEP = 270
OFFSET = 495
MAX_ANCHORS = 1536


@dataclass(frozen=True)
class Evidence:
    vector: np.ndarray
    seconds: float


class Diarizer:
    def __init__(self, models):
        segment = models / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
        speaker = models / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
        if not segment.is_file() or not speaker.is_file():
            raise FileNotFoundError("缺少本地说话人模型")
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(segment), opts, providers=["CPUExecutionProvider"])
        config = sherpa.SpeakerEmbeddingExtractorConfig(model=native_path(speaker), num_threads=1)
        self.extractor = sherpa.SpeakerEmbeddingExtractor(config)

    def cuts(self, samples):
        """Search for handoffs inside a single Silero utterance, not just after pauses."""
        n = len(samples)
        if n < 1.15 * RATE:
            return []
        span = max(0, n - WINDOW)
        count = 1 + (span + 4*RATE - 1) // (4*RATE)
        starts = np.linspace(0, span, count, dtype=int)
        candidates = []
        for offset in starts:
            window = samples[offset:offset + WINDOW]
            logits = self.model.run(None, {"x": window[None, None, :]})[0][0]
            # Pyannote powerset. Index 0 is silence, 1..3 are single speakers,
            # 4..6 are overlaps. Indices are local to this window only.
            labels = logits.argmax(axis=1)
            ix = np.flatnonzero((labels > 0) & (labels <= 3))
            if not len(ix):
                continue
            runs = []
            for group in np.split(ix, np.flatnonzero(np.diff(labels[ix])) + 1):
                if len(group) * STEP < RATE * 0.25:
                    continue
                who = labels[group[0]]
                left, right = group[0]*STEP + OFFSET, group[-1]*STEP + OFFSET
                if runs and runs[-1][0] == who:
                    runs[-1] = (who, runs[-1][1], right)
                else:
                    runs.append((who, left, right))
            for prev, nxt in zip(runs, runs[1:]):
                cut = int((prev[2] + nxt[1]) // 2)
                if cut < RATE * 0.45 or len(window)-cut < RATE * 0.45:
                    continue
                # Prefer the window in which this change is furthest from an edge.
                candidates.append((abs(cut - len(window)/2), int(offset)+cut))
        chosen = []
        for _, cut in sorted(candidates):
            if all(abs(other-cut) > RATE * 0.55 for other in chosen):
                chosen.append(cut)
        return sorted(chosen)

    def vector(self, samples):
        # Ignore long quiet tails. Represent long monologues using several
        # locations while keeping extraction cost bounded.
        frame = RATE // 50
        parts = samples[:len(samples)//frame*frame].reshape(-1, frame)
        if not len(parts):
            return None
        energy = np.abs(parts).mean(axis=1)
        active = np.flatnonzero(energy > max(0.00012, float(energy.max()) * 0.024))
        seconds = len(active) * frame / RATE
        if seconds < 0.32:
            return None
        clip = samples[max(0, active[0]-3)*frame:(active[-1]+4)*frame]
        if len(clip) > RATE * 9:
            clip = np.concatenate([clip[i:i+RATE*3] for i in
                                   np.linspace(0, len(clip)-RATE*3, 3, dtype=int)])
        stream = self.extractor.create_stream()
        stream.accept_waveform(RATE, clip)
        stream.input_finished()
        if not self.extractor.is_ready(stream):
            return None
        vector = np.asarray(self.extractor.compute(stream), dtype=np.float32)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm < 1e-6:
            return None
        return Evidence(vector / norm, seconds)

    def turns(self, samples):
        edges = [0, *self.cuts(samples), len(samples)]
        result = []
        for start, end in zip(edges, edges[1:]):
            evidence = self.vector(samples[start:end])
            # Rejoin a false handoff when both sides clearly match.
            if result and evidence is not None and result[-1][2] is not None:
                earlier = result[-1][2]
                if earlier.vector @ evidence.vector >= .48:
                    start = result.pop()[0]
                    evidence = self.vector(samples[start:end])
            result.append((start, end, evidence))
        return result


def _refine_room_groups(vectors, labels):
    """Split similar room voices only when there is repeatable evidence for each."""
    labels = np.asarray(labels, dtype=int).copy()
    next_id = int(labels.max()) + 1
    for group in np.unique(labels):
        indices = np.flatnonzero(labels == group)
        if len(indices) < 4:
            continue
        samples = vectors[indices]
        tighter = sherpa.FastClustering(sherpa.FastClusteringConfig(threshold=.60))
        proposed = np.asarray(tighter(samples))
        parts, counts = np.unique(proposed, return_counts=True)
        # No single utterance, however different, creates a new speaker here.
        if len(parts) < 2 or counts.min() < 2:
            continue
        # All anchors must agree. Reject a split when even the closest pair
        # across the boundary competes with the weakest match on either side.
        different = proposed[:, None] != proposed
        similarity = samples @ samples.T
        within = similarity[~different].min()
        between = similarity[different].max()
        if within < .60 or between > .55 or within - between < .20:
            continue
        for part in parts[1:]:
            labels[indices[proposed == part]] = next_id
            next_id += 1
    return labels.tolist()


def assign(evidence, *, room=False):
    """Cluster the entire meeting, then number speakers by first appearance."""
    valid = [i for i, item in enumerate(evidence) if item is not None]
    if not valid:
        return [None] * len(evidence)
    anchors = [i for i in valid if evidence[i].seconds >= .85]
    if not anchors:
        anchors = [i for i in valid if evidence[i].seconds >= .50]
    if not anchors:
        return [None] * len(evidence)
    # Bound the pairwise clustering matrix even in exceptionally long meetings.
    if len(anchors) > MAX_ANCHORS:
        anchors = [anchors[i] for i in np.linspace(0, len(anchors)-1, MAX_ANCHORS, dtype=int)]
    vectors = np.stack([evidence[i].vector for i in anchors])
    if len(anchors) == 1:
        labels = [0]
    else:
        cluster = sherpa.FastClustering(sherpa.FastClusteringConfig(threshold=.78))
        labels = cluster(vectors)
        if room and len(anchors) >= 4 and all(evidence[i].seconds >= .85 for i in anchors):
            labels = _refine_room_groups(vectors, labels)
    raw = dict(zip(anchors, labels))
    centers = {}
    for i, label in raw.items():
        item = evidence[i]
        centers[label] = centers.get(label, 0) + item.vector * min(3.0, item.seconds)
    ids = list(centers)
    matrix = np.stack([v / max(1e-6, np.linalg.norm(v)) for v in centers.values()])
    for i in valid:
        if i in raw:
            continue
        # A very short reply can borrow a number from stronger evidence,
        # but cannot introduce a new identity by itself.
        scores = matrix @ evidence[i].vector
        j = int(np.argmax(scores))
        if scores[j] >= .24 and (len(ids) == 1 or scores[j] - np.partition(scores, -2)[-2] >= .045):
            raw[i] = ids[j]
    names = {}
    return [names.setdefault(raw[i], len(names)+1) if i in raw else None for i in range(len(evidence))]
