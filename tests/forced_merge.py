r"""Run with runtime\python.exe -I -B -X utf8 tests\forced_merge.py.

Use the real offline model on two short, synthetic transcript chunks. Print the
intermediate model output and final minutes, then report regressions. No live
audio, meeting files or persistent sessions are used.
"""

from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch

import minutes

TESTS = Path(__file__).resolve().parent
TEXT = runpy.run_path(str(TESTS / "test_minutes.py"))["SPEAKERS"] + """- [00:01:33] 发言人2　我更正一下，我负责的修复补丁改到周二下午提交，请以这个时间为准。
- [00:01:46] 发言人3　下一次评审日期还没定，等大家确认。
"""


def split(records):
    # Only the original transcript is split. Merge both lists of highlights
    # in one call, just as for a long recording of two chunks.
    return [records[:3], records[3:]] if not records[0].kind else [records]


def main():
    infer = minutes.infer

    def traced(folder, prompt):
        print(prompt.split("<|im_start|>user")[-1], flush=True)
        value = infer(folder, prompt)
        print(value, flush=True)
        return value

    with tempfile.TemporaryDirectory(prefix="多段测试 ", dir=TESTS) as tmp:
        path = Path(tmp)
        (path / "transcript.md").write_text(TEXT, encoding="utf-8")
        (path / "draft.md").write_text("摘录", encoding="utf-8")
        with patch.object(minutes, "chunks", side_effect=split), patch.object(minutes, "infer", side_effect=traced):
            rc = minutes.run(path)
        report = (path / "会议纪要.md").read_text(encoding="utf-8")
        print(report)

    decisions = report.partition("## 已定事项")[2].partition("\n## ")[0]
    actions = report.partition("## 后续行动")[2].partition("\n## ")[0]
    checks = {
        "模型成功运行": rc == 0,
        "开场议题未归入决策": "[00:00:01]" not in decisions,
        "灰度发布决定": "[00:01:17] 发言人2" in decisions and "周五" in decisions,
        "发言人1转述小张的任务": "[00:00:23] 发言人1" in actions and "小张" in actions,
        "本人发送缺陷清单": "[00:01:00] 我" in actions and "小王" in actions,
        "发言人2改为周二下午提交": "[00:01:33] 发言人2" in actions and "周二下午" in actions,
        "已删除旧期限": "周二上午" not in report,
        "发言人3的待确认事项": "[00:01:46] 发言人3" in report,
    }
    for name, ok in checks.items():
        print("通过" if ok else "未通过", name)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
