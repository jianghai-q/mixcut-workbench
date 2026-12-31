#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""封面渲染：一张素材图 + 一个版式 + 一组参数 → 1080×1920 PNG。

版式用 JSON 描述槽位，加版式不用改代码。所有尺寸都是画布像素，所见即所得。
"""
import json
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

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
    "focus": {"x": 0.5, "y": 0.5, "zoom": 1.0, "dx": 0.0, "dy": 0.0},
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

def _scaled_cover(path, w=W, h=H, focus=None, zoom=1.0):
    """以 3:4 可见区（居中、高 75%）为编辑画框摆放源图，返回 (放大图, 左上角 x, y, 宽, 高)。

    zoom=1 的最小缩放 = 刚好铺满 3:4 可见区（不要求铺满 9:16，上下可露模糊背景）；
    focus.x / focus.y ∈ [0,1] 是在"仍盖满 3:4 可见区"范围内的位置比例：
      x=0 图片左边贴框左、x=1 右边贴框右；y=0 图片顶边贴框顶、y=1 底边贴框底。
    摆放后图片左上角 (ox, oy) 一定在框外或贴框边，所以框内永远是图片、不露背景。
    """
    im = Image.open(path).convert("RGB")
    fh = h * 0.75                                   # 3:4 可见区高度
    scale = max(w / im.width, fh / im.height) * max(1.0, float(zoom))
    nw = max(w, int(im.width * scale + 0.5))
    nh = max(int(round(fh)), int(im.height * scale + 0.5))
    im = im.resize((nw, nh), Image.LANCZOS)
    f = focus or {}
    fx = min(1.0, max(0.0, float(f.get("x", 0.5))))
    fy = min(1.0, max(0.0, float(f.get("y", 0.5))))
    ox = -fx * (nw - w)                             # 左贴框左(0) ↔ 右贴框右(w-nw)
    oy = h * 0.125 - fy * (nh - fh)                 # 顶贴框顶(h*0.125) ↔ 底贴框底
    return im, ox, oy, nw, nh


def _backdrop_from(im, w, h):
    """整图缩小→平铺居中裁→高斯模糊→压暗：拖出边界时垫在最底下的模糊背景"""
    sw, sh = max(1, w // 16), max(1, h // 16)
    scale = max(sw / im.width, sh / im.height)
    nw, nh = max(sw, int(im.width * scale + 0.5)), max(sh, int(im.height * scale + 0.5))
    small = im.resize((nw, nh), Image.BILINEAR)
    cx, cy = (nw - sw) // 2, (nh - sh) // 2
    small = small.crop((cx, cy, cx + sw, cy + sh)).filter(ImageFilter.GaussianBlur(2.5))
    small = small.resize((w, h), Image.BILINEAR)
    return Image.eval(small, lambda v: int(v * 0.5))


def fit_image(path, w=W, h=H, focus=None, zoom=1.0):
    """整底图：原图按 3:4 画框规则摆放，框外（上下）露出的部分用模糊背景补齐"""
    im, ox, oy, nw, nh = _scaled_cover(path, w, h, focus, zoom)
    ox, oy = int(round(ox)), int(round(oy))
    if ox <= 0 and oy <= 0 and ox + nw >= w and oy + nh >= h:
        return im.crop((-ox, -oy, -ox + w, -oy + h))
    canvas = _backdrop_from(im, w, h)
    canvas.paste(im, (ox, oy))
    return canvas


def _scrim_mask(w, h, alpha=0.72, start=0.40):
    mask = Image.new("L", (1, h))
    px = mask.load()
    for y in range(h):
        t = (y / h - start) / max(0.01, 1 - start)
        t = min(1.0, max(0.0, t)) ** 1.25
        px[0, y] = int(255 * alpha * t)
    return mask.resize((w, h))


def apply_scrim(img, alpha=0.72, start=0.40):
    w, h = img.size
    mask = _scrim_mask(w, h, alpha, start)
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, mask)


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
    canvas = render_backdrop(c).convert("RGBA")
    canvas = Image.alpha_composite(canvas, render_photo(c))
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



def render_photo(conf=None, scale=1.0):
    """原图层（RGBA）：只按缩放/平移摆放原图，露出的边缘透明；压暗只压在照片上。

    scale<1 用于预览（半尺寸出图快 4 倍），不透明像素仍是 255，导出走 render_conf 全尺寸。
    """
    c = _norm_conf(conf or load_conf())
    if not c.get("image"):
        raise ValueError("还没选封面图")
    w, h = max(1, int(round(W * scale))), max(1, int(round(H * scale)))
    path = resolve_source(c["image"], c.get("src_ts", 0.3))
    im, ox, oy, nw, nh = _scaled_cover(path, w, h, c.get("focus"), (c.get("focus") or {}).get("zoom", 1.0))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.paste(im, (int(round(ox)), int(round(oy))))
    s = c.get("scrim") or {}
    if s.get("on", True):
        mask = _scrim_mask(w, h, s.get("alpha", 0.72), s.get("start", 0.40))
        a = ImageChops.multiply(mask, layer.getchannel("A"))
        if a.getbbox():
            dark = Image.new("RGBA", (w, h), (0, 0, 0, 255))
            dark.putalpha(a)
            layer = Image.alpha_composite(layer, dark)
    return layer


def render_backdrop(conf=None, scale=1.0):
    """模糊压暗背景（不随平移/缩放变，只跟原图和压暗设置）：拖出边界时露在后面的就是它"""
    c = _norm_conf(conf or load_conf())
    if not c.get("image"):
        raise ValueError("还没选封面图")
    w, h = max(1, int(round(W * scale))), max(1, int(round(H * scale)))
    path = resolve_source(c["image"], c.get("src_ts", 0.3))
    im = Image.open(path).convert("RGB")
    bg = _backdrop_from(im, w, h)
    s = c.get("scrim") or {}
    if s.get("on", True):
        bg = apply_scrim(bg, s.get("alpha", 0.72), s.get("start", 0.40))
    return bg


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
