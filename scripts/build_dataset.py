#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · manifest + ASR 产物 → dataset.json + review_packet.md

这一层只做「客观事实」的整理，不做任何教学判断：
  · 校验媒体（存在性、大小、文件头魔数、时长交叉核对）
  · 合并 ASR 结果（转写文本、时长、语速、开口延迟、低置信词、疑似点）
  · 合并参考答案 / 题干图片 / 题干视频转写
  · 汇总板块得分，标出满分题（满分题按规则跳过，不进入分析）

输出：
  dataset.json       给 render_report.py / aggregate.py 用的结构化数据
  review_packet.md   给分析者（人或模型）逐题阅读的紧凑材料

用法：
  python build_dataset.py --manifest package/manifest.json --asr-out work/asr \
      --out work/dataset.json
  python build_dataset.py ... --ffprobe-check     # 额外用 ffprobe 核对时长
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_probe import sniff, ffprobe  # noqa: E402

ORDER = {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6}
ROMAN = {"Ⅰ": 1, "Ⅱ": 2, "I": 1, "II": 2}


def sec_key(name):
    """'Ⅱ-Section C' → 'C'；'Ⅰ-Section A' → 'A'"""
    m = re.search(r"Section\s*([A-Z])", name or "")
    return m.group(1) if m else (name or "?")


def roman_of(name):
    m = re.match(r"^\s*(Ⅰ|Ⅱ|I{1,2})", name or "")
    if not m:
        return 2
    return ROMAN.get(m.group(1), 2)


def clean_ref(t):
    """去掉「隐藏解析」「【语言流畅分析】」这类平台附加尾巴与末尾的平台分数（'0.6/1.0分'）。"""
    t = str(t or "")
    t = t.split("隐藏解析")[0]
    t = re.split(r"\n*\s*【", t)[0]
    t = re.sub(r"\s*\d+(?:\.\d+)?/\d+(?:\.\d+)?\s*分?\s*$", "", t.strip())
    return t.strip()


def clean_prompt(t):
    """题干视频转写常带「2.」「四,」这类题号前缀（画外音念的），去掉。"""
    return re.sub(r"^\s*(?:\d{1,2}|[一二三四五六七八九十])\s*[.、．,，:：)]\s*", "", str(t or "")).strip()


def load_asr(asr_out, item, student):
    """优先读 _index.json（权威映射），否则按命名规则猜。"""
    idx_path = os.path.join(asr_out, "_index.json")
    cand = []
    if os.path.exists(idx_path):
        idx = json.load(open(idx_path, encoding="utf-8")).get("tasks", {})
        for tag, v in idx.items():
            if v.get("item_id") == item.get("id") and v.get("kind") == "answer":
                if v.get("json"):
                    cand.append(os.path.join(asr_out, v["json"]))
    sec = item.get("section") or "?"
    no = item.get("index", item.get("no"))
    cand.append(os.path.join(asr_out, student, "%s_第%s题.json" % (sec, no)))
    cand += sorted(glob.glob(os.path.join(asr_out, student, "*_第%s题.json" % no)))
    # 学生名不一致（ASR 侧用了默认名）时，退一步在任意子目录里找
    cand += sorted(glob.glob(os.path.join(asr_out, "*", "%s_第%s题.json" % (sec, no))))
    for p in cand:
        if p and os.path.exists(p):
            return json.load(open(p, encoding="utf-8")), p
    return None, None


def load_prompt_asr(asr_out, item):
    """E 段题干视频的转写（asr_pipeline.py --prompt-videos 产出）。

    命名可能是 'Ⅱ-Section E-prompt_第1题.json' 或 'E-prompt_第1题.json'，
    两种都认（早期手工 manifest 用的是后者）。
    """
    sec = item.get("section") or "?"
    no = item.get("index", item.get("no"))
    key = sec_key(sec)
    cand = [
        os.path.join(asr_out, "PROMPT", "%s-prompt_第%s题.json" % (sec, no)),
        os.path.join(asr_out, "PROMPT", "%s-prompt_第%s题.json" % (key, no)),
    ]
    cand += sorted(glob.glob(os.path.join(asr_out, "PROMPT", "*-prompt_第%s题.json" % no)))
    for p in cand:
        if os.path.exists(p):
            return json.load(open(p, encoding="utf-8"))
    return None


def media_paths(base, pm):
    """prompt_media → 绝对路径列表（兼容 files[] 多图，如四格漫画）。"""
    out = []
    files = pm.get("files") or ([pm] if pm.get("file") else [])
    for f in files:
        fn = f.get("file") if isinstance(f, dict) else f
        if fn:
            out.append(os.path.abspath(os.path.join(base, fn)))
    if pm.get("file"):
        p = os.path.abspath(os.path.join(base, pm["file"]))
        if p not in out:
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--asr-out", required=True)
    ap.add_argument("--out", default=None, help="dataset.json 路径")
    ap.add_argument("--packet", default=None, help="review_packet.md 路径")
    ap.add_argument("--ffprobe-check", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="媒体缺失或魔数不符时直接失败（默认只告警）")
    a = ap.parse_args()

    man_path = os.path.abspath(a.manifest)
    base = os.path.dirname(man_path)
    man = json.load(open(man_path, encoding="utf-8"))
    items = man.get("items", []) if isinstance(man, dict) else man
    src = (man.get("source") or {}) if isinstance(man, dict) else {}
    student = src.get("student") or (man.get("student") if isinstance(man, dict) else None) or "student"
    report = src.get("report") or ""
    date = src.get("exam_date") or ""
    task_id = man.get("task_id") or ""

    warn = []
    built = []
    for it in items:
        sid = it.get("id") or "%s-%s" % (sec_key(it.get("section")), it.get("index"))
        audio = it.get("audio") or {}
        afile = audio.get("file") or it.get("file")
        apath = os.path.abspath(os.path.join(base, afile)) if afile else None
        score = it.get("score") or {}
        earned = float(score.get("earned", 0) or 0)
        mx = float(score.get("max", 0) or 0)

        rec, rpath = load_asr(a.asr_out, it, student)
        if rec is None:
            warn.append("%s 没找到 ASR 结果（音频 %s）" % (sid, afile))
        if apath and not os.path.exists(apath):
            warn.append("%s 音频文件不存在：%s" % (sid, afile))

        # 客观指标
        dur = (rec or {}).get("meta", {}).get("duration")
        stats = (rec or {}).get("stats") or {}
        speech = stats.get("speech_s")
        words = stats.get("words")
        onset = stats.get("onset_s")
        if onset is None and (rec or {}).get("words"):
            onset = round(rec["words"][0]["start"], 2)  # 兼容早期没有 onset_s 的产物
        wpm = round(words / (speech / 60.0), 0) if speech and words else None
        low = [[w["w"], w["p"], round(w["start"], 2)] for w in (rec or {}).get("words", [])
               if w.get("p") is not None and w["p"] < 0.5][:8]

        if a.ffprobe_check and apath and os.path.exists(apath):
            try:
                real = ffprobe(apath)["duration"]
                if dur and abs(real - dur) > max(1.5, dur * 0.1):
                    warn.append("%s 时长不一致：ASR %.1fs / ffprobe %.1fs，可能下载被截断"
                                % (sid, dur, real))
            except SystemExit as e:
                warn.append("%s ffprobe 失败：%s" % (sid, e))

        # 题干
        prompt = it.get("prompt") or ""
        prompt_src = "text" if prompt else None
        ptype = it.get("prompt_type") or ("text" if prompt else "none")
        if (not prompt) and ptype == "video":
            prec = load_prompt_asr(a.asr_out, it)
            if prec and prec.get("transcript"):
                prompt = clean_prompt(prec["transcript"])
                prompt_src = "prompt_video_asr"
            else:
                prompt_src = None

        # 参考答案
        ra = it.get("reference_answer") or {}
        refs = [{"no": x.get("no"), "text": clean_ref(x.get("text"))}
                for x in (ra.get("answers") or [])]
        kp = clean_ref(ra.get("key_points")) if ra.get("key_points") else None

        # 图片（只有 type=image 才是看图说话的判定依据；video 只记路径，不当图）
        pm = it.get("prompt_media") or {}
        imgs = media_paths(base, pm) if pm.get("type") == "image" else []
        for p in imgs:
            if not os.path.exists(p):
                warn.append("%s 题干图片不存在：%s" % (sid, p))
                continue
            s = sniff(p)
            if not s["match"]:
                warn.append("%s 图片扩展名 %s 与实际格式 %s 不符（已按实际格式处理）"
                            % (sid, s["ext"], s["fmt"]))
            if s["fmt"] in ("jpeg", "png", "gif", "webp"):
                pm["detected_format"] = s["fmt"]

        built.append({
            "id": sid,
            "section": sec_key(it.get("section")),
            "section_full": it.get("section"),
            "section_type": it.get("section_type") or "",
            "index": it.get("index", it.get("no")),
            "prompt": prompt,
            "prompt_type": ptype,
            "prompt_src": prompt_src,
            "earned": earned, "max": mx,
            "raw": score.get("raw") or ("%.1f/%.1f" % (earned, mx)),
            "ref": refs, "topic": ra.get("topic"), "kp": kp,
            "text": (rec or {}).get("transcript") or "",
            "dur": dur, "speech": speech, "words": words,
            "onset": onset, "gap": onset, "wpm": wpm,
            "ans_len": len((rec or {}).get("transcript") or ""),
            "suspects": [s for s in (rec or {}).get("asr_suspects", []) if s["trigger"] != "R4"],
            "tail_suspects": [s for s in (rec or {}).get("asr_suspects", []) if s["trigger"] == "R4"],
            "low": low,
            "asr_risk": (rec or {}).get("asr_risk"),
            "asr_path": os.path.relpath(rpath, base) if rpath else None,
            "imgs": [p for p in imgs if os.path.exists(p)],
            "img": next((p for p in imgs if os.path.exists(p)), None),
            "media": {"audio": afile, "video": (pm.get("file") if pm.get("type") == "video" else None),
                      "video_type": pm.get("type")},
            "listening": it.get("listening"),
            "note": it.get("note"),
        })

    built.sort(key=lambda x: (roman_of(x["section_full"] or ""),
                              ORDER.get(x["section"], 9), x["index"] or 0))

    # 板块汇总
    secs = []
    for s in (man.get("sections") or []):
        name = s.get("name")
        sub = [i for i in built if i["section_full"] == name]
        e_ = round(sum(i["earned"] for i in sub), 2)
        m_ = round(sum(i["max"] for i in sub), 2)
        secs.append({
            "name": name, "key": sec_key(name), "type": s.get("type") or "",
            "score": s.get("score") or ("%.1f/%.1f" % (e_, m_) if m_ else ""),
            "status": s.get("status") or ("collected" if sub else "skipped"),
            "reason": s.get("reason"),
            "items": len(sub), "earned": e_, "max": m_,
            "rate": round(e_ / m_ * 100, 1) if m_ else None,
        })
    # manifest 没写 sections 就按 items 反推
    if not secs:
        for k in sorted(set(i["section_full"] for i in built)):
            sub = [i for i in built if i["section_full"] == k]
            secs.append({"name": k, "key": sec_key(k), "type": sub[0]["section_type"],
                         "status": "collected", "items": len(sub),
                         "earned": round(sum(i["earned"] for i in sub), 2),
                         "max": round(sum(i["max"] for i in sub), 2),
                         "score": "%.1f/%.1f" % (sum(i["earned"] for i in sub),
                                                 sum(i["max"] for i in sub))})

    full = [i["id"] for i in built if i["max"] and i["earned"] == i["max"]]
    half = [i for i in built if i["max"] and i["earned"] < i["max"]]
    graded = [i for i in built if i["max"]]
    total = round(sum(i["earned"] for i in graded), 2)
    tmax = round(sum(i["max"] for i in graded), 2)

    has_listening = any(roman_of(i["section_full"] or "") == 1 for i in graded)
    ds = {
        "schema_version": "1.0",
        "sid": (task_id or "set")[:8],
        "task_id": task_id,
        "date": date, "report": report, "student": student,
        "platform": src.get("platform"),
        "url_sanitized": src.get("url_sanitized"),
        "total": total, "max": tmax,
        "rate": round(total / tmax * 100, 1) if tmax else None,
        "sections": secs,
        "items": built,
        "full_marks": full,
        "to_analyze": [i["id"] for i in half],
        "coverage": {"has_listening": has_listening,
                     "has_speaking": any(roman_of(i["section_full"] or "") == 2 for i in graded),
                     "items_total": len(graded),
                     "items_scored": len([i for i in graded if i["text"]]),
                     "missing_audio": [i["id"] for i in graded if not i["text"]]},
        "warnings": warn,
    }

    out = a.out or os.path.join(os.path.dirname(man_path), "dataset.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    json.dump(ds, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # review packet
    pkt = a.packet or os.path.join(os.path.dirname(os.path.abspath(out)), "review_packet.md")
    L = ["# 分析材料包：%s ｜ %s ｜ %s" % (report or "（未命名）", date, student), ""]
    L.append("总分 %.1f/%.1f（%.1f%%）｜ 满分题 %d 道（跳过）｜ 待分析 %d 道"
             % (total, tmax, ds["rate"] or 0, len(full), len(half)))
    L.append("")
    L.append("| 板块 | 题型 | 得分 | 得分率 | 题数 |")
    L.append("|---|---|---|---|---|")
    for s in secs:
        L.append("| %s | %s | %s | %s | %s |"
                 % (s["name"], s["type"] or "-", s["score"] or "-",
                    ("%.0f%%" % s["rate"]) if s["rate"] is not None else "-",
                    s["items"] or ("跳过" if s["status"] == "skipped" else 0)))
    L.append("")
    if full:
        L.append("**满分（跳过，不分析）**：%s" % "、".join(full))
        L.append("")
    if ds["coverage"]["missing_audio"]:
        L.append("**无转写**：%s" % "、".join(ds["coverage"]["missing_audio"]))
        L.append("")
    if warn:
        L.append("**数据告警**：")
        for w in warn:
            L.append("- %s" % w)
        L.append("")

    for i in half:
        L.append("---")
        L.append("")
        L.append("## %s　%s %s（%s，失 %.1f）"
                 % (i["id"], i["section_type"] or i["section"], i["raw"],
                    i["prompt_type"], i["max"] - i["earned"]))
        L.append("")
        L.append("**题干**：%s" % (i["prompt"] or "（无文字题干）"))
        if i["prompt_src"] == "prompt_video_asr":
            L.append("> 题干来自题干视频音轨转写，可能有识别偏差，判分以语义为准。")
        if i["ref"]:
            L.append("")
            L.append("**参考答案**：")
            for r in i["ref"]:
                L.append("- 答案%s：%s" % (r["no"], r["text"]))
        if i["kp"]:
            L.append("")
            L.append("**参考要点**：%s" % i["kp"])
        if i["imgs"]:
            L.append("")
            L.append("**题干图片**：%s" % "、".join(os.path.basename(p) for p in i["imgs"]))
            L.append("> 必须先看图再判内容切题；图片路径见 dataset.json 的 imgs 字段。")
        L.append("")
        L.append("**我的作答（ASR）**：%s" % (i["text"] or "（空）"))
        metric = []
        if i["dur"]:
            metric.append("%.1f s" % i["dur"])
        if i["speech"]:
            metric.append("语音 %.1f s" % i["speech"])
        if i["words"]:
            metric.append("%d 词" % i["words"])
        if i["wpm"]:
            metric.append("%.0f wpm" % i["wpm"])
        if i["gap"] is not None:
            metric.append("开口 %.2f s" % i["gap"])
        if metric:
            L.append("")
            L.append("**客观指标**：%s" % " ｜ ".join(metric))
        if i["suspects"]:
            L.append("")
            L.append("**疑似点（仅定位，未判定）**：")
            for s in i["suspects"]:
                L.append("- %s ｜ %s ｜ %.2fs ｜ %s ｜ %s"
                         % (s["listen_at"], s["anchor"], s["dur_s"], s["trigger"], s["note"]))
        if i["tail_suspects"]:
            L.append("- 另：尾部静默 %.1fs（R4），可能未说完"
                     % i["tail_suspects"][0]["dur_s"])
        if i["low"]:
            L.append("")
            L.append("**低置信词**：%s" % "、".join("%s(%.2f)" % (w[0], w[1]) for w in i["low"]))
        L.append("")

    open(pkt, "w", encoding="utf-8").write("\n".join(L))

    print("[dataset] %s" % out)
    print("[packet ] %s" % pkt)
    print("          %d 题 / 满分 %d / 待分析 %d / 告警 %d"
          % (len(built), len(full), len(half), len(warn)))
    for w in warn:
        print("  ! " + w)
    if a.strict and warn:
        sys.exit(1)


if __name__ == "__main__":
    main()
