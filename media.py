# -*- coding: utf-8 -*-
"""素材清点：探测属性、抽四帧拼图、按规则判定可用性

ffmpeg / ffprobe 优先用剪映自带的，其次环境变量，最后 PATH。
拼图只存一张 2x2（每帧 640x360），不保留单帧。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".flv", ".wmv", ".m4v", ".webm", ".ts"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

JIANYING_ROOT = "D:/剪影/JianyingPro"
MIN_SIDE = 720          # 短边低于此直接剔除
SHEET_VER = 2           # 缩略图生成规则版本，改规则就 +1，旧缓存自动失效
MIN_DUR = 1.5           # 短于此时长无法撑起一个画面

# 剪映自带的 ffprobe 是定制版，读不到 Display Matrix / rotate，
# 竖拍视频会被当成横屏。优先用 pip 装的 pymediainfo，其次技能包里的 vendor。
MediaInfo = None
try:
    from pymediainfo import MediaInfo
except Exception:
    _VENDOR = r"C:\Users\Administrator\.workbuddy\skills\剪映剪辑（航行）\scripts\vendor"
    try:
        if os.path.isdir(_VENDOR) and _VENDOR not in sys.path:
            sys.path.insert(0, _VENDOR)
        from pymediainfo import MediaInfo
    except Exception:
        MediaInfo = None

TMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_tmp")
os.makedirs(TMP_DIR, exist_ok=True)
_tls = threading.local()


def _tmp_frames(n=4):
    """每个线程固定一组临时帧文件名，覆盖写、从不删除。

    这台机器有批量删除守卫，扫描中反复删文件会触发 SystemExit，
    所以改成覆盖复用，代价只是目录里残留十来个垃圾文件。
    """
    if not hasattr(_tls, "pfx"):
        _tls.pfx = os.path.join(TMP_DIR, "t%d" % threading.get_ident())
    return ["%s.f%d.jpg" % (_tls.pfx, i) for i in range(n)]


def _jianying(exe):
    if not os.path.isdir(JIANYING_ROOT):
        return None
    best = None
    for d in os.listdir(JIANYING_ROOT):
        p = os.path.join(JIANYING_ROOT, d, exe)
        if os.path.exists(p):
            key = tuple(int(x) for x in d.replace("-", ".").split(".") if x.isdigit())
            if best is None or key > best[0]:
                best = (key, p)
    return best[1] if best else None


def _which(exe):
    from shutil import which
    return which(exe)


FFMPEG = os.environ.get("FFMPEG") or _jianying("ffmpeg.exe") or _which("ffmpeg")
FFPROBE = os.environ.get("FFPROBE") or _jianying("ffprobe.exe") or _which("ffprobe")


def ready():
    return bool(FFMPEG and FFPROBE)


def _run(args, timeout=120):
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


# ---------- 探测 ----------

def _rotation(path):
    """读出旋转角度。读不到就当 0。"""
    if MediaInfo is None:
        return 0.0
    try:
        for t in MediaInfo.parse(path).tracks:
            if t.track_type == "Video":
                return float(getattr(t, "rotation", 0) or 0)
    except Exception:
        pass
    return 0.0


def probe(path, is_video=True):
    r = _run([FFPROBE, "-v", "error", "-select_streams", "v:0",
              "-show_entries", "stream=width,height,codec_name,avg_frame_rate:format=duration",
              "-of", "json", path], timeout=60)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "ffprobe failed").strip()[:200])
    j = json.loads(r.stdout or "{}")
    streams = j.get("streams") or []
    if not streams:
        raise RuntimeError("没有视频流")
    s = streams[0]
    dur = 0.0
    fmt = j.get("format") or {}
    try:
        dur = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    fps = 0.0
    rate = s.get("avg_frame_rate") or "0/0"
    try:
        a, b = rate.split("/")
        if float(b):
            fps = round(float(a) / float(b), 2)
    except (ValueError, ZeroDivisionError):
        pass

    w = int(s.get("width") or 0)
    h = int(s.get("height") or 0)
    rot = _rotation(path) if is_video else 0.0
    if abs(rot) % 180 == 90:      # 竖拍：编码尺寸是横的，显示时转 90°
        w, h = h, w

    return {
        "w": w,
        "h": h,
        "codec": (s.get("codec_name") or "").lower(),
        "dur": round(dur, 2),
        "fps": fps,
        "size": os.path.getsize(path),
        "rot": rot,
    }


# ---------- 拼图 ----------

def _key(path):
    st = os.stat(path)
    raw = "%s|%d|%d" % (os.path.abspath(path).lower(), st.st_size, int(st.st_mtime))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def file_id(path):
    """素材身份 = 绝对路径的短哈希。同一文件在不同目录就是两条素材。"""
    return hashlib.md5(os.path.abspath(path).lower().encode("utf-8")).hexdigest()[:12]


def ensure_ids(items):
    """老数据补 id，返回是否改过"""
    changed = False
    for it in items:
        if not it.get("id"):
            it["id"] = file_id(it.get("path") or it.get("name") or "")
            changed = True
    return changed


CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media_cache.json")


def _load_cache():
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(data):
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, CACHE_FILE)


# ---------- 语义索引 ----------

INDEX_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media_index.json")


def load_index():
    """语义索引：{素材文件名: {what, fit, note, kind, dur, shape}}"""
    if not os.path.exists(INDEX_FILE):
        return {}
    try:
        with open(INDEX_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    if isinstance(d, dict) and isinstance(d.get("items"), dict):
        return d["items"]
    return d if isinstance(d, dict) else {}


def save_index(data):
    tmp = INDEX_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": data}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, INDEX_FILE)


# ---------- 拆画面 ----------

MIN_SHOT = 0.4     # 一个画面至少这么长，拆刀数按它封顶
MAX_PARTS = 6      # 一句最多拆这么多刀，再多也没法看


def split_shots(sents):
    """一句一画面；要不要共用、拆几刀由 sentences.json 的 join_next / parts 决定。

    join_next：这一句和下一句共用一个画面。
    parts    ：这一组画面切几刀（只看组首句）。
    这里不做任何按时间的自动合并/拆分，只把时长均分。
    """
    groups = []
    for s in sents:
        if s.get("start") is None:
            continue
        join = bool(s.get("join_next"))
        if groups and groups[-1]["join_next"]:
            g = groups[-1]
            g["end"] = s["end"]
            g["dur"] = round(g["end"] - g["start"], 2)
            g["text"] += s["text"]
            g["sents"].append(s["n"])
            g["join_next"] = join
            if s.get("scene"):
                g["scene"] = (g["scene"] + " / " + s["scene"]).strip(" /")
        else:
            groups.append({
                "start": s["start"], "end": s["end"], "dur": s["dur"],
                "text": s["text"], "sents": [s["n"]],
                "scene": s.get("scene") or "",
                "join_next": join,
                "parts": max(1, int(s.get("parts") or 1)),
            })

    shots, n = [], 0
    for g in groups:
        cap = max(1, int(g["dur"] // MIN_SHOT))
        parts = max(1, min(g["parts"], cap, MAX_PARTS))
        step = g["dur"] / parts
        for k in range(parts):
            n += 1
            st = round(g["start"] + k * step, 2)
            en = g["end"] if k == parts - 1 else round(g["start"] + (k + 1) * step, 2)
            shots.append({
                "n": n,
                "sents": g["sents"],
                "text": g["text"],
                "part": k + 1,
                "parts": parts,
                "start": st,
                "end": en,
                "dur": round(en - st, 2),
                "scene": g["scene"],
                "join_next": g["join_next"],
                "media": "",
                "src_in": 0,
                "src_out": 0,
                "trans": "硬切",
                "black": False,
                "note": "",
            })
    return shots


# ---------- 分镜校验 ----------

REUSE_MAX = 2
REUSE_GAP = 15.0
SOFT_TRANS = ("叠化", "推", "擦")


def check_shots(shots, media_map):
    """跑硬规则，返回每条画面的问题列表 + 汇总。

    media_map: {素材文件名: {dur, w, h, ...}}
    """
    problems = {s["n"]: [] for s in shots}
    used = {}
    for s in shots:
        if s.get("black") or not s.get("media"):
            if s.get("black") and not (s.get("note") or "").strip():
                problems[s["n"]].append("黑镜没写补什么")
            continue
        used.setdefault(s["media"], []).append(s)

    for name, rows in used.items():
        if len(rows) > REUSE_MAX:
            for r in rows:
                problems[r["n"]].append("素材复用 %d 次（上限 %d）" % (len(rows), REUSE_MAX))
        for i in range(len(rows) - 1):
            a, b = rows[i], rows[i + 1]
            if a.get("sents") and a.get("sents") == b.get("sents"):
                continue        # 同一句拆出来的几段，本来就共用一条素材
            gap = b["start"] - a["end"]
            if gap < REUSE_GAP:
                problems[b["n"]].append("与上次复用间隔 %.1f 秒（需 ≥%d）" % (gap, REUSE_GAP))
            if b["n"] - a["n"] == 1:
                problems[a["n"]].append("相邻画面重复用同一素材")

    for s in shots:
        if not s.get("media") or s.get("black"):
            continue
        m = media_map.get(s["media"])
        if not m:
            problems[s["n"]].append("素材不在清单里")
            continue
        # 图片没有入出点，按画面时长静止展示，不受源素材长度约束
        if m.get("kind") == "image":
            continue
        span = (s.get("src_out") or 0) - (s.get("src_in") or 0)
        if span + 0.05 < s["dur"]:
            problems[s["n"]].append("入出点只有 %.2f 秒，填不满 %.2f 秒" % (span, s["dur"]))
        if (s.get("src_out") or 0) > m.get("dur", 0) + 0.05:
            problems[s["n"]].append("出入点超出素材长度 %.2f 秒" % m.get("dur", 0))

    images = sum(1 for s in shots
                 if (media_map.get(s.get("media")) or {}).get("kind") == "image")
    img_ratio = images / max(1, len(shots))
    if images and img_ratio > 0.2:
        msg = "图片画面 %d/%d（%.0f%%），超过 20%% 上限" % (images, len(shots), img_ratio * 100)
        for s in shots:
            if (media_map.get(s.get("media")) or {}).get("kind") == "image":
                problems[s["n"]].append(msg)

    soft = [s for s in shots if s.get("trans") in SOFT_TRANS]
    ratio = len(soft) / max(1, len(shots))
    for i in range(len(shots) - 1):
        if shots[i].get("trans") in SOFT_TRANS and shots[i + 1].get("trans") in SOFT_TRANS:
            problems[shots[i]["n"]].append("与前一个都是非硬切")
    if ratio > 0.2:
        for s in soft:
            problems[s["n"]].append("非硬切占比 %.0f%%（上限 20%%）" % (ratio * 100))

    black = sum(1 for s in shots if s.get("black") or not s.get("media"))
    landscape = sum(1 for s in shots
                    if (media_map.get(s.get("media")) or {}).get("w", 0)
                    > (media_map.get(s.get("media")) or {}).get("h", 0))
    reuse = max([len(v) for v in used.values()], default=0)
    stats = {
        "shots": len(shots),
        "landscape": landscape,
        "images": images,
        "img_pct": round(img_ratio * 100, 1),
        "black": black,
        "black_pct": round(black / max(1, len(shots)) * 100, 1),
        "max_reuse": reuse,
        "soft_trans": len(soft),
        "soft_pct": round(ratio * 100, 1),
        "media_used": len(used),
        "total_dur": round(sum(s["dur"] for s in shots), 2),
        "error_rows": sum(1 for v in problems.values() if v),
    }
    return problems, stats


def _box(w, h):
    """按素材方向选择单帧容器，竖的用竖框，避免大片黑边"""
    return (360, 640) if h > w else (640, 360)


def _frame(video, t, out, fw, fh):
    vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,"
          "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black" % (fw, fh, fw, fh))
    r = _run([FFMPEG, "-ss", "%.2f" % t, "-i", video, "-frames:v", "1",
              "-vf", vf, "-q:v", "4", "-y", out], timeout=90)
    return r.returncode == 0 and os.path.exists(out)


def make_sheet(video, dur, out_path, w=0, h=0):
    """抽 10/35/60/85% 四帧拼成 2x2。临时帧覆盖复用，不删除。"""
    fw, fh = _box(w, h)
    times = [dur * p for p in (0.10, 0.35, 0.60, 0.85)]
    frames = _tmp_frames(4)
    for i, t in enumerate(times):
        if not _frame(video, t, frames[i], fw, fh):
            raise RuntimeError("第 %d 帧抽取失败（%.2fs）" % (i + 1, t))
    args = [FFMPEG]
    for fp in frames:
        args += ["-i", fp]
    args += ["-filter_complex", "[0:v][1:v]hstack[t];[2:v][3:v]hstack[b];[t][b]vstack",
             "-frames:v", "1", "-q:v", "4", "-y", out_path]
    r = _run(args, timeout=90)
    if r.returncode != 0 or not os.path.exists(out_path):
        raise RuntimeError((r.stderr or "拼图失败").strip()[:160])
    return True


def make_thumb(image, out_path, w=0, h=0):
    """图片缩略图保持原始比例，不补黑边——补边会让人误判成片画幅"""
    vf = "scale=640:640:force_original_aspect_ratio=decrease"
    r = _run([FFMPEG, "-i", image, "-frames:v", "1", "-vf", vf,
              "-q:v", "4", "-y", out_path], timeout=60)
    return r.returncode == 0 and os.path.exists(out_path)


CLIP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clips")


_SEARCH_STOP = set("的地得了是在和与及或把被就也都又很个这那些为以于")


def search_tokens(q):
    """场景描述 → 字面检索词：整段 + 中文二字词（不依赖词典/模型）"""
    s = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", " ", (q or "").strip().lower())
    toks = set()
    for seg in s.split():
        if len(seg) >= 2:
            toks.add(seg)
        if len(seg) >= 2 and any("\u4e00" <= c <= "\u9fff" for c in seg):
            for i in range(len(seg) - 1):
                toks.add(seg[i:i + 2])
    if not toks and s.strip():
        toks.add(s.strip())
    return sorted(toks)


def search_tokens_fallback(q):
    """主检索词一条都没命中时的退路：按单字找，去掉常见虚词"""
    s = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", " ", (q or "").strip().lower())
    return sorted({c for c in s if c.strip() and c not in _SEARCH_STOP})


def search_score(tokens, parts):
    """parts: [(text, weight)]；返回 (score, hits)。命中次数封顶 2，避免长描述刷分"""
    score, hits = 0.0, []
    for t in tokens:
        got = False
        for txt, w in parts:
            if not txt:
                continue
            c = txt.lower().count(t)
            if c:
                got = True
                score += w * min(c, 2)
        if got:
            hits.append(t)
    return score, hits


def strip(src, dur, out_dir, n=14, h=180, vw=100):
    """整条素材均匀抽 n 帧拼成一条横带，供「修剪」弹窗选入出点。

    返回 (文件名, 每帧对应时间)；失败返回 (None, [])。
    每帧裁成 vw×h 的同一格，前端按百分比摆放手柄即可对上时间。
    """
    n = max(4, min(40, int(n)))
    dur = float(dur or 0)
    if dur <= 0.2:
        return None, []
    try:
        tag = "%s_%d_%d_%d" % (_key(src), n, h, int(dur * 10))
    except OSError:
        return None, []
    os.makedirs(out_dir, exist_ok=True)
    name = "strip_%s.jpg" % tag
    fp = os.path.join(out_dir, name)
    if not os.path.exists(fp) or os.path.getsize(fp) < 500:
        fps = n / dur
        vf = ("fps=%.6f,scale=%d:%d:force_original_aspect_ratio=increase,"
              "crop=%d:%d,tile=%dx1" % (fps, vw, h, vw, h, n))
        r = _run([FFMPEG, "-i", src, "-vf", vf, "-frames:v", "1",
                  "-q:v", "4", "-y", fp], timeout=120)
        if r.returncode != 0 or not os.path.exists(fp) or os.path.getsize(fp) < 500:
            return None, []
    return name, [round((i + 0.5) / n * dur, 2) for i in range(n)]


def make_clip(src, t_in, t_out, out_path, width=540):
    """截一小段转成浏览器能播的 mp4，用于复检画面

    剪映自带的 ffmpeg 没有编入 libx264，只能用硬件编码器。
    预览不需要声音，去掉音轨更稳（也避开 aac 编码器可能缺失的问题）。
    """
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    dur = max(0.3, float(t_out) - float(t_in))
    for enc, extra in (("h264_nvenc", ["-preset", "fast", "-b:v", "900k"]),
                       ("h264_mf", ["-b:v", "900k"])):
        r = _run([FFMPEG, "-ss", "%.2f" % float(t_in), "-i", src,
                  "-t", "%.2f" % dur, "-vf", "scale=%d:-2" % width,
                  "-c:v", enc] + extra +
                 ["-an", "-movflags", "+faststart", "-y", out_path], timeout=120)
        if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 500:
            return True
    return False


# ---------- 判定 ----------

def judge(w, h, dur, codec, kind="video"):
    """返回 (等级, 说明)。等级：ok / warn / drop

    方向不参与判定：横屏素材用于竖屏成片是常规做法（保持比例 + 模糊填充），
    逐条报警只会把真正的问题淹掉。方向只在界面上标注。
    """
    if not w or not h:
        return "drop", "读不到画面尺寸"
    if min(w, h) < MIN_SIDE:
        return "drop", "%d×%d 低于 720p" % (w, h)
    # 图片不查时长：ffprobe 对静图返回的是单帧时长，不是素材长度
    if kind == "video" and dur and dur < MIN_DUR:
        return "drop", "仅 %.1f 秒，撑不起一个画面" % dur

    notes = []
    if codec in ("hevc", "h265"):
        notes.append("HEVC 编码，剪映导出较慢")
    if kind == "video" and dur and dur < 3:
        notes.append("时长偏短，画面调度要留余量")
    return ("warn" if notes else "ok"), "；".join(notes)


# ---------- 扫描 ----------

def collect(root):
    out = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            ext = os.path.splitext(n)[1].lower()
            if ext in VIDEO_EXT:
                out.append((os.path.join(dirpath, n), "video"))
            elif ext in IMAGE_EXT:
                out.append((os.path.join(dirpath, n), "image"))
    out.sort(key=lambda x: x[0].lower())
    return out


def scan(root, aspect, sheet_dir, progress, workers=4):
    """扫描目录。同一条素材（路径+大小+修改时间没变）直接读索引，不重复探测。

    progress 是可变 dict，用于外部读进度；hits 记录命中缓存的条数。
    """
    os.makedirs(sheet_dir, exist_ok=True)
    files = collect(root)
    progress["total"] = len(files)
    progress["done"] = 0
    progress["hits"] = 0
    results = [None] * len(files)
    cache = _load_cache()
    fresh = {}

    def one(idx_item):
        idx, (path, kind) = idx_item
        name = os.path.relpath(path, root)
        fid = file_id(path)
        try:
            key = _key(path)
        except OSError as e:
            progress["done"] += 1
            return idx, {"id": fid, "root": root, "file": name, "name": os.path.basename(path),
                         "kind": kind, "path": path, "verdict": "drop",
                         "note": "读不到文件：%s" % e, "sheet": ""}

        cached = cache.get(key)
        if cached and cached.get("sv") == SHEET_VER and cached.get("sheet") and \
                os.path.exists(os.path.join(sheet_dir, cached["sheet"])):
            entry = dict(cached)
            entry.update({"id": fid, "root": root, "file": name,
                          "name": os.path.basename(path), "path": path, "cached": True})
            fresh[key] = cached
            progress["done"] += 1
            progress["hits"] = progress.get("hits", 0) + 1
            return idx, entry

        entry = {"id": fid, "root": root, "file": name,
                 "name": os.path.basename(path), "kind": kind, "path": path}
        try:
            meta = probe(path, kind == "video")
            entry.update(meta)
            bw, bh = _box(meta["w"], meta["h"])
            # 图片保持原比例，文件名里不带宽高，避免与旧的补边缩略图混淆
            sheet_name = ("%s_v_%dx%d.jpg" % (key, bw, bh)) if kind == "video" \
                else ("%s_i_fit.jpg" % key)
            sheet_path = os.path.join(sheet_dir, sheet_name)
            if not os.path.exists(sheet_path):
                if kind == "video":
                    make_sheet(path, meta["dur"], sheet_path, meta["w"], meta["h"])
                else:
                    make_thumb(path, sheet_path, meta["w"], meta["h"])
                    entry["dur"] = 0
            entry["sheet"] = sheet_name
            entry["sv"] = SHEET_VER
            level, note = judge(meta["w"], meta["h"], meta.get("dur", 0),
                                meta.get("codec", ""), kind)
            entry["verdict"], entry["note"] = level, note
            fresh[key] = {k: v for k, v in entry.items()
                          if k not in ("file", "name", "path", "cached")}
        except Exception as e:
            entry["verdict"] = "drop"
            entry["note"] = str(e)[:120]
            entry["sheet"] = ""
        progress["done"] += 1
        return idx, entry

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, entry in pool.map(one, list(enumerate(files))):
            results[idx] = entry

    if fresh:
        cache.update(fresh)
        _save_cache(cache)
    return results
