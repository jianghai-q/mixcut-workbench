#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""成片合成：45 段画面 → 拼接 → 叠字幕 → 混音。

分三段跑，每段可单独验收：
  segments  按帧边界切出 45 个统一规格的小片段，再用 concat 拼成 base.mp4
  final     叠字幕 + 混入口播（可选 BGM），出成片
  all       两段连着跑

帧对齐：每段的起止帧由**绝对时间**换算（round(t*30)），不是各自按 -t 裁，
所以 45 段拼起来的误差不会累积，总帧数严格等于 round(总时长*30)。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import media

BASE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(BASE, "shots.json")
SCAN = os.path.join(BASE, "scan_result.json")
SEG = os.path.join(BASE, "segs")
OUT = os.path.join(BASE, "out")

W, H, FPS = 1080, 1920, 30
TARGET_AR = 9 / 16

# 质量档：cq 越小越好。18 接近视觉无损，源素材本身是手机拍的 1080p
CQ = 18

# 不同机器的 ffmpeg 能力不一样：N 卡用 nvenc，Intel 用 qsv，A 卡用 amf，
# 完整版 ffmpeg 有 libx264，最差的剪映定制版只剩 mf。启动时实编一帧试探。
_ENC_CANDIDATES = [
    ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(CQ),
                    "-b:v", "0", "-pix_fmt", "yuv420p", "-profile:v", "high"]),
    ("h264_qsv", ["-c:v", "h264_qsv", "-global_quality", "20", "-pix_fmt", "nv12"]),
    ("h264_amf", ["-c:v", "h264_amf", "-quality", "balanced", "-b:v", "12M", "-pix_fmt", "yuv420p"]),
    ("libx264", ["-c:v", "libx264", "-preset", "medium", "-crf", str(CQ), "-pix_fmt", "yuv420p"]),
    ("h264_mf", ["-c:v", "h264_mf", "-b:v", "12M", "-pix_fmt", "yuv420p"]),
]


def _pick_enc():
    if not media.FFMPEG:
        return _ENC_CANDIDATES[-1][1]
    for name, args in _ENC_CANDIDATES:
        try:
            r = subprocess.run(
                [media.FFMPEG, "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.2", "-frames:v", "1"]
                + args + ["-f", "null", "-"],
                capture_output=True, timeout=25)
            if r.returncode == 0:
                print("编码器：%s" % name)
                return args
        except Exception:
            continue
    return _ENC_CANDIDATES[-1][1]


ENC = _pick_enc()


def run(args, timeout=600):
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, (r.stderr or "")


def load():
    with open(SHOTS, encoding="utf-8") as f:
        shots = json.load(f)["items"]
    with open(SCAN, encoding="utf-8") as f:
        scan = json.load(f)["items"]
    mm = {x.get("id") or x["name"]: x for x in scan}
    return shots, mm


def frame_bounds(shots):
    """绝对时间 → 帧边界；下一段起点直接接上一段终点，保证段与段之间没有缝"""
    out = []
    prev = 0
    for i, s in enumerate(shots):
        f1 = round(s["end"] * FPS)
        f0 = 0 if i == 0 else prev
        if f1 <= f0:
            f1 = f0 + 1
        out.append((f0, f1, f1 - f0))
        prev = f1
    return out


def norm_filter(mat_w, mat_h):
    """统一到 1080×1920：比例接近就满屏，否则模糊铺底 + 原比例居中"""
    ar = (mat_w / mat_h) if mat_h else TARGET_AR
    if abs(ar - TARGET_AR) < 0.02:
        vf = ("scale=%d:%d:force_original_aspect_ratio=increase,"
              "crop=%d:%d" % (W, H, W, H))
        return "%s,fps=%d,setsar=1" % (vf, FPS), False
    g = ("[0:v]split=2[a][b];"
         "[a]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
         "gblur=sigma=26[bg];"
         "[b]scale=%d:%d:force_original_aspect_ratio=decrease[fg];"
         "[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=%d,setsar=1[v]"
         % (W, H, W, H, W, H, FPS))
    return g, True


def shots_sig(shots):
    """画面配置指纹：素材/入出点/黑镜任一变化就重切，否则复用已切好的段"""
    import hashlib
    raw = "|".join("%s:%s:%s:%s" % (s["n"], s.get("media") or "", s.get("src_in"),
                                    1 if s.get("black") else 0) for s in shots)
    raw += "|cq%d" % CQ
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def seg_chain(idx, w, h, n):
    """单个输入的滤镜链：限定帧数 + 统一画幅（满屏或模糊铺底）"""
    pre = "fps=%d,trim=end_frame=%d,setpts=PTS-STARTPTS" % (FPS, n)
    ar = (w / h) if h else TARGET_AR
    if not w or not h:
        return f"[{idx}:v]{pre},setsar=1[s{idx}]"
    if abs(ar - TARGET_AR) < 0.02:
        vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={W}:{H},setsar=1[s{idx}]")
    else:
        vf = (f"split=2[a{idx}][b{idx}];"
              f"[a{idx}]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={W}:{H},gblur=sigma=26[bg{idx}];"
              f"[b{idx}]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fg{idx}];"
              f"[bg{idx}][fg{idx}]overlay=(W-w)/2:(H-h)/2:format=yuv420,setsar=1[s{idx}]")
    return f"[{idx}:v]{pre},{vf}"


def build_single(shots, mm, subs, voice=None, bgm=None, res=1080, out_path=None,
                 cover=None, cover_dur=1.5):
    """45 段在一个滤镜图里拼完 + 叠字幕 + 混音，只编码一次。

    双次编码会把画质从 SSIM 0.977 拉到 0.90，观感明显发糊，所以宁可图复杂。
    cover 存在时，把它当片头静帧拼在最前，字幕和口播整体后移 cover_dur 秒。
    """
    bounds = frame_bounds(shots)
    total = bounds[-1][1] / FPS
    lead = float(cover_dur) if (cover and os.path.exists(cover) and cover_dur > 0.01) else 0.0

    args = [media.FFMPEG]
    fc = []
    labels = []
    v_in = 0

    if lead > 0:
        n_cov = max(1, round(lead * FPS))
        args += ["-loop", "1", "-t", "%.3f" % (lead + 0.3), "-i", cover]
        fc.append("[0:v]scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,"
                  "crop=%d:%d,fps=%d,trim=end_frame=%d,setpts=PTS-STARTPTS,setsar=1[scov]"
                  % (W, H, W, H, FPS, n_cov))
        labels.append("[scov]")
        v_in = 1

    for i, (s, (f0, f1, n)) in enumerate(zip(shots, bounds)):
        m = None if s.get("black") else mm.get(s.get("media") or "")
        dur = n / FPS
        if m is None:
            args += ["-f", "lavfi", "-t", "%.3f" % dur,
                     "-i", "color=c=black:s=%dx%d:r=%d" % (W, H, FPS)]
        elif m["kind"] == "image":
            args += ["-loop", "1", "-t", "%.3f" % (dur + 0.3), "-i", m["path"]]
        else:
            args += ["-ss", "%.3f" % (s["src_in"] or 0), "-i", m["path"]]
        fc.append(seg_chain(v_in, m["w"] if m else W, m["h"] if m else H, n))
        labels.append("[s%d]" % v_in)
        v_in += 1

    fc.append("%sconcat=n=%d:v=1:a=0[cat]" % ("".join(labels), len(labels)))
    cur = "cat"

    if subs:
        track = build_sub_track(subs, total, lead=lead)
        if not track:
            return None
        args += ["-i", track]
        fc.append("[%s][%d:v]overlay=0:0:format=yuv420[vsub]" % (cur, v_in))
        cur = "vsub"
        v_in += 1

    if voice:
        args += ["-i", voice]
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]

    if voice:
        ms = int(round(lead * 1000))
        if ms > 0:
            fc.append("[%d:a]adelay=%d|%d[vo]" % (v_in, ms, ms))
        else:
            fc.append("[%d:a]anull[vo]" % v_in)
    if voice and bgm:
        fc.append("[%d:a]volume=0.14,afade=t=in:st=0:d=1.2[bg]" % (v_in + 1))
        fc.append("[vo][bg]amix=inputs=2:duration=first:dropout_transition=0[aout]")
    elif voice:
        fc.append("[vo]anull[aout]")

    scale = "scale=540:960:flags=lanczos," if res <= 540 else ""
    fc.append("[%s]%ssetsar=1[vout]" % (cur, scale))

    args += ["-filter_complex", ";".join(fc), "-map", "[vout]"]
    if voice:
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    args += ENC + ["-movflags", "+faststart", "-shortest", "-y",
                   out_path or os.path.join(OUT, "preview.mp4")]
    rc, err = run(args, timeout=1800)
    if rc != 0:
        print("单趟合成失败：%s" % err.strip()[-800:])
        return None
    # 字幕轨是中间产物
    for p in (os.path.join(OUT, "subs.mov"), os.path.join(OUT, "subs_list.txt"),
              os.path.join(OUT, "_blank.png")):
        try:
            os.remove(p)
        except OSError:
            pass
    return out_path or os.path.join(OUT, "preview.mp4")


def build_segments(shots, mm, quiet=False, reuse=False):
    base = os.path.join(OUT, "base.mp4")
    os.makedirs(OUT, exist_ok=True)
    sig_file = os.path.join(OUT, "base.sig")
    sig = shots_sig(shots)
    bounds = frame_bounds(shots)
    if reuse and os.path.exists(base) and os.path.exists(sig_file):
        try:
            with open(sig_file, encoding="utf-8") as f:
                if f.read().strip() == sig:
                    print("画面没变，复用已切好的 %s" % os.path.basename(base))
                    return base, sum(b[2] for b in bounds)
        except Exception:
            pass

    if os.path.isdir(SEG):
        shutil.rmtree(SEG)
    os.makedirs(SEG, exist_ok=True)
    lst = os.path.join(SEG, "list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for i, (s, (f0, f1, n)) in enumerate(zip(shots, bounds), 1):
            m = None if s.get("black") else mm.get(s.get("media") or "")
            path = "%s/seg_%03d.mp4" % (SEG, i)
            if not m:
                # 黑镜：纯黑底 + 时长
                cmd = [media.FFMPEG, "-f", "lavfi",
                       "-i", "color=c=black:s=%dx%d:r=%d:d=%.3f" % (W, H, FPS, n / FPS),
                       "-frames:v", str(n), "-an"] + ENC + ["-y", path]
            else:
                dur = n / FPS
                if m["kind"] == "image":
                    src = ["-loop", "1", "-t", "%.3f" % (dur + 0.2), "-i", m["path"]]
                else:
                    src = ["-ss", "%.3f" % (s["src_in"] or 0), "-i", m["path"]]
                vf, needs = norm_filter(m["w"], m["h"])
                if needs:
                    fc = ["-filter_complex", vf, "-map", "[v]"]
                else:
                    fc = ["-vf", vf]
                cmd = [media.FFMPEG] + src + fc + ["-frames:v", str(n), "-an"] + ENC + ["-y", path]
            rc, err = run(cmd)
            if rc != 0:
                print("  段 %d 失败：%s" % (i, err.strip().splitlines()[-1][:150]))
                return None
            f.write("file 'seg_%03d.mp4'\n" % i)
            if not quiet and i % 10 == 0:
                print("  已切 %d / %d 段" % (i, len(shots)))

    base = os.path.join(OUT, "base.mp4")
    os.makedirs(OUT, exist_ok=True)
    rc, err = run([media.FFMPEG, "-f", "concat", "-safe", "0", "-i", lst,
                   "-c", "copy", "-y", base], timeout=600)
    if rc != 0:
        print("拼接失败：%s" % err.strip()[-300:])
        return None
    with open(sig_file, "w", encoding="utf-8") as f:
        f.write(sig)
    total_frames = sum(b[2] for b in bounds)
    print("拼接完成：%d 段 / %d 帧 / 理论 %.2f 秒" % (len(shots), total_frames, total_frames / FPS))
    return base, total_frames


def probe_dur(path):
    r = subprocess.run([media.FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return float((r.stdout or "").strip().splitlines()[0])
    except Exception:
        return 0.0


def find_voice(total):
    """在 audio/ 里找和成片等长的那份口播"""
    best, best_diff = None, 9e9
    ad = os.path.join(BASE, "audio")
    if not os.path.isdir(ad):
        return None, best_diff
    for fn in os.listdir(ad):
        low = fn.lower()
        if low.startswith("preview") or not low.endswith(
                (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma")):
            continue
        p = os.path.join(ad, fn)
        d = probe_dur(p)
        diff = abs(d - total)
        if diff < best_diff:
            best, best_diff = p, diff
    return best, best_diff


def build_sub_track(subs, total, out_path=None, lead=0.0):
    """把字幕烘成一条带 alpha 的轨道（qtrle/mov），最后一次 overlay 搞定。

    比给 33 张图逐个加 enable 门控可靠——单帧图配 enable 在剪映这版 ffmpeg 上不生效。
    lead > 0 时在轨道最前面补一段空白，让字幕跟着封面片头整体后移。
    """
    from PIL import Image
    out_path = out_path or os.path.join(OUT, "subs.mov")
    blank = os.path.join(OUT, "_blank.png")
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)

    units, prev = [], 0.0
    if lead > 0.02:
        units.append((blank, lead))
    for s, p in subs:
        gap = s["start"] - prev
        if gap > 0.02:
            units.append((blank, gap))
        units.append((p, max(0.04, s["end"] - s["start"])))
        prev = s["end"]
    if total - prev > 0.02:
        units.append((blank, total - prev))

    lst = os.path.join(OUT, "subs_list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p, d in units:
            f.write("file '%s'\n" % p.replace("\\", "/"))
            f.write("duration %.3f\n" % d)
        f.write("file '%s'\n" % units[-1][0].replace("\\", "/"))

    cmd = [media.FFMPEG, "-f", "concat", "-safe", "0", "-i", lst,
           "-fps_mode", "cfr", "-r", str(FPS),
           "-c:v", "qtrle", "-pix_fmt", "argb", "-y", out_path]
    rc, err = run(cmd, timeout=600)
    if rc != 0 or not os.path.exists(out_path):
        print("字幕轨道生成失败：%s" % err.strip()[-300:])
        return None
    return out_path


def build_final(base, subs, voice=None, bgm=None, res=1080, out_path=None):
    """叠字幕 + 混音"""
    total = probe_dur(base)
    args = [media.FFMPEG, "-i", base]
    fc = []
    cur = "0:v"

    if subs:
        track = build_sub_track(subs, total)
        if not track:
            return None
        args += ["-i", track]
        fc.append("[0:v][1:v]overlay=0:0:format=auto[vsub]")
        cur = "vsub"
        sub_idx = 1
    else:
        sub_idx = 0

    if voice:
        args += ["-i", voice]
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]

    # 音轨
    v_idx = 1 + sub_idx
    if voice and bgm:
        fc.append("[%d:a]volume=1.0[vo]" % v_idx)
        fc.append("[%d:a]volume=0.14,afade=t=in:st=0:d=1.2[bg]" % (v_idx + 1))
        fc.append("[vo][bg]amix=inputs=2:duration=first:dropout_transition=0[aout]")
    elif voice:
        fc.append("[%d:a]anull[aout]" % v_idx)

    scale = "scale=540:960:flags=lanczos," if res <= 540 else ""
    fc.append("[%s]%ssetsar=1[vout]" % (cur, scale))

    args += ["-filter_complex", ";".join(fc), "-map", "[vout]"]
    if voice:
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    args += ENC + ["-movflags", "+faststart", "-shortest", "-y",
                   out_path or os.path.join(OUT, "preview.mp4")]
    rc, err = run(args, timeout=900)
    if rc != 0:
        print("合成失败：%s" % err.strip()[-500:])
        return None
    # 字幕轨道是中间产物，占 20MB+，用完即删（下次会重建）
    for p in (os.path.join(OUT, "subs.mov"), os.path.join(OUT, "subs_list.txt"),
              os.path.join(OUT, "_blank.png")):
        try:
            os.remove(p)
        except OSError:
            pass
    return out_path or os.path.join(OUT, "preview.mp4")


def main():
    global BASE, SHOTS, SEG, OUT, SCAN
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["segments", "final", "all"], nargs="?", default="all")
    ap.add_argument("--no-subs", action="store_true")
    ap.add_argument("--no-voice", action="store_true")
    ap.add_argument("--bgm", default="")
    ap.add_argument("--preview", action="store_true", help="出 540p 快速预览，默认 1080p")
    ap.add_argument("--res", type=int, default=1080, help="输出高度：1080 或 540")
    ap.add_argument("--size", type=int, default=54)
    ap.add_argument("--pos", default="bottom")
    ap.add_argument("--reuse", action="store_true", help="画面没变就复用已切好的段")
    ap.add_argument("--out", default="")
    ap.add_argument("--cover", default="", help="封面 PNG：作为片头静帧拼在最前")
    ap.add_argument("--cover-dur", type=float, default=1.5, help="封面停留秒数")
    ap.add_argument("--voice", default="", help="指定口播音频，默认找和成片等长的那份")
    ap.add_argument("--project", default="", help="项目目录（默认脚本所在目录）")
    ap.add_argument("--scan", default="", help="所属素材库的 scan_result.json")
    a = ap.parse_args()

    if a.project:
        BASE = os.path.abspath(a.project)
        SHOTS = os.path.join(BASE, "shots.json")
        SEG = os.path.join(BASE, "segs")
        OUT = os.path.join(BASE, "out")
    if a.scan:
        SCAN = os.path.abspath(a.scan)

    shots, mm = load()
    real = [s for s in shots if s.get("media") and not s.get("black")]
    print("画面 %d 段（其中黑镜 %d）" % (len(shots), len(shots) - len(real)))

    subs = []
    if not a.no_subs:
        import subs as subsmod
        import subimg
        subimg.configure(os.path.join(BASE, "subs_png"),
                         os.path.join(BASE, "subtitle_style.json"))
        sents = None
        sfile = os.path.join(os.path.dirname(SHOTS), "sentences.json")
        if os.path.exists(sfile):
            with open(sfile, encoding="utf-8") as f:
                plan = json.load(f).get("items") or []
            if plan and all(x.get("start") is not None for x in plan):
                sents = subsmod.build_subs(plan)       # 字幕按独立划分决策生成
        if sents is None:
            sents = subsmod.group_sentences(shots)
        st = subimg.load_style()
        if a.size:
            st["size"] = a.size
        if a.pos:
            st["position"] = a.pos
        subs = subimg.render_all(sents, st)
        print("字幕 %d 条已渲染（%s %dpx）" % (len(subs), st["font"], st["size"]))

    voice = None
    if not a.no_voice:
        if a.voice and os.path.exists(a.voice):
            voice = a.voice
        else:
            bounds = frame_bounds(shots)
            voice = find_voice(bounds[-1][1] / FPS)[0]
        if voice:
            print("口播：%s" % os.path.basename(voice))

    bgm = a.bgm if a.bgm and os.path.exists(a.bgm) else None
    res = 540 if (a.preview or a.res <= 540) else 1080
    if a.stage == "segments":
        r = build_segments(shots, mm, reuse=a.reuse)
        if not r:
            return 1
        base, frames = r
        print("实际 base 时长：%.3f 秒 · %.2f 帧 @30fps" % (probe_dur(base), probe_dur(base) * FPS))
        return 0

    cover = a.cover if (a.cover and os.path.exists(a.cover)) else None
    if cover:
        print("封面片头：%s · %.2f 秒" % (os.path.basename(cover), a.cover_dur))
    elif a.cover:
        print("封面不存在，跳过片头：%s" % a.cover)

    out = build_single(shots, mm, subs, voice, bgm, res=res, out_path=(a.out or None),
                       cover=cover, cover_dur=a.cover_dur)
    if out:
        print("成片：%s · %.2f 秒 · %s" % (out, probe_dur(out),
                                        "540p 预览" if res <= 540 else "1080p"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
