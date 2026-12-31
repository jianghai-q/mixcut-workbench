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


GRAD = {"on": False, "top": "#FFFFFF", "bottom": "#FFB020"}
BOX = {"on": False, "color": "#000000", "alpha": 0.45, "radius": 24,
       "pad_x": 28, "pad_y": 16}
SHADOW = {"on": False, "color": "#000000", "alpha": 0.55,
          "distance": 12, "angle": 90, "blur": 16}


def _element(text="", size=48, family="微软雅黑", color="#FFFFFF",
             shadow_on=False, pos=(50, 80)):
    """三个文字元素共用同一套字段：文字、字体、填充、描边、底板、阴影、位置"""
    return {"text": text, "size": size, "family": family, "color": color,
            "line_gap": 1.2, "stroke": 0, "stroke_on": False, "stroke_color": "#000000",
            "gradient": dict(GRAD, top=color, bottom=color),
            "box": dict(BOX), "shadow": dict(SHADOW, on=shadow_on),
            "pos": {"x": pos[0], "y": pos[1]}}


DEFAULT = {
    "image": "",
    "src_ts": 0.3,
    "focus": {"x": 0.5, "y": 0.45, "zoom": 1.0, "dx": 0.0, "dy": 0.0},
    "title": dict(_element("一套课\n两个月的现金流", 124, "阿里巴巴普惠体",
                           shadow_on=True, pos=(54, 80)),
                  line_gap=1.14, stroke=10, stroke_on=True, stroke_color="#0B0B0B",
                  gradient={"on": True, "top": "#FFE9A8", "bottom": "#FFB020"},
                  shadow={"on": True, "color": "#000000", "alpha": 0.62,
                          "distance": 18, "angle": 90, "blur": 22}),
    "subtitle": _element("创木星球 PBL 木作课 · 招商说明", 42, "微软雅黑",
                         "#E9EEF6", pos=(46, 90)),
    "badge": dict(_element("创木星球", 32, "微软雅黑", "#0B0B0B", pos=(22, 10)),
                  on=True,
                  box={"on": True, "color": "#FFC24B", "alpha": 1,
                       "radius": -1, "pad_x": 23, "pad_y": 13}),
    "scrim": {"on": True, "alpha": 0.72, "start": 0.40},
}


def _norm_el(name, el):
    """补全元素缺的字段；老配置的 gradient 是「c1,c2」字符串，在这里换成新结构"""
    if not isinstance(el, dict):
        el = {}
    base = DEFAULT[name]
    g = el.get("gradient")
    if isinstance(g, str):
        cs = [x.strip() for x in g.split(",") if x.strip()]
        col = el.get("color") or base.get("color", "#FFFFFF")
        el["gradient"] = {"on": len(cs) > 1, "top": cs[0] if cs else col,
                          "bottom": cs[1] if len(cs) > 1 else (cs[0] if cs else col)}
    el.setdefault("text", base.get("text", ""))
    for sub in ("gradient", "box", "shadow"):
        cur = el.get(sub) if isinstance(el.get(sub), dict) else {}
        merged = dict(base.get(sub) or {})
        merged.update(cur)
        el[sub] = merged
    pos = el.get("pos") if isinstance(el.get("pos"), dict) else {}
    el["pos"] = {"x": float(pos.get("x", base["pos"]["x"])),
                 "y": float(pos.get("y", base["pos"]["y"]))}
    for k, v in base.items():
        if k in ("text", "gradient", "box", "shadow", "pos", "stroke_on"):
            continue
        if el.get(k) is None:
            el[k] = v
    if el.get("stroke_on") is None:      # 老配置没有开关：有描边宽度就算开
        el["stroke_on"] = bool(el.get("stroke") or 0)
    if name == "badge":
        el.setdefault("on", True)
        if el.get("bg") and not el["box"].get("color"):
            el["box"]["color"] = el["bg"]
    return el


def _norm_conf(c):
    """老配置逐层补默认：外层按元素合并，元素内按 gradient/box/shadow/pos 合并"""
    d = json.loads(json.dumps(DEFAULT))
    for k, v in (c or {}).items():
        if isinstance(v, dict) and isinstance(d.get(k), dict):
            d[k] = {**d[k], **v}
        elif k in d:
            d[k] = v
    for name in ("title", "subtitle", "badge"):
        d[name] = _norm_el(name, d[name])
    return d


def load_conf():
    saved = {}
    if os.path.exists(CONF):
        try:
            with open(CONF, encoding="utf-8") as f:
                saved = json.load(f)
        except Exception:
            saved = {}
    return _norm_conf(saved)


def save_conf(c):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    with open(CONF, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)


# ---------- 图片 ----------

def fit_image(path, w=W, h=H, focus=None, zoom=1.0):
    """铺满画布：按 zoom 放大，再按焦点位置裁切。

    dx/dy 是再自由平移的比例（相对画布宽/高，正数=画面往右/往下移）：
    即使没放大也允许拖动，拖出边界露出的部分用同一张图模糊压暗做底，不露纯色块。
    """
    im = Image.open(path).convert("RGB")
    scale = max(w / im.width, h / im.height) * max(1.0, float(zoom))
    nw, nh = max(w, int(im.width * scale + 0.5)), max(h, int(im.height * scale + 0.5))
    im = im.resize((nw, nh), Image.LANCZOS)
    f = focus or {}
    fx = float(f.get("x", 0.5))
    fy = float(f.get("y", 0.45))
    pd = float(f.get("dx", 0) or 0)
    pe = float(f.get("dy", 0) or 0)
    # 裁切窗口在放大后图片里的左上角（正常在 [0, nw-w]×[0, nh-h] 内；自由平移可越界）
    x = int(max(0, min(nw - w, fx * (nw - w)))) - int(round(pd * w))
    y = int(max(0, min(nh - h, fy * (nh - h)))) - int(round(pe * h))
    if 0 <= x <= nw - w and 0 <= y <= nh - h:
        return im.crop((x, y, x + w, y + h))
    # 拖出边界：模糊压暗的同图铺底，再把原图按 (x, y) 贴到画布上（越界部分自动裁掉）
    canvas = Image.new("RGB", (w, h), (11, 18, 32))
    small = im.resize((max(1, w // 16), max(1, h // 16)), Image.BILINEAR)
    bg = small.filter(ImageFilter.GaussianBlur(2.5)).resize((w, h), Image.BILINEAR)
    bg = Image.eval(bg, lambda v: int(v * 0.5))
    canvas.paste(bg, (0, 0))
    canvas.paste(im, (-x, -y))
    return canvas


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
               gradient=None, shadow=None, box=None):
    """多行文字 → RGBA 图层：底板 → 阴影 → 描边 → 填充（填充可渐变）。

    返回 (图, pad, 内容宽, 内容高)。pad 是四周为描边/阴影/底板预留的透明边距，
    摆放时按「内容中心」对齐：(cx - 图宽/2, cy - 图高/2)。
    """
    font = load_font(family, size)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lh = int(size * float(line_gap))
    widths = [probe.textlength(ln, font=font) for ln in lines]
    cw = int(max(widths) if widths else size)
    ch = lh * len(lines)

    sh = shadow or {}
    sh_alpha = float(sh.get("alpha", 0) or 0)
    sh_on = bool(sh.get("on")) and sh_alpha > 0
    blur = float(sh.get("blur", 0) or 0) if sh_on else 0.0
    dist = float(sh.get("distance", 0) or 0) if sh_on else 0.0
    ang = math.radians(float(sh.get("angle", 90) or 90))   # 0°向右、90°向下
    dx, dy = dist * math.cos(ang), dist * math.sin(ang)
    # 阴影可能溢出文字块，四周留够空间，否则模糊边缘会被裁掉
    sp = int(blur * 3 + abs(dx) + abs(dy) + 8) if sh_on else 0

    bx = box or {}
    box_on = bool(bx.get("on")) and float(bx.get("alpha", 1) or 0) > 0
    bpx = int(bx.get("pad_x", 0) or 0) if box_on else 0
    bpy = int(bx.get("pad_y", 0) or 0) if box_on else 0

    pad = max(int(stroke) + 6, bpx + 2, bpy + 2) + sp
    bw, bh = cw + pad * 2, ch + pad * 2
    out = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))

    # 1. 底板：颜色 + 透明度 + 圆角（负数 = 胶囊）
    if box_on:
        r = int(bx.get("radius", 0) or 0)
        if r < 0:
            r = (ch + bpy * 2) // 2
        bc = hex_rgba(bx.get("color", "#000000"))
        bc = bc[:3] + (int(255 * float(bx.get("alpha", 1))),)
        ImageDraw.Draw(out).rounded_rectangle(
            [pad - bpx, pad - bpy, pad + cw + bpx, pad + ch + bpy],
            radius=r, fill=bc)

    # 2. 阴影：文字（含描边）→ 遮罩 → 高斯模糊 → 按角度偏移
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
        x0, y0 = sp - int(round(dx)), sp - int(round(dy))
        out = Image.alpha_composite(out, big.crop((x0, y0, x0 + bw, y0 + bh)))

    # 3. 描边实色
    if stroke > 0:
        d = ImageDraw.Draw(out)
        sc = hex_rgba(stroke_color)
        for i, ln in enumerate(lines):
            d.text((pad, pad + i * lh), ln, font=font, fill=sc,
                   stroke_width=int(stroke), stroke_fill=sc)

    # 4. 填充（纯色或渐变）
    fill_mask = Image.new("L", (bw, bh), 0)
    dm = ImageDraw.Draw(fill_mask)
    for i, ln in enumerate(lines):
        dm.text((pad, pad + i * lh), ln, font=font, fill=255)

    grad = gradient or {}
    if isinstance(grad, dict) and grad.get("on"):
        fill_img = _linear_grad((bw, bh), grad.get("top", "#FFFFFF"),
                                grad.get("bottom", "#FFB020")).convert("RGBA")
    else:
        fill_img = Image.new("RGBA", (bw, bh), hex_rgba(color))

    fill_layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    fill_layer.paste(fill_img, (0, 0), fill_mask)
    return Image.alpha_composite(out, fill_layer), pad, cw, ch


# ---------- 版式 ----------

def element_of(conf, name):
    """取一个要绘制的元素；空文字 = 不画，角标另有 on 开关"""
    el = conf.get(name)
    if not isinstance(el, dict):
        return None
    if name == "badge" and not el.get("on"):
        return None
    if not (el.get("text") or "").strip():
        return None
    return el


def element_layer(el):
    """元素 → (图层, 内容框)。内容框是画布像素坐标，x/y 是图层左上角"""
    lines = [ln for ln in (el.get("text") or "").split("\n") if ln.strip()]
    if not lines:
        return None, None
    stroke = int(el.get("stroke") or 0) if el.get("stroke_on", True) else 0
    img, pad, cw, ch = text_block(lines, el.get("family", "微软雅黑"),
                                  int(el.get("size") or 48), el.get("line_gap", 1.2),
                                  el.get("color", "#FFFFFF"), stroke,
                                  el.get("stroke_color", "#000000"),
                                  el.get("gradient"), el.get("shadow"), el.get("box"))
    pos = el.get("pos") or {}
    cx = float(pos.get("x", 50)) / 100.0 * W
    cy = float(pos.get("y", 50)) / 100.0 * H
    box = {"x": int(round(cx - img.width / 2.0)),
           "y": int(round(cy - img.height / 2.0)),
           "w": img.width, "h": img.height, "cx": cx, "cy": cy, "cw": cw, "ch": ch}
    return img, box


def render_conf(conf=None):
    c = _norm_conf(conf or load_conf())
    if not c.get("image"):
        raise ValueError("还没选封面图")
    path = resolve_source(c["image"], c.get("src_ts", 0.3))

    img = fit_image(path, W, H, c.get("focus"), (c.get("focus") or {}).get("zoom", 1.0))
    canvas = img.convert("RGBA")
    s = c.get("scrim") or {}
    if s.get("on", True):
        canvas = apply_scrim(canvas.convert("RGB"), s.get("alpha", 0.72),
                             s.get("start", 0.40)).convert("RGBA")

    for name in ("title", "subtitle", "badge"):
        el = element_of(c, name)
        if not el:
            continue
        layer, box = element_layer(el)
        if layer is not None:       # paste 支持负坐标，出界的部分自动裁掉
            canvas.paste(layer, (box["x"], box["y"]), layer)
    return canvas.convert("RGB")


def element_boxes(conf=None):
    """预览上拖拽用的内容框（画布像素），和渲染用同一套文字测量"""
    c = _norm_conf(conf or load_conf())
    out = {}
    for name in ("title", "subtitle", "badge"):
        el = element_of(c, name)
        if not el:
            continue
        layer, box = element_layer(el)
        if layer is not None:
            out[name] = {"x": int(round(box["cx"] - box["cw"] / 2.0)),
                         "y": int(round(box["cy"] - box["ch"] / 2.0)),
                         "w": box["cw"], "h": box["ch"]}
    return out


TEMPLATES = {"free": render_conf}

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



def render_bg(conf=None):
    """只出底图（选图 + 缩放/平移 + 压暗），不带文字；前端拖动/缩放时只换这一层"""
    c = _norm_conf(conf or load_conf())
    if not c.get("image"):
        raise ValueError("还没选封面图")
    path = resolve_source(c["image"], c.get("src_ts", 0.3))
    img = fit_image(path, W, H, c.get("focus"), (c.get("focus") or {}).get("zoom", 1.0))
    s = c.get("scrim") or {}
    if s.get("on", True):
        img = apply_scrim(img, s.get("alpha", 0.72), s.get("start", 0.40))
    return img


def render_overlay(conf=None):
    """只出文字层（透明底 RGBA），和底图叠起来就是完整封面"""
    c = _norm_conf(conf or load_conf())
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for name in ("title", "subtitle", "badge"):
        el = element_of(c, name)
        if not el:
            continue
        layer, box = element_layer(el)
        if layer is not None:
            canvas.paste(layer, (box["x"], box["y"]), layer)
    return canvas


if __name__ == "__main__":
    import sys
    c = load_conf()
    if len(sys.argv) > 1:
        c["image"] = sys.argv[1]
    out = os.path.join(OUT_DIR, "cover.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    render_conf(c).save(out)
    print("已生成", out)
