#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · 环境自检

跑数据之前先跑一遍，把「装错版本 / 证书没配 / 模型没下」这类问题挡在前面，
而不是等 99 条转写跑到一半才崩。

用法：python preflight.py [--model DIR]
退出码 0 = 可跑；1 = 有阻塞项。
"""
import argparse
import os
import shutil
import subprocess
import sys

OK, WARN, BAD = "✓", "!", "✗"


def line(flag, text):
    print("%s  %s" % (flag, text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get(
        "ASR_MODEL_DIR", os.path.expanduser("~/.cache/koukao/models/large-v3-turbo")))
    a = ap.parse_args()

    bad = 0
    line(OK, "Python %s（%s）" % (sys.version.split()[0], sys.executable))

    for tool in ("ffmpeg", "ffprobe"):
        p = shutil.which(tool)
        if p:
            line(OK, "%s %s" % (tool, p))
        else:
            bad += 1
            line(BAD, "缺 %s：apt install ffmpeg（否则 mp4 抽轨与时长核对都做不了）" % tool)

    try:
        import faster_whisper
        line(OK, "faster-whisper %s" % getattr(faster_whisper, "__version__", "?"))
    except Exception as e:
        bad += 1
        line(BAD, "faster-whisper 不可用：%s" % e)
        line(" ", "  安装时必须带证书变量（企业/云端代理会拦 pip）：")
        line(" ", "  SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \\")
        line(" ", "  REQUESTS_CA_BUNDLE=$SSL_CERT_FILE PIP_CERT=$SSL_CERT_FILE \\")
        line(" ", "  pip install faster-whisper")

    # 模型目录
    if not os.path.isdir(a.model):
        bad += 1
        line(BAD, "模型目录不存在：%s" % a.model)
        line(" ", "  跑 scripts/setup_env.sh，或手动 huggingface-cli download "
                  "Systran/faster-whisper-large-v3 --local-dir %s" % a.model)
    else:
        size = 0
        for root, _, files in os.walk(a.model):
            for f in files:
                size += os.path.getsize(os.path.join(root, f))
        need = ("model.bin", "config.json", "tokenizer.json")
        miss = [n for n in need if not os.path.exists(os.path.join(a.model, n))]
        if miss:
            bad += 1
            line(BAD, "模型目录缺文件 %s：%s" % (",".join(miss), a.model))
        else:
            line(OK, "模型 %s（%.0f MB）" % (a.model, size / 1e6))
            if size < 300e6:
                line(WARN, "模型偏小，确认不是只下了 tiny/base")

    # 证书变量：仅在 pip 场景需要，运行期不是硬要求
    for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        v = os.environ.get(k)
        if v and os.path.exists(v):
            line(OK, "%s=%s" % (k, v))
        else:
            line(WARN, "%s 未设置（只影响 pip/模型下载，不影响已装好的推理）" % k)

    # 磁盘
    st = os.statvfs(".")
    free_gb = st.f_bavail * st.f_frsize / 1e9
    if free_gb < 2:
        bad += 1
        line(BAD, "磁盘剩余 %.1f GB，转写中间产物可能写不下" % free_gb)
    else:
        line(OK, "磁盘剩余 %.1f GB" % free_gb)

    print("\n%s" % ("可开始分析。" if not bad else "有 %d 个阻塞项，先修再跑。" % bad))
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
