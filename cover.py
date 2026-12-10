#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""封面渲染：一张素材图 + 一个版式 + 一组参数 → 1080×1920 PNG。

版式用 JSON 描述槽位，加版式不用改代码。所有尺寸都是画布像素，所见即所得。
"""
import json
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from subimg import FONTS, hex_rgba

BASE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(BASE, "cover_config.json")
SCAN_FILE = os.path.join(BASE, "scan_result.json")
OUT_DIR = os.path.join(BASE, "out")
SRC_CACHE = os.path.join(OUT_DIR, "cover_src")
FONT_DIR = "C:/Windows/Fonts"

W, H = 1080, 1920


def configure(scan_file=None, out_dir=None, conf_file=None):
    """绑定当前库/项目的路径。库按库走，封面配置与成品跟项目走。"""
    global SCAN_FILE, OUT_DIR, SRC_CACHE, CONF
    if scan_file:
        SCAN_FILE = scan_file
    if out_dir:
        OUT_DIR = out_dir
        SRC_CACHE = os.path.join(out_dir, "cover_src")
    if conf_file:
        CONF = conf_file
    return {"scan": SCAN_FILE, "out": OUT_DIR, "conf": CONF}


def load_font(family, size, bold=True):
    reg, bd = FONTS.get(family, FONTS["微软雅黑"])
    return ImageFont.truetype(os.path.join(FONT_DIR, bd if bold else reg), int(size))


DEFAULT = {
    "image": "",
    "template": "left_bottom",
    "focus": {"x": 0.5, "y": 0.45, "zoom": 1.0},
    "title": {"text": "一套课\n两个月的现金流", "size": 124, "family": "阿里巴巴普惠体",
              "color": "#FFFFFF", "line_gap": 1.14, "stroke": 10, "stroke_color": "#0B0B0B",
              "gradient": "#FFE9A8,#FFB020",
              "shadow": {"on": True, "color": "#000000", "alpha": 0.62,
                         "distance": 18, "angle": 90, "blur": 22}},
    "subtitle": {"text": "创木星球 PBL 木作课 · 招商说明", "size": 42,
                 "family": "微软雅黑", "color": "#E9EEF6", "stroke": 0, "stroke_color": "#000000"},
    "badge": {"on": True, "text": "创木星球", "size": 32, "color": "#0B0B0B",
              "bg": "#FFC24B"},
    "scrim": {"on": True, "alpha": 0.72, "start": 0.40},
    "margin": 150,
}


def load_conf():
    d = json.loads(json.dumps(DEFAULT))
    if os.path.exists(CONF):
        try:
            with open(CONF, encoding="utf-8") as f:
                saved = json.load(f)
        except Exception:
            saved = {}
        for k, v in saved.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict):
                d[k].update(v)
            else:
                d[k] = v
    return d


def save_conf(c):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    with open(CONF, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)


# ---------- 图片 ----------

def fit_image(path, w=W, h=H, focus=None, zoom=1.0):
    """铺满画布：按 zoom 放大，再按焦点位置裁切"""
    im = Image.open(path).convert("RGB")
    scale = max(w / im.width, h / im.height) * max(1.0, float(zoom))
    nw, nh = max(w, int(im.width * scale + 0.5)), max(h, int(im.height * scale + 0.5))
    im = im.resize((nw, nh), Image.LANCZOS)
    fx = float((focus or {}).get("x", 0.5))
    fy = float((focus or {}).get("y", 0.5))
    x = int(max(0, min(nw - w, fx * (nw - w))))
    y = int(max(0, min(nh - h, fy * (nh - h))))
    return im.crop((x, y, x + w, y + h))


def apply_scrim(img, alpha=0.72, start=0.40):
    """底部渐变压暗，保证白字可读"""
    w, h = img.size
    mask = Image.new("L", (1, h))
    px = mask.load()
    for y in range(h):
        t = (y / h - start) / max(0.01, 1 - start)
        t = min(1.0, max(0.0, t)) ** 1.25
        px[0, y] = int(255 * alpha * t)
    mask = mask.resize((w, h))
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, mask)


# ---------- 文字 ----------

def _linear_grad(size, c1, c2):
    w, h = size
    g = Image.new("RGB", (1, h))
    px = g.load()
    r1, g1, b1 = hex_rgba(c1)[:3]
    r2, g2, b2 = hex_rgba(c2)[:3]
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = (int(r1 + (r2 - r1) * t), int(g1 + (g2 - g1) * t), int(b1 + (b2 - b1) * t))
    return g.resize((w, h))


def text_block(lines, family, size, line_gap, color, stroke=0, stroke_color="#000000",
               gradient="", shadow=None):
    """把多行文字渲成一张 RGBA 图（描边实色，填充可渐变，可带软阴影）

    返回 (图, pad)：pad 是图内四周为描边/阴影预留的透明边距。
    摆放时用「内容左上角」对齐，即 (x - pad, y - pad)。
    """
    font = load_font(family, size)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lh = int(size * float(line_gap))
    widths = [probe.textlength(ln, font=font) for ln in lines]

    sh = shadow or {}
    sh_alpha = float(sh.get("alpha", 0) or 0)
    sh_on = bool(sh.get("on")) and sh_alpha > 0
    blur = float(sh.get("blur", 0) or 0) if sh_on else 0.0
    dist = float(sh.get("distance", 0) or 0) if sh_on else 0.0
    ang = math.radians(float(sh.get("angle", 90) or 90))
    dx, dy = dist * math.cos(ang), dist * math.sin(ang)
    # 阴影可能溢出文字块，四周留够空间，否则模糊边缘会被裁掉
    sp = int(blur * 3 + abs(dx) + abs(dy) + 8) if sh_on else 0

    pad = int(stroke) + 6 + sp
    bw = int(max(widths) if widths else size) + pad * 2
    bh = lh * len(lines) + pad * 2

    out = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))

    # 1. 阴影：文字（含描边）→ 遮罩 → 高斯模糊 → 按角度偏移
    if sh_on:
        mask = Image.new("L", (bw, bh), 0)
        dm = ImageDraw.Draw(mask)
        for i, ln in enumerate(lines):
            dm.text((pad, pad + i * lh), ln, font=font, fill=255,
                    stroke_width=int(stroke), stroke_fill=255)
        if blur > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(blur))
        mask = mask.point(lambda v: int(v * sh_alpha))
        sh_layer = Image.new("RGBA", (bw, bh), hex_rgba(sh.get("color", "#000000")))
        sh_layer.putalpha(mask)
        big = Image.new("RGBA", (bw + 2 * sp, bh + 2 * sp), (0, 0, 0, 0))
        big.paste(sh_layer, (sp, sp))
        x0, y0 = sp + int(round(dx)), sp + int(round(dy))
        out = Image.alpha_composite(out, big.crop((x0, y0, x0 + bw, y0 + bh)))

    # 2. 描边实色
    if stroke > 0:
        d = ImageDraw.Draw(out)
        sc = hex_rgba(stroke_color)
        for i, ln in enumerate(lines):
            d.text((pad, pad + i * lh), ln, font=font, fill=sc,
                   stroke_width=int(stroke), stroke_fill=sc)

    # 3. 填充（纯色或渐变）
    fill_mask = Image.new("L", (bw, bh), 0)
    dm = ImageDraw.Draw(fill_mask)
    for i, ln in enumerate(lines):
        dm.text((pad, pad + i * lh), ln, font=font, fill=255)

    if gradient and "," in gradient:
        c1, c2 = [c.strip() for c in gradient.split(",", 1)]
        fill_img = _linear_grad((bw, bh), c1, c2).convert("RGBA")
    else:
        fill_img = Image.new("RGBA", (bw, bh), hex_rgba(color))

    fill_layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    fill_layer.paste(fill_img, (0, 0), fill_mask)
    return Image.alpha_composite(out, fill_layer), pad


# ---------- 版式 ----------

def tpl_left_bottom(canvas, conf):
    m = int(conf.get("margin", 72))
    w, h = canvas.size
    d = ImageDraw.Draw(canvas)

    # 副标题先定在底部
    sub = conf["subtitle"]
    sub_lines = [ln for ln in sub["text"].split("\n") if ln.strip()]
    sub_img = sub_pad = None
    if sub_lines:
        sub_img, sub_pad = text_block(sub_lines, sub.get("family", "微软雅黑"), sub["size"], 1.2,
                                      sub.get("color", "#fff"), sub.get("stroke", 0),
                                      sub.get("stroke_color", "#000"), shadow=sub.get("shadow"))
    sub_h = (sub_img.height - sub_pad * 2) if sub_img else 0
    sub_edge = int(sub.get("stroke", 0)) + 6          # 和旧版一样，描边外再留一点白
    sub_y = h - m - sub_edge - sub_h

    # 主标题贴着副标题往上排
    t = conf["title"]
    title_img, title_pad = text_block([ln for ln in t["text"].split("\n")],
                                      t.get("family", "阿里巴巴普惠体"),
                                      t["size"], t.get("line_gap", 1.14), t.get("color", "#fff"),
                                      t.get("stroke", 0), t.get("stroke_color", "#000"),
                                      t.get("gradient", ""), shadow=t.get("shadow"))
    title_h = title_img.height - title_pad * 2
    title_y = sub_y - 34 - title_h
    canvas.alpha_composite(title_img, (m - title_pad, title_y - title_pad))
    if sub_img:
        canvas.alpha_composite(sub_img, (m - sub_pad, sub_y - sub_pad))

    # 角标
    b = conf.get("badge") or {}
    if b.get("on") and b.get("text"):
        f = load_font(b.get("family", "微软雅黑"), b["size"], bold=True)
        tw = d.textlength(b["text"], font=f)
        pad_x, pad_y = int(b["size"] * 0.72), int(b["size"] * 0.40)
        x0, y0 = m, m + 24
        d.rounded_rectangle([x0, y0, x0 + tw + pad_x * 2, y0 + b["size"] + pad_y * 2],
                            radius=int((b["size"] + pad_y * 2) / 2),
                            fill=hex_rgba(b.get("bg", "#FFC24B")))
        d.text((x0 + pad_x, y0 + pad_y - 2), b["text"], font=f, fill=hex_rgba(b.get("color", "#111")))
    return canvas


TEMPLATES = {"left_bottom": tpl_left_bottom}

def resolve_source(name, ts_frac=0.3):
    """素材可以是图片，也可以是视频——视频按时间比例抽一帧当封面底图"""
    import json as _json
    if not os.path.exists(SCAN_FILE):
        raise ValueError("素材清单还没生成，请先到第 2 步扫描素材")
    with open(SCAN_FILE, encoding="utf-8") as f:
        items = _json.load(f).get("items") or []
    scan = {x.get("id") or x["name"]: x for x in items}
    m = scan.get(name)
    if m is None:      # 老配置存的是文件名
        cand = [x for x in items if x.get("name") == name]
        m = cand[0] if len(cand) == 1 else None
    if not m:
        raise ValueError("素材不在清单里：%s" % name)
    if m.get("kind") != "video":
        return m["path"]

    import media
    os.makedirs(SRC_CACHE, exist_ok=True)
    out = os.path.join(SRC_CACHE, "%.2f_%s.jpg" % (ts_frac, m["name"].replace("/", "_")))
    if not os.path.exists(out):
        t = max(0.0, float(m.get("dur") or 0) * float(ts_frac))
        import subprocess
        subprocess.run([media.FFMPEG, "-ss", "%.2f" % t, "-i", m["path"],
                        "-frames:v", "1", "-q:v", "2", "-y", out],
                       capture_output=True)
    if not os.path.exists(out):
        raise ValueError("从视频里抽帧失败：%s" % m["name"])
    return out


def render_conf(conf=None):
    c = conf or load_conf()
    if not c.get("image"):
        raise ValueError("还没选封面图")
    path = resolve_source(c["image"], c.get("src_ts", 0.3))

    img = fit_image(path, W, H, c.get("focus"), (c.get("focus") or {}).get("zoom", 1.0))
    canvas = img.convert("RGBA")
    s = c.get("scrim") or {}
    if s.get("on", True):
        canvas = apply_scrim(canvas.convert("RGB"), s.get("alpha", 0.72),
                             s.get("start", 0.40)).convert("RGBA")
    tpl = TEMPLATES.get(c.get("template", "left_bottom"), tpl_left_bottom)
    return tpl(canvas, c).convert("RGB")


if __name__ == "__main__":
    import sys
    c = load_conf()
    if len(sys.argv) > 1:
        c["image"] = sys.argv[1]
    out = os.path.join(OUT_DIR, "cover.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    render_conf(c).save(out)
    print("已生成", out)
