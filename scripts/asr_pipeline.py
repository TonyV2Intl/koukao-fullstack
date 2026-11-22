#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · 批量 ASR 转写 + 疑似点定位

对应 references/analysis-rules.md §6「疑似点定位算法」。
输入 koukao_fetch.py / koukao_listening.py 产出的 manifest.json，输出每题一个 JSON + _index.json + suspects.md。

用法：
  python asr_pipeline.py --manifest manifest.json --outdir out/asr
  python asr_pipeline.py --manifest manifest.json --outdir out/asr --prompt-videos
  python asr_pipeline.py --manifest manifest.json --outdir out/asr --limit 3 --debug

--prompt-videos：额外把 items[].prompt_media.type=="video" 的题干视频当作
独立任务转写（学生名 PROMPT），用于还原 Ⅱ-Section E 的口头题干。

输出：
  <outdir>/<student>/<section>_第N题.json   单题转写 + 段级置信度 + 疑似点
  <outdir>/_index.json                      id → 输出文件映射（下游优先读它）
  <outdir>/suspects.md                      疑似清单（人工复听用）
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

DEFAULT_MODEL = os.environ.get(
    "ASR_MODEL_DIR",
    os.path.expanduser("~/.cache/koukao/models/large-v3-turbo"),
)

# 逐字化场景提示：只做场景陈述，不下达指令。
# 指令式（"请逐字转写，不要省略"）会让 Whisper 压缩输出、丢掉迟疑声。
PROMPT = ("英语口语考试中学生即兴作答的录音。说话人带口音，边想边说，"
          "句子常不完整，有 um, uh, er 这类填充词、重复和自我更正。")

R1_DUR = 0.6      # 单音节词时长阈值
R2_GAP = 0.8      # 词间停顿阈值
R3_LP = -0.7      # avg_logprob 下限
R3_NS = 0.6       # no_speech_prob 上限
R3_CR = 2.4       # compression_ratio 上限
R4_TAIL = 1.5     # 尾部静默阈值

SIB = re.compile(r"^[^aeiouy]*[aeiouy]+[^aeiouy]*$", re.I)  # 粗糙单音节判定
TAIL_RISK = ("ed", "es", "s", "th", "ks")
# 词尾规则会误伤这些词，排除
TAIL_EXEMPT = {"is", "was", "his", "this", "us", "as", "has", "does", "and",
               "end", "need", "feed", "would", "could", "should", "sound", "find"}

VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".flv")


def log(msg):
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


def extract_audio(src, dst):
    """抽音轨 → 16 kHz 单声道 wav（ASR 原生输入格式）。返回 (ok, msg)"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-i", src, "-vn", "-ac", "1", "-ar", "16000",
           "-c:a", "pcm_s16le", dst]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300)
    except FileNotFoundError:
        return False, "系统没有 ffmpeg，请先安装（apt install ffmpeg）"
    except Exception as e:
        return False, "ffmpeg 调用失败: %s" % e
    if r.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) < 1024:
        return False, "ffmpeg 抽轨失败: %s" % (r.stderr.decode("utf-8", "ignore")[:200])
    return True, "ok"


def is_monosyllable(w):
    w = w.strip().strip(".,?!'\"")
    return bool(w) and bool(SIB.match(w)) and w.lower() not in ("i", "a")


def ts(s):
    m, s = divmod(max(0.0, s), 60)
    return "%02d:%04.1f" % (m, s)


def find_suspects(words, segs, duration):
    """R1–R4。只定位「有东西没转出来」，不判定对错。"""
    out = []
    prev_end = None
    for w in words:
        dur = w["end"] - w["start"]
        if is_monosyllable(w["w"]) and dur > R1_DUR:
            stem = w["w"].strip().strip(".,?!'\"").lower()
            note = "单音节词时长异常：内部可能含未转出的填充/拖长"
            if stem not in TAIL_EXEMPT and stem.endswith(TAIL_RISK):
                note += "；词尾类，也可能为 32kbps 编码衰减所致（见规则 §5.1）"
            out.append({
                "t_start": round(w["start"], 2), "t_end": round(w["end"], 2),
                "anchor": w["w"].strip(), "dur_s": round(dur, 2),
                "trigger": "R1", "asr_risk": "medium",
                "listen_at": "%s–%s" % (ts(w["start"] - 0.5), ts(w["end"] + 0.5)),
                "note": note,
            })
        if prev_end is not None and w["start"] - prev_end > R2_GAP:
            out.append({
                "t_start": round(prev_end, 2), "t_end": round(w["start"], 2),
                "anchor": "-", "dur_s": round(w["start"] - prev_end, 2),
                "trigger": "R2", "asr_risk": "medium",
                "listen_at": "%s–%s" % (ts(prev_end - 0.5), ts(w["start"] + 0.5)),
                "note": "词间长停顿：可能夹迟疑或半句中断",
            })
        prev_end = w["end"]

    # R3：解码置信度
    for s in segs:
        bad = []
        if s.get("avg_logprob") is not None and s["avg_logprob"] < R3_LP:
            bad.append("avg_logprob=%.2f" % s["avg_logprob"])
        if s.get("no_speech_prob") is not None and s["no_speech_prob"] > R3_NS and s["text"].strip():
            bad.append("no_speech_prob=%.2f" % s["no_speech_prob"])
        if s.get("compression_ratio") is not None and s["compression_ratio"] > R3_CR:
            bad.append("compression_ratio=%.2f" % s["compression_ratio"])
        if bad:
            out.append({
                "t_start": round(s["start"], 2), "t_end": round(s["end"], 2),
                "anchor": s["text"].strip()[:40], "dur_s": round(s["end"] - s["start"], 2),
                "trigger": "R3", "asr_risk": "high",
                "listen_at": "%s–%s" % (ts(s["start"] - 0.5), ts(s["end"] + 0.5)),
                "note": "解码不可靠（" + ",".join(bad) + "）：不下结论，仅复听",
            })

    # R4：尾部静默
    if segs:
        tail = duration - segs[-1]["end"]
        if tail > R4_TAIL:
            out.append({
                "t_start": round(segs[-1]["end"], 2), "t_end": round(duration, 2),
                "anchor": "-", "dur_s": round(tail, 2),
                "trigger": "R4", "asr_risk": "medium",
                "listen_at": "%s–%s" % (ts(segs[-1]["end"] - 0.5), ts(duration)),
                "note": "尾部 %.1fs 无转写：可能未说完、VAD 截断或纯静音" % tail,
            })
    out.sort(key=lambda x: x["t_start"])
    return out


def transcribe(model, path, lang="en", vad=True):
    segs, info = model.transcribe(
        path, language=lang, beam_size=5, temperature=0.0,
        condition_on_previous_text=False, word_timestamps=True,
        vad_filter=vad, initial_prompt=PROMPT,
    )
    out, words = [], []
    for s in segs:
        out.append({"start": s.start, "end": s.end, "text": s.text.strip(),
                    "avg_logprob": s.avg_logprob,
                    "no_speech_prob": s.no_speech_prob,
                    "compression_ratio": s.compression_ratio})
        for w in (s.words or []):
            words.append({"w": w.word, "start": w.start, "end": w.end,
                          "p": round(w.probability, 3)})
    return out, words, info


def item_media_file(it):
    """契约 v1.0 用 audio.file；早期脚本用 file。两者都认。"""
    a = it.get("audio") or {}
    return a.get("file") or it.get("file")


def collect_tasks(items, with_prompt_video, default_student="student"):
    """把 manifest items 展开成待转写任务。"""
    tasks = []
    for it in items:
        f = item_media_file(it)
        if not f:
            continue
        tasks.append({
            "student": it.get("student") or default_student,
            "section": it.get("section") or "?",
            "no": it.get("index") if it.get("index") is not None else it.get("no"),
            "file": f, "item": it, "kind": "answer",
        })
        pm = it.get("prompt_media") or {}
        if with_prompt_video and pm.get("type") == "video" and pm.get("file"):
            tasks.append({
                "student": "PROMPT",
                "section": "%s-prompt" % (it.get("section") or "?"),
                "no": it.get("index") if it.get("index") is not None else it.get("no"),
                "file": pm["file"], "item": it, "kind": "prompt",
            })
    return tasks


def safe_name(s):
    """去掉文件名里的路径分隔符；保留中文（Linux 下没问题，Windows 见 SKILL.md 提示）。"""
    return str(s).replace("/", "＿").replace("\\", "＿").replace("\0", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--language", default="en")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute-type", default="int8")
    ap.add_argument("--cpu-threads", type=int, default=5)
    ap.add_argument("--prompt-videos", action="store_true")
    ap.add_argument("--no-vad", action="store_true")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()

    base = os.path.dirname(os.path.abspath(a.manifest))
    raw = json.load(open(a.manifest, encoding="utf-8"))
    items = raw.get("items", []) if isinstance(raw, dict) else raw
    if not items:
        log("[fatal] manifest 里没有 items，检查是不是传错文件")
        sys.exit(2)

    default_student = "student"
    if isinstance(raw, dict):
        default_student = ((raw.get("source") or {}).get("student")
                           or raw.get("student") or "student")
    tasks = collect_tasks(items, a.prompt_videos, default_student)
    if a.limit:
        tasks = tasks[:a.limit]
    os.makedirs(a.outdir, exist_ok=True)

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log("[fatal] 没装 faster-whisper。见 SKILL.md「环境准备」，"
            "注意 pip 必须带 SSL_CERT_FILE / REQUESTS_CA_BUNDLE")
        sys.exit(2)

    t0 = time.time()
    model = WhisperModel(a.model, device=a.device, compute_type=a.compute_type,
                         cpu_threads=a.cpu_threads)
    log("[asr] 模型就绪 %.1fs，任务 %d 条（其中题干视频 %d 条）"
        % (time.time() - t0, len(tasks), sum(1 for t in tasks if t["kind"] == "prompt")))

    rows, index = [], {}
    for i, t in enumerate(tasks, 1):
        path = t["file"] if os.path.isabs(t["file"]) else os.path.join(base, t["file"])
        tag = "%s_%s_第%s题" % (safe_name(t["student"]), safe_name(t["section"]), t["no"])
        if not os.path.exists(path):
            log("[%d/%d] MISSING %s" % (i, len(tasks), path))
            rows.append((tag, t, None, "文件缺失: %s" % path))
            index[tag] = {"json": None, "status": "missing", "file": t["file"]}
            continue

        src_kind, asr_src = "audio", path
        if path.lower().endswith(VIDEO_EXTS):
            src_kind = "video"
            asr_src = os.path.join(a.outdir, "_audio", tag + ".wav")
            ok, msg = extract_audio(path, asr_src)
            if not ok:
                log("[%d/%d] EXTRACT_FAIL %s -> %s" % (i, len(tasks), tag, msg))
                rows.append((tag, t, None, msg))
                index[tag] = {"json": None, "status": "extract_fail", "file": t["file"]}
                continue

        t1 = time.time()
        try:
            segs, words, info = transcribe(model, asr_src, a.language, vad=not a.no_vad)
            # 兜底：中文幻觉 / 解码崩溃 → 关 VAD 重解一次，取更干净的一份
            esc = None
            txt = " ".join(x["text"] for x in segs)
            cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
            worst = min([x["avg_logprob"] for x in segs], default=0.0)
            if not a.no_vad and (cjk > 0 or worst < -1.0 or not segs):
                segs2, words2, info2 = transcribe(model, asr_src, a.language, vad=False)
                txt2 = " ".join(x["text"] for x in segs2)
                cjk2 = len(re.findall(r"[\u4e00-\u9fff]", txt2))
                if cjk2 < cjk or (cjk2 == cjk and segs2 and
                                  min([x["avg_logprob"] for x in segs2], default=-9) > worst):
                    esc = "no_vad_retry"
                    segs, words, info = segs2, words2, info2
                    txt = txt2
        except Exception as e:
            log("[%d/%d] ERROR %s -> %s" % (i, len(tasks), tag, e))
            rows.append((tag, t, None, "转写失败: %s" % e))
            index[tag] = {"json": None, "status": "error", "error": str(e), "file": t["file"]}
            continue

        dur = info.duration
        sus = find_suspects(words, segs, dur)
        it = t["item"]
        rec = {
            "schema_version": "1.0",
            "meta": {
                "file": os.path.basename(path), "source_kind": src_kind,
                "duration": round(dur, 2), "kind": t["kind"],
                "task_id": raw.get("task_id") if isinstance(raw, dict) else None,
                "student": t["student"], "section": t["section"], "no": t["no"],
                "item_id": it.get("id"),
                "prompt": it.get("prompt"),
                "platform_score": (it.get("score") or {}).get("raw") or it.get("platform_score"),
                "oss_path": (it.get("audio") or {}).get("oss_path"),
            },
            "transcript": " ".join(s["text"] for s in segs).strip(),
            "segments": segs, "words": words,
            "asr_suspects": sus,
            "stats": {
                "segments": len(segs), "words": len(words),
                "speech_s": round(sum(s["end"] - s["start"] for s in segs), 2),
                "onset_s": round(words[0]["start"], 2) if words else None,
                "suspects": len(sus),
            },
            "model": a.model,
            "params": {"language": a.language, "temperature": 0.0, "beam_size": 5,
                       "vad": (not a.no_vad) and esc is None, "escalation": esc},
        }

        d = os.path.join(a.outdir, safe_name(t["student"]))
        os.makedirs(d, exist_ok=True)
        jname = "%s_第%s题.json" % (safe_name(t["section"]), t["no"])
        jpath = os.path.join(d, jname)
        with open(jpath, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)

        index[tag] = {"json": os.path.relpath(jpath, a.outdir), "status": "ok",
                      "file": t["file"], "kind": t["kind"], "item_id": it.get("id"),
                      "student": t["student"], "section": t["section"], "no": t["no"],
                      "duration": round(dur, 2), "words": len(words),
                      "chars": len(rec["transcript"])}
        log("[%d/%d] %-30s %6.2fs %3d段 %4d词 疑似%2d (%4.1fs)"
            % (i, len(tasks), tag, dur, len(segs), len(words), len(sus), time.time() - t1))
        rows.append((tag, t, rec, None))

    with open(os.path.join(a.outdir, "_index.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema_version": "1.0", "model": a.model,
                   "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "tasks": index}, fh, ensure_ascii=False, indent=1)

    # 疑似清单
    md = ["# ASR 疑似点汇总（人工复听用）", "",
          "> 仅定位「有东西没转出来」，不判定对错。R1/R2/R4 = `medium`，R3 = `high`（不进结论统计）。", ""]
    n_sus = sum(len(r[2]["asr_suspects"]) for r in rows if r[2])
    md.append("共 %d 题，疑似点 %d 个。\n" % (len(rows), n_sus))
    for tag, t, rec, err in rows:
        md.append("## %s\n" % tag)
        if err:
            md.append("- 失败：%s\n" % err)
            continue
        md.append("- 时长 %.1fs ｜ 语音 %.1fs ｜ %d 词"
                  % (rec["meta"]["duration"], rec["stats"]["speech_s"], rec["stats"]["words"]))
        md.append("- 转写：%s\n" % (rec["transcript"] or "（空）"))
        if not rec["asr_suspects"]:
            md.append("- 无疑似点\n")
            continue
        md.append("| 复听区间 | 锚点 | 时长 | 规则 | 风险 | 说明 |")
        md.append("|---|---|---|---|---|---|")
        for s in rec["asr_suspects"]:
            md.append("| %s | %s | %.2fs | %s | %s | %s |"
                      % (s["listen_at"], s["anchor"], s["dur_s"], s["trigger"],
                         s["asr_risk"], s["note"]))
        md.append("")
    with open(os.path.join(a.outdir, "suspects.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))

    fail = [r for r in rows if r[3]]
    log("\n[done] %d 题成功 / %d 失败 → %s"
        % (len(rows) - len(fail), len(fail), os.path.join(a.outdir, "_index.json")))
    if fail:
        for tag, t, rec, err in fail:
            log("  ! %s: %s" % (tag, err))
    # 失败非零退出，方便上层流水线中断
    sys.exit(0 if not fail else 1)


if __name__ == "__main__":
    main()
