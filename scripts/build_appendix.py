#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 dataset.json（口语）+ listening.json（听力）生成「逐板块对照附录」Markdown。

硬性覆盖（见 references/report-spec.md §2.3）：
  - 每个板块都要出现：Ⅰ-A / Ⅰ-B / Ⅱ-A·Ⅱ-B（朗读，说明行）/ Ⅱ-C / Ⅱ-D / Ⅱ-E / Ⅱ-F
  - 每题三件套：我的作答（听力=我选，口语=转写）
                平台给出的全部参考答案示例（听力=正解+原文，口语=ref 全部条目）
                满分题同样列出，不跳过
  - 不得用「平台不提供标准答案」这类话糊过去；ref 为空时写「平台未返回」，不编造

用法：
  python3 build_appendix.py --dataset work/2026-12-15/dataset.json \
      --listening work/listening/<taskId>/listening.json \
      --out work/2026-12-15/appendix.md
"""
import argparse
import json
import re

SEP = re.compile(r"\s{2,}/\s+")
PLATE = {"情景问答": "Ⅱ-C", "看图说话": "Ⅱ-D", "口语交际": "Ⅱ-E", "话题表达": "Ⅱ-F"}
ORDER = ["情景问答", "看图说话", "口语交际", "话题表达"]


def clean_ref(t):
    """与 build_dataset.clean_ref 一致：去掉平台附加的【…】尾巴。"""
    return re.split(r"\n*\s*【", str(t or ""))[0].strip()


def rom(s):
    return s.replace("I-A-", "Ⅰ-A-").replace("I-B-", "Ⅰ-B-")


def split_seg(t):
    t = (t or "").replace("\r", " ").replace("\n", " ")
    segs = [x.strip() for x in SEP.split(t) if x.strip()]
    if len(segs) <= 1:
        segs = [x.strip() for x in re.split(r"(?=\b[MW]:)", t) if x.strip()]
    return segs


def q_block(it):
    qid = rom(it["id"])
    ok = it.get("correct")
    opts = {chr(65 + i): c for i, c in enumerate(it.get("choices") or [])}
    mine, key = it.get("my_choice", ""), it.get("answer", "")
    lines = [
        f"**{qid}**　{it['prompt']}　{'√' if ok else '×'}　`我选 {mine} ｜ 正解 {key}`",
        "",
    ]
    for k in "ABCD":
        if k not in opts:
            continue
        if k == mine == key:
            tail = "　← **我选＝正解**"
        elif k == key:
            tail = "　← **正解**"
        elif k == mine:
            tail = "　← **我选**"
        else:
            tail = ""
        lines.append(f"&nbsp;&nbsp;{k}. {opts[k]}{tail}")
    lines.append("")
    return "\n".join(lines)


def listening_part(L, out):
    secs = {s["name"]: s for s in L.get("sections", [])}
    a = secs.get("I-Section A", {}).get("items", [])
    b = secs.get("I-Section B", {}).get("items", [])

    if a:
        ok = sum(1 for x in a if x.get("correct"))
        out += [f"### 附.1　Ⅰ-A 短对话（{len(a)} 题，对 {ok} 题）", ""]
        for it in a:
            out.append(q_block(it))
            segs = split_seg(it.get("transcript"))
            if segs:
                out.append(f"原文：{segs[0]}")
                for x in segs[1:]:
                    out.append(f"&nbsp;&nbsp;&nbsp;&nbsp;{x}")
                out.append("")

    if b:
        ok = sum(1 for x in b if x.get("correct"))
        out += [
            f"### 附.2　Ⅰ-B 长对话与短文（{len(b)} 题，对 {ok} 题）",
            "",
            "Ⅰ-B 一篇材料带 3～4 问，故先列该篇原文，再列题目；每题的正解即该题标准答案。",
            "",
        ]
        # 按共用材料音频分组（没有音频字段时退化为按 transcript 分组）
        groups, cur_key, cur = [], None, []
        for it in b:
            key = (it.get("material_audio") or {}).get("file") or (it.get("transcript") or "")[:80]
            if key != cur_key and cur:
                groups.append(cur)
                cur = []
            cur_key = key
            cur.append(it)
        if cur:
            groups.append(cur)
        n = 1
        for g in groups:
            out += [f"#### 第 {n} 篇（{rom(g[0]['id'])} ～ {rom(g[-1]['id'])}）", ""]
            segs = split_seg(g[0].get("transcript"))
            for x in segs:
                out.append(f"> {x}")
                out.append(">")
            if out[-1] == ">":
                out.pop()
            out.append("")
            for it in g:
                out.append(q_block(it))
            n += 1

    out.append(
        "### 附.3　Ⅱ-A 句子朗读 / Ⅱ-B 短文朗读\n\n"
        "朗读段为机器评分（准确度 / 流利度 / 完整性），平台只返回得分与三项分数，"
        "不返回朗读原文与参考答案示例。本报告按规则只记分、不逐题分析，得分见正文板块表。\n"
    )


def speaking_part(D, out):
    items = D.get("items") or []
    buckets = {}
    for it in items:
        buckets.setdefault(it.get("section_type", ""), []).append(it)

    idx = 4
    for st in ORDER:
        group = buckets.get(st)
        if not group:
            continue
        pre = PLATE.get(st, "")
        out += [f"### 附.{idx}　{pre} {st}（{len(group)} 题）", ""]
        if idx == 4:
            out += [
                "每题的「参考答案示例」是平台随题目返回的评分参考（通常 3 条），照录、未改写；"
                "开放题没有唯一答案，示例用于对照「问到/答到了哪些角度」。",
                "",
            ]
        for it in group:
            qid = f"{pre}-{it['id'].split('-')[-1]}" if not it["id"].startswith(pre) else it["id"]
            prompt = re.sub(r"^Questions?\s*\d+[~～]\d+:\s*", "", it.get("prompt", "")).strip()
            out.append(f"**{qid}**　{it.get('earned')} / {it.get('max')}")
            out.append("")
            out.append(f"题面：{prompt}")
            out.append("")
            ans = (it.get("text") or "").strip()
            out.append(f"> 我的作答：{ans}" if ans else "> 我的作答：（未转写）")
            out.append("")
            refs = it.get("ref") or []
            if refs:
                for r in refs:
                    out.append(f"参考答案示例 {r.get('no', '')}：{clean_ref(r.get('text', ''))}")
                    out.append("")
            else:
                out.append("参考答案示例：平台未返回（本报告不编造）。")
                out.append("")
        idx += 1


def main():
    ap = argparse.ArgumentParser(description="生成逐板块对照附录 Markdown")
    ap.add_argument("--dataset", required=True, help="口语 dataset.json")
    ap.add_argument("--listening", help="听力 listening.json；缺省则从 dataset 的 items[].listening 读")
    ap.add_argument("--out", required=True, help="输出 Markdown 路径")
    a = ap.parse_args()

    D = json.load(open(a.dataset, encoding="utf-8"))
    L = json.load(open(a.listening, encoding="utf-8")) if a.listening else None

    out = [
        "## 附录 · 逐板块对照：我的作答 ／ 平台标准答案示例",
        "",
        "按照平台返回的原始数据照录，未作改写。听力每题给「我选 / 正解」与听力原文；"
        "口语每题给「我的作答」与平台随题返回的全部参考答案示例；满分题同样列出。"
        "正文的逐板块分析与此处的参考答案示例逐条对应。",
        "",
    ]
    if L:
        listening_part(L, out)
    else:
        lis = [it for it in (D.get("items") or []) if it.get("listening")]
        if lis:
            out += ["### 附.1　听力（来自 dataset.items[].listening）", ""]
            for it in lis:
                out.append(q_block(it["listening"]))
    speaking_part(D, out)

    md = "\n".join(out)
    open(a.out, "w", encoding="utf-8").write(md)
    print(f"wrote {a.out}  ({len(md)} chars)")


if __name__ == "__main__":
    main()
