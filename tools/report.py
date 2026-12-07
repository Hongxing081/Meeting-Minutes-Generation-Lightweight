"""会议报告生成器

输入：captures/live-state.json（采集管线产出）+ tools/glossary.json（术语表）
输出：captures/report.html（自包含，截图内嵌，可直接打印 PDF）
      captures/report.md  （Markdown 版）

做的事：
  1) 术语校正：高置信度错误按术语表自动修正，并逐条记录替换次数与例句
  2) 幻觉过滤：剔除模型复读提示词、循环重复的假段落
  3) 摘要：按 5 分钟分块做抽取式摘要（不编造，只摘原文里信息量高的句子）
  4) 待确认清单：低置信度疑点只提示不改，交人工判断是否准确

跑法： C:\\Windows\\py.exe tools\\report.py
"""

import base64
import json
import os
import re
import sys
from collections import Counter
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
GLOSSARY = os.path.join(paths.TOOLS_DIR, "glossary.json")
OUT_HTML = os.path.join(CAP, "report.html")
OUT_MD = os.path.join(CAP, "report.md")

MAX_IMG_W = 900
JPEG_Q = 72

with open(GLOSSARY, encoding="utf-8") as f:
    G = json.load(f)
if not os.path.exists(STATE):
    print("还没有会议数据（captures/live-state.json 不存在），请先录制一场。")
    sys.exit(0)
with open(STATE, encoding="utf-8") as f:
    state = json.load(f)

segments = state.get("segments", [])
shots = state.get("highlights", [])
elapsed = state.get("elapsed", 0)

# 说话人编号 → 名字（来自采集管线写入的 speakers）
SPK_NAMES = {int(x.get("id", 0)): x.get("name", "") for x in (state.get("speakers") or [])}


def spk_name(seg):
    sid = seg.get("spk") or 0
    if not sid:
        return ""
    return SPK_NAMES.get(int(sid)) or f"发言人{int(sid)}"


def stamp(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


# ---------------- 1. 幻觉过滤 ----------------
HALLU_PATTERNS = [p for item in G["suggest"] for p in item["wrong"] if "普通话" in p or "术语" in p]


def is_hallucination(text):
    if any(p in text for p in HALLU_PATTERNS):
        return True
    # 同一短句在一条里重复 3 次以上
    for unit in re.findall(r"[^，,。.？?！!]{4,12}", text):
        if text.count(unit) >= 3:
            return True
    return False


kept, dropped = [], []
for s in segments:
    (dropped if is_hallucination(s["text"]) else kept).append(s)

# ---------------- 1.5 拼音词库匹配（先做，能抓到没穷举的同音错字） ----------------
sys.path.insert(0, paths.TOOLS_DIR)
lex_terms, lex_block = [], []
lex_hits = {}
try:
    from lexicon_fix import build_index, fix_text, load_lexicon

    lex_terms, lex_block = load_lexicon()
    lex_max = max(len(t["proper"] if isinstance(t, dict) else t) for t in lex_terms)
    lex_index = build_index(lex_terms, fuzzy=False)
    for s in kept:
        new_text, changes = fix_text(s["text"], lex_index, lex_max, lex_block)
        if changes:
            for wrong, right in changes:
                key = (wrong, right)
                if key not in lex_hits:
                    lex_hits[key] = {"count": 0, "examples": []}
                lex_hits[key]["count"] += 1
                if len(lex_hits[key]["examples"]) < 2:
                    lex_hits[key]["examples"].append((s["t"], s["text"]))
            s["text"] = new_text
except Exception as err:  # noqa: BLE001
    print(f"[警告] 拼音词库未生效：{err}")

# ---------------- 2. 术语校正（规则表） ----------------
corrections = []  # {wrong, right, count, note, confidence, source, examples}
for (wrong, right), info in sorted(lex_hits.items(), key=lambda kv: -kv[1]["count"]):
    corrections.append({
        "wrong": wrong,
        "right": right,
        "count": info["count"],
        "note": "拼音匹配（同音纠错）",
        "confidence": 0.9,
        "source": "拼音词库",
        "examples": info["examples"],
    })

for rule in G["auto"]:
    if not rule.get("right"):
        continue
    total = 0
    examples = []
    for s in kept:
        hit = False
        for w in rule["wrong"]:
            if w and w in s["text"]:
                total += s["text"].count(w)
                if len(examples) < 2:
                    examples.append((s["t"], s["text"]))
                s["text"] = s["text"].replace(w, rule["right"])
                hit = True
        if hit:
            continue
    if total:
        corrections.append({
            "wrong": "／".join(rule["wrong"][:3]),
            "right": rule["right"],
            "count": total,
            "note": rule.get("note", ""),
            "confidence": rule.get("confidence", 0),
            "source": "规则表",
            "examples": examples,
        })
corrections.sort(key=lambda x: -x["count"])

# ---------------- 3. 待确认清单 ----------------
suggestions = []
for rule in G["suggest"]:
    hits = []
    for s in kept:
        for w in rule["wrong"]:
            if w and w in s["text"]:
                hits.append((s["t"], s["text"]))
                break
    if hits:
        suggestions.append({
            "wrong": "／".join(rule["wrong"][:3]),
            "right": rule["right"],
            "note": rule.get("note", ""),
            "confidence": rule.get("confidence", 0),
            "count": len(hits),
            "examples": hits[:2],
        })
suggestions.sort(key=lambda x: -x["count"])

# ---------------- 4. 抽取式摘要（每 5 分钟） ----------------
TERMS = [
    "测头", "表面形貌测头", "波长", "多波长", "单波长", "光路", "耦合器", "波分复用器",
    "汇聚透镜", "准直", "被测物", "参考镜", "载波", "调制器", "光电探测器", "干涉",
    "共模", "纳米", "微米", "台阶高度", "封装", "环形器", "菲涅尔",
]


def score(text):
    return sum(text.count(t) for t in TERMS)


blocks = {}
for s in kept:
    blocks.setdefault(int(s["t"] // 300), []).append(s)

summary_blocks = []
for b in sorted(blocks):
    lines = sorted(blocks[b], key=lambda s: -score(s["text"]))[:3]
    lines.sort(key=lambda s: s["t"])
    if lines:
        summary_blocks.append({"start": b * 300, "lines": lines})

# ---------------- 5. 指标 ----------------
term_counter = Counter()
for s in kept:
    for t in TERMS:
        term_counter[t] += s["text"].count(t)
top_terms = [k for k, v in term_counter.most_common(12) if v > 0]
cjk = sum(len(re.findall(r"[\u4e00-\u9fff]", s["text"])) for s in kept)

metrics = [
    ("采集时长", f"{elapsed / 60:.1f}", "分钟"),
    ("有效转写", str(len(kept)), "条"),
    ("剔除幻觉段", str(len(dropped)), "条"),
    ("自动校正", str(sum(c["count"] for c in corrections)), "处"),
    ("待确认术语", str(len(suggestions)), "组"),
    ("说话人数", str(state.get("speakerCount") or 0), "人"),
    ("关键截图", str(len(shots)), "张"),
    ("转写字数", str(cjk), "字"),
]


def img_data_uri(path):
    try:
        from PIL import Image
    except ImportError:
        with open(path, "rb") as f:
            return "data:image/png;base64," + base64.b64encode(f.read()).decode()
    with Image.open(path) as im:
        im = im.convert("RGB")
        if im.width > MAX_IMG_W:
            im = im.resize((MAX_IMG_W, int(im.height * MAX_IMG_W / im.width)))
        import io

        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=JPEG_Q)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------------- 6. Markdown ----------------
md = []
md.append("# 会议记录报告\n")
md.append(f"- 开始：{state.get('startedAt', '')}　结束：{state.get('stoppedAt', state.get('updatedAt', ''))}")
md.append(f"- 音频来源：{state.get('device', '')}（WASAPI loopback）　转写模型：{state.get('model', '')}（本地 CPU）")
md.append(f"- 会议时长：{elapsed / 60:.1f} 分钟　有效转写：{len(kept)} 条　关键截图：{len(shots)} 张\n")
md.append("## 一、阶段摘要（抽取原文，未经改写）\n")
for blk in summary_blocks:
    md.append(f"**{stamp(blk['start'])} 起**")
    for s in blk["lines"]:
        md.append(f"- `{stamp(s['t'])}` {s['text']}")
    md.append("")
md.append("## 二、自动校正的术语\n")
md.append("| 原识别 | 校正为 | 处数 | 来源 | 置信度 | 说明 |")
md.append("| --- | --- | --- | --- | --- | --- |")
for c in corrections:
    md.append(
        f"| {c['wrong']} | {c['right']} | {c['count']} | {c.get('source', '规则表')} | "
        f"{int(c['confidence'] * 100)}% | {c['note']} |"
    )
md.append("")
md.append("## 三、待人工确认的疑点\n")
md.append("| 原识别 | 建议 | 出现 | 置信度 | 说明 |")
md.append("| --- | --- | --- | --- | --- |")
for s in suggestions:
    md.append(f"| {s['wrong']} | {s['right']} | {s['count']} 处 | {int(s['confidence'] * 100)}% | {s['note']} |")
md.append("")
md.append("## 四、关键截图\n")
for h in shots:
    md.append(f"### {h.get('stamp', '')} （{stamp(h['t'])}）")
    md.append(f"![关键帧]({h['file']})\n")
md.append("## 五、全文转写\n")
for s in kept:
    nm = spk_name(s)
    who = f"【{nm}】" if nm else ""
    md.append(f"- **{stamp(s['t'])}** {who}{s['text']}")
if dropped:
    md.append("\n## 六、已剔除的幻觉段（模型复读提示词）\n")
    for s in dropped:
        md.append(f"- ~~{stamp(s['t'])} {s['text']}~~")

with open(OUT_MD, "w", encoding="utf-8") as f:
    f.write("\n".join(md))

# ---------------- 7. HTML（自包含） ----------------
def esc(x):
    return (str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


metric_html = "".join(
    f'<div class="m"><div class="k">{k}</div><div class="v">{v}<small>{u}</small></div></div>'
    for k, v, u in metrics
)

summary_html = ""
for blk in summary_blocks:
    items = "".join(f"<li><code>{stamp(s['t'])}</code> {esc(s['text'])}</li>" for s in blk["lines"])
    summary_html += f'<div class="block"><h3>{stamp(blk["start"])} 起</h3><ul>{items}</ul></div>'

corr_rows = "".join(
    f"<tr><td>{esc(c['wrong'])}</td><td class='fix'>{esc(c['right'])}</td>"
    f"<td class='num'>{c['count']}</td>"
    f"<td><span class='tag ok'>{esc(c.get('source', '规则表'))}</span></td>"
    f"<td>{int(c['confidence'] * 100)}%</td><td class='muted'>{esc(c['note'])}</td></tr>"
    for c in corrections
)

sugg_rows = "".join(
    f"<tr><td>{esc(s['wrong'])}</td><td class='fix'>{esc(s['right'])}</td>"
    f"<td class='num'>{s['count']}</td><td>{int(s['confidence'] * 100)}%</td><td class='muted'>{esc(s['note'])}</td></tr>"
    for s in suggestions
)

shots_html = ""
for h in shots:
    path = os.path.join(CAP, h["file"])
    if not os.path.exists(path):
        continue
    shots_html += (
        f'<figure><img src="{img_data_uri(path)}" alt="关键截图" />'
        f'<figcaption><b>{esc(h.get("stamp", ""))}</b>（{stamp(h["t"])}）{esc(h.get("note", ""))}</figcaption></figure>'
    )


def history_html():
    """历史会议列表（archive/ 下每场一份），作为所有报告的入口"""
    arch = os.path.join(CAP, "archive")
    rows = []
    if os.path.isdir(arch):
        for name in sorted(os.listdir(arch), reverse=True)[:12]:
            d = os.path.join(arch, name)
            if not os.path.isdir(d):
                continue
            if not os.path.exists(os.path.join(d, "report.html")):
                continue
            info = {}
            p = os.path.join(d, "live-state.json")
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        info = json.load(f)
                except Exception:
                    info = {}
            started = info.get("startedAt", name)
            dur = info.get("elapsed", 0) or 0
            rows.append(
                f"<tr><td>{esc(started)}</td>"
                f"<td class='num'>{dur / 60:.0f} 分钟</td>"
                f"<td class='num'>{len(info.get('segments', []))}</td>"
                f"<td class='num'>{len(info.get('highlights', []))}</td>"
                f"<td><a href='./archive/{esc(name)}/report.html'>打开</a></td></tr>"
            )
    if not rows:
        return ""
    return (
        '<div class="card"><h2>历史会议 <span class="tag ok">'
        + str(len(rows))
        + ' 场</span></h2><p class="meta">每场会议的转写、截图与报告都留在本地 captures/archive/ 下。</p>'
        "<table><thead><tr><th>开始时间</th><th>时长</th><th>转写</th><th>截图</th><th>报告</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )

def spk_label(seg):
    name = spk_name(seg)
    return f'<b style="color:#014DB2">{esc(name)}</b> ' if name else ""


full_html = "".join(
    f'<p><code>{stamp(s["t"])}</code> {spk_label(s)}{esc(s["text"])}</p>' for s in kept
)

dropped_html = ""
if dropped:
    dropped_html = "<div class='block'><h2>已剔除的幻觉段</h2><p class='muted'>模型复读了提示词，非真实发言。</p><ul class='strike'>" + "".join(
        f"<li><code>{stamp(s['t'])}</code> {esc(s['text'])}</li>" for s in dropped
    ) + "</ul></div>"

html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>会议记录报告 · {esc(state.get('startedAt',''))}</title>
<style>
  :root {{ --accent:#014DB2; --ink:#0E1626; --ink2:#33415C; --muted:#6B7891; --line:#E5E9F1; --ok:#1E9E6A; --warn:#D98324; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:32px; background:#F3F5F9; color:var(--ink);
    font:14px/1.7 "Noto Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif; }}
  .page {{ max-width:960px; margin:0 auto; }}
  .card {{ background:#fff; border:1px solid var(--line); border-radius:18px; padding:26px 28px;
    box-shadow:0 12px 30px rgba(1,77,178,.07); margin-bottom:18px; }}
  h1 {{ font-size:22px; margin:0 0 6px; }}
  h2 {{ font-size:15px; margin:0 0 12px; color:var(--ink2); }}
  h3 {{ font-size:13px; margin:14px 0 6px; color:var(--accent); }}
  .meta {{ color:var(--muted); font-size:12px; }}
  .metrics {{ display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin:18px 0 4px; }}
  .m {{ background:#FAFBFD; border:1px solid var(--line); border-radius:12px; padding:10px 12px; }}
  .m .k {{ font-size:11px; color:var(--muted); }}
  .m .v {{ font:600 18px/1.2 "Roboto Mono",Consolas,monospace; margin-top:4px; }}
  .m .v small {{ font:500 10px/1 sans-serif; color:var(--muted); margin-left:3px; }}
  .block {{ margin-bottom:18px; }}
  ul {{ margin:0; padding-left:18px; }}
  li {{ margin:4px 0; }}
  code {{ font:11px/1 Consolas,monospace; color:var(--accent); background:#F2F6FD;
    padding:2px 5px; border-radius:4px; margin-right:6px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th {{ text-align:left; font-size:11px; color:var(--muted); border-bottom:1px solid var(--line); padding:7px 8px; }}
  td {{ padding:8px; border-bottom:1px solid var(--line); vertical-align:top; }}
  td.fix {{ color:var(--ok); font-weight:600; }}
  td.num {{ font-family:Consolas,monospace; }}
  .muted {{ color:var(--muted); }}
  .tag {{ display:inline-block; padding:1px 8px; border-radius:99px; font-size:10.5px; font-weight:600; }}
  .tag.ok {{ background:#E7F6EF; color:var(--ok); }}
  .tag.warn {{ background:#FDF1E3; color:var(--warn); }}
  figure {{ margin:0 0 16px; }}
  figure img {{ width:100%; border-radius:12px; border:1px solid var(--line); display:block; }}
  figcaption {{ font-size:12px; color:var(--muted); margin-top:6px; }}
  .full p {{ margin:5px 0; font-size:13px; }}
  .strike li {{ color:#98a2b3; text-decoration:line-through; }}
  .terms span {{ display:inline-block; margin:0 6px 6px 0; padding:3px 10px; border-radius:99px;
    background:#F2F6FD; color:var(--accent); font-size:12px; }}
  .foot {{ font-size:11.5px; color:var(--muted); }}
  @media print {{
    body {{ background:#fff; padding:0; }}
    .card {{ box-shadow:none; border:0; padding:0 0 18px; break-inside:avoid; }}
    .page {{ max-width:none; }}
  }}
</style></head><body><div class="page">

<div class="card">
  <h1>会议记录报告</h1>
  <div class="meta">{esc(state.get('startedAt',''))} 起 · 约 {elapsed/60:.0f} 分钟 · 音频来源 {esc(state.get('device',''))} · 本地转写 {esc(state.get('model',''))}</div>
  <div class="metrics">{metric_html}</div>
</div>

<div class="card">
  <h2>一、阶段摘要 <span class="tag ok">抽取原文</span></h2>
  <p class="meta">按 5 分钟分块，从原文中挑出信息量最高的句子，不做改写与推断。</p>
  {summary_html}
</div>

<div class="card">
  <h2>二、技术术语自动校正 <span class="tag ok">{sum(c['count'] for c in corrections)} 处</span></h2>
  <p class="meta">高置信度误识别已直接修正；下表可逐条核对。</p>
  <table><thead><tr><th>原识别</th><th>校正为</th><th>处数</th><th>置信度</th><th>说明</th></tr></thead>
  <tbody>{corr_rows}</tbody></table>
</div>

<div class="card">
  <h2>三、待确认疑点 <span class="tag warn">{len(suggestions)} 组</span></h2>
  <p class="meta">这些词改了可能反而错，只标记不改，请人工判断。</p>
  <table><thead><tr><th>原识别</th><th>建议</th><th>出现</th><th>置信度</th><th>说明</th></tr></thead>
  <tbody>{sugg_rows}</tbody></table>
</div>

<div class="card">
  <h2>四、关键截图 <span class="tag ok">{len(shots)} 张</span></h2>
  <p class="meta">画面发生明显变化时自动抓取，与转写时间点对齐。</p>
  {shots_html}
</div>

<div class="card">
  <h2>五、高频术语</h2>
  <div class="terms">{''.join(f'<span>{esc(t)}</span>' for t in top_terms)}</div>
</div>

<div class="card full">
  <h2>六、全文转写（已校正）</h2>
  {full_html}
</div>

{dropped_html}

{history_html()}

<div class="foot">
  本报告由本地管线生成：WASAPI loopback 采集系统声音 → faster-whisper 本地转写 → 术语表校正 → 抽取式摘要。<br>
  已知局限：无说话人分离（无法区分发言人）；专业术语仍可能有误，请以「待确认疑点」为准人工复核；转写时间戳因分块采集可能与实际有秒级偏差。
</div>

</div></body></html>"""

with open(OUT_HTML, "w", encoding="utf-8") as f:
    f.write(html)

print(f"报告已生成：{elapsed/60:.1f} 分钟 / {len(kept)} 条有效转写（剔除 {len(dropped)} 条幻觉）")
print(f"术语自动校正 {sum(c['count'] for c in corrections)} 处 / 待确认 {len(suggestions)} 组 / 截图 {len(shots)} 张")
print("HTML：", OUT_HTML)
print("MD  ：", OUT_MD)
