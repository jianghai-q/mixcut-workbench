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

import edge_tts
import media

BASE = os.path.dirname(os.path.abspath(__file__))
DOC = os.path.join(BASE, "doc.txt")
SENT = os.path.join(BASE, "sentences.json")
AUDIO = os.path.join(BASE, "audio")
SHEETS = os.path.join(BASE, "sheets")
CLIPS = os.path.join(BASE, "clips")
OUT = os.path.join(BASE, "out")
BGM = os.path.join(BASE, "bgm")
SHOTS = os.path.join(BASE, "shots.json")
SCAN_FILE = os.path.join(BASE, "scan_result.json")
PORT = 8780

SCAN = {"running": False, "total": 0, "done": 0, "items": [],
        "error": "", "dir": "", "aspect": "portrait"}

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


SAMPLE_BG = os.path.join(OUT, "_sample_bg.jpg")
SAMPLE_META = os.path.join(OUT, "_sample.json")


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
            scan = {x["name"]: x for x in (json.load(f).get("items") or [])}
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

os.makedirs(AUDIO, exist_ok=True)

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


def desc_rows():
    """素材 + 语义描述合并成页面要的一张表"""
    import media as _media
    items = [x for x in scan_items() if x.get("verdict") != "drop"]
    idx = _media.load_index()
    rows, done = [], 0
    seen = set()
    for x in items:
        name = x.get("name") or ""
        seen.add(name)
        d = idx.get(name) or {}
        what = (d.get("what") or "").strip()
        rows.append({
            "name": name, "file": x.get("file") or name, "kind": x.get("kind"),
            "w": x.get("w", 0), "h": x.get("h", 0), "dur": x.get("dur", 0),
            "sheet": x.get("sheet", ""), "verdict": x.get("verdict", ""),
            "note": x.get("note", ""),
            "what": what, "fit": d.get("fit") or [], "dnote": d.get("note", ""),
            "at": d.get("at", ""), "by": d.get("by", ""),
            "status": "done" if what else "todo",
        })
        done += 1 if what else 0
    orphan = [n for n in idx if n not in seen]
    return rows, done, orphan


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


SHARE_SEC = 0.75     # 低于此：与邻句共用画面
SPLIT_SEC = 1.8      # 高于此：一句话拆多画面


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
        files = [os.path.join(AUDIO, f) for f in os.listdir(AUDIO) if f.endswith(".mp3")]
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


def media_map():
    """素材文件名 -> 元数据（含绝对路径），用于校验和取片段"""
    out = {}
    items = SCAN.get("items") or []
    if not items and os.path.exists(SCAN_FILE):
        try:
            with open(SCAN_FILE, encoding="utf-8") as f:
                items = (json.load(f).get("items") or [])
        except Exception:
            items = []
    for it in items:
        if it.get("name"):
            out[it["name"]] = it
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
        p = self.path.split("?")[0]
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
            d = read_shots()
            if d.get("items"):
                refresh_shot_checks(d)   # 规则可能改过，读的时候重算一遍，别拿旧统计
            self._json(d)
        elif p == "/api/semantic":
            self._json({"index": media.load_index()})
        elif p.startswith("/sheets/"):
            fp = os.path.join(SHEETS, os.path.basename(p))
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "image/jpeg")
            else:
                self._json({"error": "not found"}, 404)
        elif p.startswith("/clips/"):
            fp = os.path.join(CLIPS, os.path.basename(p))
            if os.path.exists(fp):
                self._audio(fp, "video/mp4")
            else:
                self._json({"error": "not found"}, 404)
        elif p.startswith("/out/"):
            fp = os.path.join(OUT, os.path.basename(p))
            if os.path.exists(fp):
                self._audio(fp, "video/mp4")
            else:
                self._json({"error": "not found"}, 404)
        elif p == "/api/render/status":
            self._json(RENDER)
        elif p == "/api/render/options":
            out = RENDER.get("url") or ""
            if not out and os.path.exists(os.path.join(OUT, "preview.mp4")):
                out = "/out/preview.mp4"   # 重启后内存状态清空，但文件还在
            self._json({"bgm": list_bgm(), "out": out})
        elif p == "/api/subtitle/style":
            import subimg
            self._json({"style": subimg.load_style(), "fonts": list(subimg.FONTS)})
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
                        "images": [{"name": x["name"], "sheet": x.get("sheet", ""),
                                    "kind": x["kind"], "w": x["w"], "h": x["h"],
                                    "dur": x.get("dur", 0)}
                                   for x in items
                                   if x.get("verdict") != "drop"]})
        elif p == "/api/media/desc":
            rows, done, orphan = desc_rows()
            self._json({"ok": True, "items": rows, "total": len(rows),
                        "done": done, "todo": len(rows) - done,
                        "orphan": orphan, "dir": SCAN.get("dir") or ""})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        p = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            self._json({"ok": False, "msg": "bad body"}, 400)
            return

        if p == "/api/doc":
            with open(DOC, "w", encoding="utf-8") as f:
                f.write(body.get("text", ""))
            self._json({"ok": True, **read_doc()})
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
            if os.path.exists(SENT):
                try:
                    with open(SENT, encoding="utf-8") as f:
                        old = json.load(f)
                    for it in old.get("items", []):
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

            def job():
                log = os.path.join(BASE, "_scan.log")
                try:
                    items = media.scan(root, aspect, SHEETS, SCAN, workers=4)
                    with open(log, "w", encoding="utf-8") as f:
                        f.write("returned %d items (total=%s done=%s)\n"
                                % (len(items), SCAN.get("total"), SCAN.get("done")))
                    with open(SCAN_FILE, "w", encoding="utf-8") as f:
                        json.dump({"items": items, "dir": root, "aspect": aspect,
                                   "at": datetime.now().isoformat(timespec="seconds")},
                                  f, ensure_ascii=False)
                    if SCAN.get("job") == job_id:
                        SCAN["items"] = items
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
            with open(SENT, encoding="utf-8") as f:
                sd = json.load(f)
            sents = sd.get("items") or []
            if not sents or "start" not in sents[0]:
                self._json({"ok": False, "msg": "先算时码，才有画面时间轴"}, 400)
                return
            out = {"items": media.split_shots(sents),
                   "built_at": datetime.now().isoformat(timespec="seconds"),
                   "total": sd.get("total", 0)}
            refresh_shot_checks(out)
            write_shots(out)
            self._json(out)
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

        if p == "/api/media/desc":
            import media as _media
            rows = body.get("items")
            if rows is None:
                rows = [body] if body.get("name") else []
            meta = {x.get("name"): x for x in scan_items()}
            idx = _media.load_index()
            saved = 0
            for r in rows:
                name = (r.get("name") or "").strip()
                m = meta.get(name)
                if not m or m.get("verdict") == "drop":
                    continue
                what = (r.get("what") or "").strip()
                if not what:
                    idx.pop(name, None)          # 清空描述 = 重新排进待办
                    saved += 1
                    continue
                fit = r.get("fit") or []
                if isinstance(fit, str):
                    fit = [s.strip() for s in fit.replace("，", ",").split(",") if s.strip()]
                idx[name] = {
                    "what": what,
                    "fit": [str(s).strip() for s in fit if str(s).strip()][:8],
                    "note": (r.get("dnote") or "").strip(),
                    "kind": m.get("kind", ""),
                    "dur": m.get("dur", 0),
                    "shape": "竖" if (m.get("h") or 0) > (m.get("w") or 0) else "横",
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "by": "manual", "status": "done",
                }
                saved += 1
            _media.save_index(idx)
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

            cmd = [sys.executable, os.path.join(BASE, "render.py"), "all", "--reuse"]
            try:
                res = 540 if int(body.get("res") or 1080) <= 540 else 1080
            except (TypeError, ValueError):
                res = 1080
            cmd += ["--res", str(res)]
            if not subs_on:
                cmd.append("--no-subs")
            if bgm:
                cmd += ["--bgm", bgm]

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

            try:
                fname, bounds = ensure_audio(text, voice, "tts")
            except Exception as e:
                self._json({"ok": False, "msg": "合成失败：%r" % e}, 500)
                return

            items, method = assign_timing(items, bounds)

            # TTS 的相邻句边界会有一点点冗余，压平保证时间轴不重叠
            prev = None
            for it in items:
                if prev is not None and it["start"] < prev:
                    it["start"] = prev
                    it["dur"] = round(max(it["end"] - it["start"], 0.01), 2)
                prev = it["end"]

            share = split = 0
            for it in items:
                d = it["dur"]
                it["flag"] = "share" if d < SHARE_SEC else ("split" if d > SPLIT_SEC else "")
                share += it["flag"] == "share"
                split += it["flag"] == "split"

            total = round(bounds[-1]["start"] + bounds[-1]["dur"], 2) if bounds else 0.0
            data.update({"items": items, "voice": voice, "total": total, "method": method})
            with open(SENT, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)

            cleanup_audio()
            self._json({"ok": True, "items": items, "total": total, "method": method,
                        "voice": voice, "share": share, "split": split,
                        "url": "/audio/" + fname})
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
            cleanup_audio()
            self._json({"ok": True, "url": "/audio/" + fname,
                        "dur": dur, "size": os.path.getsize(fp)})
            return

        self._json({"error": "not found"}, 404)


def main():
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
    httpd.serve_forever()


if __name__ == "__main__":
    main()
