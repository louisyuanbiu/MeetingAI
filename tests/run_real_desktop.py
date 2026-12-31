"""On-demand monitor check for this installation. Run with --record-cards."""
from pathlib import Path
import datetime
import hashlib
import html
import json
import os
import subprocess
import sys

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
BIN = ROOT / 'bin'
FFMPEG = BIN / "ffmpeg.exe"
NAMES = {"desktop": "整个桌面", "display1": "只录屏幕 1", "display2": "只录屏幕 2"}


def run(*args, timeout=60):
    p = subprocess.run(list(map(str, args)), cwd=ROOT, capture_output=True, timeout=timeout,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    out = (p.stdout + p.stderr).decode("utf-8", errors="replace").strip()
    if p.returncode:
        raise RuntimeError(out or f"{Path(args[0]).name} exited with {p.returncode}")
    return out


def capture():
    exe = TESTS / 'RealDesktopTest.exe'
    src = exe.with_suffix(".cs")
    if not exe.exists() or exe.stat().st_mtime_ns < src.stat().st_mtime_ns:
        run(Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
            "/nologo", "/codepage:65001", "/utf8output", "/optimize+", "/platform:x64",
            "/win32manifest:src/app.manifest", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
            "/r:System.Web.Extensions.dll", f"/out:{exe}", src)
    print("双屏测试会暂时显示两张测试卡，约 12 秒。请保持亮屏，不采集声音。", flush=True)
    receipt = run(exe, "--record-cards", timeout=38)
    print(receipt, flush=True)
    dest = Path(next(line[7:] for line in receipt.splitlines() if line.startswith("Output "))).resolve()
    if dest.parent != TESTS or not dest.name.startswith('real-desktop-'):
        raise RuntimeError("Unexpected test path")
    (dest / "capture.txt").write_text(receipt + "\nMeetingAI.exe SHA256  " +
        hashlib.sha256((BIN/"MeetingAI.exe").read_bytes()).hexdigest(), encoding="utf8")
    return dest


def report(root):
    layout = json.loads((root / "layout.json").read_text(encoding="utf-8-sig"))
    result = json.loads((root / "verification.json").read_text(encoding="utf8"))
    stamp = datetime.datetime.fromtimestamp((root/"layout.json").stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    passed = result["passed"]
    title = "双屏完整录入，单屏隔离通过" if passed else "双屏实录需要复核"
    desc = "整个桌面保留了两块屏幕的动态画面。两段单屏录像逐帧检查，均未检出另一块屏幕的测试底色。" if passed else "请查看未通过的项目和对应录像。"
    details = "　".join("屏幕 {id}　{width} × {height}　位置 ({x}, {y})".format(**m) for m in layout["monitors"])
    body = []
    for key, caption in NAMES.items():
        r = result["runs"][key]
        wh = " × ".join(map(str, r["decoded_size"]))
        text = "通过" if r["passed"] else "请复核"
        readings = []
        notes = []
        if key=="desktop":
            x1,y1,x2,y2 = r["source_xyxy"]
            notes.append(f"两屏合起来是 {x2-x1} × {y2-y1} 像素，录像等比例缩小。两屏尺寸或位置不同形成的空白区域会显示为黑色。")
        else:
            notes.append("单屏逐帧检查全部像素，包含四周边缘。只要检出另一屏的测试底色，即判为需要复核。")
        for k, d in r["monitors"].items():
            label = "屏幕 " + html.escape(k)
            outside = d["other_color_outside_reference_seam"]
            raw = d["other_color_pixels_total"]
            if key=="desktop" and raw and not outside:
                x1,y1,x2,y2=d["reference_seam_xyxy"]
                notes.append(f"{label}区域共检出 {raw:,} 个另一屏的底色像素，全部位于接缝的 {min(x2-x1,y2-y1)} 像素宽区域。"
                             "用边界准确对齐的两块纯色图按相同参数缩小和编码，在同一位置复现了该偏差。")
            readings.append(f'<tr><td>{label}</td><td>{d["progress_changes"]} 次</td>'
                f'<td>{min(d["min_white_line_fraction"].values()):.1%}</td>'
                f'<td>{raw:,}</td><td>{outside:,}</td></tr>')
        body.append(f'''<section><h2>{caption}　<small>{text}</small></h2>
        <p>{wh}　·　{r["frames"]} 帧　·　<a href="{key}/result.mp4">打开录像</a></p>
        <video muted playsinline controls preload="metadata" poster="{key}/preview.png" src="{key}/result.mp4"></video>
        <p>{" ".join(notes)}</p>
        <div><table><thead><tr><th>检查区域</th><th>进度变化</th><th>四边最低覆盖率</th>
        <th>另一屏底色像素总数</th><th>无法由缩放解释的像素</th></tr></thead><tbody>{"".join(readings)}</tbody></table></div></section>''')
        print(f'{caption}  {text}  {wh}  {r["frames"]} 帧  '
              f'另一底色像素 {sum(d["other_color_pixels_total"] for d in r["monitors"].values())}', flush=True)
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>会议录音笔 · 双屏实录</title>
    <style>body{background:#f3f7f7;color:#122d35;font:16px/1.65 "Microsoft YaHei UI",sans-serif;margin:32px auto;padding:0 20px;max-width:960px}
    a,small{color:#007765}small{font-size:15px}h1,h2,p{margin:6px 0}p{color:#435d65}
    section{background:white;border:1px solid #d6e4e5;padding:20px;border-radius:16px;margin:22px 0}
    video{display:block;width:100%;max-height:500px;background:#111b23;margin:14px 0}div{overflow:auto}
    table{border-collapse:collapse;min-width:685px;margin-top:14px;width:100%;font-size:14px;text-align:left}
    th,td{padding:8px;border-bottom:1px solid #dce6e8}th{background:#f5f8f9}</style>
    ''' + f'''<header>会议录音笔　/　{stamp}<h1>{title}</h1><p>{desc}</p><p>{details}</p></header>
    {"".join(body)}<h2>怎样判断是否串屏</h2><p>使用已安装录音笔的屏幕录制组件，分别实录三次，不接入麦克风。
    画面中的测试卡显示在实体屏幕上，屏幕 1 为蓝色，屏幕 2 为橙色。原始录像转为 MP4 时保留原视频流。
    逐帧核对两屏的位置、边框和进度条，并统计每个区域中另一屏的底色像素。为容纳视频压缩色差，RGB 每个通道允许相差 35。
    双屏录像仅对与独立对照图逐像素吻合、且距离两屏接缝不超过一像素的缩放偏差单独计数。此规则不适用于单屏录像。
    结果仅适用于本次显示器布局与测试时段。<a href="verification.json">查看校验数据</a></p></html>'''
    (root/"双屏实录报告.html").write_text(page,encoding="utf8")
    print(root/"双屏实录报告.html", flush=True)
    return passed


def check(dest):
    for key in NAMES:
        p = dest/key
        run(FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-i", p/"screen.mkv",
            "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart", p/"result.mp4")
        run(FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-ss", "1.1", "-i",
            p/"result.mp4", "-frames:v", "1", "-update", "1", p/"preview.png")
    verify = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TESTS/"verify_real_desktop.py"), str(dest)],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    if not (dest/"verification.json").is_file():
        raise RuntimeError(verify.stderr.decode("utf8", errors="replace"))
    return report(dest) and verify.returncode == 0


if __name__=="__main__":
    if sys.argv[1:] != ["--record-cards"]:
        raise SystemExit("Use --record-cards to explicitly run the two-monitor recording test.")
    try:
        raise SystemExit(0 if check(capture()) else 1)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
