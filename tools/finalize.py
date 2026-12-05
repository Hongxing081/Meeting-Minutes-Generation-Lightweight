"""收尾：把 captures/live-state.json 整理成最终纪要文件

用途：管线被强制结束（没有走 Ctrl+C）时，用这个把状态标记为 stopped，
并生成 live-report.md / live-transcript.md，避免界面一直显示「录制中」。

跑法： C:\\Windows\\py.exe tools\\finalize.py
"""

import json
import os
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import paths  # noqa: E402

ROOT = paths.APP_DIR
CAP = paths.CAP
STATE = os.path.join(CAP, "live-state.json")

if not os.path.exists(STATE):
    print("没有 live-state.json，先跑一次采集")
    raise SystemExit(1)

with open(STATE, encoding="utf-8") as f:
    state = json.load(f)

state["status"] = "stopped"
state["stoppedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
with open(STATE, "w", encoding="utf-8") as f:
    json.dump(state, f, ensure_ascii=False)

segments = state.get("segments", [])
highlights = state.get("highlights", [])
elapsed = state.get("elapsed", 0)


def stamp(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


md = os.path.join(CAP, "live-transcript.md")
with open(md, "w", encoding="utf-8") as f:
    f.write(f"# 会议实时记录 · {state.get('startedAt', '')}\n\n")
    f.write(f"- 音频设备：{state.get('device', '')}\n- 模型：{state.get('model', '')}（本地 CPU）\n")
    f.write(f"- 采集时长：{elapsed:.0f} 秒\n- 转写条数：{len(segments)}\n\n")
    f.write("| 时间 | 转写内容 |\n| --- | --- |\n")
    for s in segments:
        f.write(f"| {stamp(s['t'])} | {s['text']} |\n")

report = os.path.join(CAP, "live-report.md")
with open(report, "w", encoding="utf-8") as f:
    f.write("# 会议记录报告\n\n")
    f.write(f"- 开始：{state.get('startedAt', '')}\n- 结束：{state['stoppedAt']}\n")
    f.write(f"- 采集时长：{elapsed:.0f} 秒（{elapsed / 60:.1f} 分钟）\n")
    f.write(f"- 转写条数：{len(segments)}\n- 关键截图：{len(highlights)} 张\n")
    f.write(f"- 音频文件：live-transcript.wav\n\n")
    f.write("## 转写全文\n\n")
    for s in segments:
        f.write(f"- **{stamp(s['t'])}** {s['text']}\n")
    f.write("\n## 关键截图\n\n")
    for h in highlights:
        f.write(f"- `{h.get('stamp', '')}` `{h['file']}` — {h.get('note', '')}\n")

print(f"已收尾：{elapsed:.0f}s / {len(segments)} 条转写 / {len(highlights)} 张关键截图")
print("报告：", report)
print("转写：", md)
