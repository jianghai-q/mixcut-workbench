# -*- coding: utf-8 -*-
"""素材库与项目的目录管理。

一个库（library）对应一个素材目录、一份索引、一套标签词表；
一个项目（project）绑定一个库，存文案、分镜、口播和成片。
库与库之间完全隔离，切库只换目录，不搬文件。
"""
import json
import os
import re
import shutil
import time

BASE = os.path.dirname(os.path.abspath(__file__))
LIBS = os.path.join(BASE, "libraries")
PROJS = os.path.join(BASE, "projects")
STATE = os.path.join(BASE, "state.json")
MIGRATED = os.path.join(BASE, ".migrated")

DIM_LABELS = {
    "scene": "场景",
    "subject": "主体",
    "action": "动作",
    "shot": "景别",
    "quality": "质量",
}
DIM_ORDER = ["scene", "subject", "action", "shot", "quality"]

DEFAULT_VOCAB = {
    "scene": ["社区市集", "教室课堂", "会场活动", "颁奖典礼", "室内空镜", "户外环境"],
    "subject": ["孩子", "家长", "老师", "工作人员", "作品", "环境"],
    "action": ["动手制作", "讲解演示", "围观咨询", "颁奖合影", "走动参观"],
    "shot": ["特写", "中景", "全景", "空镜"],
    "quality": ["干净", "有遮挡", "有水印", "逆光偏暗", "需肖像授权"],
}


def _read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _new_id(prefix):
    n = int(time.time() * 1000)
    while True:
        i = "%s_%d" % (prefix, n)
        d = os.path.join(LIBS if prefix == "l" else PROJS, i)
        if not os.path.exists(d):
            return i
        n += 1


def _safe_name(name, fallback):
    name = (name or "").strip()
    return name or fallback


def ensure_dirs():
    os.makedirs(LIBS, exist_ok=True)
    os.makedirs(PROJS, exist_ok=True)


# ---------- 库 ----------

def list_libraries():
    ensure_dirs()
    out = []
    for i in sorted(os.listdir(LIBS)):
        conf = _read(os.path.join(LIBS, i, "library.json"))
        if not conf:
            continue
        out.append({
            "id": i,
            "name": conf.get("name", i),
            "root": conf.get("root", ""),
            "aspect": conf.get("aspect", "portrait"),
            "created_at": conf.get("created_at", ""),
            "media": _count_media(i),
            "projects": len([p for p in list_projects(i)]),
        })
    return out


def _count_media(lid):
    d = _read(os.path.join(LIBS, lid, "scan_result.json"), {})
    return len(d.get("items") or [])


def get_library(lid):
    conf = _read(os.path.join(LIBS, lid, "library.json"))
    if not conf:
        return None
    conf["id"] = lid
    conf.setdefault("vocab", json.loads(json.dumps(DEFAULT_VOCAB)))
    conf.setdefault("aliases", {})
    return conf


def create_library(name, root="", aspect="portrait", vocab=None):
    ensure_dirs()
    lid = _new_id("l")
    d = os.path.join(LIBS, lid)
    os.makedirs(d, exist_ok=True)
    conf = {
        "id": lid,
        "name": _safe_name(name, "未命名库"),
        "root": (root or "").strip(),
        "aspect": aspect or "portrait",
        "created_at": _now(),
        "vocab": json.loads(json.dumps(vocab or DEFAULT_VOCAB)),
        "aliases": {},
    }
    _write(os.path.join(d, "library.json"), conf)
    return conf


def update_library(lid, patch):
    conf = get_library(lid)
    if not conf:
        return None
    for k in ("name", "root", "roots", "aspect", "vocab", "aliases"):
        if k in patch:
            conf[k] = patch[k]
    conf["id"] = lid
    _write(os.path.join(LIBS, lid, "library.json"), conf)
    return conf


def delete_library(lid):
    libs = list_libraries()
    if len(libs) <= 1:
        raise ValueError("至少保留一个库")
    d = os.path.join(LIBS, lid)
    if not os.path.isdir(d):
        return False
    trash = os.path.join(BASE, ".trash", "lib_" + lid + "_" + str(int(time.time())))
    os.makedirs(os.path.dirname(trash), exist_ok=True)
    shutil.move(d, trash)
    for p in list_projects(lid):
        pd = os.path.join(PROJS, p["id"])
        if os.path.isdir(pd):
            shutil.move(pd, trash + "_" + p["id"])
    st = get_state()
    if st.get("library") == lid:
        st["library"] = list_libraries()[0]["id"]
        st["project"] = ""
        set_state(st)
    return True


def lib_file(lid, name):
    return os.path.join(LIBS, lid, name)


# ---------- 项目 ----------

def list_projects(library=None):
    ensure_dirs()
    out = []
    for i in sorted(os.listdir(PROJS)):
        conf = _read(os.path.join(PROJS, i, "project.json"))
        if not conf:
            continue
        if library and conf.get("library") != library:
            continue
        shots = _read(os.path.join(PROJS, i, "shots.json"), {})
        out.append({
            "id": i,
            "name": conf.get("name", i),
            "library": conf.get("library", ""),
            "created_at": conf.get("created_at", ""),
            "shots": len(shots.get("items") or []),
        })
    return out


def get_project(pid):
    conf = _read(os.path.join(PROJS, pid, "project.json"))
    if not conf:
        return None
    conf["id"] = pid
    return conf


def create_project(name, library):
    ensure_dirs()
    if not get_library(library):
        raise ValueError("库不存在")
    pid = _new_id("p")
    d = os.path.join(PROJS, pid)
    os.makedirs(d, exist_ok=True)
    conf = {
        "id": pid,
        "name": _safe_name(name, "未命名项目"),
        "library": library,
        "created_at": _now(),
    }
    _write(os.path.join(d, "project.json"), conf)
    return conf


def update_project(pid, patch):
    conf = get_project(pid)
    if not conf:
        return None
    for k in ("name", "library"):
        if k in patch:
            conf[k] = patch[k]
    conf["id"] = pid
    _write(os.path.join(PROJS, pid, "project.json"), conf)
    return conf


def delete_project(pid):
    d = os.path.join(PROJS, pid)
    if not os.path.isdir(d):
        return False
    trash = os.path.join(BASE, ".trash", "proj_" + pid + "_" + str(int(time.time())))
    os.makedirs(os.path.dirname(trash), exist_ok=True)
    shutil.move(d, trash)
    st = get_state()
    if st.get("project") == pid:
        st["project"] = ""
        set_state(st)
    return True


def proj_file(pid, name):
    return os.path.join(PROJS, pid, name)


# ---------- 当前上下文 ----------

def get_state():
    st = _read(STATE, {}) or {}
    return {"library": st.get("library", ""), "project": st.get("project", "")}


def set_state(st):
    _write(STATE, st)
    return st


def cur_library():
    ensure_dirs()
    libs = list_libraries()
    if not libs:
        return None
    st = get_state()
    hit = next((x for x in libs if x["id"] == st.get("library")), None)
    if not hit:
        hit = libs[0]
        st["library"] = hit["id"]
        set_state(st)
    return get_library(hit["id"])


def cur_project():
    lib = cur_library()
    if not lib:
        return None
    ps = list_projects(lib["id"])
    if not ps:
        return None
    st = get_state()
    hit = next((x for x in ps if x["id"] == st.get("project")), None)
    if not hit:
        hit = ps[0]
        st["project"] = hit["id"]
        set_state(st)
    return get_project(hit["id"])


def switch(library=None, project=None):
    st = get_state()
    if library:
        if not get_library(library):
            raise ValueError("库不存在")
        st["library"] = library
        ps = list_projects(library)
        if not ps:
            create_project("默认项目", library)
            ps = list_projects(library)
        st["project"] = ps[0]["id"] if ps else ""
    if project:
        p = get_project(project)
        if not p:
            raise ValueError("项目不存在")
        st["project"] = project
        st["library"] = p["library"]
    set_state(st)
    return st


# ---------- 旧数据迁移 ----------

LEGACY_LIB = ["scan_result.json", "media_index.json", "media_cache.json"]
LEGACY_LIB_DIR = ["sheets"]
LEGACY_PROJ = ["doc.txt", "sentences.json", "shots.json", "cover_config.json",
               "subtitle_style.json", "subs.ass"]
LEGACY_PROJ_DIR = ["out", "audio", "segs", "clips", "subs_png"]


def _move(src, dst):
    if not os.path.exists(src):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        base, ext = os.path.splitext(dst)
        dst = base + "_" + str(int(time.time())) + ext
    shutil.move(src, dst)
    return True


def migrate_legacy():
    """把根目录那套单库数据搬进 libraries/ 与 projects/。

    只在第一次启动、且根目录确实有 scan_result.json 时执行。
    """
    if os.path.exists(MIGRATED):
        return {"migrated": False, "reason": "already"}
    if not os.path.exists(os.path.join(BASE, "scan_result.json")):
        return {"migrated": False, "reason": "no-legacy"}

    scan = _read(os.path.join(BASE, "scan_result.json"), {})
    root = (scan.get("dir") or "").rstrip("\\/")
    name = os.path.basename(root) if root else "默认素材库"
    if not name or len(name) > 30:
        name = "默认素材库"

    lib = create_library(name, root=root, aspect=scan.get("aspect", "portrait"))
    proj = create_project("默认项目", lib["id"])

    moved, failed = [], []
    for fn in LEGACY_LIB:
        try:
            if _move(os.path.join(BASE, fn), lib_file(lib["id"], fn)):
                moved.append(fn)
        except Exception as e:
            failed.append("%s: %s" % (fn, e))
    for fn in LEGACY_LIB_DIR:
        try:
            if _move(os.path.join(BASE, fn), lib_file(lib["id"], fn)):
                moved.append(fn + "/")
        except Exception as e:
            failed.append("%s: %s" % (fn, e))
    for fn in LEGACY_PROJ:
        try:
            if _move(os.path.join(BASE, fn), proj_file(proj["id"], fn)):
                moved.append(fn)
        except Exception as e:
            failed.append("%s: %s" % (fn, e))
    for fn in LEGACY_PROJ_DIR:
        try:
            if _move(os.path.join(BASE, fn), proj_file(proj["id"], fn)):
                moved.append(fn + "/")
        except Exception as e:
            failed.append("%s: %s" % (fn, e))

    set_state({"library": lib["id"], "project": proj["id"]})
    with open(MIGRATED, "w", encoding="utf-8") as f:
        json.dump({"at": _now(), "library": lib["id"], "project": proj["id"],
                   "moved": moved, "failed": failed}, f, ensure_ascii=False, indent=1)
    return {"migrated": True, "library": lib, "project": proj,
            "moved": moved, "failed": failed}


def ensure():
    ensure_dirs()
    migrate_legacy()
    lib = cur_library()
    if not lib:
        lib = create_library("默认素材库")
    if not cur_project():
        create_project("默认项目", lib["id"])
    return cur_library(), cur_project()
