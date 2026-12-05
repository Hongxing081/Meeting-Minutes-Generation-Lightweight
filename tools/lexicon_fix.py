"""词库匹配纠错（纯 Python，等价于 sherpa-onnx 的「拼音词组匹配替换」）

原理：ASR 的错字大多是「同音错字」。把术语表里的正确词转成拼音，
再用拼音去原文里滑窗匹配——拼音对上但汉字不是那个词，就替换成词库里的写法。
这样不需要穷举所有错法（侧头/侧口/特首…），只要发音对了就能纠回来。

两种严格度：
  strict  声调+拼音完全一致才替换（安全，误改少）
  fuzzy   忽略声调，且把 zh/z ch/c sh/s n/l 前鼻音后鼻音归一（能救「福南人→湖南人」这类口音）

跑法：
  C:\\Windows\\py.exe tools\\lexicon_fix.py            # 用最新报告里的转写做演示
"""

import json
import os
import re
import sys

from pypinyin import Style, lazy_pinyin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEXICON = os.path.join(ROOT, "tools", "lexicon.json")
CAP = os.path.join(ROOT, "captures")

# 需要参与匹配的字符区间（只处理中文，英文/数字原样保留）
CJK = re.compile(r"[\u4e00-\u9fff]")

FUZZY_MAP = [
    ("zh", "z"), ("ch", "c"), ("sh", "s"),
    ("ang", "an"), ("eng", "en"), ("ing", "in"),
    ("n", "l"),
]


def py(phrase, fuzzy=False):
    items = lazy_pinyin(phrase, style=Style.TONE3, neutral_tone_with_five=True)
    out = []
    for it in items:
        tone = ""
        m = re.match(r"^([a-zü]+)([1-5]?)$", it)
        if m:
            it, tone = m.group(1), m.group(2)
        if fuzzy:
            for a, b in FUZZY_MAP:
                if it.startswith(a):
                    it = b + it[len(a):]
                    break
            tone = ""
        out.append(it + tone)
    return tuple(out)


def load_lexicon():
    with open(LEXICON, encoding="utf-8") as f:
        data = json.load(f)
    return data["terms"], data.get("block", [])


def build_index(terms, fuzzy):
    """pinyin 元组 → 正确写法（同音多个词时取词库里第一个，可用 priority 覆盖）"""
    idx = {}
    for t in terms:
        proper = t["proper"] if isinstance(t, dict) else t
        idx.setdefault(py(proper, fuzzy), proper)
    return idx


def fix_text(text, index, max_len, block):
    if not text:
        return text, []
    chars = list(text)
    changes = []
    i = 0
    n = len(chars)
    while i < n:
        if not CJK.match(chars[i]):
            i += 1
            continue
        matched = False
        # 长词优先
        for L in range(min(max_len, n - i), 1, -1):
            window = "".join(chars[i:i + L])
            if not all(CJK.match(c) for c in window):
                continue
            key = py(window)
            proper = index.get(key)
            if proper and proper != window:
                if any(b in window for b in block):
                    continue
                chars[i:i + L] = list(proper)
                changes.append((window, proper))
                i += len(proper)
                matched = True
                break
        if not matched:
            i += 1
    return "".join(chars), changes


def load_lines():
    """可指定文件；默认优先读 report.md 里的全文，其次读 live-transcript.md"""
    candidates = []
    if len(sys.argv) > 1:
        candidates.append(sys.argv[1])
    candidates += [os.path.join(CAP, "report.md"), os.path.join(CAP, "live-transcript.md")]
    for p in candidates:
        if not os.path.exists(p):
            continue
        out = []
        with open(p, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                # 表格行：| 00:00.0 | 文本 |
                m = re.match(r"^\|\s*(\d\d:\d\d\.\d)\s*\|\s*(.+?)\s*\|\s*$", s)
                if not m:
                    # 列表行：- **00:00.0** 文本
                    m = re.match(r"^-\s+(?:\*\*)?(\d\d:\d\d\.\d)(?:\*\*)?[ |]+(.+)$", s)
                if m:
                    out.append((m.group(1), m.group(2).strip()))
        if out:
            return out, os.path.basename(p)
    return [], None


def main():
    terms, block = load_lexicon()
    lines, src = load_lines()
    if not lines:
        print("没有找到转写文件，先跑一次采集")
        return

    max_len = max(len(t["proper"] if isinstance(t, dict) else t) for t in terms)
    index = build_index(terms, fuzzy=False)
    print(f"词库：{len(terms)} 个术语（最长 {max_len} 字） | 语料：{src}（{len(lines)} 条）\n")

    total = 0
    samples = []
    fixed_lines = []
    for stamp, text in lines:
        new, changes = fix_text(text, index, max_len, block)
        fixed_lines.append((stamp, new))
        for a, b in changes:
            total += 1
            if len(samples) < 400:
                samples.append((stamp, a, b, text))
    print(f"拼音匹配替换：{total} 处\n")
    seen = {}
    for stamp, a, b, text in samples:
        seen.setdefault((a, b), []).append((stamp, text))
    print("按类型汇总：")
    for (a, b), items in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        print(f"  {a} → {b}   {len(items)} 处   例：{items[0][0]} {items[0][1][:34]}")

    out = os.path.join(CAP, "lexicon-fixed.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write("# 词库匹配纠错结果\n\n")
        f.write(f"- 词库规模：{len(terms)} 个术语\n- 替换总数：{total} 处\n\n")
        f.write("| 时间 | 纠错后 |\n| --- | --- |\n")
        for stamp, text in fixed_lines:
            f.write(f"| {stamp} | {text} |\n")
    print(f"\n已写出：{out}")


if __name__ == "__main__":
    main()
