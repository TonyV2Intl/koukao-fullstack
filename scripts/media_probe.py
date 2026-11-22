#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · 媒体体检与预处理

四个子命令：
  sniff  <file...>                校验真实格式（文件头魔数），识破「PNG 改名成 .jpg」
  probe  <file>                   ffprobe 摘要：时长/采样率/声道/码率（禁止用字节数估时长）
  audio  <file> <out.wav>         抽音轨 → 16 kHz 单声道（ASR 原生输入）
  frames <video> --outdir D -n 6  抽关键帧：uniform 均匀采样 / scene 场景切换

为什么需要「抽帧」：Ⅱ-Section E 快速应答的题干是视频，音频转写只能拿到「说了什么」，
拿不到「画面里在干什么」。涉及图示类题干（如指着图片提问）时，必须把关键帧喂给多模态，
否则内容切题判定会跑偏。看图说话（D）同理——图片是判定基准，不是配图。

示例：
  python media_probe.py sniff package/*.jpg package/*.mp4
  python media_probe.py probe package/Ⅱ-Section\\ C_第1题.mp3
  python media_probe.py frames package/E-1.mp4 --outdir work/frames/E-1 -n 4
"""
import argparse
import json
import os
import subprocess
import sys

MAGIC = [
    (b"\xff\xd8\xff", "jpeg", (".jpg", ".jpeg")),
    (b"\x89PNG\r\n\x1a\n", "png", (".png",)),
    (b"GIF87a", "gif", (".gif",)),
    (b"GIF89a", "gif", (".gif",)),
    (b"BM", "bmp", (".bmp",)),
    (b"%PDF", "pdf", (".pdf",)),
    (b"ID3", "mp3", (".mp3",)),
    (b"\xff\xfb", "mp3", (".mp3",)),
    (b"\xff\xf3", "mp3", (".mp3",)),
    (b"\xff\xf2", "mp3", (".mp3",)),
    (b"OggS", "ogg", (".ogg", ".opus")),
    (b"fLaC", "flac", (".flac",)),
    (b"RIFF", "riff", (".wav", ".webp")),
    (b"\x1aE\xdf\xa3", "webm", (".webm", ".mkv")),
]


def sniff(path):
    """返回 dict(fmt, ext, match, note)。读前 16 字节，不加载整文件。"""
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as fh:
        head = fh.read(16)
    fmt = None
    for sig, name, exts in MAGIC:
        if head.startswith(sig):
            fmt = name
            break
    if fmt is None and head[4:8] == b"ftyp":
        fmt = "mp4"
    if fmt == "riff":
        fmt = "webp" if head[8:12] == b"WEBP" else "wav"
    ok = fmt is not None and (ext in dict((f, e) for _, f, e in MAGIC).get(fmt, ()) or
                              (fmt == "mp4" and ext in (".mp4", ".m4v", ".mov")))
    return {"path": path, "ext": ext or "(无)", "fmt": fmt or "unknown",
            "match": bool(ok), "bytes": os.path.getsize(path),
            "head": head[:12].hex()}


def cmd_sniff(a):
    bad = 0
    for p in a.files:
        if not os.path.exists(p):
            print("MISSING  %s" % p)
            bad += 1
            continue
        r = sniff(p)
        if r["match"]:
            print("ok       %-46s %-5s %8d B" % (os.path.basename(p), r["fmt"], r["bytes"]))
        else:
            bad += 1
            print("MISMATCH %-46s 扩展名 %-5s 实际 %-5s %8d B  head=%s"
                  % (os.path.basename(p), r["ext"], r["fmt"], r["bytes"], r["head"]))
    print("\n%d 个文件，%d 个与扩展名不符" % (len(a.files), bad))
    sys.exit(0 if not bad else 1)


def ffprobe(path):
    cmd = ["ffprobe", "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", path]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60)
    except FileNotFoundError:
        raise SystemExit("没有 ffprobe，请安装 ffmpeg")
    if r.returncode != 0:
        raise SystemExit("ffprobe 失败：%s" % r.stderr.decode("utf-8", "ignore")[:300])
    d = json.loads(r.stdout.decode("utf-8", "ignore"))
    st = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), {})
    vst = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    fmt = d.get("format", {})
    return {
        "duration": float(fmt.get("duration") or 0),
        "size": int(fmt.get("size") or 0),
        "format": fmt.get("format_name"),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "audio_codec": st.get("codec_name"),
        "sample_rate": int(st.get("sample_rate") or 0),
        "channels": st.get("channels"),
        "video_codec": vst.get("codec_name"),
        "width": vst.get("width"), "height": vst.get("height"),
        "fps": vst.get("r_frame_rate"),
    }


def cmd_probe(a):
    info = ffprobe(a.file)
    print(json.dumps(info, ensure_ascii=False, indent=1))
    if info["duration"] <= 0:
        print("\n[warn] 时长为 0，文件可能被截断，重新下载", file=sys.stderr)
        sys.exit(1)


def cmd_audio(a):
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", a.file,
           "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", a.out]
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    if r.returncode != 0:
        sys.exit("抽轨失败：%s" % r.stderr.decode("utf-8", "ignore")[:300])
    print("ok %s (%d B)" % (a.out, os.path.getsize(a.out)))


def cmd_frames(a):
    """均匀采样 或 场景切换抽帧。输出 frame_00.jpg ..."""
    os.makedirs(a.outdir, exist_ok=True)
    dur = ffprobe(a.file)["duration"]
    if dur <= 0:
        sys.exit("视频时长为 0，无法抽帧")
    if a.mode == "uniform":
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", a.file,
               "-vf", "fps=%d/%d,scale=%d:-1" % (a.n, max(1, int(dur)), a.width),
               "-q:v", "3", os.path.join(a.outdir, "frame_%02d.jpg")]
    else:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", a.file,
               "-vf", "select='gt(scene,0.25)',scale=%d:-1" % a.width,
               "-vsync", "vfr", "-q:v", "3", os.path.join(a.outdir, "frame_%02d.jpg")]
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    if r.returncode != 0:
        sys.exit("抽帧失败：%s" % r.stderr.decode("utf-8", "ignore")[:300])
    got = sorted(f for f in os.listdir(a.outdir) if f.startswith("frame_"))
    if a.mode == "scene" and not got:  # 场景检测太严 → 退回均匀采样
        print("[warn] 未检出场景切换，退回均匀采样", file=sys.stderr)
        a.mode = "uniform"
        return cmd_frames(a)
    print("ok %s：%d 帧（时长 %.1fs）" % (a.outdir, len(got), dur))
    for f in got:
        print("  " + os.path.join(a.outdir, f))


def main():
    ap = argparse.ArgumentParser(description="媒体体检与预处理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sniff", help="校验文件头魔数")
    s.add_argument("files", nargs="+")
    s.set_defaults(func=cmd_sniff)

    s = sub.add_parser("probe", help="ffprobe 摘要")
    s.add_argument("file")
    s.set_defaults(func=cmd_probe)

    s = sub.add_parser("audio", help="抽音轨为 16k 单声道 wav")
    s.add_argument("file")
    s.add_argument("out")
    s.set_defaults(func=cmd_audio)

    s = sub.add_parser("frames", help="抽关键帧")
    s.add_argument("file")
    s.add_argument("--outdir", required=True)
    s.add_argument("-n", type=int, default=6, help="均匀采样帧数")
    s.add_argument("--mode", choices=("uniform", "scene"), default="uniform")
    s.add_argument("--width", type=int, default=720)
    s.set_defaults(func=cmd_frames)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
