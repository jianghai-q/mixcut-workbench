#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""拉取最新代码并检查依赖。只动代码，不碰任何本地数据文件。"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def version():
    try:
        with open(os.path.join(BASE, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "?"


def run(cmd):
    print("> " + " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=BASE).returncode


def main():
    print("当前版本：%s" % version())
    if not os.path.isdir(os.path.join(BASE, ".git")):
        print("这里不是 git 仓库。请先 git clone，再用这个脚本更新。")
        return 1

    rc = run(["git", "pull", "--ff-only"])
    if rc != 0:
        print("\ngit pull 失败。本地有未提交改动时先处理掉，再重试。")
        return rc

    rc = run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
    if rc != 0:
        print("\n依赖安装失败。代码已更新，可以先按旧依赖启动试试。")
        return rc

    print("\n已更新到版本 %s。重启 server.py 生效。" % version())
    return 0


if __name__ == "__main__":
    sys.exit(main())
