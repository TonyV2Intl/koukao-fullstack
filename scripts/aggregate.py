#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · 多套汇总（跨试卷诊断）

输入多个 dataset.json（每套一份），输出：
  aggregate.json  结构化汇总
  aggregate.md    可直接粘进综合报告的表

统计口径（刻意保守）：
  · 板块得分率 = Σ得分 / Σ满分，不做简单平均（各套满分不同）
  · 「零满分题位」= 同一 (板块, 题号) 在多套中出现 ≥3 次且从未满分 → 结构性短板
  · 只看分，不推断原因；原因留给分析环节

用法：
  python aggregate.py --sets work/*/dataset.json --out work/agg
"""
import argparse
import glob
import json
import os
import re
from collections import defaultdict


def roman(s):
    return 1 if re.match(r"^\s*Ⅰ", s or "") else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", required=True, help="dataset.json 路径或通配")
    ap.add_argument("--out", default="aggregate", help="输出前缀")
    a = ap.parse_args()

    paths = []
    for p in a.sets:
        paths += glob.glob(p)
    paths = sorted(set(paths))
    if not paths:
        raise SystemExit("没有匹配到 dataset.json")

    sets = [json.load(open(p, encoding="utf-8")) for p in paths]
    sets.sort(key=lambda s: s.get("date") or "")

    # 每套概览
    rows = []
    for s in sets:
        rows.append({
            "sid": s["sid"], "date": s.get("date"), "report": s.get("report"),
            "student": s.get("student"),
            "total": s["total"], "max": s["max"], "rate": s.get("rate"),
            "sections": {x["key"]: x.get("rate") for x in s["sections"] if x.get("rate") is not None},
        })

    # 板块聚合
    agg = defaultdict(lambda: {"earned": 0.0, "max": 0.0, "sets": 0, "full": 0})
    for s in sets:
        for sec in s["sections"]:
            if not sec.get("max"):
                continue
            k = (sec["name"], sec["key"], sec.get("type") or "")
            agg[k]["earned"] += sec["earned"]
            agg[k]["max"] += sec["max"]
            agg[k]["sets"] += 1
            if abs(sec["earned"] - sec["max"]) < 1e-9:
                agg[k]["full"] += 1
    sections = []
    for (name, key, typ), v in agg.items():
        sections.append({"name": name, "key": key, "type": typ, "sets": v["sets"],
                         "earned": round(v["earned"], 2), "max": round(v["max"], 2),
                         "rate": round(v["earned"] / v["max"] * 100, 1) if v["max"] else None,
                         "full_sets": v["full"]})
    sections.sort(key=lambda x: (roman(x["name"]), x["key"]))

    # 题位稳定性：同一 (板块, 题号) 跨套
    slots = defaultdict(lambda: {"n": 0, "full": 0, "lost": 0.0, "label": ""})
    for s in sets:
        for i in s["items"]:
            if not i["max"]:
                continue
            k = (i["section_full"], i["index"])
            slots[k]["n"] += 1
            slots[k]["lost"] += max(0.0, i["max"] - i["earned"])
            if i["earned"] == i["max"]:
                slots[k]["full"] += 1
            if i["section_type"]:
                slots[k]["label"] = i["section_type"]
    never = [{"section": k[0], "index": k[1], "type": v["label"], "n": v["n"],
              "full": v["full"], "avg_lost": round(v["lost"] / v["n"], 2)}
             for k, v in slots.items() if v["n"] >= 3 and v["full"] == 0]
    never.sort(key=lambda x: (roman(x["section"]), x["section"], x["index"]))

    rates = [r["rate"] for r in rows if r["rate"] is not None]
    out = {
        "schema_version": "1.0",
        "sets": rows,
        "summary": {
            "n_sets": len(rows),
            "rate_mean": round(sum(rates) / len(rates), 1) if rates else None,
            "rate_min": min(rates) if rates else None,
            "rate_max": max(rates) if rates else None,
            "spread": round(max(rates) - min(rates), 1) if rates else None,
            "first": rates[0] if rates else None,
            "last": rates[-1] if rates else None,
            "delta": round(rates[-1] - rates[0], 1) if len(rates) >= 2 else None,
        },
        "sections": sections,
        "never_full_slots": never,
    }

    base = a.out
    os.makedirs(os.path.dirname(os.path.abspath(base)) or ".", exist_ok=True)
    json.dump(out, open(base + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    L = ["# 跨试卷汇总（%d 套）" % len(rows), "", "## 一、逐套得分", "",
         "| 日期 | 报告 | 得分 | 得分率 |", "|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %.1f / %.1f | %.1f%% |"
                 % (r["date"], r["report"], r["total"], r["max"], r["rate"] or 0))
    sm = out["summary"]
    L += ["", "均值 %.1f%%　极差 %.1f 个百分点（%.1f%%–%.1f%%）　首末差 %+.1f"
          % (sm["rate_mean"] or 0, sm["spread"] or 0, sm["rate_min"] or 0,
             sm["rate_max"] or 0, sm["delta"] or 0), "",
          "## 二、板块", "",
          "| 板块 | 题型 | 套数 | 得分率 | 满分套数 | 平均失分/套 |", "|---|---|---|---|---|---|"]
    for s in sections:
        lost = (s["max"] - s["earned"]) / s["sets"] if s["sets"] else 0
        L.append("| %s | %s | %d | %.1f%% | %d | %.2f |"
                 % (s["name"], s["type"], s["sets"], s["rate"] or 0, s["full_sets"], lost))
    if never:
        L += ["", "## 三、零满分题位（跨套 ≥3 次、从未满分）", "",
              "| 板块 | 题号 | 题型 | 出现次数 | 平均失分 |", "|---|---|---|---|---|"]
        for s in never:
            L.append("| %s | %s | %s | %d | %.2f |"
                     % (s["section"], s["index"], s["type"], s["n"], s["avg_lost"]))
    else:
        L += ["", "## 三、零满分题位", "", "无（每个题位至少满分过一次）。"]
    L += ["", "> 本表只陈述分数事实。是否构成「结构性短板」，需结合逐题分析判断；"
              "单套样本不足以支撑结论时不要下判断。"]

    open(base + ".md", "w", encoding="utf-8").write("\n".join(L))
    print("[agg] %s.json / %s.md" % (base, base))
    print("      %d 套，均值 %.1f%%，极差 %.1f，零满分题位 %d 个"
          % (len(rows), sm["rate_mean"] or 0, sm["spread"] or 0, len(never)))


if __name__ == "__main__":
    main()
