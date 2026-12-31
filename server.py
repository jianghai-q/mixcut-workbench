# -*- coding: utf-8 -*-
"""混剪工作台 · 第 1 步：文案 → TTS 口播"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlparse

import edge_tts
import media
import store

BASE = os.path.dirname(os.path.abspath(__file__))
DOC = SENT = AUDIO = SHEETS = CLIPS = OUT = SHOTS = SCAN_FILE = DESC_FILE = STRIPS = ""
BGM = os.path.join(BASE, "bgm")
SAMPLE_BG = SAMPLE_META = ""
PORT = 8780


def reload_paths():
    """切库/切项目后重新绑定所有数据路径。"""
    global DOC, SENT, AUDIO, SHEETS, CLIPS, OUT, SHOTS, SCAN_FILE, SAMPLE_BG, SAMPLE_META, DESC_FILE, STRIPS
    lib = store.cur_library()
    proj = store.cur_project()
    if not proj:
        proj = store.create_project("默认项目", lib["id"])
    DOC = store.proj_file(proj["id"], "doc.txt")
    SENT = store.proj_file(proj["id"], "sentences.json")
    SHOTS = store.proj_file(proj["id"], "shots.json")
    AUDIO = store.proj_file(proj["id"], "audio")
    CLIPS = store.proj_file(proj["id"], "clips")
    OUT = store.proj_file(proj["id"], "out")
    SHEETS = store.lib_file(lib["id"], "sheets")
    STRIPS = store.lib_file(lib["id"], "strips")
    SCAN_FILE = store.lib_file(lib["id"], "scan_result.json")
    DESC_FILE = store.lib_file(lib["id"], "media_index.json")
    SAMPLE_BG = os.path.join(OUT, "_sample_bg.jpg")
    SAMPLE_META = os.path.join(OUT, "_sample.json")
    for d in (AUDIO, CLIPS, OUT, SHEETS, STRIPS):
        os.makedirs(d, exist_ok=True)
    import cover as _cover      # 封面：素材跟库、配置与成品跟项目
    _cover.configure(SCAN_FILE, OUT, store.proj_file(proj["id"], "cover_config.json"))
    import subimg as _subimg    # 字幕样式：一个项目一套
    _subimg.configure(store.proj_file(proj["id"], "subs_png"),
                      store.proj_file(proj["id"], "subtitle_style.json"))
    # media 模块的默认路径也跟库走，避免扫描/索引写回工作台根目录
    media.INDEX_FILE = DESC_FILE
    media.CACHE_FILE = store.lib_file(lib["id"], "media_cache.json")
    try:
        ensure_media_identity()   # 老数据：文件名索引迁到路径 id
        ensure_doc_consistency()  # 文案变了就清掉旧句子/分镜，别沿用上一条视频的
        ensure_plan()             # 老项目：把现有画面反推成划分决策
    except Exception:
        pass

SCAN = {"running": False, "total": 0, "done": 0, "items": [],
        "error": "", "dir": "", "aspect": "portrait"}
SCAN_LOCK = threading.Lock()   # scan_result.json 读-改-写互斥：扫描线程 vs 删除接口
_PURGED = set()                # 本次运行中被删掉的素材 id，重扫合并时不再带回

RENDER = {"running": False, "stage": "", "msg": "", "log": [], "url": "",
          "at": "", "error": ""}

AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac")


def list_bgm():
    """bgm/ 目录下的曲子，给前端下拉用"""
    os.makedirs(BGM, exist_ok=True)
    out = []
    for fn in sorted(os.listdir(BGM)):
        if fn.lower().endswith(AUDIO_EXT):
            out.append({"name": fn, "path": os.path.join(BGM, fn),
                        "size": os.path.getsize(os.path.join(BGM, fn))})
    return out


def sample_source():
    """字幕样张的底图 + 示例文案：挑一句最长、用竖屏视频的画面"""
    if os.path.exists(SAMPLE_BG) and os.path.exists(SAMPLE_META):
        try:
            with open(SAMPLE_META, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    os.makedirs(OUT, exist_ok=True)
    try:
        with open(SHOTS, encoding="utf-8") as f:
            shots = json.load(f).get("items") or []
        with open(SCAN_FILE, encoding="utf-8") as f:
            scan = {x.get("id") or x["name"]: x for x in (json.load(f).get("items") or [])}
    except Exception:
        return {"text": "字幕样式预览"}

    cand = []
    for s in shots:
        m = scan.get(s.get("media") or "")
        if not m or m.get("kind") != "video" or m["w"] >= m["h"]:
            continue
        cand.append((len(s.get("text") or ""), s, m))
    cand.sort(key=lambda x: -x[0])

    for _, s, m in cand:
        t = (s.get("src_in") or 0) + s["dur"] * 0.45
        subprocess.run([media.FFMPEG, "-ss", "%.2f" % t, "-i", m["path"],
                        "-frames:v", "1",
                        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,"
                               "crop=1080:1920",
                        "-q:v", "2", "-y", SAMPLE_BG],
                       capture_output=True)
        if os.path.exists(SAMPLE_BG):
            info = {"text": s["text"], "media": m["name"]}
            with open(SAMPLE_META, "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False)
            return info
    return {"text": "字幕样式预览"}

VOICES = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓", "sex": "女", "style": "温暖叙事"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊", "sex": "女", "style": "活泼"},
    {"id": "zh-CN-YunxiNeural", "name": "云希", "sex": "男", "style": "阳光"},
    {"id": "zh-CN-YunjianNeural", "name": "云健", "sex": "男", "style": "激情解说"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬", "sex": "男", "style": "新闻播报"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏", "sex": "男", "style": "少年感"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "小北", "sex": "女", "style": "东北话"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "小妮", "sex": "女", "style": "陕西话"},
]

DEFAULT_VOICE = "zh-CN-YunjianNeural"


def scan_items():
    """扫描结果：内存优先，服务刚重启时回落到 scan_result.json"""
    items = SCAN.get("items") or []
    if not items and os.path.exists(SCAN_FILE):
        try:
            with open(SCAN_FILE, encoding="utf-8") as f:
                items = json.load(f).get("items") or []
        except Exception:
            items = []
    return items


def load_desc():
    try:
        with open(DESC_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    if isinstance(d.get("items"), dict):
        return d["items"]
    return d if isinstance(d, dict) else {}


def save_desc(items):
    os.makedirs(os.path.dirname(DESC_FILE), exist_ok=True)
    tmp = DESC_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DESC_FILE)


def load_scan_file():
    try:
        with open(SCAN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_scan_file(d):
    os.makedirs(os.path.dirname(SCAN_FILE), exist_ok=True)
    tmp = SCAN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, SCAN_FILE)


def lib_roots(lib):
    """库的素材目录列表；老库只有一个 root"""
    rs = [r for r in (lib or {}).get("roots") or [] if r.get("path")]
    if not rs and (lib or {}).get("root"):
        rs = [{"path": lib["root"]}]
    return rs


def ensure_media_identity():
    """把按文件名索引的老数据迁到「路径哈希 id」上，同一个文件名在不同目录算两条"""
    d = load_scan_file()
    items = d.get("items") or []
    if not items:
        return
    changed = media.ensure_ids(items)

    # 老素材没有来源目录，按库原来的单 root 补上
    lib = store.cur_library() or {}
    legacy = (lib_roots(lib)[0]["path"] if lib_roots(lib) else "") or lib.get("root") or ""
    for it in items:
        if not it.get("root"):
            it["root"] = legacy
            changed = True
    if legacy and not lib.get("roots"):
        store.update_library(lib["id"], {"roots": [{"path": legacy,
                                                   "at": datetime.now().isoformat(timespec="seconds")}],
                                        "root": legacy})
    by_name = {}
    for it in items:
        by_name.setdefault(it.get("name") or "", []).append(it["id"])
    id_set = {it["id"] for it in items}

    idx = load_desc()
    new_idx, moved = {}, 0
    for k, v in idx.items():
        if k in id_set:
            new_idx[k] = v
        elif len(by_name.get(k) or []) == 1:
            new_idx[by_name[k][0]] = v
            moved += 1
        else:
            new_idx[k] = v          # 认不出来的留着，页面按孤儿处理
    if moved or changed:
        save_desc(new_idx)

    sh = read_shots()
    hit = 0
    for s in sh.get("items") or []:
        m = s.get("media") or ""
        if m and m not in id_set and len(by_name.get(m) or []) == 1:
            s["media"] = by_name[m][0]
            hit += 1
    if hit:
        write_shots(sh)

    try:
        import cover as _cover
        c = _cover.load_conf()
        img = c.get("image") or ""
        if img and img not in id_set and len(by_name.get(img) or []) == 1:
            c["image"] = by_name[img][0]
            _cover.save_conf(c)
    except Exception:
        pass

    if changed:
        save_scan_file(d)


def purge_media(ids):
    """从库清单、描述索引、缩略图里彻底删掉这些素材"""
    ids = set(ids)
    if not ids:
        return 0
    _PURGED.update(ids)
    with SCAN_LOCK:
        d = load_scan_file()
        items = d.get("items") or []
        gone = [x for x in items if x.get("id") in ids]
        d["items"] = [x for x in items if x.get("id") not in ids]
        save_scan_file(d)

    idx = load_desc()
    up_dir = os.path.join(os.path.dirname(SCAN_FILE), "uploads")
    for x in gone:
        idx.pop(x["id"], None)
        sheet = x.get("sheet") or ""
        if sheet:
            try:
                os.remove(os.path.join(SHEETS, os.path.basename(sheet)))
            except OSError:
                pass
        # 上传进库的图片：文件在工作台库目录里，删素材连文件一起清掉
        if x.get("uploaded"):
            fp = x.get("path") or ""
            if fp and os.path.dirname(os.path.abspath(fp)) == os.path.abspath(up_dir):
                try:
                    os.remove(fp)
                except OSError:
                    pass
    save_desc(idx)

    SCAN["items"] = d["items"]
    SCAN["total"] = len(d["items"])
    SCAN["done"] = len(d["items"])
    return len(gone)


def _tags_of(d):
    t = (d or {}).get("tags") or {}
    return {k: [str(x) for x in (t.get(k) or []) if str(x).strip()]
            for k in store.DIM_ORDER}


def desc_rows():
    """素材 + 语义描述合并成页面要的一张表（id 是主键，name 只用于显示）"""
    items = [x for x in scan_items() if x.get("verdict") != "drop"]
    idx = load_desc()
    rows, done = [], 0
    seen = set()
    for x in items:
        fid = x.get("id") or media.file_id(x.get("path") or "")
        name = x.get("name") or ""
        seen.add(fid)
        d = idx.get(fid) or {}
        what = (d.get("what") or "").strip()
        rows.append({
            "id": fid, "name": name, "root": x.get("root", ""),
            "file": x.get("file") or name, "kind": x.get("kind"),
            "w": x.get("w", 0), "h": x.get("h", 0), "dur": x.get("dur", 0),
            "sheet": x.get("sheet", ""), "verdict": x.get("verdict", ""),
            "note": x.get("note", ""),
            "what": what, "fit": d.get("fit") or [], "dnote": d.get("note", ""),
            "tags": _tags_of(d),
            "at": d.get("at", ""), "by": d.get("by", ""),
            "status": "done" if what else "todo",
        })
        done += 1 if what else 0
    orphan = [n for n in idx if n not in seen]
    return rows, done, orphan


def _use_count():
    try:
        with open(SHOTS, encoding="utf-8") as f:
            items = json.load(f).get("items") or []
    except Exception:
        items = []
    c = {}
    for s in items:
        m = s.get("media") or ""
        if m:
            c[m] = c.get(m, 0) + 1
    return c


def parse_tag_filter(raw):
    sel = {}
    for part in (raw or "").split("|"):
        if ":" not in part:
            continue
        dim, vals = part.split(":", 1)
        dim = dim.strip()
        if dim not in store.DIM_ORDER:
            continue
        sel[dim] = [v.strip() for v in vals.split(",") if v.strip()]
    return sel


def _search_parts(r):
    """搜索打分字段与权重：what/fit 最重，标签次之，备注和文件名轻"""
    tags = r.get("tags") or {}
    tag_txt = " ".join(x for dim in store.DIM_ORDER for x in (tags.get(dim) or []))
    return [(r.get("what") or "", 3.0),
            (" ".join(r.get("fit") or []), 3.0),
            (tag_txt, 2.0),
            (r.get("dnote") or "", 1.0),
            ((r.get("name") or "") + " " + (r.get("file") or ""), 0.5)]


def media_query(q="", tags="", sort="relevance", offset=0, limit=60, status="all"):
    rows, _, _ = desc_rows()
    use = _use_count()
    sel = parse_tag_filter(tags)
    q = (q or "").strip().lower()
    for r in rows:
        r["use"] = use.get(r["id"], 0)

    def tag_ok(r):
        for dim, vals in sel.items():
            if vals and not (set(vals) & set((r.get("tags") or {}).get(dim) or [])):
                return False
        return True

    def mark(r, toks):
        """按场景描述算相关度；没撞上任何词就剔除"""
        if not q:
            return True
        sc, hits = media.search_score(toks, _search_parts(r))
        if sc <= 0:
            return False
        r["match"] = round(sc, 1)
        r["hits"] = hits[:8]
        return True

    base = [r for r in rows if tag_ok(r)]
    if q:
        toks = media.search_tokens(q)
        filtered = [r for r in base if mark(r, toks)]
        if not filtered:
            # 二字词一个都没撞上：退到单字兜底，宁可多给几条也别 0 结果
            toks = media.search_tokens_fallback(q)
            for r in base:
                r.pop("match", None)
                r.pop("hits", None)
            filtered = [r for r in base if mark(r, toks)]
    else:
        filtered = base
    if status == "todo":
        filtered = [r for r in filtered if r.get("status") != "done"]
    elif status == "done":
        filtered = [r for r in filtered if r.get("status") == "done"]

    if sort == "dur":
        filtered.sort(key=lambda r: -(r.get("dur") or 0))
    elif sort == "recent":
        filtered.sort(key=lambda r: r.get("at") or "", reverse=True)
    elif sort == "use":
        filtered.sort(key=lambda r: (-r.get("use", 0), r.get("name", "")))
    elif q:
        filtered.sort(key=lambda r: (-(r.get("match") or 0), -r.get("use", 0), r.get("name", "")))

    facet = {k: {} for k in store.DIM_ORDER}
    for r in filtered:
        for k, vals in (r.get("tags") or {}).items():
            for v in vals:
                facet.setdefault(k, {})[v] = facet[k].get(v, 0) + 1

    total = len(filtered)
    page = filtered[offset:offset + limit]
    done = sum(1 for r in rows if r.get("status") == "done")
    tagged = sum(1 for r in rows if any((r.get("tags") or {}).get(k) for k in store.DIM_ORDER))
    return {"ok": True, "items": page, "total": total, "offset": offset,
            "limit": limit, "facet": facet, "selected": sel,
            "all": len(rows), "done": done, "todo": len(rows) - done,
            "tagged": tagged}


def vocab_usage():
    counts = {k: {} for k in store.DIM_ORDER}
    for d in load_desc().values():
        for k, vals in _tags_of(d).items():
            for v in vals:
                counts[k][v] = counts[k].get(v, 0) + 1
    return counts


def read_doc():
    if not os.path.exists(DOC):
        return {"text": "", "saved_at": ""}
    with open(DOC, "r", encoding="utf-8") as f:
        text = f.read()
    ts = datetime.fromtimestamp(os.path.getmtime(DOC)).isoformat(timespec="seconds")
    return {"text": text, "saved_at": ts}


END_PUNCT = "。！？；…!?;"
MID_PUNCT = "，、,：:"
ALL_PUNCT = END_PUNCT + MID_PUNCT


def _chars(s):
    """字数口径：不含空白、不含标点（字幕上屏时标点不显示）"""
    return len(re.sub(r"[\s%s]" % re.escape(ALL_PUNCT), "", s))


def split_text(text, limit=18):
    """句末标点和逗号一起断，每段成一个短句。切不动的长句原样保留。"""
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        for seg in re.findall(r"[^%s]+[%s]*" % (ALL_PUNCT, ALL_PUNCT), line):
            seg = seg.strip()
            if seg:
                out.append(seg)
    items = []
    for i, s in enumerate(out, 1):
        c = _chars(s)
        items.append({"n": i, "text": s, "chars": c, "over": c > limit})
    return items


async def synth(text, voice, path):
    """生成音频，返回 TTS 的句子边界列表（秒）"""
    comm = edge_tts.Communicate(text, voice)
    bounds = []
    with open(path, "wb") as f:
        async for ch in comm.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] in ("WordBoundary", "SentenceBoundary"):
                bounds.append({
                    "start": ch["offset"] / 1e7,
                    "dur": ch["duration"] / 1e7,
                    "text": ch.get("text", ""),
                })
    return bounds


def _plain(s):
    return re.sub(r"[\s%s]" % re.escape(ALL_PUNCT), "", s)


def assign_timing(items, bounds):
    """把短句的起止落到音频时间轴上。逐字对齐优先，对不齐退回字数比例。"""
    total = (bounds[-1]["start"] + bounds[-1]["dur"]) if bounds else 0.0
    s_all = "".join(_plain(it["text"]) for it in items)
    t_all = "".join(_plain(b["text"]) for b in bounds)

    if not bounds or s_all != t_all:
        n_all = len(s_all) or 1
        cur = 0.0
        for it in items:
            d = total * len(_plain(it["text"])) / n_all
            it["start"], it["dur"], it["end"] = round(cur, 2), round(d, 2), round(cur + d, 2)
            cur += d
        return items, "fallback"

    spans, acc = [], 0
    for b in bounds:
        n = len(_plain(b["text"]))
        spans.append((acc, acc + n, b))
        acc += n

    pos = 0
    for it in items:
        n = len(_plain(it["text"]))
        a, b_end = pos, pos + n
        hit = None
        for s0, s1, bd in spans:
            if s0 <= a < s1:
                hit = (s0, s1, bd)
                break
        if hit is None:
            it["start"], it["dur"], it["end"] = 0.0, 0.0, 0.0
        else:
            s0, s1, bd = hit
            blen = max(s1 - s0, 1)
            t0 = bd["start"] + (a - s0) / blen * bd["dur"]
            t1 = bd["start"] + (min(b_end, s1) - s0) / blen * bd["dur"]
            it["start"], it["end"], it["dur"] = round(t0, 2), round(t1, 2), round(t1 - t0, 2)
        pos = b_end
    return items, "exact"


def ensure_audio(text, voice, kind="tts"):
    """同一段文本 + 同一音色只合成一次。返回 (文件名, 句边界)。
    生成口播与算时码共用同一份文件，不重复合成、不重复占盘。"""
    tag = hashlib.md5(text.encode("utf-8")).hexdigest()[:8]
    short = voice.split("-")[-1].replace("Neural", "")
    fname = "%s_%s_%s.mp3" % (kind, short, tag)
    fp = os.path.join(AUDIO, fname)
    meta = fp + ".json"

    if os.path.exists(fp) and os.path.exists(meta):
        try:
            with open(meta, encoding="utf-8") as f:
                m = json.load(f)
            if m.get("bounds"):
                return fname, m["bounds"]
        except Exception:
            pass

    bounds = asyncio.run(synth(text, voice, fp))
    dur = round(bounds[-1]["start"] + bounds[-1]["dur"], 2) if bounds else 0
    with open(meta, "w", encoding="utf-8") as f:
        json.dump({"dur": dur, "voice": voice, "kind": kind,
                   "chars": len(text), "bounds": bounds}, f, ensure_ascii=False)
    return fname, bounds


MAX_AUDIO = 40      # 音频最多留这么多份，按时间留新的


def cleanup_audio(keep=MAX_AUDIO):
    """旧音频连同元数据一起清掉，避免无限堆积"""
    try:
        files = [os.path.join(AUDIO, f) for f in os.listdir(AUDIO)
                 if f.endswith(".mp3") and not f.startswith("upload_")]
    except OSError:
        return
    if len(files) <= keep:
        return
    files.sort(key=os.path.getmtime)
    # 单次最多删 10 个：这台机器有批量删除守卫，删多了会 SystemExit 把主流程带崩
    for p in files[:max(0, len(files) - keep)][:10]:
        for suffix in ("", ".json"):
            try:
                os.remove(p + suffix)
            except OSError:
                pass


def read_voice():
    """当前口播来源：上传的音频，或没有（用 TTS）"""
    try:
        with open(os.path.join(AUDIO, "_voice.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def audio_dur(path):
    r = media._run([media.FFPROBE, "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", path], timeout=60)
    try:
        return round(float((r.stdout or "").strip().splitlines()[0]), 2)
    except (ValueError, IndexError):
        return 0.0


def silence_spans(path):
    """静音段 (开始, 结束)。环境噪声大或压了 BGM 时可能一个都测不到。"""
    r = media._run([media.FFMPEG, "-hide_banner", "-i", path,
                    "-af", "silencedetect=noise=-32dB:d=0.25",
                    "-f", "null", "-"], timeout=900)
    spans, cur = [], None
    for ln in (r.stderr or "").splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", ln)
        if m:
            cur = float(m.group(1))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", ln)
        if m and cur is not None:
            spans.append((cur, float(m.group(1))))
            cur = None
    return spans


def align_upload(path, items, total):
    """上传的音频没有时间戳，用「语音段 + 停顿」估算每句的起点。

    1. 先按语音时长（去掉停顿）分摊字数，得到每句的预测位置；
    2. 再把预测位置吸附到最近的「开口点」（静音结束处）。
    停顿就是句子边界最可靠的证据，吸附不上的保持预测值。
    返回 (items, 吸附数, 停顿数)
    """
    spans = silence_spans(path)
    segs, pos = [], 0.0
    for a, b in spans:
        if a - pos > 0.12:
            segs.append((pos, a - pos))
        pos = b
    if total - pos > 0.12:
        segs.append((pos, total - pos))
    if not segs:
        segs = [(0.0, total)]

    weights = [max(1, len((it.get("text") or "").strip())) for it in items]
    speech = sum(d for _, d in segs)
    rate = speech / (sum(weights) or 1)

    def to_real(x):
        acc = 0.0
        for st, d in segs:
            if x <= acc + d:
                return st + (x - acc)
            acc += d
        return segs[-1][0] + segs[-1][1]

    preds, acc = [], 0
    for w in weights[:-1]:
        acc += w
        preds.append(to_real(acc * rate))

    cands = [b for _, b in spans]
    avg = total / max(len(items), 1)
    win = min(2.0, max(1.2, avg * 0.85))
    used, bounds, snapped = set(), [0.0], 0
    for p in preds:
        best, best_d = None, 9e9
        for i, c in enumerate(cands):
            if i in used or c <= bounds[-1] + 0.2 or c > total - 0.2:
                continue
            d = abs(c - p)
            if d < best_d and d <= win:
                best, best_d = i, d
        if best is None:
            t = max(p, bounds[-1] + 0.2)
        else:
            used.add(best)
            t = cands[best]
            snapped += 1
        bounds.append(t)
    bounds.append(total)

    for i, it in enumerate(items):
        s = bounds[i]
        e = min(max(bounds[i + 1], s + 0.05), total)
        it["start"], it["end"], it["dur"] = round(s, 2), round(e, 2), round(e - s, 2)
    return items, snapped, len(cands)


def read_shots():
    if not os.path.exists(SHOTS):
        return {"items": [], "stats": {}, "problems": {}}
    try:
        with open(SHOTS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"items": [], "stats": {}, "problems": {}}


def write_shots(data):
    tmp = SHOTS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SHOTS)


def read_sents():
    try:
        with open(SENT, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_sents(data):
    tmp = SENT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SENT)


def clear_script_derived(keep_sents=False):
    """文案换了 = 换了一条视频：按旧文案产出的句子 / 分镜 / 口播来源一并清空"""
    fps = [SHOTS, os.path.join(AUDIO, "_voice.json")]
    if not keep_sents:
        fps.append(SENT)
    for fp in fps:
        try:
            if os.path.exists(fp):
                os.remove(fp)
        except OSError:
            pass


def ensure_doc_consistency():
    """文案和句子对不上（旧项目 / 中途改过文案）→ 清掉旧的句子与分镜，避免沿用上一条视频的分镜"""
    if not (os.path.exists(DOC) and os.path.exists(SENT)):
        return False
    try:
        items = read_sents().get("items") or []
        if not items:
            return False
        have = _plain("".join(str(x.get("text") or "") for x in items))
        want = _plain(read_doc().get("text") or "")
        if have == want:
            return False
    except Exception:
        return False
    clear_script_derived()
    return True


def attach_plan(d):
    """把句子上存的合并状态贴回画面，前端不用再拉一次"""
    by_n = {it["n"]: it for it in (read_sents().get("items") or [])}
    if not by_n:
        return d
    for s in d.get("items") or []:
        last = (s.get("sents") or [s.get("n")])[-1]
        s["join_next"] = bool(by_n.get(last, {}).get("join_next"))
    d["sents_total"] = len(by_n)
    return d


def ensure_plan():
    """老项目：从现有画面反推「哪几句共用、每段拆几刀」，只做一次"""
    if not (os.path.exists(SENT) and os.path.exists(SHOTS)):
        return False
    sd, sh = read_sents(), read_shots()
    items = sd.get("items") or []
    shots = sh.get("items") or []
    if not items or not shots:
        return False
    if any("parts" in it or "join_next" in it for it in items):
        return False

    by_n = {it["n"]: it for it in items}
    groups = {}
    for s in shots:
        key = tuple(s.get("sents") or [])
        if key:
            groups.setdefault(key, []).append(s)
    for key, rows in groups.items():
        first = by_n.get(key[0])
        if not first:
            continue
        first["parts"] = len(rows)
        for n in key[:-1]:
            if n in by_n:
                by_n[n]["join_next"] = True
    for it in items:
        it.setdefault("parts", 1)
        it.setdefault("join_next", False)
    write_sents(sd)
    return True


SHOT_FIELDS = ("media", "src_in", "src_out", "trans", "black", "note")


def rebuild_shots(sents, old_items):
    """按决策重建画面，尽量把已配的素材带过去。

    句子集合完全一样 → 按第几段对应；合并或拆分 → 取包含在其中的老画面的素材。
    """
    new = media.split_shots(sents)
    buckets = {}
    for o in old_items:
        key = tuple(o.get("sents") or [])
        if key:
            buckets.setdefault(key, []).append(o)

    for s in new:
        key = tuple(s["sents"])
        o = None
        if key in buckets:
            olds = buckets[key]
            o = olds[s["part"] - 1] if len(olds) >= s["part"] else olds[0]
        else:
            cand = [x for k, xs in buckets.items() if k and set(k) <= set(key) for x in xs]
            cand.sort(key=lambda x: (x.get("sents") or [0])[0])
            o = next((x for x in cand if x.get("media")), cand[0] if cand else None)
            if o is None and key:
                # 拆开共用画面：老画面包含新句集时，素材沿用给从组首句开始的那段
                for k, xs in buckets.items():
                    if k and len(k) > len(key) and list(k[:len(key)]) == list(key):
                        o = next((x for x in xs if x.get("media")), xs[0])
                        break
        if o:
            op = _plain(o.get("text") or "")
            np = _plain(s.get("text") or "")
            same_text = bool(op and np) and (op == np or op in np or np in op)
            if same_text:
                for f in SHOT_FIELDS:
                    if o.get(f) not in (None, ""):
                        s[f] = o[f]

    kept = sum(1 for s in new if s.get("media"))
    missing = len(new) - kept
    return new, kept, missing


def media_map():
    """素材 id -> 元数据（含绝对路径），用于校验和取片段"""
    out = {}
    for it in scan_items():
        if it.get("id"):
            out[it["id"]] = it
    return out


def refresh_shot_checks(data):
    mm = media_map()
    problems, stats = media.check_shots(data.get("items") or [], mm)
    data["problems"] = {str(k): v for k, v in problems.items()}
    data["stats"] = stats
    return data


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _audio(self, fp, ctype="audio/mpeg"):
        size = os.path.getsize(fp)
        rng = self.headers.get("Range") or ""
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            try:
                start = int(a or 0)
                end = int(b) if b else size - 1
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            with open(fp, "rb") as f:
                f.seek(start)
                self.wfile.write(f.read(length))
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with open(fp, "rb") as f:
            self.wfile.write(f.read())

    def do_GET(self):
        p = unquote(self.path.split("?")[0])   # 中文文件名等要解码后再匹配路由
        if p in ("/", "/index.html"):
            with open(os.path.join(BASE, "index.html"), encoding="utf-8") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif p == "/api/doc":
            self._json(read_doc())
        elif p == "/api/voices":
            self._json({"voices": VOICES, "default": DEFAULT_VOICE})
        elif p.startswith("/audio/"):
            fp = os.path.join(AUDIO, os.path.basename(p))
            if os.path.exists(fp):
                self._audio(fp)
            else:
                self._json({"error": "not found"}, 404)
        elif p == "/api/scan/status":
            if not SCAN.get("items") and os.path.exists(SCAN_FILE):
                try:
                    with open(SCAN_FILE, encoding="utf-8") as f:
                        saved = json.load(f)
                    items = saved.get("items") or []
                    SCAN["items"] = items
                    SCAN["dir"] = SCAN.get("dir") or saved.get("dir", "")
                    SCAN["aspect"] = saved.get("aspect", "portrait")
                    SCAN["total"] = len(items)
                    SCAN["done"] = len(items)
                except Exception:
                    pass
            self._json(SCAN)
        elif p == "/api/shots":
            d = attach_plan(read_shots())   # 合并状态、字幕划分都贴回画面，前端不用再拉句子表
            if d.get("items"):
                refresh_shot_checks(d)   # 规则可能改过，读的时候重算一遍，别拿旧统计
            self._json(d)
        elif p == "/api/shots/candidates":
            qs = parse_qs(urlparse(self.path).query)
            try:
                cn = int((qs.get("n") or ["0"])[0])
            except ValueError:
                cn = 0
            shot = next((x for x in (read_shots().get("items") or []) if x.get("n") == cn), None)
            if not shot:
                self._json({"ok": False, "msg": "找不到画面"}, 404)
                return
            rows, _, _ = desc_rows()
            by_id = {r["id"]: r for r in rows}
            use = _use_count()
            items = []
            for c in shot.get("candidates") or []:
                row = by_id.get(c.get("id"))
                if not row:              # 素材已删/已移除库，跳过
                    continue
                it = dict(row)
                it["use"] = use.get(row["id"], 0)
                it["reason"] = c.get("reason") or ""
                items.append(it)
            self._json({"ok": True, "query": shot.get("cand_query") or "", "items": items})
        elif p == "/api/semantic":
            self._json({"index": media.load_index()})
        elif p.startswith("/sheets/"):
            fp = os.path.join(SHEETS, os.path.basename(p))
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "image/jpeg")
            else:
                self._json({"error": "not found"}, 404)
        elif p == "/api/media/strip":
            qs = parse_qs(urlparse(self.path).query)
            mid = (qs.get("id") or [""])[0]
            try:
                n = int((qs.get("n") or ["14"])[0])
            except ValueError:
                n = 14
            m = media_map().get(mid)
            if not m or m.get("kind") != "video":
                self._json({"ok": False, "msg": "只有视频素材能修剪"}, 400)
                return
            name, times = media.strip(m["path"], m.get("dur") or 0, STRIPS, n)
            if not name:
                self._json({"ok": False, "msg": "抽帧失败，素材可能损坏"}, 500)
                return
            self._json({"ok": True, "url": "/strips/" + name, "times": times,
                        "n": len(times), "dur": m.get("dur") or 0,
                        "w": m.get("w"), "h": m.get("h")})
        elif p.startswith("/strips/"):
            fp = os.path.join(STRIPS, os.path.basename(p))
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "image/jpeg")
            else:
                self._json({"error": "not found"}, 404)
        elif p.startswith("/media/"):
            m = media_map().get(p[len("/media/"):].strip("/"))
            if not m or m.get("kind") != "video" or not os.path.exists(m["path"]):
                self._json({"error": "素材不可预览"}, 404)
                return
            self._audio(m["path"], "video/mp4")
        elif p.startswith("/clips/"):
            fp = os.path.join(CLIPS, os.path.basename(p))
            if os.path.exists(fp):
                self._audio(fp, "video/mp4")
            else:
                self._json({"error": "not found"}, 404)
        elif p.startswith("/out/"):
            fp = os.path.join(OUT, os.path.basename(p))
            if os.path.exists(fp):
                ext = os.path.splitext(fp)[1].lower()
                ctype = {".png": "image/png", ".jpg": "image/jpeg",
                         ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "video/mp4")
                self._audio(fp, ctype)
            else:
                self._json({"error": "not found"}, 404)
        elif p == "/api/render/status":
            self._json(RENDER)
        elif p == "/api/audio/source":
            v = read_voice()
            if v.get("kind") == "upload" and os.path.exists(os.path.join(AUDIO, v.get("file") or "")):
                self._json({"ok": True, "kind": "upload", "file": v["file"],
                            "dur": v.get("dur", 0), "name": v.get("name", ""),
                            "url": "/audio/" + v["file"]})
            else:
                self._json({"ok": True, "kind": "tts"})
        elif p == "/api/render/options":
            out = RENDER.get("url") or ""
            if not out and os.path.exists(os.path.join(OUT, "preview.mp4")):
                out = "/out/preview.mp4"   # 重启后内存状态清空，但文件还在
            self._json({"bgm": list_bgm(), "out": out})
        elif p == "/api/subtitle/style":
            import subimg
            self._json({"style": subimg.load_style(), "fonts": list(subimg.FONTS)})
        elif p == "/api/cover/source":
            # 封面源图：图片素材给原图、视频素材给抽出的那一帧；浏览器本地做剪映式拖拽/缩放
            qs = parse_qs(urlparse(self.path).query)
            img = (qs.get("image") or [""])[0]
            try:
                ts = float((qs.get("ts") or ["0.3"])[0] or 0.3)
            except ValueError:
                ts = 0.3
            import cover
            try:
                fp = cover.resolve_source(img, ts)
                with open(fp, "rb") as f:
                    data = f.read()
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            ext = os.path.splitext(fp)[1].lower()
            ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".webp": "image/webp", ".bmp": "image/bmp", ".gif": "image/gif"}.get(ext, "application/octet-stream")
            self._send(200, data, ctype)
        elif p == "/api/cover/config":
            import cover
            items = SCAN.get("items") or []
            if not items and os.path.exists(SCAN_FILE):     # 刚重启、内存还没装扫描结果
                with open(SCAN_FILE, encoding="utf-8") as f:
                    items = json.load(f).get("items") or []
            self._json({"conf": cover.load_conf(),
                        "templates": list(cover.TEMPLATES),
                        "fonts": list(cover.FONTS),
                        "exported": os.path.exists(os.path.join(OUT, "cover.png")),
                        "images": [{"id": x.get("id", ""), "name": x["name"],
                                    "root": x.get("root", ""), "sheet": x.get("sheet", ""),
                                    "kind": x["kind"], "w": x["w"], "h": x["h"],
                                    "dur": x.get("dur", 0)}
                                   for x in items
                                   if x.get("verdict") != "drop"]})
        elif p == "/api/media/desc":
            rows, done, orphan = desc_rows()
            self._json({"ok": True, "items": rows, "total": len(rows),
                        "done": done, "todo": len(rows) - done,
                        "orphan": orphan, "dir": SCAN.get("dir") or ""})
        elif p == "/api/context":
            lib = store.cur_library()
            proj = store.cur_project()
            self._json({"ok": True,
                        "library": {"id": lib["id"], "name": lib["name"], "root": lib.get("root", "")},
                        "project": ({"id": proj["id"], "name": proj["name"], "library": proj["library"]}
                                    if proj else None),
                        "libraries": store.list_libraries(),
                        "projects": store.list_projects(lib["id"])})
        elif p == "/api/library/roots":
            lib = store.cur_library() or {}
            counts = {}
            for x in scan_items():
                counts[x.get("root", "")] = counts.get(x.get("root", ""), 0) + 1
            self._json({"ok": True,
                        "roots": [{"path": r["path"], "count": counts.get(r["path"], 0),
                                   "at": r.get("at", "")} for r in lib_roots(lib)],
                        "total": len(scan_items())})
        elif p == "/api/libraries":
            self._json({"ok": True, "items": store.list_libraries(),
                        "current": store.get_state()})
        elif p == "/api/media":
            qs = parse_qs(urlparse(self.path).query)
            q = (qs.get("q") or [""])[0]
            tags = (qs.get("tags") or [""])[0]
            sort = (qs.get("sort") or ["relevance"])[0]
            status = (qs.get("status") or ["all"])[0]
            try:
                offset = max(0, int((qs.get("offset") or ["0"])[0]))
                limit = max(1, min(500, int((qs.get("limit") or ["60"])[0])))
            except ValueError:
                offset, limit = 0, 60
            self._json(media_query(q, tags, sort, offset, limit, status))
        elif p.startswith("/api/libraries/"):
            seg = p[len("/api/libraries/"):].split("/")
            lid = seg[0]
            lib = store.get_library(lid)
            if not lib:
                self._json({"error": "库不存在"}, 404)
            elif len(seg) > 1 and seg[1] == "vocab":
                self._json({"ok": True, "vocab": lib["vocab"],
                            "aliases": lib.get("aliases") or {},
                            "labels": store.DIM_LABELS, "order": store.DIM_ORDER,
                            "usage": vocab_usage()})
            else:
                self._json({"ok": True, "library": lib,
                            "projects": store.list_projects(lid)})
        elif p == "/api/projects":
            qs = parse_qs(urlparse(self.path).query)
            self._json({"ok": True, "items": store.list_projects((qs.get("library") or [""])[0] or None)})
        else:
            self._json({"error": "not found"}, 404)

    def _upload_audio(self, n):
        """收上传的音频：原样落盘（不转码，避免容器时长被改写），记成当前口播来源"""
        qs = parse_qs(urlparse(self.path).query)
        name = (qs.get("name") or ["audio"])[0] or "audio"
        ext = os.path.splitext(name)[1].lower()
        if n <= 0:
            self._json({"ok": False, "msg": "没有收到文件"}, 400)
            return
        if n > 600 * 1024 * 1024:
            self._json({"ok": False, "msg": "文件太大（上限 600MB）"}, 413)
            return
        if ext not in (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg",
                       ".opus", ".wma", ".aiff", ".aif", ""):
            self._json({"ok": False, "msg": "不支持的音频格式：%s" % ext}, 400)
            return

        base = os.path.join(AUDIO, "upload_%d" % int(time.time()))
        fp, i = base + (ext or ".bin"), 1
        while os.path.exists(fp):          # 同一秒传两次也不覆盖
            fp = "%s_%d%s" % (base, i, ext or ".bin")
            i += 1
        fname = os.path.basename(fp)
        tmp = fp + ".part"
        left = n
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left > 0:
                raise IOError("只收到 %d/%d 字节" % (n - left, n))
            os.replace(tmp, fp)
        except Exception as e:
            for p in (tmp, fp):
                try:
                    os.remove(p)
                except OSError:
                    pass
            self._json({"ok": False, "msg": "写入失败：%r" % e}, 500)
            return

        dur = audio_dur(fp)
        if dur <= 0:
            try:
                os.remove(fp)
            except OSError:
                pass
            self._json({"ok": False, "msg": "读不出音频时长，换个格式试试"}, 400)
            return

        with open(os.path.join(AUDIO, "_voice.json"), "w", encoding="utf-8") as f:
            json.dump({"kind": "upload", "file": fname, "dur": dur, "name": name,
                       "at": datetime.now().isoformat(timespec="seconds")},
                      f, ensure_ascii=False)
        self._json({"ok": True, "url": "/audio/" + fname, "file": fname,
                    "dur": dur, "name": name})

    def _upload_media(self, n):
        """收用户上传的本地图片：存到当前库的 uploads/，登记成库内一条图片素材，
        这样封面、分镜、成片都能像普通素材一样直接用它。"""
        qs = parse_qs(urlparse(self.path).query)
        raw_name = (qs.get("name") or ["image"])[0] or "image"
        raw_name = os.path.basename(raw_name.replace("\\", "/")).strip() or "image"
        ext = os.path.splitext(raw_name)[1].lower()
        if n <= 0:
            self._json({"ok": False, "msg": "没有收到文件"}, 400)
            return
        if n > 80 * 1024 * 1024:
            self._json({"ok": False, "msg": "图片太大（上限 80MB）"}, 413)
            return
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"):
            self._json({"ok": False, "msg": "不支持的图片格式：%s（支持 jpg/png/webp/bmp/gif）" % (ext or "无扩展名")}, 400)
            return

        up_dir = os.path.join(os.path.dirname(SCAN_FILE), "uploads")
        os.makedirs(up_dir, exist_ok=True)
        base = os.path.splitext(raw_name)[0][:60] or "image"
        fp = os.path.join(up_dir, "up_%d_%s%s" % (int(time.time() * 1000), base, ext))
        tmp = fp + ".part"
        left = n
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left > 0:
                raise IOError("只收到 %d/%d 字节" % (n - left, n))
            os.replace(tmp, fp)
        except Exception as e:
            for q in (tmp, fp):
                try:
                    os.remove(q)
                except OSError:
                    pass
            self._json({"ok": False, "msg": "写入失败：%r" % e}, 500)
            return

        try:
            meta = media.probe(fp, False)
        except Exception as e:
            try:
                os.remove(fp)
            except OSError:
                pass
            self._json({"ok": False, "msg": "读不出图片内容：%s" % str(e)[:80]}, 400)
            return
        if not meta.get("w") or not meta.get("h"):
            try:
                os.remove(fp)
            except OSError:
                pass
            self._json({"ok": False, "msg": "读不出图片尺寸"}, 400)
            return

        # 缩略图：优先 ffmpeg，失败退 Pillow，两者都不行就留空缩略图，不挡上传
        fid = media.file_id(fp)
        key = media._key(fp)
        sheet_name = "%s_i_fit.jpg" % key
        sheet_path = os.path.join(SHEETS, sheet_name)
        ok_thumb = False
        try:
            ok_thumb = media.make_thumb(fp, sheet_path)
        except Exception:
            ok_thumb = False
        if not ok_thumb or not os.path.exists(sheet_path):
            try:
                from PIL import Image as _Image
                im = _Image.open(fp)
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.thumbnail((640, 640))
                im.save(sheet_path, "JPEG", quality=88)
                ok_thumb = True
            except Exception:
                ok_thumb = False
        if not ok_thumb or not os.path.exists(sheet_path):
            sheet_name = ""

        entry = {
            "id": fid, "root": up_dir, "file": os.path.basename(fp), "name": raw_name,
            "kind": "image", "path": fp,
            "w": meta["w"], "h": meta["h"], "codec": meta.get("codec", ""),
            "dur": 0, "fps": 0.0, "size": meta.get("size", n), "rot": 0.0,
            "sheet": sheet_name, "sv": media.SHEET_VER,
            "verdict": "ok", "note": "本地图片", "uploaded": True,
        }
        with SCAN_LOCK:
            d = load_scan_file()
            items = [x for x in (d.get("items") or []) if x.get("id") != fid]
            items.append(entry)
            d.update({"items": items, "dir": SCAN.get("dir") or d.get("dir") or up_dir,
                      "at": datetime.now().isoformat(timespec="seconds")})
            save_scan_file(d)
        SCAN["items"] = d["items"]
        SCAN["total"] = len(d["items"])
        SCAN["done"] = len(d["items"])
        _PURGED.discard(fid)
        self._json({"ok": True, "item": {k: entry[k] for k in (
            "id", "name", "file", "kind", "w", "h", "dur", "sheet", "root")}})

    def do_POST(self):
        p = unquote(self.path.split("?")[0])   # 中文文件名等要解码后再匹配路由
        n = int(self.headers.get("Content-Length") or 0)
        if p == "/api/audio/upload":
            self._upload_audio(n)      # 二进制体，不能先按 JSON 读
            return
        if p == "/api/media/upload":
            self._upload_media(n)      # 同样走二进制体
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            self._json({"ok": False, "msg": "bad body"}, 400)
            return

        if p == "/api/doc":
            new_text = body.get("text", "")
            old_text = read_doc().get("text", "")
            with open(DOC, "w", encoding="utf-8") as f:
                f.write(new_text)
            cleared = False
            if _plain(old_text) != _plain(new_text) and (os.path.exists(SENT) or os.path.exists(SHOTS)):
                clear_script_derived()
                cleared = True
            self._json({"ok": True, "cleared": cleared, **read_doc()})
            return

        if p == "/api/split":
            text = body.get("text")
            if text is None:
                text = read_doc()["text"]
            limit = max(6, min(int(body.get("limit") or 18), 60))
            items = split_text(text, limit)
            if not items:
                self._json({"ok": False, "msg": "没有可拆的文案"}, 400)
                return

            # 重新拆句时，文本相同的句子继承已填的画面与线索，别让改动白费
            exact, loose = {}, {}
            old_items = []
            if os.path.exists(SENT):
                try:
                    with open(SENT, encoding="utf-8") as f:
                        old_items = json.load(f).get("items", [])
                    for it in old_items:
                        pair = (it.get("scene", ""), it.get("clue", ""))
                        if any(pair):
                            exact[it["text"]] = pair
                            loose.setdefault(_plain(it["text"]), pair)
                except Exception:
                    pass
            kept = 0
            for it in items:
                pair = exact.get(it["text"]) or loose.get(_plain(it["text"]))
                if pair:
                    it["scene"], it["clue"] = pair
                    kept += 1

            new_plain = _plain("".join(it["text"] for it in items))
            old_plain = _plain("".join(x.get("text", "") for x in old_items)) if os.path.exists(SENT) else ""
            if old_plain and old_plain != new_plain:
                clear_script_derived(keep_sents=True)   # 文案换了：旧分镜和口播来源作废
            with open(DOC, "w", encoding="utf-8") as f:
                f.write(text)          # 拆句以当前输入为准，顺便同步文案，避免稍后自动保存再触发一次清空
            with open(SENT, "w", encoding="utf-8") as f:
                json.dump({"limit": limit, "items": items}, f, ensure_ascii=False, indent=1)
            self._json({"ok": True, "items": items, "limit": limit, "inherited": kept})
            return

        if p == "/api/scan":
            if not media.ready():
                self._json({"ok": False, "msg": "没找到 ffmpeg / ffprobe"}, 500)
                return
            root = (body.get("dir") or "").strip().strip('"').strip("'")
            aspect = body.get("aspect") or "portrait"
            if not root or not os.path.isdir(root):
                self._json({"ok": False, "msg": "目录不存在：%s" % root}, 400)
                return
            if SCAN.get("running"):
                self._json({"ok": False, "msg": "上一次还没扫完"}, 409)
                return
            # 每次扫描发一个编号，旧任务不许覆盖新任务的状态
            SCAN["job"] = SCAN.get("job", 0) + 1
            job_id = SCAN["job"]
            SCAN.update({"running": True, "total": 0, "done": 0, "items": [],
                         "error": "", "dir": root, "aspect": aspect})

            lid = (store.cur_library() or {}).get("id", "")
            scan_file = store.lib_file(lid, "scan_result.json") if lid else SCAN_FILE
            sheet_dir = store.lib_file(lid, "sheets") if lid else SHEETS

            def job():
                log = os.path.join(BASE, "_scan.log")
                try:
                    items = media.scan(root, aspect, sheet_dir, SCAN, workers=4)
                    # 合并：同一个目录重扫就替换它自己，其它目录的素材保留
                    with SCAN_LOCK:
                        d = load_scan_file()
                        norm = os.path.normcase
                        old = d.get("items") or []
                        keep = [x for x in old
                                if norm(os.path.abspath(x.get("root") or ""))
                                != norm(os.path.abspath(root))]
                        merged = [x for x in keep + items
                                  if x.get("id") not in _PURGED]
                        d.update({"items": merged, "dir": root, "aspect": aspect,
                                  "at": datetime.now().isoformat(timespec="seconds")})
                        save_scan_file(d)
                    with open(log, "w", encoding="utf-8") as f:
                        f.write("root %s -> %d, total %d\n" % (root, len(items), len(merged)))
                    if lid:
                        lib = store.get_library(lid) or {}
                        roots = [r for r in lib_roots(lib)
                                 if norm(os.path.abspath(r.get("path") or ""))
                                 != norm(os.path.abspath(root))]
                        roots.append({"path": root,
                                      "at": datetime.now().isoformat(timespec="seconds")})
                        store.update_library(lid, {"roots": roots, "root": roots[0]["path"],
                                                   "aspect": aspect})
                    if SCAN.get("job") == job_id:
                        SCAN["items"] = merged
                        SCAN["total"] = len(merged)
                        SCAN["done"] = len(merged)
                except BaseException as e:
                    with open(log, "w", encoding="utf-8") as f:
                        f.write("EXC %s: %r\n" % (type(e).__name__, e))
                    if SCAN.get("job") == job_id:
                        SCAN["error"] = "%s: %r" % (type(e).__name__, e)
                finally:
                    if SCAN.get("job") == job_id:
                        SCAN["running"] = False

            threading.Thread(target=job, daemon=True).start()
            self._json({"ok": True, "dir": root, "aspect": aspect})
            return

        if p == "/api/shots/build":
            if not os.path.exists(SENT):
                self._json({"ok": False, "msg": "还没有短句"}, 400)
                return
            sd = read_sents()
            sents = sd.get("items") or []
            if not sents or "start" not in sents[0]:
                self._json({"ok": False, "msg": "先算时码，才有画面时间轴"}, 400)
                return
            items, kept, missing = rebuild_shots(sents, read_shots().get("items") or [])
            out = {"items": items,
                   "built_at": datetime.now().isoformat(timespec="seconds"),
                   "total": sd.get("total", 0), "sents_total": len(sents)}
            refresh_shot_checks(out)
            write_shots(out)
            attach_plan(out)
            self._json({"ok": True, "kept": kept, "missing": missing, **out})
            return

        if p == "/api/shots/plan":
            action = (body.get("action") or "").strip()
            try:
                n = int(body.get("n") or 0)
            except (TypeError, ValueError):
                n = 0
            sd = read_sents()
            items = sd.get("items") or []
            if not items:
                self._json({"ok": False, "msg": "先拆句"}, 400)
                return
            by_n = {it["n"]: it for it in items}

            def group_start(num):
                while num - 1 in by_n and by_n[num - 1].get("join_next"):
                    num -= 1
                return num

            if action == "reset":
                for it in items:
                    it["parts"] = 1
                    it["join_next"] = False
                focus = items[0]["n"]
            elif action == "parts":
                first = by_n.get(group_start(n))
                if not first:
                    self._json({"ok": False, "msg": "找不到句子 %d" % n}, 404)
                    return
                first["parts"] = max(1, min(media.MAX_PARTS, int(body.get("parts") or 1)))
                focus = first["n"]
            elif action == "join":
                hit = by_n.get(n)
                if not hit:
                    self._json({"ok": False, "msg": "找不到句子 %d" % n}, 404)
                    return
                turning_on = not hit.get("join_next", False)
                hit["join_next"] = turning_on
                if turning_on:
                    # 共用 = 一个画面；原来拆过刀的，合并时归 1
                    first = by_n.get(group_start(n))
                    if first:
                        first["parts"] = 1
                focus = group_start(n)
            elif action == "break":
                first = by_n.get(group_start(n))
                if not first:
                    self._json({"ok": False, "msg": "找不到句子 %d" % n}, 404)
                    return
                # 拆开整段共用画面：组内相邻 join_next 全部清零
                unit = [first]
                nxt = first["n"] + 1
                while nxt in by_n and unit[-1].get("join_next"):
                    unit.append(by_n[nxt])
                    nxt += 1
                for it in unit[:-1]:
                    it["join_next"] = False
                focus = first["n"]
            else:
                self._json({"ok": False, "msg": "未知操作"}, 400)
                return

            write_sents(sd)
            shots, kept, missing = rebuild_shots(items, read_shots().get("items") or [])
            out = {"items": shots,
                   "built_at": datetime.now().isoformat(timespec="seconds"),
                   "total": sd.get("total", 0), "sents_total": len(items)}
            refresh_shot_checks(out)
            write_shots(out)
            attach_plan(out)
            self._json({"ok": True, "focus": focus, "kept": kept,
                        "missing": missing, **out})
            return

        if p == "/api/shots/assign":
            data = read_shots()
            rows = {s["n"]: s for s in data.get("items") or []}
            hit = 0
            for it in body.get("items") or []:
                s = rows.get(it.get("n"))
                if not s:
                    continue
                for k in ("media", "src_in", "src_out", "trans", "black", "note"):
                    if k in it:
                        s[k] = it[k]
                hit += 1
            refresh_shot_checks(data)
            write_shots(data)
            self._json({"ok": True, "updated": hit, **data})
            return

        if p == "/api/shots/update":
            try:
                n = int(body.get("n"))
            except (TypeError, ValueError):
                self._json({"ok": False, "msg": "缺画面序号"}, 400)
                return
            data = read_shots()
            s = next((x for x in data.get("items") or [] if x["n"] == n), None)
            if s is None:
                self._json({"ok": False, "msg": "找不到画面 %d" % n}, 404)
                return
            for k, v in (body.get("patch") or {}).items():
                if k in ("media", "src_in", "src_out", "trans", "black", "note", "dur"):
                    s[k] = v
                    if k == "media":          # 换了素材，旧的 AI 候选使命完成
                        s.pop("candidates", None)
                        s.pop("cand_query", None)
            refresh_shot_checks(data)
            write_shots(data)
            self._json({"ok": True, **data})
            return

        if p == "/api/semantic":
            idx = media.load_index()
            incoming = body.get("items") or {}
            if isinstance(incoming, dict):
                idx.update(incoming)
            media.save_index(idx)
            self._json({"ok": True, "count": len(idx)})
            return

        if p == "/api/clip":
            m = media_map().get(body.get("media") or "")
            if not m:
                self._json({"ok": False, "msg": "素材不在清单里"}, 400)
                return
            try:
                t_in = float(body.get("in") or 0)
                t_out = float(body.get("out") or 0)
            except (TypeError, ValueError):
                self._json({"ok": False, "msg": "时间点不合法"}, 400)
                return
            if t_out <= t_in:
                self._json({"ok": False, "msg": "出点要大于入点"}, 400)
                return
            tag = hashlib.md5(("%s|%.2f|%.2f" % (m["path"], t_in, t_out)).encode("utf-8")).hexdigest()[:12]
            fp = os.path.join(CLIPS, tag + ".mp4")
            if not os.path.exists(fp):
                if not media.make_clip(m["path"], t_in, t_out, fp):
                    self._json({"ok": False, "msg": "片段截取失败"}, 500)
                    return
            self._json({"ok": True, "url": "/clips/" + tag + ".mp4"})
            return

        if p == "/api/subtitle/style":
            import subimg
            if body.get("reset"):
                subimg.save_style(subimg.DEFAULT)
                self._json({"ok": True, "style": subimg.load_style()})
                return
            incoming = body.get("style") or {}
            st = subimg.load_style()
            for k, v in incoming.items():
                if isinstance(v, dict) and isinstance(st.get(k), dict):
                    st[k].update(v)
                elif k in subimg.DEFAULT:
                    st[k] = v
            subimg.save_style(st)
            self._json({"ok": True, "style": st})
            return

        if p == "/api/subtitle/sample":
            import io
            import subimg
            import subs as subsmod
            from PIL import Image
            st = body.get("style") or subimg.load_style()
            info = sample_source()
            text = (body.get("text") or info.get("text") or "字幕样式预览").strip()
            lines, sz = subimg.fit_text(text, int(st.get("size", 54)))
            st = dict(st)
            st["size"] = sz
            png = os.path.join(OUT, "_sample_sub.png")
            subimg.render(lines, png, st)
            if not os.path.exists(SAMPLE_BG):
                self._json({"ok": False, "msg": "还没有素材可以取底图"}, 400)
                return
            base = Image.open(SAMPLE_BG).convert("RGBA")
            ov = Image.open(png).convert("RGBA")
            buf = io.BytesIO()
            Image.alpha_composite(base, ov).convert("RGB").save(buf, "JPEG", quality=92)
            data = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Sub-Size", str(sz))   # 长句可能被自动缩字号，告诉前端实际值
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if p == "/api/libraries":
            name = (body.get("name") or "").strip()
            if not name:
                self._json({"ok": False, "msg": "库名不能为空"}, 400)
                return
            root = (body.get("root") or "").strip()
            vocab = None
            src = body.get("vocab_from") or ""
            if src:
                l = store.get_library(src)
                if l:
                    vocab = l["vocab"]
            lib = store.create_library(name, root, body.get("aspect") or "portrait", vocab)
            if body.get("switch", True):
                store.switch(lib["id"])
                reload_paths()
                SCAN.update({"running": False, "total": 0, "done": 0, "items": [],
                             "error": "", "dir": root, "aspect": body.get("aspect") or "portrait"})
            self._json({"ok": True, "library": lib, "current": store.get_state()})
            return

        if p == "/api/libraries/switch":
            if SCAN.get("running"):
                self._json({"ok": False, "msg": "正在扫描，等扫完再切库"}, 409)
                return
            try:
                st = store.switch(body.get("library"), body.get("project"))
            except ValueError as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            reload_paths()
            lib = store.cur_library()
            SCAN.update({"running": False, "total": 0, "done": 0, "items": [], "error": "",
                         "dir": lib.get("root", ""), "aspect": lib.get("aspect", "portrait")})
            RENDER.update({"running": False, "stage": "", "msg": "", "log": [],
                           "url": "", "at": "", "error": ""})
            self._json({"ok": True, "current": st, "library": lib})
            return

        if p.startswith("/api/libraries/"):
            seg = p[len("/api/libraries/"):].split("/")
            lid = seg[0]
            if not store.get_library(lid):
                self._json({"ok": False, "msg": "库不存在"}, 404)
                return
            if len(seg) > 1 and seg[1] == "vocab":
                vocab = body.get("vocab")
                if isinstance(vocab, dict):
                    clean = {k: [str(x).strip() for x in (vocab.get(k) or []) if str(x).strip()]
                             for k in store.DIM_ORDER}
                    store.update_library(lid, {"vocab": clean,
                                               "aliases": body.get("aliases") or {}})
                renames = body.get("renames") or {}
                if renames and lid == (store.cur_library() or {}).get("id"):
                    idx = load_desc()
                    for d in idx.values():
                        tags = d.get("tags") or {}
                        for dim, mapping in renames.items():
                            if dim in tags and isinstance(mapping, dict):
                                tags[dim] = [mapping.get(v, v) for v in tags[dim]]
                        d["tags"] = tags
                    save_desc(idx)
                self._json({"ok": True, "library": store.get_library(lid)})
                return
            if body.get("action") == "delete":
                try:
                    store.delete_library(lid)
                except ValueError as e:
                    self._json({"ok": False, "msg": str(e)}, 400)
                    return
                reload_paths()
                self._json({"ok": True, "current": store.get_state()})
                return
            patch = {k: body[k] for k in ("name", "root", "aspect") if k in body}
            lib = store.update_library(lid, patch)
            self._json({"ok": True, "library": lib})
            return

        if p == "/api/projects":
            lib = store.cur_library()
            name = (body.get("name") or "").strip()
            if not name:
                self._json({"ok": False, "msg": "项目名不能为空"}, 400)
                return
            proj = store.create_project(name, body.get("library") or lib["id"])
            if body.get("switch", True):
                store.switch(project=proj["id"])
                reload_paths()
            self._json({"ok": True, "project": proj, "current": store.get_state()})
            return

        if p == "/api/projects/switch":
            try:
                st = store.switch(project=body.get("project"))
            except ValueError as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            reload_paths()
            self._json({"ok": True, "current": st})
            return

        if p == "/api/media/delete":
            fid = (body.get("id") or "").strip()
            if not fid:
                self._json({"ok": False, "msg": "缺素材 id"}, 400)
                return
            n = purge_media([fid])
            self._json({"ok": True, "deleted": n, "total": len(scan_items())})
            return

        if p == "/api/library/roots/remove":
            root = (body.get("path") or "").strip()
            if not root:
                self._json({"ok": False, "msg": "缺目录路径"}, 400)
                return
            norm = lambda p: os.path.normcase(os.path.abspath(p or ""))
            ids = [x["id"] for x in scan_items() if norm(x.get("root")) == norm(root)]
            n = purge_media(ids)
            lib = store.cur_library() or {}
            roots = [r for r in lib_roots(lib) if norm(r.get("path")) != norm(root)]
            store.update_library(lib["id"], {"roots": roots,
                                             "root": roots[0]["path"] if roots else ""})
            self._json({"ok": True, "deleted": n, "roots": roots})
            return

        if p == "/api/media/desc":
            rows = body.get("items")
            if rows is None:
                rows = [body] if (body.get("id") or body.get("name")) else []
            by_id = {x["id"]: x for x in scan_items() if x.get("id")}
            by_name = {}
            for x in scan_items():
                by_name.setdefault(x.get("name") or "", []).append(x)
            idx = load_desc()
            lib = store.cur_library() or {}
            vocab = lib.get("vocab") or {}
            saved = 0
            for r in rows:
                fid = (r.get("id") or "").strip()
                m = by_id.get(fid)
                if not m:      # 兼容老调用：按文件名，且必须唯一
                    cand = by_name.get((r.get("name") or "").strip()) or []
                    m = cand[0] if len(cand) == 1 else None
                if not m or m.get("verdict") == "drop":
                    continue
                fid = m["id"]
                what = (r.get("what") or "").strip()
                if not what:
                    idx.pop(fid, None)          # 清空描述 = 重新排进待办
                    saved += 1
                    continue
                fit = r.get("fit") or []
                if isinstance(fit, str):
                    fit = [s.strip() for s in fit.replace("，", ",").split(",") if s.strip()]
                tags_in = r.get("tags") or {}
                tags, pending = {}, []
                for dim in store.DIM_ORDER:
                    vals = tags_in.get(dim) or []
                    if isinstance(vals, str):
                        vals = [s.strip() for s in vals.replace("，", ",").split(",") if s.strip()]
                    allowed = set(vocab.get(dim) or [])
                    tags[dim] = [v for v in vals if v in allowed]
                    pending += [v for v in vals if v not in allowed]
                idx[fid] = {
                    "what": what,
                    "fit": [str(s).strip() for s in fit if str(s).strip()][:8],
                    "note": (r.get("dnote") or "").strip(),
                    "kind": m.get("kind", ""),
                    "dur": m.get("dur", 0),
                    "shape": "竖" if (m.get("h") or 0) > (m.get("w") or 0) else "横",
                    "tags": tags,
                    "pending": pending,
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "by": "manual", "status": "done",
                }
                saved += 1
            save_desc(idx)
            self._json({"ok": True, "saved": saved})
            return

        if p == "/api/cover/config":
            import cover
            conf = body.get("conf") or {}
            cur = cover.load_conf()
            for k, v in conf.items():
                if isinstance(v, dict) and isinstance(cur.get(k), dict):
                    cur[k].update(v)
                elif k in cover.DEFAULT:
                    cur[k] = v
            cover.save_conf(cur)
            self._json({"ok": True, "conf": cur})
            return

        if p == "/api/cover/boxes":
            import cover
            conf = body.get("conf") or cover.load_conf()
            try:
                boxes = cover.element_boxes(conf)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            self._json({"ok": True, "boxes": boxes, "w": cover.W, "h": cover.H})
            return

        if p == "/api/cover/image":
            # 单独导出一张 PNG 存到项目的 out 目录并返回路径、链接。
            # 不用浏览器 download：WorkBuddy 内嵌预览的 iframe 沙箱会静默拦掉下载。
            import cover
            conf = body.get("conf") or cover.load_conf()
            try:
                img = cover.render_conf(conf)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            os.makedirs(OUT, exist_ok=True)
            name = "封面_%s.png" % datetime.now().strftime("%Y%m%d_%H%M%S")
            fp = os.path.join(OUT, name)
            img.save(fp)
            self._json({"ok": True, "url": "/out/" + name, "path": fp, "name": name})
            return

        if p in ("/api/cover/photo", "/api/cover/backdrop", "/api/cover/overlay"):
            # 分层预览：原图层（透明 PNG）/ 模糊背景（JPEG）/ 文字层（透明 PNG）
            # 前端叠放；拖动时只动原图层，模糊背景与文字、参考框都静止
            import io
            import cover
            conf = body.get("conf") or cover.load_conf()
            try:
                if p == "/api/cover/photo":
                    img = cover.render_photo(conf, 0.5)      # 预览半尺寸，速度约快 4 倍
                elif p == "/api/cover/backdrop":
                    img = cover.render_backdrop(conf, 0.5)
                else:
                    img = cover.render_overlay(conf)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            buf = io.BytesIO()
            if p == "/api/cover/photo" and img.getchannel("A").getextrema()[0] == 255:
                # 没有被裁掉的边（不需要透明）→ JPEG 又小又快
                img.convert("RGB").save(buf, "JPEG", quality=86)
                self._send(200, buf.getvalue(), "image/jpeg")
            elif p == "/api/cover/backdrop":
                img.save(buf, "JPEG", quality=86)
                self._send(200, buf.getvalue(), "image/jpeg")
            else:
                img.save(buf, "PNG", compress_level=3)
                self._send(200, buf.getvalue(), "image/png")
            return

        if p == "/api/cover/preview" or p == "/api/cover/export":
            import io
            import cover
            from PIL import Image
            conf = body.get("conf") or cover.load_conf()
            try:
                img = cover.render_conf(conf)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            if p == "/api/cover/export":
                os.makedirs(OUT, exist_ok=True)
                fp = os.path.join(OUT, "cover.png")
                img.save(fp)
                cover.save_conf({**cover.load_conf(), **conf})
                self._json({"ok": True, "url": "/out/cover.png?v=%d" % int(time.time())})
                return
            buf = io.BytesIO()
            img.resize((540, 960), Image.LANCZOS).save(buf, "JPEG", quality=90)
            self._send(200, buf.getvalue(), "image/jpeg")
            return

        if p == "/api/render":
            if RENDER.get("running"):
                self._json({"ok": False, "msg": "上一次还在渲染，等它跑完"}, 409)
                return
            subs_on = body.get("subs", True) is not False
            bgm = (body.get("bgm") or "").strip()
            if bgm and not os.path.exists(bgm):
                bgm = os.path.join(BGM, os.path.basename(bgm))
            if bgm and not os.path.exists(bgm):
                bgm = ""

            proj = store.cur_project()
            lib = store.cur_library()
            cmd = [sys.executable, os.path.join(BASE, "render.py"), "all", "--reuse",
                   "--project", os.path.join(store.PROJS, proj["id"]),
                   "--scan", store.lib_file(lib["id"], "scan_result.json")]
            try:
                res = 540 if int(body.get("res") or 1080) <= 540 else 1080
            except (TypeError, ValueError):
                res = 1080
            cmd += ["--res", str(res)]
            if not subs_on:
                cmd.append("--no-subs")
            if bgm:
                cmd += ["--bgm", bgm]

            # 算过时码就按记录的那份音频来，避免上传与 TTS 时长接近时选错
            try:
                with open(SENT, encoding="utf-8") as f:
                    vf = (json.load(f) or {}).get("audio") or ""
            except Exception:
                vf = ""
            if vf and os.path.exists(os.path.join(AUDIO, vf)):
                cmd += ["--voice", os.path.join(AUDIO, vf)]

            # 封面片头：只有导出过 out/cover.png 才带，没导出就正常出片
            cover_png = os.path.join(OUT, "cover.png")
            if body.get("cover") and os.path.exists(cover_png):
                try:
                    cd = max(0.5, min(5.0, float(body.get("cover_dur") or 1.5)))
                except (TypeError, ValueError):
                    cd = 1.5
                cmd += ["--cover", cover_png, "--cover-dur", "%.2f" % cd]

            RENDER.update({"running": True, "stage": "segments", "msg": "准备切片",
                           "log": [], "url": "", "error": "",
                           "at": datetime.now().isoformat(timespec="seconds")})

            def job():
                tail = []
                try:
                    pr = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True,
                                          encoding="utf-8", errors="replace", bufsize=1)
                    for line in pr.stdout:
                        line = line.rstrip()
                        if not line:
                            continue
                        tail.append(line)
                        tail = tail[-6:]
                        RENDER["msg"] = line
                        if "已切" in line or "拼接" in line:
                            RENDER["stage"] = "segments"
                        elif "字幕" in line:
                            RENDER["stage"] = "subs"
                        elif "成片" in line:
                            RENDER["stage"] = "done"
                        RENDER["log"] = tail
                    pr.wait()
                    fp = os.path.join(OUT, "preview.mp4")
                    if pr.returncode == 0 and os.path.exists(fp):
                        RENDER.update({"url": "/out/preview.mp4?v=%d" % int(time.time() * 1000),
                                       "msg": "成片已生成", "stage": "done", "error": ""})
                    else:
                        RENDER.update({"stage": "error", "error": "；".join(tail[-3:]) or "渲染失败"})
                except Exception as e:
                    RENDER.update({"stage": "error", "error": repr(e)})
                finally:
                    RENDER["running"] = False

            threading.Thread(target=job, daemon=True).start()
            self._json({"ok": True, "started": True})
            return

        if p == "/api/item":
            try:
                n = int(body.get("n"))
            except (TypeError, ValueError):
                self._json({"ok": False, "msg": "缺少序号"}, 400)
                return
            if not os.path.exists(SENT):
                self._json({"ok": False, "msg": "还没有短句"}, 400)
                return
            with open(SENT, encoding="utf-8") as f:
                data = json.load(f)
            hit = next((it for it in data.get("items", []) if it.get("n") == n), None)
            if hit is None:
                self._json({"ok": False, "msg": "找不到第 %d 句" % n}, 404)
                return
            for k in ("scene", "clue"):
                if k in body:
                    hit[k] = (body[k] or "").strip()
            with open(SENT, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            self._json({"ok": True, "item": hit})
            return

        if p == "/api/timing":
            voice = body.get("voice") or DEFAULT_VOICE
            if not os.path.exists(SENT):
                self._json({"ok": False, "msg": "先拆句"}, 400)
                return
            with open(SENT, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("items") or []
            text = (body.get("text") or read_doc()["text"]).strip()
            if not items or not text:
                self._json({"ok": False, "msg": "文案或短句是空的"}, 400)
                return
            if _plain(text) != "".join(_plain(it["text"]) for it in items):
                self._json({"ok": False, "msg": "文案改过了，先重新拆句再算时码"}, 409)
                return

            up = read_voice()
            up_path = (os.path.join(AUDIO, up.get("file") or "")
                       if up.get("kind") == "upload" else "")
            extra = {}
            if up_path and os.path.exists(up_path):
                # 上传的音频：按停顿对齐，出错只影响精度不影响流程
                total = audio_dur(up_path) or float(up.get("dur") or 0)
                if total <= 0:
                    self._json({"ok": False, "msg": "读不出音频时长"}, 400)
                    return
                items, snapped, marks = align_upload(up_path, items, total)
                method = "pause" if snapped else "estimate"
                fname = up["file"]
                extra = {"snapped": snapped, "marks": marks,
                         "audio_name": up.get("name", "")}
            else:
                try:
                    fname, bounds = ensure_audio(text, voice, "tts")
                except Exception as e:
                    self._json({"ok": False, "msg": "合成失败：%r" % e}, 500)
                    return
                items, method = assign_timing(items, bounds)
                total = round(bounds[-1]["start"] + bounds[-1]["dur"], 2) if bounds else 0.0

            # 相邻句边界会有一点点冗余，压平保证时间轴不重叠
            prev = None
            for it in items:
                if prev is not None and it["start"] < prev:
                    it["start"] = prev
                    it["dur"] = round(max(it["end"] - it["start"], 0.01), 2)
                prev = it["end"]

            share = split = 0
            for it in items:
                # 标记跟着划分决策走，不再按时长猜
                if it.get("join_next"):
                    it["flag"] = "share"
                elif int(it.get("parts") or 1) > 1:
                    it["flag"] = "split"
                else:
                    it["flag"] = ""
                share += it["flag"] == "share"
                split += it["flag"] == "split"

            data.update({"items": items, "voice": voice, "total": total,
                         "method": method, "audio": fname})
            with open(SENT, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)

            cleanup_audio()
            self._json({"ok": True, "items": items, "total": total, "method": method,
                        "voice": voice, "share": share, "split": split,
                        "url": "/audio/" + fname, **extra})
            return

        if p == "/api/tts":
            text = (body.get("text") or "").strip()
            voice = body.get("voice") or DEFAULT_VOICE
            kind = body.get("kind") or "full"
            if not text:
                self._json({"ok": False, "msg": "文案是空的"}, 400)
                return
            if voice not in {v["id"] for v in VOICES}:
                self._json({"ok": False, "msg": "未知音色"}, 400)
                return

            prefix = "preview" if kind == "preview" else "tts"
            try:
                fname, bounds = ensure_audio(text, voice, prefix)
            except Exception as e:
                self._json({"ok": False, "msg": "合成失败：%r" % e}, 500)
                return

            dur = round(bounds[-1]["start"] + bounds[-1]["dur"], 2) if bounds else 0
            fp = os.path.join(AUDIO, fname)
            if kind != "preview":       # 生成整段口播后，口播来源回到 TTS
                try:
                    os.remove(os.path.join(AUDIO, "_voice.json"))
                except OSError:
                    pass
            cleanup_audio()
            self._json({"ok": True, "url": "/audio/" + fname,
                        "dur": dur, "size": os.path.getsize(fp)})
            return

        self._json({"error": "not found"}, 404)


def main():
    store.ensure()
    reload_paths()
    port = PORT
    httpd = None
    for p in range(PORT, PORT + 10):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), H)
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        sys.exit("no free port")
    with open(os.path.join(BASE, ".port"), "w", encoding="utf-8") as f:
        f.write(str(port))
    print("READY http://127.0.0.1:%d" % port, flush=True)
    if "--open" in sys.argv:          # 给启动脚本用：端口定了再开浏览器
        import webbrowser
        webbrowser.open("http://127.0.0.1:%d/" % port)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
