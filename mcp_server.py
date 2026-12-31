#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""混剪工作台 MCP Server（零依赖，stdio 传输）

让 WorkBuddy / 豆包等支持 MCP 的客户端直接读写工作台内容：

  文案层
    read_workbench  —— 读出文案全文与逐句表（含时码、画面、线索）
    fill_scenes     —— 批量填写每句的画面内容与素材线索

  素材层
    read_media      —— 列出待写语义索引的素材（含四帧拼图的绝对路径）
    write_media_desc—— 写入素材语义描述（拍的是什么、能配什么文案）

stdout 只走协议消息，日志一律走 stderr。
"""
import json
import os
import sys
from datetime import datetime

import media
import store

BASE = os.path.dirname(os.path.abspath(__file__))
DOC = SENT = SCAN = SHEETS = SHOTS = DESC = ""


def refresh():
    """每次调用前对齐 server 当前选中的库与项目。"""
    global DOC, SENT, SCAN, SHEETS, SHOTS, DESC
    lib = store.cur_library()
    proj = store.cur_project()
    if not lib or not proj:
        return
    DOC = os.path.join(store.PROJS, proj["id"], "doc.txt")
    SENT = os.path.join(store.PROJS, proj["id"], "sentences.json")
    SHOTS = os.path.join(store.PROJS, proj["id"], "shots.json")
    SCAN = os.path.join(store.LIBS, lib["id"], "scan_result.json")
    SHEETS = os.path.join(store.LIBS, lib["id"], "sheets")
    DESC = os.path.join(store.LIBS, lib["id"], "media_index.json")

PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "read_workbench",
        "description": (
            "读取混剪工作台当前内容：文案全文、逐句清单（序号、文案、起止秒、时长、"
            "画面内容、素材线索、是否需要拆多画面）。填画面前必须先调它。\n"
            "读到文案后先判断片型，再按该片型骨架分配画面：\n"
            "- 招商：前 3 秒给具体数字或反常识结论；证据位放真实点位、人次、榜单名次；收尾邀约参观，不喊口号\n"
            "- 产品销售：开场是使用场景痛点；证据位放成分、参数、真实使用反馈；收尾给价格或购买路径\n"
            "- 活动：开场是现场情绪高点；证据位放现场人数、嘉宾、规模；收尾给时间地点\n"
            "- 产品信息流：3 秒内出结果；前后对比或单一卖点；强行动指令\n"
            "判断依据不足时先问用户，不要硬猜。"
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "fill_scenes",
        "description": (
            "为句子填写画面内容与素材线索。传 items 数组，每项 {n, scene, clue}，按句序号覆盖，"
            "只传需要修改的句子即可。\n"
            "填写要求：\n"
            "- scene 写「这句该出现什么场景」，要具体到能拍或能找，不要写「相关画面」「展示实力」这类空话\n"
            "- clue 写「去哪类素材里找」，类目级即可（如 门店/门头、工厂产线、家长手机界面），不需要具体文件名\n"
            "- scene 与 clue 必须对得上，不能一个要教室一个找工厂\n"
            "- 同一条素材不要重复用在超过 2 个相邻画面上\n"
            "- 顺序要跟文案的情绪走：痛点段配压抑画面，方案段配明亮画面"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "n": {"type": "integer", "description": "句子序号，从 1 开始"},
                            "scene": {"type": "string", "description": "画面内容：这句该出现什么场景"},
                            "clue": {"type": "string", "description": "素材线索：大概去哪类素材里找"},
                        },
                        "required": ["n"],
                    },
                }
            },
            "required": ["items"],
        },
    },
    {
        "name": "read_media",
        "description": (
            "列出混剪工作台当前素材库的素材清单，用于写语义描述或补五维标签。"
            "返回文件名、类型、规格、时长、缩略图绝对路径、已写描述和已有标签。\n"
            "视频缩略图是 2×2 四宫格，顺序为左上、右上、左下、右下，对应视频 10% / 35% / 60% / 85%；"
            "图片缩略图就是图片本身。\n"
            "写描述必须打开缩略图；只是补标签时可以依据已有 what 推断，不必重新看图。\n"
            "参数用法：only_missing=true 取还没写描述的；only_untagged=true 取已有描述但没标签的；"
            "两个都不传则返回全部。一次取 12 条左右，写完再取下一批。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "only_missing": {
                    "type": "boolean",
                    "description": "只返回还没写描述的素材，默认 false（返回全部）",
                },
                "only_untagged": {
                    "type": "boolean",
                    "description": "只返回已有描述但还没打标签的素材，用于补标签，默认 false",
                },
                "limit": {
                    "type": "integer",
                    "description": "最多返回多少条，默认全部。建议一次 12 条",
                },
                "kind": {
                    "type": "string",
                    "enum": ["all", "video", "image"],
                    "description": "只取某一类素材，默认 all",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "write_media_desc",
        "description": (
            "写入素材语义描述。传 items 数组，每项 {id, what, fit, note, tags}：\n"
            "补标签时可以只传 {id, tags}，what / fit / note 会自动沿用旧值，不会被清空。\n"
            "- id：素材唯一 id，必须和 read_media 返回的一致；只有 name 时也可用文件名（必须唯一）\n"
            "- what：这段素材拍的是什么。写具体的人、物、地、动作，例如"
            "「商场中庭的活动展台，几张长桌摆着手工作品，家长带孩子驻足」。"
            "禁止写「展示实力」「氛围感」这类没有信息量的词\n"
            "- fit：能配什么文案，给 3–6 个短语，例如 [\"成果展示\",\"现场氛围\",\"家长互动\",\"作品特写\"]。"
            "要写能用它讲的内容，不要写画面里没有的东西\n"
            "- note：可选。画质或可用性问题，例如「左侧有遮挡」「右下角有相机水印」「画面偏暗」\n"
            "- tags：可选。五维标签对象，值必须从 read_media 返回的词表里选："
            "scene 场景、subject 主体、action 动作、shot 景别、quality 质量。\n"
            "写完会落到当前库的 media_index.json，按素材 id 缓存，下次不用重写。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "素材 id（read_media 返回，优先用这个）"},
                            "name": {"type": "string", "description": "素材文件名，仅在没有 id 时用；必须唯一"},
                            "what": {"type": "string",
                                     "description": "拍的是什么。新建描述必填；补标签时可省略，沿用旧值"},
                            "fit": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "能配什么文案，3–6 个短语",
                            },
                            "note": {"type": "string", "description": "可选：画质或可用性备注"},
                            "tags": {
                                "type": "object",
                                "description": "五维标签，值必须在当前库词表内",
                                "properties": {
                                    "scene": {"type": "array", "items": {"type": "string"}},
                                    "subject": {"type": "array", "items": {"type": "string"}},
                                    "action": {"type": "array", "items": {"type": "string"}},
                                    "shot": {"type": "array", "items": {"type": "string"}},
                                    "quality": {"type": "array", "items": {"type": "string"}},
                                },
                            },
                        },
                    },
                },
            },
            "required": ["items"],
        },
    },
    {
        "name": "read_shots",
        "description": (
            "读分镜表：每个画面的文案、画面内容、当前素材、已有的硬规则问题，"
            "并在末尾附上全部素材的语义索引（what=拍的是什么，fit=能配什么文案）。"
            "配素材之前先调它。\n"
            "只想看某一个画面时传 only_shot=n：只返回该画面，且不附素材索引（素材多时省上下文）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_media": {
                    "type": "boolean",
                    "description": "是否附上素材索引，默认 true；传了 only_shot 时不生效",
                },
                "only_shot": {
                    "type": "integer",
                    "description": "只看这个序号的画面（可选）；传了就不附素材索引",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "fill_shots",
        "description": (
            "给画面配素材。items 每项 {n, media}，可带 trans；只传要改的画面。\n"
            "服务端会自动做三件事：把入出点收进素材可用范围（图片自动按画面时长静止）、"
            "重跑全部硬规则校验、返回还剩下的问题行。\n"
            "匹配原则：\n"
            "- 按素材的 what / fit 和这个画面的「画面内容」做语义匹配，不要只看文件名\n"
            "- 单条素材最多用 2 次，两次间隔 ≥15 秒，且不能用在相邻画面\n"
            "- 图片画面不超过总数的 20%（图片只能补位，主体必须是视频）\n"
            "- 竖屏成片优先竖屏素材；横屏素材走模糊背景填充，可以用但少用\n"
            "- 实在没有合适素材就留空，由服务端标成黑镜——不要硬凑一条不相关的\n"
            "留黑镜的写法：{n, media: \"\", note: \"补什么 / 约几秒 / 横竖\"}，note 必填，"
            "例如「补一排同业机构门头 / 约 1.5 秒 / 竖」。\n"
            "写完会返回统计与剩余问题行；如果问题行不为 0，按提示再调一次修正。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "n": {"type": "integer", "description": "画面序号"},
                            "media": {"type": "string",
                                      "description": "素材 id（read_media / read_shots 里的 [id=…]）；传文件名也可以，但必须唯一"},
                            "trans": {"type": "string", "description": "可选：硬切/叠化/推/擦"},
                        },
                        "required": ["n"],
                    },
                }
            },
            "required": ["items"],
        },
    },
    {
        "name": "search_media",
        "description": (
            "按用户的场景描述在素材库里做字面召回（分词 + 命中计数，不做语义理解）。\n"
            "用途：用户说某个画面素材不好、想换成「孩子们围在一起做木工」这类场景时，先调它找候选。\n"
            "返回：相关度最高的若干条素材（id、名称、时长横竖、what/fit、本片用过次数、四帧拼图绝对路径）。\n"
            "注意：\n"
            "- 这是纯词级匹配，不懂同义：「小朋友」搜不到「孩子」。一条都没命中或不够贴切时，"
            "换同义词/拆短词再搜几轮（如「围坐」「手工」「儿童 木工」）。\n"
            "- 返回的「命中」词告诉你为什么会召回它；一定要看图（四帧拼图）再挑，别只看 what。\n"
            "- 挑出 3–6 条最符合用户要求的，用 set_shot_candidates 写到对应画面，让用户在工作台弹窗里点选。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "用户原话或场景描述，例如「孩子们围在一起做木工」"},
                "limit": {"type": "integer", "description": "最多返回几条，默认 20（1–40）"},
                "kind": {"type": "string", "enum": ["all", "video", "image"],
                         "description": "只找某一类素材，默认 all"},
                "skip_used": {"type": "boolean",
                              "description": "true 时排除本片已经用过的素材，默认 false"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_shot_candidates",
        "description": (
            "把筛选出的候选素材写到某个画面的「AI 候选」里，用户到工作台分镜页点该画面的「更换素材」，"
            "弹窗顶部就会出现这些候选卡片（带四帧图、what 和 reason），点卡片即替换。\n"
            "items 每项 {id, reason}：id 用 search_media 返回的 [id=…]；reason 写一句为什么推荐它（十五字左右，"
            "例如「人数最多、动作最全，最贴合围在一起」）。\n"
            "最多 8 条；传空数组 = 清空该画面的候选；会覆盖上一次写的候选。\n"
            "典型流程：用户说「分镜 5 换成 XX 场景」→ search_media 搜（可多轮换词）→ 看图挑 3–6 条 → "
            "调本工具写候选 → 回复用户去工作台分镜 5 的「更换素材」里点选。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "n": {"type": "integer", "description": "画面序号"},
                "query": {"type": "string", "description": "用户要求的场景描述（显示在候选区标题上），可选"},
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "素材 id（search_media 返回的 [id=…]）"},
                            "reason": {"type": "string", "description": "推荐理由，一句话"},
                        },
                        "required": ["id"],
                    },
                },
            },
            "required": ["n", "items"],
            "additionalProperties": False,
        },
    },
]


# ---------- 读写辅助 ----------

def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_doc():
    if not os.path.exists(DOC):
        return ""
    with open(DOC, encoding="utf-8") as f:
        return f.read().strip()


def load_sent():
    return load_json(SENT, None)


def load_desc():
    d = load_json(DESC, None)
    if not d:
        return {"items": {}}
    d.setdefault("items", {})
    return d


def media_list(kind="all"):
    d = load_json(SCAN, {})
    items = d.get("items") or []
    media.ensure_ids(items)
    out = []
    for x in items:
        if x.get("verdict") == "drop":
            continue
        k = x.get("kind")
        if k not in ("video", "image"):
            continue
        if kind in ("video", "image") and k != kind:
            continue
        out.append(x)
    return out


# ---------- 素材层 ----------

def _has_tags(d):
    t = (d or {}).get("tags") or {}
    return any((t.get(k) or []) for k in store.DIM_ORDER)


def read_media(only_missing=False, only_untagged=False, limit=0, kind="all"):
    vids = media_list(kind)
    if not vids:
        return "混剪工作台还没有可用素材。请先在第 2 步填目录并扫描。"
    desc = load_desc()["items"]

    rows = []
    for v in vids:
        d = desc.get(v["id"])
        if only_missing and d:
            continue
        if only_untagged and (not d or _has_tags(d)):
            continue
        rows.append((v, d))

    total_missing = sum(1 for v in vids if not desc.get(v["id"]))
    total_untagged = sum(1 for v in vids
                         if (desc.get(v["id"]) or {}) and not _has_tags(desc.get(v["id"])))
    if limit and limit > 0:
        rows = rows[:limit]

    nv = sum(1 for v in vids if v["kind"] == "video")
    out = ["【混剪工作台 · 素材清单】%s共 %d 条（视频 %d · 图片 %d）"
           "｜ 已写描述 %d，待写 %d ｜ 已打标签 %d，待打 %d"
           % ({"all": "", "video": "只看视频：", "image": "只看图片："}[kind if kind in ("video", "image") else "all"],
              len(vids), nv, len(vids) - nv,
              len(vids) - total_missing, total_missing,
              len(vids) - total_untagged, total_untagged),
           "本次返回 %d 条。" % len(rows), ""]
    out.append("每条给出缩略图的绝对路径。写描述要打开图片；补标签可依据已有 what，不必重新看图。")
    lib = store.cur_library() or {}
    vocab = lib.get("vocab") or {}
    if vocab:
        out.append("【标签词表】" + " ｜ ".join(
            "%s：%s" % (store.DIM_LABELS.get(k, k), "、".join(vocab.get(k) or []))
            for k in store.DIM_ORDER))
        out.append("写描述或补标签时，tags 只能从词表里选，五个维度都可以留空。")
    out.append("")
    out.append("视频缩略图 = 2×2 四宫格，左上→右上→左下→右下 对应 10%/35%/60%/85% 处；图片缩略图就是图本身。")
    out.append("")

    for v, d in rows:
        p = os.path.join(SHEETS, v["sheet"]) if v.get("sheet") else ""
        tag = "视频" if v["kind"] == "video" else "图片"
        if v["kind"] == "video":
            spec = "%d×%d %s · %.1f 秒 · %s" % (
                v["w"], v["h"], "竖屏" if v["h"] > v["w"] else "横屏", v.get("dur", 0), v.get("codec", ""))
        else:
            spec = "%d×%d %s · 图片" % (v["w"], v["h"], "竖构图" if v["h"] > v["w"] else "横构图")
        out.append("%s  [id=%s]" % (v["name"], v["id"]))
        out.append("    [%s] %s" % (tag, spec))
        out.append("    缩略图：%s" % (p if p and os.path.exists(p) else "（缺，需重扫）"))
        if d:
            out.append("    已写：%s" % d.get("what", ""))
            out.append("    能配：%s" % "、".join(d.get("fit") or []))
            tags = d.get("tags") or {}
            flat = ["%s=%s" % (store.DIM_LABELS.get(k, k), "、".join(tags.get(k) or []))
                    for k in store.DIM_ORDER if (tags.get(k) or [])]
            out.append("    标签：%s" % ("；".join(flat) if flat else "未打标签"))
        out.append("")

    if rows:
        out.append("调 write_media_desc 写回，items 一次可传多条；补标签时 what / fit 可原样带回。")
    return "\n".join(out)


def write_media_desc(items):
    vids = media_list("all")
    by_id = {v["id"]: v for v in vids}
    by_name = {}
    for v in vids:
        by_name.setdefault(v["name"], []).append(v)
    data = load_desc()
    bucket = data["items"]
    vocab = (store.cur_library() or {}).get("vocab") or {}
    done, miss, pend_all = [], [], []
    for row in items:
        key = (row.get("id") or "").strip()
        meta = by_id.get(key)
        if meta is None:      # 兼容只给 name 的调用：必须唯一
            cand = by_name.get((row.get("name") or "").strip()) or []
            meta = cand[0] if len(cand) == 1 else None
        if meta is None:
            miss.append((row.get("name") or key or "?").strip())
            continue
        key = meta["id"]
        name = meta["name"]
        old = bucket.get(key) or {}
        what = (row.get("what") if "what" in row else old.get("what") or "").strip()
        if not what:
            miss.append(name + "（缺 what）")
            continue
        fit = row["fit"] if "fit" in row else (old.get("fit") or [])
        if isinstance(fit, str):
            fit = [s.strip() for s in fit.replace("，", ",").split(",") if s.strip()]
        note = row["note"] if "note" in row else old.get("note", "")
        tags_in = row.get("tags")
        if tags_in is None:
            tags = old.get("tags") or {}
            pending = old.get("pending") or []
        else:
            tags, pending = {}, []
            for dim in store.DIM_ORDER:
                vals = tags_in.get(dim) or []
                if isinstance(vals, str):
                    vals = [s.strip() for s in vals.replace("，", ",").split(",") if s.strip()]
                allowed = set(vocab.get(dim) or [])
                tags[dim] = [v for v in vals if v in allowed]
                pending += [v for v in vals if v not in allowed]
        bucket[key] = {
            "what": what,
            "fit": [s.strip() for s in fit if str(s).strip()][:8],
            "note": (note or "").strip(),
            "kind": meta["kind"],
            "dur": meta.get("dur", 0),
            "shape": "竖" if meta["h"] > meta["w"] else "横",
            "tags": tags,
            "pending": pending,
            "at": datetime.now().isoformat(timespec="seconds"),
            "by": "ai",
            "status": "done",
        }
        done.append(name)
        pend_all += pending
    save_json(DESC, data)

    left_v = sum(1 for v in vids if v["kind"] == "video" and v["id"] not in bucket)
    left_i = sum(1 for v in vids if v["kind"] == "image" and v["id"] not in bucket)
    msg = "已写入 %d 条。还没写：视频 %d 条、图片 %d 条。" % (len(done), left_v, left_i)
    if pend_all:
        msg += "\n词表外的标签已记为待确认：%s" % "、".join(sorted(set(pend_all))[:12])
    if miss:
        msg += "\n文件名对不上，已跳过：%s" % miss
    return msg


def call_tool(name, args):
    refresh()
    if name == "read_workbench":
        return read_workbench()
    if name == "fill_scenes":
        return fill_scenes(args.get("items") or [])
    if name == "read_media":
        return read_media(bool(args.get("only_missing")),
                          bool(args.get("only_untagged")),
                          int(args.get("limit") or 0),
                          (args.get("kind") or "all"))
    if name == "write_media_desc":
        return write_media_desc(args.get("items") or [])
    if name == "read_shots":
        return read_shots(bool(args.get("include_media", True)), int(args.get("only_shot") or 0))
    if name == "fill_shots":
        return fill_shots(args.get("items") or [])
    if name == "search_media":
        return search_media(args.get("query") or "", int(args.get("limit") or 20),
                            args.get("kind") or "all", bool(args.get("skip_used")))
    if name == "set_shot_candidates":
        return set_shot_candidates(int(args.get("n") or 0), args.get("items") or [],
                                   args.get("query") or "")
    raise ValueError("未知工具：%s" % name)

# ---------- 文案层 ----------

def read_shots(include_media=True, only_shot=0):
    d = load_json(SHOTS, {})
    items = d.get("items") or []
    if not items:
        return "还没有分镜。请先在工作台点「生成分镜」。"
    only_shot = int(only_shot or 0)
    total_n = len(items)
    if only_shot:
        items = [x for x in items if x.get("n") == only_shot]
        if not items:
            return "找不到画面 %d（分镜表里没有这个序号）" % only_shot
        include_media = False
    st = d.get("stats") or {}
    prob = d.get("problems") or {}
    mm = {x["id"]: x for x in media_list("all")}
    if only_shot:
        out = ["【分镜表 · 只看画面 %d】共 %d 个画面（总长 %s 秒）" % (only_shot, total_n, st.get("total_dur", "?")), ""]
    else:
        out = ["【分镜表】%d 个画面，总长 %s 秒，其中黑镜 %s 个、图片 %s 个"
               % (total_n, st.get("total_dur", "?"), st.get("black", "?"), st.get("images", 0)), ""]
    for s in items:
        out.append("画面 %d [%.2f 秒] %s" % (s["n"], s.get("dur", 0), s.get("text", "")))
        out.append("    画面内容：%s" % (s.get("scene") or "（未填）"))
        mid = s.get("media") or ""
        cur = "（未配）"
        if mid:
            cur = "%s  [id=%s]" % (mm.get(mid, {}).get("name", mid), mid)
        out.append("    当前素材：%s" % cur)
        cands = s.get("candidates") or []
        if cands:
            out.append("    已有 AI 候选：%d 条（找：%s）" % (len(cands), s.get("cand_query") or ""))
        p = prob.get(str(s["n"])) or []
        if p:
            out.append("    问题：%s" % "；".join(p))
    if include_media:
        idx = load_desc()["items"]
        out += ["", "【素材索引】共 %d 条" % len(idx),
                "（what = 拍的是什么，fit = 能配什么文案；图片只能补位，不超过画面总数 20%）",
                "配素材时 media 传 [id=…]，不要传文件名。", ""]
        for mid, v in idx.items():
            name = mm.get(mid, {}).get("name", mid)
            out.append("%s  [id=%s] [%s]" % (name, mid, v.get("kind", "video")))
            out.append("    what: %s" % v.get("what", ""))
            out.append("    fit : %s" % "、".join(v.get("fit") or []))
            tags = v.get("tags") or {}
            flat = [x for dim in store.DIM_ORDER for x in (tags.get(dim) or [])]
            if flat:
                out.append("    tags: %s" % "、".join(flat))
            if v.get("note"):
                out.append("    note: %s" % v["note"])
    return "\n".join(out)


def fill_shots(rows):
    import media as _m
    d = load_json(SHOTS, {})
    items = d.get("items") or []
    if not items:
        return "还没有分镜。请先在工作台点「生成分镜」。"
    by_n = {s["n"]: s for s in items}
    vids = media_list("all")
    mm = {x["id"]: x for x in vids}
    by_name = {}
    for x in vids:
        by_name.setdefault(x["name"], []).append(x)
    done, miss = [], []
    for r in rows:
        n = r.get("n")
        s = by_n.get(n)
        if s is None:
            miss.append("画面 %s" % n)
            continue
        key = (r.get("media") or "").strip()
        # 显式清空 = 留黑镜：media 传空串或 null，再在 note 里写补什么、多长、横竖
        if "media" in r and not key:
            s["media"] = ""
            s["src_in"] = 0.0
            s["src_out"] = 0.0
            s["black"] = True
            s["note"] = (r.get("note") or "").strip()
            s.pop("candidates", None)
            s.pop("cand_query", None)
            done.append(n)
            continue
        if key:
            m = mm.get(key)
            if not m:      # 兼容传文件名的情况，必须唯一
                cand = by_name.get(key) or []
                m = cand[0] if len(cand) == 1 else None
            if not m:
                miss.append("%s（素材不存在）" % key)
                continue
            s["media"] = m["id"]
            s.pop("candidates", None)
            s.pop("cand_query", None)
            s["black"] = False
            if m["kind"] == "image":
                s["src_in"] = 0.0
                s["src_out"] = round(s["dur"], 2)
            else:
                mdur = float(m.get("dur") or 0)
                need = float(s["dur"])
                tin = float(r.get("src_in") or 0)
                tin = max(0.0, min(tin, max(0.0, mdur - need - 0.05)))
                s["src_in"] = round(tin, 2)
                s["src_out"] = round(min(mdur - 0.05, tin + need + 0.2), 2)
        if r.get("trans"):
            s["trans"] = r["trans"]
        done.append(n)

    problems, stats = _m.check_shots(items, mm)
    d["problems"] = {str(k): v for k, v in problems.items()}
    d["stats"] = stats
    save_json(SHOTS, d)

    bad = {k: v for k, v in problems.items() if v}
    msg = "已配 %d 个画面（%s）。统计：图片 %s 个（%s%%）· 黑镜 %s 个 · 单素材最多 %s 次 · 问题行 %d。" % (
        len(done), done[:20], stats["images"], stats["img_pct"],
        stats["black"], stats["max_reuse"], len(bad))
    if bad:
        msg += "\n\n还要修的："
        for n, v in list(bad.items())[:12]:
            msg += "\n画面 %s：%s" % (n, "；".join(v))
    if miss:
        msg += "\n\n没处理：%s" % miss
    return msg


def _search_tokens(q):
    """把查询切成字面检索词：整段 + 中文二字词（不依赖任何词典/模型）"""
    import re as _re
    s = _re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", " ", (q or "").strip().lower())
    toks = set()
    for seg in s.split():
        if len(seg) < 2:
            continue
        toks.add(seg)
        if any("\u4e00" <= c <= "\u9fff" for c in seg):
            for i in range(len(seg) - 1):
                toks.add(seg[i:i + 2])
    return sorted(toks)


def search_media(query, limit=20, kind="all", skip_used=False):
    """按字面词召回素材：分词 + 命中计数，不懂语义、不联网。
    agent 负责换词多搜几轮，并看四帧拼图判断。"""
    q = (query or "").strip()
    if not q:
        return "query 不能为空：请给一段用户原话或场景描述，例如「孩子们围在一起做木工」。"
    try:
        limit = max(1, min(40, int(limit or 20)))
    except (TypeError, ValueError):
        limit = 20
    toks = _search_tokens(q)
    if not toks:
        return "query 太短，换一个具体的场景描述（例如「孩子们围在一起做木工」）。"
    desc = load_desc()["items"]
    used = {}
    for s in (load_json(SHOTS, {}).get("items") or []):
        mid = s.get("media") or ""
        if mid:
            used[mid] = used.get(mid, 0) + 1
    vids = media_list(kind if kind in ("video", "image") else "all")
    all_n = len(media_list("all"))
    scored = []
    for v in vids:
        d = desc.get(v["id"]) or {}
        tags = d.get("tags") or {}
        tag_txt = " ".join(x for dim in store.DIM_ORDER for x in (tags.get(dim) or []))
        parts = [
            (d.get("what") or "", 3.0),
            (" ".join(d.get("fit") or []), 3.0),
            (tag_txt, 2.0),
            (d.get("note") or "", 1.0),
            ((v.get("name") or "") + " " + (v.get("file") or ""), 0.5),
        ]
        score, hits = 0.0, []
        for t in toks:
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
        if score <= 0:
            continue
        if skip_used and used.get(v["id"], 0) > 0:
            continue
        scored.append((score, hits, v, d))
    if not scored:
        return ("【素材搜索】查询「%s」没有匹配到任何素材（库内共 %d 条，纯字面匹配）。\n"
                "换个说法再搜：拆成更短更常见的词，或换同义词（例如「小朋友 / 孩子」「手工 / 木工」「围坐 / 围在一起」）。"
                % (q, all_n))
    scored.sort(key=lambda x: (-x[0], -(x[2].get("dur") or 0)))
    out = ["【素材搜索】查询「%s」｜库内 %d 条，字面匹配 %d 条（检索词：%s），按相关度前 %d 条："
           % (q, all_n, len(scored), "、".join(toks[:10]), min(limit, len(scored))), ""]
    for i, (score, hits, v, d) in enumerate(scored[:limit], 1):
        p = os.path.join(SHEETS, v["sheet"]) if v.get("sheet") else ""
        spec = ("视频 %.1fs" % (v.get("dur") or 0)) if v["kind"] == "video" else "图片"
        spec += " · %d×%d %s" % (v["w"], v["h"], "横" if v["w"] > v["h"] else "竖")
        out.append("%d. %s  [id=%s] · %s · 本片用过 %d 次 · 命中：%s"
                   % (i, v["name"], v["id"], spec, used.get(v["id"], 0), "、".join(hits[:6])))
        out.append("    what: %s" % (d.get("what") or "（未写描述）"))
        if d.get("fit"):
            out.append("    fit : %s" % "、".join(d["fit"]))
        out.append("    四帧拼图：%s" % (p if p and os.path.exists(p) else "（缺，去工作台重扫）"))
    out += ["", "下一步：看四帧拼图挑 3–6 条最符合的，用 set_shot_candidates 写到对应画面；不够贴切就换个说法再搜。"]
    return "\n".join(out)


def set_shot_candidates(n, items, query=""):
    d = load_json(SHOTS, {})
    rows = d.get("items") or []
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        n = 0
    s = next((x for x in rows if x.get("n") == n), None)
    if s is None:
        return "找不到画面 %s。先用 read_shots(only_shot=%s) 确认画面序号。" % (n, n)
    vids = media_list("all")
    by_id = {v["id"]: v for v in vids}
    by_name = {}
    for v in vids:
        by_name.setdefault(v.get("name") or "", []).append(v)
    clean, miss = [], []
    for it in items or []:
        key = str(it.get("id") or it.get("name") or "").strip()
        m = by_id.get(key)
        if not m:
            cand = by_name.get(key) or []
            m = cand[0] if len(cand) == 1 else None
        if not m:
            miss.append(key or "?")
            continue
        if any(c["id"] == m["id"] for c in clean):
            continue
        clean.append({"id": m["id"], "reason": str(it.get("reason") or "").strip()})
    clean = clean[:8]
    if not clean:
        s.pop("candidates", None)
        s.pop("cand_query", None)
        save_json(SHOTS, d)
        msg = "已清空画面 %d 的 AI 候选。" % s["n"]
        if miss:
            msg += "（传入的 id 都不在素材库里：%s）" % "、".join(miss[:5])
        return msg
    s["candidates"] = clean
    s["cand_query"] = str(query or "").strip()
    save_json(SHOTS, d)
    msg = ("已为画面 %d 写入 %d 条 AI 候选%s。请用户到工作台「分镜」点该画面的「更换素材」，"
           "在弹窗顶部「AI 候选」里点卡片替换。" %
           (s["n"], len(clean), ("（找：%s）" % s["cand_query"]) if s["cand_query"] else ""))
    if miss:
        msg += "\n以下 id 无效已跳过：%s" % "、".join(miss[:5])
    return msg


# ---------- 文案层 ----------

def read_workbench():
    text = load_doc()
    data = load_sent()
    if not text and not data:
        return "工作台还是空的：没有文案，也没有拆句。"

    out = ["【文案全文】", text or "（空）", ""]
    if not data:
        out.append("还没拆句。请在界面上点「拆短句」。")
        return "\n".join(out)

    items = data.get("items", [])
    total = data.get("total", 0)
    has_time = bool(items) and all("start" in it for it in items)
    if has_time:
        out.append("【逐句表】共 %d 句，总长 %s 秒，音色 %s，对齐方式 %s"
                   % (len(items), total, data.get("voice", "?"), data.get("method", "?")))
    else:
        out.append("【逐句表】共 %d 句（还没算时码，请在工作台点「算时码」）" % len(items))
    out.append("")
    for it in items:
        if "start" in it:
            head = "%2d. [%.2f-%.2f / %.2fs]%s %s" % (
                it["n"], it["start"], it["end"], it["dur"],
                "  ⚑拆多画面" if it.get("flag") == "split" else
                ("  ⚑共用画面" if it.get("flag") == "share" else ""),
                it["text"],
            )
        else:
            head = "%2d. %s" % (it["n"], it["text"])
        out.append(head)
        out.append("    画面：%s" % (it.get("scene") or "（未填）"))
        out.append("    线索：%s" % (it.get("clue") or "（未填）"))
    unfilled = [it["n"] for it in items if not it.get("scene")]
    out.append("")
    out.append("未填画面的句子：" + (str(unfilled) if unfilled else "无"))
    return "\n".join(out)


def fill_scenes(items):
    data = load_sent()
    if not data:
        return "还没有拆句，先在工作台点「拆短句」。"
    by_n = {it["n"]: it for it in data.get("items", [])}
    done, miss = [], []
    for row in items:
        n = row.get("n")
        it = by_n.get(n)
        if it is None:
            miss.append(n)
            continue
        if "scene" in row:
            it["scene"] = (row.get("scene") or "").strip()
        if "clue" in row:
            it["clue"] = (row.get("clue") or "").strip()
        done.append(n)
    save_json(SENT, data)
    msg = "已填写 %d 句：%s" % (len(done), done)
    if miss:
        msg += "\n序号不存在，已跳过：%s" % miss
    msg += "\n工作台页面 1.5 秒内会自动刷新。"
    return msg


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue

        method = msg.get("method")
        mid = msg.get("id")

        # 通知没有 id，不回
        if mid is None:
            continue

        try:
            if method == "initialize":
                ver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
                result = {
                    "protocolVersion": ver,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "mixcut-workbench", "version": "1.1.0"},
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                text = call_tool(params.get("name"), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            elif method == "ping":
                result = {}
            else:
                send({"jsonrpc": "2.0", "id": mid,
                      "error": {"code": -32601, "message": "未知方法：%s" % method}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        except Exception as e:
            send({"jsonrpc": "2.0", "id": mid,
                  "error": {"code": -32000, "message": repr(e)}})


if __name__ == "__main__":
    store.ensure()
    refresh()
    main()
