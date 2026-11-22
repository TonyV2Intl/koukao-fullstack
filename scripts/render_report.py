#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koukao-fullstack · dataset.json + analysis.json → 单套报告 HTML

设计约束（踩过的坑）：
  · docx 转换器不解析表格内的富文本标签 → 单元格一律过 tcell() 去标签
  · 判定词前加符号（✓/✗/△）而不是靠颜色 → docx 里颜色常丢失，符号不会
  · 满分题不进入正文；只在「满分跳过」一行列出
  · 附录 A-2 有无听力数据都要能出：有就列错题，没有就写缺口与补法
  · 图片默认用文件路径（转换器认路径），--embed-images 可改为 base64 内嵌

用法：
  python render_report.py --dataset work/dataset.json --analysis work/analysis.json \
      --out work/report.html
  python render_report.py ... --embed-images
"""
import argparse
import base64
import html
import json
import mimetypes
import os
import re

SECDESC = {"A": "句子朗读", "B": "短文朗读", "C": "情景问答",
           "D": "看图说话", "E": "快速应答", "F": "听后回答"}
SEC_DEFAULT = {"A": "听力", "B": "听力"}

CSS = """
@page { size: A4; margin: 2.0cm 1.9cm; }
body { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 10.5pt;
       line-height: 1.72; color: #1a1a1a; }
h1 { font-size: 19pt; color: #16365c; text-align: center; margin: 0 0 4pt 0;
     letter-spacing: 1pt; }
.sub { text-align: center; font-size: 10pt; color: #5a6b80; margin: 0 0 18pt 0; }
h2 { font-size: 13.5pt; color: #16365c; margin: 22pt 0 8pt 0; padding-bottom: 4pt;
     border-bottom: 1.2pt solid #16365c; }
h3 { font-size: 11.5pt; color: #1f4e79; margin: 16pt 0 6pt 0; }
p { margin: 5pt 0; text-align: justify; }
table { width: 100%; border-collapse: collapse; margin: 7pt 0 10pt 0; font-size: 9.5pt; }
th { background: #e6ecf5; color: #16365c; border: 0.5pt solid #9fb0c7; padding: 5pt 6pt;
     text-align: left; font-weight: bold; }
td { border: 0.5pt solid #9fb0c7; padding: 5pt 6pt; vertical-align: top; }
.kv td:first-child { background: #f4f7fb; width: 22%; color: #35506f; }
.lab { color: #16365c; font-weight: bold; }
.good { color: #1e6b33; }
.mid { color: #9a6410; }
.bad { color: #a52121; }
.note { font-size: 9pt; color: #5a6b80; }
.quote { background: #f6f8fb; border-left: 3pt solid #4a7ab8; padding: 6pt 10pt; margin: 6pt 0; }
img { margin: 6pt 0; }
"""

MARK = [("部分达标", "△ "), ("部分命中", "△ "), ("未达标", "✗ "), ("未命中", "✗ "),
        ("无法判定", "? "), ("达标", "✓ "), ("命中", "✓ ")]


def e(t):
    return html.escape(str(t if t is not None else ""))


def tcell(t):
    """表格单元格：去掉富文本标签，保留纯文本（docx 表格不解析 HTML）。"""
    t = re.sub(r"<br\s*/?>", " ", str(t if t is not None else ""))
    t = re.sub(r"</?b>", "", t)
    t = re.sub(r"<[^>]+>", "", t)
    return html.escape(t)


def mark(v):
    v = str(v or "")
    for k, m in MARK:
        if v.startswith(k):
            return m + v
    return v


def img_tag(path, embed, width="92%"):
    if embed and os.path.exists(path):
        mt = mimetypes.guess_type(path)[0] or "image/jpeg"
        if mt not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
            mt = "image/jpeg"
        b64 = base64.b64encode(open(path, "rb").read()).decode("ascii")
        return '<img src="data:%s;base64,%s" style="width:%s">' % (mt, b64, width)
    return '<img src="%s" style="width:%s">' % (e(path), width)


def render_item(it, a, embed):
    sid, sec = it["id"], it["section"]
    desc = SECDESC.get(sec, "") or it.get("section_type") or ""
    h = ['<h3>%s　%s（%s）</h3>' % (e(sid), e(desc), e(it["raw"]))]

    if it["prompt"]:
        tag = ' <span class="note">（题干来自题干视频音轨转写）</span>' \
            if it.get("prompt_src") == "prompt_video_asr" else ""
        h.append('<p><span class="lab">题目：</span>%s%s</p>' % (e(it["prompt"]), tag))
    else:
        h.append('<p><span class="lab">题目：</span>（无文字题干）</p>')

    metric = []
    if it.get("dur"):
        metric.append("录音窗口 %.1f s" % it["dur"])
    if it.get("speech"):
        metric.append("有效语音 %.1f s" % it["speech"])
    if it.get("words"):
        metric.append("%d 词" % it["words"])
    if it.get("wpm"):
        metric.append("语速 %.0f wpm" % it["wpm"])
    if it.get("gap") is not None:
        metric.append("开口延迟 %.2f s" % it["gap"])
    if metric:
        h.append('<p class="note">%s</p>' % "　·　".join(metric))

    if it.get("ref"):
        refs = "　/　".join("答案%s：%s" % (r["no"], e(r["text"])) for r in it["ref"])
        h.append('<p><span class="lab">平台参考答案：</span>%s</p>' % refs)
    if it.get("kp") and len(it["kp"]) < 500:
        h.append('<p class="note">参考要点：%s</p>' % e(it["kp"]))

    h.append('<p><span class="lab">我的作答（ASR 转写）：</span></p>')
    h.append('<p class="quote">%s</p>' % e(it["text"] or "（无有效语音）"))

    if a.get("cover"):
        h.append('<p><span class="lab">%s</span></p>' % e(a.get("cover_title", "评分点对照")))
        rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (tcell(c[0]), e(mark(c[1])), tcell(c[2])) for c in a["cover"])
        h.append('<table><tr><th style="width:26%%">评分点 / 要素</th><th style="width:16%%">判定</th>'
                 '<th style="width:58%%">依据</th></tr>%s</table>' % rows)

    if a.get("dims"):
        rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (tcell(d[0]), e(mark(d[1])), tcell(d[2])) for d in a["dims"])
        h.append('<table><tr><th style="width:18%%">维度</th><th style="width:14%%">判定</th>'
                 '<th style="width:68%%">依据（转写原文）</th></tr>%s</table>' % rows)

    for key, lab in (("diag", "诊断"), ("fix", "改法")):
        if a.get(key):
            h.append('<p><span class="lab">%s：</span>%s</p>' % (lab, a[key]))
    if a.get("risk"):
        h.append('<p class="note">ASR 风险：%s</p>' % e(a["risk"]))

    for p in (it.get("imgs") or []):
        if os.path.exists(p):
            h.append('<p class="note">题干图片：</p>')
            h.append('<p>%s</p>' % img_tag(p, embed))
    return "".join(h)


def build(ds, an, embed=False):
    items = ds["items"]
    graded = [i for i in items if i["max"]]
    full = [i["id"] for i in graded if i["earned"] == i["max"]]
    half = [i for i in graded if i["earned"] < i["max"]]

    h = ['<!DOCTYPE html><html><head><meta charset="utf-8"><style>%s</style></head><body>' % CSS]
    h.append("<h1>英语听说测试 · 口语分析报告</h1>")
    h.append('<p class="sub">%s　|　%s　|　%s</p>'
             % (e(ds.get("report")), e(ds.get("student")), e(ds.get("date"))))

    # 一、概览
    h.append('<h2>一、本次成绩概览</h2>')
    rows = ""
    for sec in ds["sections"]:
        sub = [i for i in graded if i["section_full"] == sec["name"]]
        e_ = sum(i["earned"] for i in sub)
        m_ = sum(i["max"] for i in sub)
        if not sub:
            rows += ("<tr><td>%s</td><td>%s</td><td>%s</td><td>—</td><td>按规则跳过</td></tr>"
                     % (e(sec["name"]), e(sec["type"]), e(sec["score"] or "-")))
            continue
        st = "全部满分，跳过" if e_ == m_ and m_ else "分析 %d 题" % sum(1 for i in sub if i["earned"] < i["max"])
        rows += ("<tr><td>%s</td><td>%s</td><td>%.1f / %.1f</td><td>%.0f%%</td><td>%s</td></tr>"
                 % (e(sec["name"]), e(sec["type"]), e_, m_, e_ / m_ * 100 if m_ else 0, st))
    h.append('<table><tr><th style="width:16%%">板块</th><th style="width:22%%">题型</th>'
             '<th style="width:18%%">得分</th><th style="width:14%%">得分率</th>'
             '<th style="width:30%%">处理</th></tr>%s</table>' % rows)

    lis = [i for i in graded if re.match(r"^Ⅰ", i["section_full"] or "")]
    spk = [i for i in graded if re.match(r"^Ⅱ", i["section_full"] or "")]
    parts = []
    if spk:
        se = sum(i["earned"] for i in spk)
        sm = sum(i["max"] for i in spk)
        parts.append('<span class="lab">口语：</span>%.1f / %.1f（%.1f%%）'
                     % (se, sm, se / sm * 100 if sm else 0))
    if lis:
        le = sum(i["earned"] for i in lis)
        lm = sum(i["max"] for i in lis)
        parts.append('<span class="lab">听力：</span>%.1f / %.1f（%.1f%%）'
                     % (le, lm, le / lm * 100 if lm else 0))
    else:
        parts.append('<span class="lab">听力：</span>本包未包含 Ⅰ 板块数据（见附录 A-2）')
    h.append("<p>%s　|　<b>合计 %.1f / %.1f（%.1f%%）</b></p>"
             % ("　".join(parts), ds["total"], ds["max"], ds.get("rate") or 0))
    h.append('<p><span class="lab">满分跳过：</span>%s</p>' % ("、".join(full) if full else "无"))
    h.append('<p><span class="lab">本报告分析：</span>%s（共 %d 题）</p>'
             % ("、".join(i["id"] for i in half), len(half)))

    # 二、总评
    h.append('<h2>二、总评</h2>')
    for p in an.get("summary") or []:
        h.append("<p>%s</p>" % p)
    if not an.get("summary"):
        h.append('<p class="note">（未提供总评）</p>')

    # 三、逐题
    h.append('<h2>三、逐题分析</h2>')
    h.append('<p class="note">以下仅列扣分题。判定四档：达标 / 部分达标 / 未达标 / 无法判定（ASR 不可靠）。</p>')
    for it in half:
        h.append(render_item(it, (an.get("items") or {}).get(it["id"], {}), embed))

    # 四、共性
    h.append('<h2>四、共性问题</h2>')
    if an.get("common"):
        rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % tuple(tcell(x) for x in c[:4]) for c in an["common"])
        h.append('<table><tr><th style="width:24%%">问题</th><th style="width:10%%">次数</th>'
                 '<th style="width:26%%">出现位置</th><th style="width:40%%">机制</th></tr>%s</table>' % rows)
    h.append("<p>%s</p>" % (an.get("common_note") or ""))

    # 五、行动
    h.append('<h2>五、优先改进动作</h2>')
    for i, act in enumerate(an.get("actions") or [], 1):
        h.append('<p><b>%d.</b> %s</p>' % (i, act))
    if an.get("forecast"):
        h.append("<p>%s</p>" % an["forecast"])

    # 附录 A
    h.append('<h2>附录 A　扣分题目与答案全录</h2>')
    h.append("<h3>A-1　口语（Ⅱ 板块）扣分题一览</h3>")
    spk_half = [i for i in half if re.match(r"^Ⅱ", i["section_full"] or "")]
    if spk_half:
        rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%.1f</td></tr>"
                       % (e(i["id"]), e(SECDESC.get(i["section"], i["section_type"])),
                          e(i["raw"]), i["max"] - i["earned"]) for i in spk_half)
        h.append('<table><tr><th style="width:14%%">题号</th><th style="width:30%%">题型</th>'
                 '<th style="width:26%%">得分</th><th style="width:30%%">失分</th></tr>%s</table>' % rows)
    for it in spk_half:
        a = (an.get("items") or {}).get(it["id"], {})
        h.append("<h3>%s　%s（%s，失 %.1f 分）</h3>"
                 % (e(it["id"]), e(SECDESC.get(it["section"], it["section_type"])),
                    e(it["raw"]), it["max"] - it["earned"]))
        h.append('<p><span class="lab">题目要求：</span>%s</p>' % e(it["prompt"] or "（无文字题干）"))
        for r in (it.get("ref") or []):
            h.append('<p><span class="lab">参考答案 %s：</span>%s</p>' % (r["no"], e(r["text"])))
        if it.get("kp") and len(it["kp"]) < 500:
            h.append('<p><span class="lab">参考要点：</span>%s</p>' % e(it["kp"]))
        h.append('<p><span class="lab">我的作答：</span>%s</p>' % e(it["text"] or "（无有效语音）"))
        if a.get("lost"):
            h.append('<p><span class="lab">失分点：</span>%s</p>' % a["lost"])

    h.append("<h3>A-2　听力（Ⅰ 板块）</h3>")
    lis_half = [i for i in half if re.match(r"^Ⅰ", i["section_full"] or "")]
    if lis_half:
        rows = ""
        for i in lis_half:
            L = i.get("listening") or {}
            rows += ("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                     % (e(i["id"]), e(L.get("my_choice") or "—"),
                        e(L.get("standard") or "—"), e(L.get("question") or ""),
                        e(L.get("reason") or "")))
        h.append('<table><tr><th style="width:10%%">题号</th><th style="width:10%%">我的选择</th>'
                 '<th style="width:10%%">正确答案</th><th style="width:40%%">题干</th>'
                 '<th style="width:30%%">错因</th></tr>%s</table>' % rows)
    else:
        h.append("<p>本次数据包（<b>%s</b>）未包含 Ⅰ 听力板块的结构化数据"
                 "（音频无下载入口，且抓取时未落盘题干/选项/原文）。"
                 "因此本报告不列听力题目与答案，也不作推测性分析。</p>" % e(ds.get("task_id") or ds.get("sid")))
        h.append("<p>补齐方式：本地抓取时切到<b>听力</b>标签，逐题抓「查看解析」里的"
                 "【听力原文】【题目】【选项】【答案】，按 manifest 同一结构追加 "
                 "<b>section: Ⅰ-…</b> 条目并带 <b>listening</b> 字段，重跑 "
                 "<code>build_dataset.py</code> + 本脚本即可补齐 A-2，口语无需重跑。</p>")

    # 附录 B 图片
    imgs = [i for i in items if i.get("imgs")]
    if imgs:
        h.append('<h2>附录 B　题干图片</h2>')
        for i in imgs:
            h.append('<p class="note">%s　题干（看图说话）原图。图片本身不含文字答案，'
                     '作答判定依据见正文与附录 A。</p>' % e(i["id"]))
            for p in i["imgs"]:
                if os.path.exists(p):
                    h.append('<p>%s</p>' % img_tag(p, embed, "96%"))

    # 附录 C
    h.append('<h2>附录 C　数据与口径说明</h2>')
    if an.get("meta_rows"):
        rows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (e(k), v) for k, v in an["meta_rows"])
        h.append('<table class="kv">%s</table>' % rows)
    h.append("<p>%s</p>" % (an.get("meta_note") or ""))
    h.append("</body></html>")
    return "".join(h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--analysis", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--embed-images", action="store_true",
                    help="图片转 base64 内嵌（HTML 可单独分发，体积变大）")
    a = ap.parse_args()

    ds = json.load(open(a.dataset, encoding="utf-8"))
    an = json.load(open(a.analysis, encoding="utf-8"))
    doc = build(ds, an, a.embed_images)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    open(a.out, "w", encoding="utf-8").write(doc)
    n = len(ds.get("to_analyze") or [])
    miss = [i for i in (ds.get("to_analyze") or []) if i not in (an.get("items") or {})]
    print("[report] %s（%d KB，应分析 %d 题，缺分析 %d 题）"
          % (a.out, len(doc) // 1024, n, len(miss)))
    if miss:
        print("  ! 以下题没有分析，报告里会是空区块：%s" % "、".join(miss))


if __name__ == "__main__":
    main()
