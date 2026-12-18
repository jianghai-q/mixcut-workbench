#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""字幕生成：把句子排成 ASS。

单位是「句子」而不是「画面」——一句话被拆进多个镜头时，字幕不跟着切。

断行规则：
  1. 每行视觉宽度不超过 MAX_W（中文 1 格，英文数字约 0.55 格）
  2. 超过就折两行；只折两行，折完还超就交给调用方缩字号
  3. 断点优先取标点后（，、；：），其次虚词后（的了就而并把被），最后才是任意处
  4. 品牌名、数字+单位、英文缩写不拆
  5. 两行宽度尽量均衡
  6. 句尾的「，、；：。」不上屏，「！？」这类语气标点保留
"""
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(BASE, "shots.json")

MAX_W = 14.5          # 单行上限（视觉格）
ASCII_W = 0.55        # 英文/数字按这个宽度算
NARROW = set("–—·•'’“”")   # 连字符、引号这类半角标点
BREAK_PUNCT = "，、；：,;:"
KEEP_PUNCT = "。！？!?…"
MID_WORDS = "的了就而并把被是"
TAIL_STRIP = "，、；：。.,;: "

# 不能拆的块：英文缩写、数字+单位、数字区间
ATOM = re.compile(
    r"[A-Za-z][A-Za-z0-9.+&'\-]*"
    r"|\d+(?:[.\-–~]\d+)?\s*(?:岁|人次|人|家|个|年|月|日|天|秒|分钟|小时|折|元|万|节|间|期)?"
)


def vw(s):
    """视觉宽度：英文数字按 0.55 格，连字符和引号这类也按半角算"""
    n = 0.0
    for c in s:
        n += ASCII_W if (ord(c) < 128 or c in NARROW) else 1.0
    return n


def tokenize(text):
    """切成原子块：不可拆的整体 + 单个汉字/符号"""
    out, i = [], 0
    while i < len(text):
        m = ATOM.match(text, i)
        if m and m.end() > i:
            out.append(m.group(0))
            i = m.end()
        else:
            out.append(text[i])
            i += 1
    return out


def _clean(text):
    t = text.strip()
    # 句尾标点：逗号类不上屏，句号问号保留
    while t and t[-1] in TAIL_STRIP:
        t = t[:-1]
    return t


def wrap(text, max_w=MAX_W, strict=False):
    """返回 [line1] 或 [line1, line2]

    strict=True 时，如果两行内塞不下（找不到合法断点），返回 None，
    交给调用方缩小字号再试——不要硬切在词中间。
    """
    t = _clean(text)
    if vw(t) <= max_w:
        return [t]

    toks = tokenize(t)
    n = len(toks)
    best = None
    for i in range(1, n):
        a, b = "".join(toks[:i]), "".join(toks[i:])
        wa, wb = vw(a), vw(b)
        if wa > max_w or wb > max_w:
            continue
        # 偏好：断在标点后 > 虚词后 > 任意处
        prev = toks[i - 1]
        if prev and prev[-1] in BREAK_PUNCT:
            pref = 0
        elif prev and prev in MID_WORDS or (prev and prev[-1] in MID_WORDS and len(prev) == 1):
            pref = 1
        elif prev and prev[-1] in KEEP_PUNCT:
            pref = 0
        else:
            pref = 2
        score = pref * 10 + abs(wa - wb)
        if best is None or score < best[0]:
            best = (score, a, b)

    if best is None:
        if strict:
            return None
        # 一行放不下又切不开（极少见）：硬切在中间
        half = len(t) // 2
        return [t[:half], t[half:]]
    return [best[1].strip(), best[2].strip()]


def group_sentences(shots):
    """把画面按句子归并：一句话跨多个镜头时，字幕从第一镜开始到最后一镜结束"""
    groups = {}
    order = []
    for s in shots:
        ids = s.get("sents") or [s["n"]]
        key = tuple(ids)
        if key not in groups:
            groups[key] = {"start": s["start"], "end": s["end"], "text": s["text"]}
            order.append(key)
        else:
            g = groups[key]
            g["start"] = min(g["start"], s["start"])
            g["end"] = max(g["end"], s["end"])
    out = []
    for k in order:
        g = groups[k]
        out.append({"start": g["start"], "end": g["end"], "text": _clean(g["text"])})
    # TTS 的相邻句边界有几十毫秒冗余，压平，避免字幕互相压住
    prev_end = 0.0
    for s in out:
        if s["start"] < prev_end:
            s["start"] = prev_end
        if s["end"] <= s["start"]:
            s["end"] = s["start"] + 0.3
        prev_end = s["end"]
    return out


MAX_SUB_PARTS = 6


def build_subs(sents):
    """按字幕划分决策（sub_join_next / sub_parts）把句子排成字幕条。

    与画面划分（join_next / parts）完全独立：
      sub_join_next：这一句的字幕和下一句合并成一条
      sub_parts    ：这一组字幕拆成 N 条（只看组首句）
    返回 [{start, end, text}]，时间已压平不重叠。
    """
    rows = [s for s in sents if s.get("start") is not None]
    units, cur = [], []
    for s in rows:
        cur.append(s)
        if not s.get("sub_join_next"):
            units.append(cur)
            cur = []
    if cur:
        units.append(cur)

    out = []
    for u in units:
        parts = max(1, min(MAX_SUB_PARTS, int(u[0].get("sub_parts") or 1)))
        if parts == 1:
            out.append({"start": u[0]["start"], "end": u[-1]["end"],
                        "text": "".join(x["text"] for x in u)})
        elif parts <= len(u):
            # 句子够拆：按句边界分组，每组的起止用句子的真实时码
            buckets = [[] for _ in range(parts)]
            for i, x in enumerate(u):
                buckets[min(parts - 1, i * parts // len(u))].append(x)
            for g in buckets:
                if g:
                    out.append({"start": g[0]["start"], "end": g[-1]["end"],
                                "text": "".join(x["text"] for x in g)})
        else:
            # 句数不够拆：时间均分、文字按字数均分
            st, en = u[0]["start"], u[-1]["end"]
            text = "".join(x["text"] for x in u)
            step = (en - st) / parts
            for i in range(parts):
                a = round(i * len(text) / parts)
                b = round((i + 1) * len(text) / parts)
                t = text[a:b].strip()
                if t:
                    out.append({"start": st + i * step,
                                "end": en if i == parts - 1 else st + (i + 1) * step,
                                "text": t})
    res, prev_end = [], 0.0
    for c in sorted(out, key=lambda x: x["start"]):
        st = max(c["start"], prev_end)
        en = max(c["end"], st + 0.3)
        txt = _clean(c["text"])
        if not txt:
            continue
        res.append({"start": st, "end": en, "text": txt})
        prev_end = en
    return res


def ts(sec):
    if sec < 0:
        sec = 0
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = sec % 60
    return "%d:%02d:%05.2f" % (h, m, s)


POS = {
    "bottom": (2, 200),
    "middle": (5, 0),
    "top": (8, 200),
}


def build_ass(sents, font="Microsoft YaHei", size=54, pos="bottom",
              width=1080, height=1920, color="&H00FFFFFF",
              outline_color="&H00000000", outline=3, shadow=1, bold=True):
    align, mv = POS.get(pos, POS["bottom"])
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: %d" % width,
        "PlayResY: %d" % height,
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,%s,%d,%s,&H000000FF,%s,&H80000000,%d,0,0,0,100,100,1,0,1,%d,%d,%d,80,80,%d,1"
        % (font, size, color, outline_color, -1 if bold else 0, outline, shadow, align, mv),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for s in sents:
        rows = wrap(s["text"])
        body = "\\N".join(rows)
        lines.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s"
                     % (ts(s["start"]), ts(s["end"]), body))
    return "\n".join(lines) + "\n"


def load_sents():
    with open(SHOTS, encoding="utf-8") as f:
        d = json.load(f)
    return group_sentences(d.get("items") or [])


if __name__ == "__main__":
    sents = load_sents()
    out = os.path.join(BASE, "subs.ass")
    with open(out, "w", encoding="utf-8") as f:
        f.write(build_ass(sents))
    print("句子 %d 条，已写 %s" % (len(sents), out))
    print()
    multi = 0
    for s in sents:
        rows = wrap(s["text"])
        if len(rows) > 1:
            multi += 1
        print("%6.2f-%6.2f  %s" % (s["start"], s["end"], " / ".join(rows)))
    print()
    print("折两行的 %d 条；最宽一行 %.1f 格" % (multi, max(vw(r) for s in sents for r in wrap(s["text"]))))
