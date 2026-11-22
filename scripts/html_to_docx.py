#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · HTML → DOCX 转换封装

自动按顺序找一个可用的转换器，然后原样转发参数：
  1. 环境变量 KOUKAO_DOCX_CONVERTER 指向的脚本
  2. WorkBuddy 的 convert_doc.py（本机装过就有）
  3. pandoc（通用兜底，样式会丢一部分，但表格/图片/分页基本可用）

用法：
  python html_to_docx.py report.html report.docx
  python html_to_docx.py report.html report.docx -- --no-preflight
"""
import os
import glob
import shutil
import subprocess
import sys

CANDIDATES = [
    os.path.expanduser("~/.codebuddy/local_plugins/workbuddy-docx/plugins/"
                       "workbuddy-docx/skills/html-to-doc/scripts/convert_doc.py"),
]
GLOBS = [
    os.path.expanduser("~/.codebuddy/**/html-to-doc/scripts/convert_doc.py"),
]


def find_converter():
    env = os.environ.get("KOUKAO_DOCX_CONVERTER")
    if env and os.path.exists(env):
        return ("convert_doc", env)
    for p in CANDIDATES:
        if os.path.exists(p):
            return ("convert_doc", p)
    for g in GLOBS:
        hit = sorted(glob.glob(g, recursive=True))
        if hit:
            return ("convert_doc", hit[0])
    if shutil.which("pandoc"):
        return ("pandoc", shutil.which("pandoc"))
    return (None, None)


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    html, docx = sys.argv[1], sys.argv[2]
    extra = sys.argv[3:]
    if extra and extra[0] == "--":
        extra = extra[1:]
    if not os.path.exists(html):
        sys.exit("找不到 %s" % html)
    os.makedirs(os.path.dirname(os.path.abspath(docx)) or ".", exist_ok=True)

    kind, exe = find_converter()
    if kind == "convert_doc":
        cmd = [sys.executable, exe, "--html", html, "--output", docx] + extra
        # 该脚本在无浏览器环境会卡在 preflight，默认跳过校验
        if not any(x in extra for x in ("--no-preflight", "--preflight")):
            cmd.append("--no-preflight")
        if "--no-verify" not in extra and "--verify" not in extra:
            cmd.append("--no-verify")
    elif kind == "pandoc":
        print("[warn] 没找到 convert_doc.py，退回 pandoc：样式细节会丢，务必人工看一遍版式",
              file=sys.stderr)
        cmd = [exe, html, "-o", docx]
    else:
        sys.exit("没有可用的 HTML→DOCX 转换器。装一个：\n"
                 "  · WorkBuddy 的 docx 插件（convert_doc.py）\n"
                 "  · 或 apt install pandoc\n"
                 "  · 或设置 KOUKAO_DOCX_CONVERTER=/path/to/convert_doc.py")

    print("[docx] " + " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit("转换失败（exit %d）" % r.returncode)
    if not os.path.exists(docx):
        sys.exit("转换器返回成功但没有产出 %s" % docx)
    print("[docx] ok %s（%.0f KB）" % (docx, os.path.getsize(docx) / 1024))


if __name__ == "__main__":
    main()
