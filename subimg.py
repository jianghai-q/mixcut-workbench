#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把字幕渲染成透明 PNG（叠在视频上用），不依赖 libass。

样式全部走 subtitle_style.json：字体、字号、颜色、描边、软阴影、圆角底衬、位置。
单位一律是 1080×1920 画布上的像素，前端调多少这里就画多少，不需要换算。
"""
import json
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "subs_png")
STYLE_FILE = os.path.join(BASE, "subtitle_style.json")
FONT_DIR = "C:/Windows/Fonts"


def configure(out_dir=None, style_file=None):
    """绑定当前项目的字幕目录与样式文件（一个项目一套样式）"""
    global OUT, STYLE_FILE
    if out_dir:
        OUT = out_dir
    if style_file:
        STYLE_FILE = style_file
    return {"out": OUT, "style": STYLE_FILE}

# 断行基准：字号 54 时每行最多 15 格（1 格 ≈ 1 个汉字宽），约 810px，两侧各留 135px
BASE_SIZE = 54
BASE_W = 15.5

# 字体族 → (常规, 加粗)。只列确认装了的，避免加载失败
FONTS = {
    "微软雅黑": ("msyh.ttc", "msyhbd.ttc"),
    "阿里巴巴普惠体": ("AlibabaPuHuiTi_2_55_Regular.ttf", "AlibabaPuHuiTi_2_65_Medium.ttf"),
    "黑体": ("simhei.ttf", "simhei.ttf"),
    "等线": ("Deng.ttf", "Dengb.ttf"),
    # 宋体没有粗体文件（simsunb.ttf 是 SimSun-ExtB 生僻字集，会渲成豆腐块），加粗只能用常规字重
    "宋体": ("simsun.ttc", "simsun.ttc"),
}

DEFAULT = {
    "font": "微软雅黑",
    "bold": True,
    "size": 54,
    "color": "#FFFFFF",
    "line_gap": 1.32,
    "outline": {"on": True, "color": "#000000", "width": 6},
    "shadow": {"on": True, "color": "#000000", "alpha": 0.35,
               "distance": 3, "angle": 90, "blur": 6},
    "background": {"on": False, "color": "#000000", "alpha": 0.0,
                   "radius": 14, "pad_x": 20, "pad_y": 10},
    "position": "bottom",
    "margin": 260,
}


def load_style():
    """读样式文件，缺字段用默认值补（老文件升级时不至于炸）"""
    d = json.loads(json.dumps(DEFAULT))
    if os.path.exists(STYLE_FILE):
        try:
            with open(STYLE_FILE, encoding="utf-8") as f:
                saved = json.load(f)
        except Exception:
            saved = {}
        for k, v in saved.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict):
                d[k].update(v)
            else:
                d[k] = v
    return d


def save_style(style):
    os.makedirs(os.path.dirname(STYLE_FILE), exist_ok=True)
    with open(STYLE_FILE, "w", encoding="utf-8") as f:
        json.dump(style, f, ensure_ascii=False, indent=1)


def font_path(style):
    reg, bold = FONTS.get(style.get("font"), FONTS["微软雅黑"])
    name = bold if style.get("bold", True) else reg
    return os.path.join(FONT_DIR, name)


def hex_rgba(h, alpha=1.0):
    h = (h or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, max(0, min(255, int(round(255 * alpha)))))


def wrap_width(size):
    """字号变大时每行字数要相应变少"""
    return BASE_W * BASE_SIZE / max(20, size)


def fit_text(text, size, floor=0.4, min_size=36):
    """按当前字号折行；两行塞不下就按 2px 递减缩字号。

    宁可这一句小一点，也不要在词中间硬切。
    """
    import subs
    s = int(size)
    low = max(min_size, int(size * floor))
    while s > low:
        lines = subs.wrap(text, wrap_width(s), strict=True)
        if lines:
            return lines, s
        s -= 2
    return subs.wrap(text, wrap_width(low)), low


def render(lines, path, style=None, width=1080, height=1920):
    """渲染一条字幕为透明 PNG"""
    st = style or load_style()
    size = int(st.get("size", 54))
    font = ImageFont.truetype(font_path(st), size)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    line_h = int(size * float(st.get("line_gap", 1.32)))
    block_h = line_h * len(lines)
    mv = int(st.get("margin", 260))
    pos = st.get("position", "bottom")
    if pos == "bottom":
        y0 = height - mv - block_h
    elif pos == "top":
        y0 = mv
    else:
        y0 = (height - block_h) // 2

    widths = [probe.textlength(ln, font=font) for ln in lines]
    text_w = max(widths) if widths else 0

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    # 1. 底衬
    bg = st.get("background") or {}
    if bg.get("on") and float(bg.get("alpha", 0)) > 0:
        px, py = int(bg.get("pad_x", 20)), int(bg.get("pad_y", 10))
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle(
            [(width - text_w) / 2 - px, y0 - py, (width + text_w) / 2 + px, y0 + block_h + py],
            radius=int(bg.get("radius", 14)),
            fill=hex_rgba(bg.get("color", "#000000"), float(bg.get("alpha", 0))))
        img = Image.alpha_composite(img, layer)

    # 2. 软阴影：整块文字画到单独图层 → 高斯模糊 → 按角度偏移
    sh = st.get("shadow") or {}
    ol = st.get("outline") or {}
    ow = int(ol.get("width", 0)) if ol.get("on") else 0
    if sh.get("on") and float(sh.get("alpha", 0)) > 0:
        blur = float(sh.get("blur", 0))
        dist = float(sh.get("distance", 0))
        ang = math.radians(float(sh.get("angle", 90)))
        dx, dy = dist * math.cos(ang), dist * math.sin(ang)
        pad = int(blur * 3 + abs(dx) + abs(dy) + 8)
        lay = Image.new("RGBA", (width + pad * 2, height + pad * 2), (0, 0, 0, 0))
        dl = ImageDraw.Draw(lay)
        scol = hex_rgba(sh.get("color", "#000000"), float(sh.get("alpha", 0.35)))
        for i, ln in enumerate(lines):
            dl.text(((width - widths[i]) / 2 + pad, y0 + i * line_h + pad), ln,
                    font=font, fill=scol, stroke_width=ow, stroke_fill=scol)
        if blur > 0:
            lay = lay.filter(ImageFilter.GaussianBlur(blur))
        img = Image.alpha_composite(img, lay.crop((int(pad - dx), int(pad - dy),
                                                   int(pad - dx) + width,
                                                   int(pad - dy) + height)))

    # 3. 文字本体
    d = ImageDraw.Draw(img)
    fill = hex_rgba(st.get("color", "#FFFFFF"))
    stroke = hex_rgba(ol.get("color", "#000000")) if ow > 0 else None
    for i, ln in enumerate(lines):
        d.text(((width - widths[i]) / 2, y0 + i * line_h), ln,
               font=font, fill=fill, stroke_width=ow, stroke_fill=stroke)

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img.save(path)
    return path


def render_all(sents, style=None, width=1080, height=1920):
    """给每个句子渲染一张 PNG，文件名带序号与起止时间"""
    import subs
    st = style or load_style()
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):          # 清掉旧样式留下的图
        if f.endswith(".png"):
            try:
                os.remove(os.path.join(OUT, f))
            except OSError:
                pass
    out = []
    for i, s in enumerate(sents, 1):
        lines, sz = fit_text(s["text"], st.get("size", 54))
        st_i = dict(st)
        st_i["size"] = sz
        p = os.path.join(OUT, "%03d_%.2f_%.2f.png" % (i, s["start"], s["end"]))
        render(lines, p, st_i, width, height)
        out.append((s, p))
    return out


if __name__ == "__main__":
    import subs
    st = load_style()
    with open(os.path.join(BASE, "shots.json"), encoding="utf-8") as f:
        sents = subs.group_sentences(json.load(f)["items"])
    files = render_all(sents, st)
    print("已渲染 %d 张（字号 %d · 字体 %s）" % (len(files), st["size"], st["font"]))
