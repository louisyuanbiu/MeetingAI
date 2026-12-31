r"""Local verification for the two-color monitor test. No capture or upload.

Run runtime\python.exe -I -X utf8 tests\verify_real_desktop.py <recording-dir>.
Reads layout.json and each run's result.mp4. Writes verification.json.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np


FFMPEG = Path(__file__).resolve().parents[1] / "bin" / "ffmpeg.exe"
PALETTE = {1: (22, 73, 197), 2: (228, 98, 24)}
TOLERANCE = 35


def frames(path):
    # PPM preserves the native decoded dimensions of each frame. Avoid
    # re-sampling, frame-rate conversion or using the requested size as fact.
    with subprocess.Popen([
        FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-protocol_whitelist", "file,pipe", "-i", path, "-map", "0:v:0",
        "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-c:v", "ppm",
        "-f", "image2pipe", "pipe:1"
    ], stdout=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as p:
        while header := p.stdout.readline():
            if header.strip() != b"P6":
                raise ValueError("Unexpected FFmpeg frame header")
            width, height = map(int, p.stdout.readline().split())
            if p.stdout.readline().strip() != b"255":
                raise ValueError("Unexpected FFmpeg color depth")
            data = p.stdout.read(width * height * 3)
            yield np.frombuffer(data, np.uint8).reshape(height, width, 3)
        if p.wait() != 0:
            raise ValueError(f"Cannot decode {path.name}")


def rectangle(monitor):
    return (monitor["x"], monitor["y"], monitor["x"] + monitor["width"],
            monitor["y"] + monitor["height"])


def project(rect, canvas, size):
    x, y, right, bottom = canvas
    sx, sy = size[0] / (right - x), size[1] / (bottom - y)
    return [round((a - b) * c) for a, b, c in zip(rect, (x, y, x, y), (sx, sy, sx, sy))]


def color_mask(channels, rgb):
    selected = np.ones(channels[0].shape, dtype=bool)
    for c, target in zip(channels, rgb):
        selected &= c >= max(0, target - TOLERANCE)
        selected &= c <= min(255, target + TOLERANCE)
    return selected


def composite_reference(rects, canvas, size):
    """Scale an independent, perfectly aligned pair of solid rectangles in memory.

    This never reads or edits the recording. Only the composite can have a
    shared seam. A single-display test always checks every pixel against zero.
    """
    x, y, right, bottom = canvas
    width, height = right-x, bottom-y
    if len(rects) != 2 or width * height > 40_000_000:
        return None
    source = np.zeros((height, width, 4), dtype=np.uint8)
    for k, (l, t, r, b) in rects.items():
        source[t-y:b-y, l-x:r-x, :3] = PALETTE[k][::-1]
    def pipe(args, data):
        return subprocess.run([FFMPEG, "-nostdin", "-v", "error", *args, "pipe:1"],
                              input=data, check=True, capture_output=True, timeout=15,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    w, h = size
    encoded = pipe(["-f","rawvideo","-pix_fmt","bgr0","-s",f"{width}x{height}",
                    "-i","pipe:0","-frames:v","1","-vf",f"scale={w}:{h}:flags=fast_bilinear,setsar=1",
                    "-c:v","libx264","-preset","ultrafast","-tune","zerolatency","-threads:v","3",
                    "-pix_fmt","yuv420p","-g","20","-crf","21","-maxrate","6M","-bufsize","12M",
                    "-f","h264"], source.tobytes())
    rgb = pipe(["-f","h264","-i","pipe:0","-frames:v","1","-pix_fmt","rgb24","-f","rawvideo"], encoded)
    return np.frombuffer(rgb, np.uint8).reshape(h,w,3)


def seam_map(reference, regions, k):
    if reference is None:
        return None
    x1,y1,x2,y2 = regions[k]
    l,t,r,b = regions[3-k]
    predicted = color_mask(np.moveaxis(reference[y1:y2,x1:x2],-1,0), PALETTE[3-k])
    # Never account for any pixel farther than one pixel from the other
    # display's expected footprint, even if the reference were to include it.
    yy,xx = np.ogrid[y1:y2,x1:x2]
    return predicted & (xx >= l-1) & (xx < r+1) & (yy >= t-1) & (yy < b+1)


def measure(frame, monitor_id, region, seam=None):
    x1, y1, x2, y2 = region
    crop = frame[y1:y2, x1:x2]
    h, w, _ = crop.shape
    rgb = np.moveaxis(crop, -1, 0)
    own = int(color_mask(rgb, PALETTE[monitor_id]).sum())
    match = color_mask(rgb, PALETTE[3 - monitor_id])
    other = int(match.sum())
    unexplained = other if seam is None else int(np.count_nonzero(match & ~seam))
    r, g, b = rgb
    # The test cards have a thin white inset border. Look near each edge
    # for a continuous light line, excluding corners and title decorations.
    light = (r > 125) & (g > 145) & (b > 125)
    inset = max(3, round(.04 * h))
    xs = slice(w // 8, -w // 8)
    ys = slice(h // 8, -h // 8)
    edges = [light[ys, :inset].mean(0).max(), light[:inset, xs].mean(1).max(),
             light[ys, -inset:].mean(0).max(), light[-inset:, xs].mean(1).max()]
    # Measure the moving fill area, independently on each screen.
    bar = crop[int(.80 * h):int(.89 * h), int(.10 * w):int(.90 * w)]
    fill = int(np.count_nonzero((bar[..., 0] > 215) & (bar[..., 1] > 215) &
                                (bar[..., 2] > 215)))
    return (own / (w * h), other, *edges, fill, unexplained)


def summarize(samples, region, seam=None):
    data = np.array(samples)
    other = data[:, 1]
    edges = data[:, 2:6].min(axis=0)
    area = (region[2]-region[0]) * (region[3]-region[1])
    threshold = max(5, int(area * .0001))
    changes = int(np.count_nonzero(np.abs(np.diff(data[:, 6])) > threshold))
    swing = int(np.ptp(data[:, 6]))
    enough_movement = changes >= 2 and swing > threshold * 4
    footprint = None
    if seam is not None and np.any(seam):
        y,x = np.where(seam)
        footprint = [int(x.min())+region[0],int(y.min())+region[1],
                     int(x.max())+region[0]+1,int(y.max())+region[1]+1]
    return {
        "rect_xyxy": region, "pixels_per_frame": area,
        "min_own_color_fraction": round(float(data[:, 0].min()), 5),
        "other_color_pixels_total": int(other.sum()),
        "other_color_pixels_peak": int(other.max()),
        "frames_with_other_color": int(np.count_nonzero(other)),
        "zero_other_color": bool(other.max()==0),
        "reference_seam_xyxy": footprint,
        "reference_seam_pixels_per_frame": 0 if seam is None else int(seam.sum()),
        "other_color_outside_reference_seam": int(data[:,7].sum()),
        "min_white_line_fraction": dict(zip(("left", "top", "right", "bottom"),
                                            edges.round(4).tolist())),
        "progress_changes": changes, "progress_pixel_swing": swing,
        "passed": bool(data[:, 0].min() >= .70 and edges.min() >= .65 and
                       data[:,7].max() == 0 and enough_movement),
    }


def check(path, ids, monitors):
    rects = {k: rectangle(monitors[k]) for k in ids}
    canvas = [func(parts) for func, parts in zip((min, min, max, max), zip(*rects.values()))]
    width, height = canvas[2] - canvas[0], canvas[3] - canvas[1]
    scale = min(1, 1920 / width, 1080 / height)
    expected = [max(2, 2 * round(s * scale / 2)) for s in (width, height)]
    samples = {k: [] for k in ids}
    size = None
    for frame in frames(path):
        h, w, _ = frame.shape
        if size is None:
            size = [w, h]
            regions = {k: project(rects[k], canvas, size) for k in ids}
            reference = composite_reference(rects, canvas, size) if size == expected else None
            seams = {k: seam_map(reference, regions, k) for k in ids}
        if [w, h] != size:
            raise ValueError("Unexpected video size change")
        for k in ids:
            samples[k].append(measure(frame, k, regions[k], seams[k]))
    if size is None:
        raise ValueError("No decoded frames")
    details = {k: summarize(samples[k], regions[k], seams[k]) for k in ids}
    count = len(samples[ids[0]])
    return {
        "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source_xyxy": canvas, "expected_size": expected, "decoded_size": size,
        "frames": count, "monitors": details,
        "passed": size == expected and count >= 10 and all(s["passed"] for s in details.values()),
    }


def verify(root):
    layout = json.loads((root / "layout.json").read_text(encoding="utf-8-sig"))
    monitors = {int(m["id"]): m for m in layout["monitors"]}
    expected = {"desktop": [1, 2], "display1": [1], "display2": [2]}
    if monitors.keys() != PALETTE.keys():
        raise ValueError("The test requires DISPLAY1 and DISPLAY2")
    results = {}
    for run in layout["runs"]:
        key = run["id"].lower()
        path = (root / run["folder"] / "result.mp4").resolve()
        if not path.is_relative_to(root) or key in results:
            raise ValueError("Invalid test run")
        results[key] = check(path, expected[key], monitors)
        print(key, json.dumps(results[key], ensure_ascii=False), flush=True)
    passed = results.keys() == expected.keys() and all(r["passed"] for r in results.values())
    output = {"palette_rgb": PALETTE, "max_channel_error": TOLERANCE, "passed": passed, "runs": results}
    (root / "verification.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    return passed


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("folder", type=Path)
    raise SystemExit(0 if verify(args.parse_args().folder.resolve()) else 1)
