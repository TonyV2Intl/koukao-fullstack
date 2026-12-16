#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 dataset.json（口语）+ listening.json（听力）生成「错题卡」Markdown 骨架。

规范（见 references/report-spec.md §2.2）：
  - 报告只把**错题**放进正文，每题紧跟在本板块的逐题订正里，**不设附录**
  - 听力错题：口语 earned < max；听力 correct == false
  - 每张错题卡固定五件套：
      题面（听力含四选项）→ 我的作答 → 标准答案（口语=全部参考答案示例；听力=正解+原文）
      → 分析 → 建议
  - 标准答案示例全部照录（ref 通常 1～3 条），不得只挑一条
  - 满分题不进正文（得分见板块表）
  - 分析与建议由报告撰写时填写；脚本留下 `（待填）` 占位，不允许留空交付

用法：
  python3 build_mistake_cards.py --dataset work/2026-12-15/dataset.json \
      --listening work/listening/<taskId>/listening.json \
      --out work/2026-12-15/mistakes.md
"""
import argparse
import json
import re

SEP = re.compile(r"\s{2,}/\s+")
PLATE = {"情景问答": "Ⅱ-C", "看图说话": "Ⅱ-D", "口语交际": "Ⅱ-E", "话题表达": "Ⅱ-F"}
ORDER = ["情景问答", "看图说话", "口语交际", "话题表达"]
TODO = "（待填）"


def clean_ref(t):
    """与 build_dataset.clean_ref 一致：去掉平台附加的【…】尾巴。"""
    return re.split(r"\n*\s*【", str(t or ""))[0].strip()


def split_seg(t):
    t = (t or "").replace("\r", " ").replace("\n", " ")
    segs = [x.strip() for x in SEP.split(t) if x.strip()]
    if len(segs) <= 1:
        segs = [x.strip() for x in re.split(r"(?=\b[MW]:)", t) if x.strip()]
    return segs


def rom(s):
    return s.replace("I-A-", "Ⅰ-A-").replace("I-B-", "Ⅰ-B-")


def listening_cards(L, out):
    wrong = []
    for s in L.get("sections", []):
        for it in s.get("items", []):
            if not it.get("correct"):
                wrong.append(it)
    if not wrong:
        out += ["## 听力错题（0 题）", "", "听力全部答对，无错题可订正。", ""]
        return
    out += [f"## 听力错题（{len(wrong)} 题）", ""]
    for it in wrong:
        qid = rom(it["id"])
        mine, key = it.get("my_choice", ""), it.get("answer", "")
        opts = {chr(65 + i): c for i, c in enumerate(it.get("choices") or [])}
        out += [
            f"**{qid}　×　我选 {mine} ｜ 正解 {key}**",
            "",
            f"**题干**　{it.get('prompt', '')}",
            "",
            "**选项**",
            "",
        ]
        for k in "ABCD":
            if k in opts:
                tail = "　← 正解" if k == key else ("　← 我选" if k == mine else "")
                out.append(f"- {k}. {opts[k]}{tail}")
        out.append("")
        segs = split_seg(it.get("transcript"))
        if segs:
            out += ["**听力原文**", ""]
            for x in segs:
                out.append(f"> {x}")
                out.append(">")
            out.pop()
            out.append("")
        out += [f"**分析**　{TODO}", "", f"**建议**　{TODO}", ""]


def speaking_cards(D, out):
    items = D.get("items") or []
    wrong = [it for it in items if (it.get("earned") or 0) < (it.get("max") or 0) - 1e-9]
    if not wrong:
        out += ["## 口语错题（0 题）", "", "口语无扣分题。", ""]
        return
    buckets = {}
    for it in wrong:
        buckets.setdefault(it.get("section_type", ""), []).append(it)
    out += [f"## 口语错题（{len(wrong)} 题）", ""]
    for st in ORDER:
        group = buckets.get(st)
        if not group:
            continue
        pre = PLATE.get(st, "")
        out += [f"### {pre} {st}（错 {len(group)} 题）", ""]
        for it in group:
            qid = it["id"] if it["id"].startswith(pre) else f"{pre}-{it['id'].split('-')[-1]}"
            prompt = re.sub(r"^Questions?\s*\d+[~～]\d+:\s*", "", it.get("prompt", "")).strip()
            out += [f"**{qid}　{it.get('earned')} / {it.get('max')}**", ""]
            out += [f"**题面**　{prompt}", ""]
            ans = (it.get("text") or "").strip()
            out += [f"**我的作答**　{ans}" if ans else "**我的作答**　（未转写）", ""]
            refs = it.get("ref") or []
            if refs:
                out += ["**标准答案示例**", ""]
                for i, r in enumerate(refs, 1):
                    out.append(f"{r.get('no', i)}. {clean_ref(r.get('text', ''))}")
                out.append("")
            else:
                out += ["**标准答案示例**　平台未返回（不编造）", ""]
            out += [f"**分析**　{TODO}", "", f"**建议**　{TODO}", ""]


def main():
    ap = argparse.ArgumentParser(description="生成错题卡 Markdown 骨架")
    ap.add_argument("--dataset", required=True, help="口语 dataset.json")
    ap.add_argument("--listening", help="听力 listening.json；有错题时必传")
    ap.add_argument("--out", required=True, help="输出 Markdown 路径")
    a = ap.parse_args()

    D = json.load(open(a.dataset, encoding="utf-8"))
    L = json.load(open(a.listening, encoding="utf-8")) if a.listening else None

    out = ["<!-- 错题卡骨架：仅含错题；每题的分析/建议需由撰写者补全，不得保留（待填） -->", ""]
    if L:
        listening_cards(L, out)
    speaking_cards(D, out)

    md = "\n".join(out)
    open(a.out, "w", encoding="utf-8").write(md)
    print(f"wrote {a.out}  ({len(md)} chars)")


if __name__ == "__main__":
    main()
