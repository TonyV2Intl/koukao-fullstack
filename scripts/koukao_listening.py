#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""听力段（Ⅰ-Section A/B）抓取：题干、选项、正确答案、学生作答、听力原文、音频。

数据来源（全部是页面自己发的接口，不是猜的）：
  getTaskPaper                → 板块与题量（I-A 10 题 / I-B 10 题）
  item/findByIds              → 题干、选项、answer 索引、groups[].content.innerText（听力原文）、
                                groups[].audio（整段材料）、questions[].questionAudio（题干录音）
  getStudentScore.questionScore.questions → questionChoice（学生选了什么）+ questionScore

音频 URL = item.baseUrl + fileName + item.baseSign（auth_key 约 4 小时）
注意 airescdn 走中间人代理，requests 必须 verify=False。

用法：
  python koukao_listening.py --user U --password P --outdir ../work --limit 3
  python koukao_listening.py --state state.json --all
"""
import argparse, asyncio, json, os, re, sys, time
import urllib3

sys.path.insert(0, os.path.dirname(__file__))
import koukao_fetch as K

urllib3.disable_warnings()

LETTER = "ABCDEFGH"
OUT_NAME = "listening.json"


# ---------------------------------------------------------------- 解析

def answer_letter(item_q):
    """item.answer.value 是选项下标（'3'），也可能是 'D'。"""
    v = (item_q.get("answer") or {}).get("value")
    if v is None or v == "":
        return None
    s = str(v).strip()
    if s.isdigit():
        i = int(s)
        return LETTER[i] if i < len(LETTER) else s
    if re.fullmatch(r"[A-Ha-h]", s):
        return s.upper()
    return s


def split_sections(items, sections):
    """按 paperStruct 的题数边界，把 items 切成 section 组。

    I-B 是「一段材料 3~4 题」的形态，item 数 ≠ 题数，所以必须按题数累加切。
    """
    out, idx = [], 0
    for sec in sections:
        need = len(sec.get("questions") or [])
        got, bucket = 0, []
        while idx < len(items) and got < need:
            it = items[idx]
            g = ((it.get("content") or {}).get("groups") or [{}])[0]
            nq = len(g.get("questions") or [])
            bucket.append(it)
            got += nq
            idx += 1
        out.append((sec, bucket))
    if idx < len(items):
        out.append(({"displayTitle": "?", "questions": []}, items[idx:]))
    return out


def build_section(sec, bucket, stu_map):
    """把一组 item 展开成逐小题记录（一段材料多题时共享原文与音频）。"""
    title = sec.get("displayTitle") or ""
    items_out = []

    for ii, it in enumerate(bucket):
        content = it.get("content") or {}
        for gi, g in enumerate(content.get("groups") or []):
            transcript = ((g.get("content") or {}).get("innerText") or "").strip()
            material = g.get("audio") or {}
            for q in g.get("questions") or []:
                items_out.append({
                    "group_key": "%s#%d#%d" % (title, ii, gi),
                    "prompt": ((q.get("questionText") or {}).get("value") or "").strip(),
                    "choices": [c.get("value") for c in (q.get("choice") or [])],
                    "answer": answer_letter(q),
                    "analysis": ((q.get("questionAnalysis") or {}).get("value") or "").strip(),
                    "transcript": transcript,
                    "material_audio": {
                        "name": material.get("value") or "",
                        "duration": _f(material.get("duration")),
                        "url": (it.get("baseUrl") or "") + (material.get("value") or "") + (it.get("baseSign") or ""),
                    },
                    "question_audio": {
                        "name": (q.get("questionAudio") or {}).get("value") or "",
                        "duration": _f((q.get("questionAudio") or {}).get("duration")),
                        "url": (it.get("baseUrl") or "") + ((q.get("questionAudio") or {}).get("value") or "") + (it.get("baseSign") or ""),
                    },
                    "topic": _topic(q),
                })

    # 回填 questionId / 学生作答
    paper_qs = sec.get("questions") or []
    for i, rec in enumerate(items_out):
        if i < len(paper_qs):
            qid = paper_qs[i].get("questionId")
            rec["questionId"] = qid
            rec["questionName"] = paper_qs[i].get("questionName")
            rec["full_score"] = paper_qs[i].get("questionFullScore")
            st = stu_map.get(qid) or {}
            rec["my_choice"] = st.get("questionChoice")
            rec["score"] = st.get("questionScore")
            rec["correct"] = (rec["my_choice"] == rec["answer"]) if rec["my_choice"] and rec["answer"] else None
        else:
            rec["questionId"] = None
        rec["id"] = "%s-%d" % (sec_code(title), i + 1)
    return {"name": title, "items": items_out}


def _f(v):
    try:
        return round(float(v), 2)
    except Exception:
        return None


def _topic(q):
    t = (q.get("questionAnalysis") or {}).get("value") or ""
    m = re.search(r"【话题】([^\n<]+)", t)
    return m.group(1).strip() if m else ""


def sec_code(title):
    m = re.match(r"\s*[ⅠⅡI]+-Section\s*([A-Z])", title)
    if not m:
        m = re.search(r"Section\s*([A-Z])", title)
    return ("I-" if "Ⅰ" in title or re.match(r"\s*I-", title) else "II-") + (m.group(1) if m else "?")


# ---------------------------------------------------------------- 下载

def download(url, dest, tries=2):
    if not url or "?" not in url:
        return None
    import requests
    for k in range(tries):
        try:
            r = requests.get(url, timeout=40, verify=False)
            if r.status_code == 200 and len(r.content) > 2000:
                with open(dest, "wb") as f:
                    f.write(r.content)
                return len(r.content)
        except Exception:
            time.sleep(1 + k)
    return None


# ---------------------------------------------------------------- 单场

async def fetch_task(pg, ctx, plan, outdir, want_q_audio=True):
    tid = plan["taskId"]
    name = plan.get("taskName") or tid
    K.log("== 听力 %s | %s" % (name, tid))

    cap = {"items": None, "stu": None, "hdr": {}}

    async def on_req(r):
        if not cap["hdr"] and "api.koukao.cn" in r.url:
            hh = {k: v for k, v in (r.headers or {}).items() if k.lower().startswith("s-auth")}
            if hh:
                cap["hdr"].update(hh)

    pg.on("request", lambda r: asyncio.create_task(on_req(r)))

    async def on_resp(r):
        u = r.url
        if "item/findByIds" in u and cap["items"] is None:
            try:
                cap["items"] = json.loads(await r.text())
            except Exception:
                pass
        elif "getStudentScore" in u and cap["stu"] is None:
            try:
                cap["stu"] = json.loads(await r.text())
            except Exception:
                pass

    pg.on("response", lambda r: asyncio.create_task(on_resp(r)))

    await K.goto_report(pg, tid, plan.get("schoolId"), plan.get("sourcePlanType") or 1)
    for _ in range(40):
        if cap["items"]:
            break
        await pg.wait_for_timeout(500)

    if not cap["items"]:
        K.log("  没拿到 item/findByIds（页面未渲染题目）")
        return None

    items = cap["items"].get("data") or []

    # 结构仍以 getTaskPaper 为准（复用页面自己的 s-auth 头）
    paper = None
    if cap["hdr"]:
        r = await ctx.request.post(
            "https://api.koukao.cn/jk/tas/jktas/mk/common/getTaskPaper",
            data=json.dumps({"taskId": tid}),
            headers={**cap["hdr"], "Content-Type": "application/json"})
        paper = await r.json()

    if not paper:
        K.log("  getTaskPaper 失败")
        return None

    secs = (((paper.get("data") or {}).get("paperStruct") or {}).get("sections") or [])

    K.log("  item=%d  stu响应=%s" % (len(items), bool(cap["stu"])))
    stu_map = {}
    for sec0 in ((((cap["stu"] or {}).get("data") or {}).get("scoreDetail") or {}).get("sections") or []):
        for q in sec0.get("questions") or []:
            stu_map[q.get("questionId")] = q

    K.log("  学生作答命中 %d 题" % len(stu_map))
    # 只要听力段
    dict_sec = {s.get("displayTitle"): s for s in secs}
    grouped = split_sections(items, secs)

    out = {"taskId": tid, "taskName": name,
           "schoolId": plan.get("schoolId"), "sourcePlanType": plan.get("sourcePlanType"),
           "capturedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
           "sections": []}

    adir = os.path.join(outdir, "audio")
    os.makedirs(adir, exist_ok=True)

    for sec, bucket in grouped:
        title = sec.get("displayTitle") or ""
        if not re.match(r"\s*I-Section", title):
            continue
        s = build_section(dict_sec.get(title, sec), bucket, stu_map)
        mat_done = {}
        for rec in s["items"]:
            rid = rec["id"]
            gk = rec.pop("group_key", None)
            if rec["material_audio"]["url"]:
                if gk in mat_done:                      # 同一段材料只下一次
                    rec["material_audio"]["file"] = mat_done[gk]
                    rec["material_audio"]["bytes"] = os.path.getsize(
                        os.path.join(adir, mat_done[gk])) if mat_done[gk] else None
                    rec["material_audio"]["shared"] = True
                else:
                    fn = "%s_material.mp3" % rid
                    nb = download(rec["material_audio"]["url"], os.path.join(adir, fn))
                    rec["material_audio"]["file"] = fn if nb else None
                    rec["material_audio"]["bytes"] = nb
                    mat_done[gk] = fn if nb else None
            if want_q_audio and rec["question_audio"]["url"]:
                fn = "%s_question.mp3" % rid
                nb = download(rec["question_audio"]["url"], os.path.join(adir, fn))
                rec["question_audio"]["file"] = fn if nb else None
                rec["question_audio"]["bytes"] = nb
        out["sections"].append(s)
        K.log("  %s：%d 题（音频已落盘）" % (title, len(s["items"])))

    d = os.path.join(outdir, "%s" % tid)
    os.makedirs(d, exist_ok=True)
    # 音频挪到本场目录
    if os.path.isdir(adir):
        tgt = os.path.join(d, "audio")
        os.makedirs(tgt, exist_ok=True)
        for f in os.listdir(adir):
            os.replace(os.path.join(adir, f), os.path.join(tgt, f))
        os.rmdir(adir)
    for s in out["sections"]:
        for rec in s["items"]:
            for k in ("material_audio", "question_audio"):
                rec[k].pop("url", None)   # 签名会过期，不留死链
    with open(os.path.join(d, OUT_NAME), "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    K.log("  → %s" % os.path.join(d, OUT_NAME))
    return out


# ---------------------------------------------------------------- main

async def run(a):
    from playwright.async_api import async_playwright
    K.ensure_display()
    os.makedirs(a.outdir, exist_ok=True)

    async with async_playwright() as p:
        b = await p.chromium.launch(headless=False, args=[
            "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--ignore-certificate-errors", "--window-size=1600,1000"])
        kw = dict(viewport={"width": 1600, "height": 1000}, user_agent=K.UA,
                  locale="zh-CN", timezone_id="Asia/Shanghai", ignore_https_errors=True)
        ctx = await (b.new_context(storage_state=a.state, **kw) if a.state else b.new_context(**kw))
        await ctx.add_init_script("""
            Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
            window.chrome={runtime:{}};
            Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3]});
        """)
        pg = await ctx.new_page()

        if not a.state:
            if not await K.login(pg, a.user, a.password):
                await pg.screenshot(path=os.path.join(a.outdir, "login_failed.png"))
                return 2
            if a.state_out:
                await ctx.storage_state(path=a.state_out)

        plans = await K.list_plans(pg)
        K.log("账号下 %d 场考试" % len(plans))
        if a.task:
            plans = [x for x in plans if x["taskId"].startswith(a.task)] or plans
        if not a.all:
            plans = plans[:a.limit]

        for pl in plans:
            try:
                await fetch_task(pg, ctx, pl, a.outdir, not a.no_question_audio)
            except Exception as e:
                K.log("  单场异常 %s" % str(e)[:150])
            await pg.wait_for_timeout(1200)

        await b.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("KK_USER", ""), help="账号；缺省读环境变量 KK_USER")
    ap.add_argument("--password", default=os.environ.get("KK_PWD", ""), help="密码；缺省读环境变量 KK_PWD")
    ap.add_argument("--state", default="", help="storageState 文件，免登录")
    ap.add_argument("--state-out", default="")
    ap.add_argument("--outdir", default="../work")
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--task", default="", help="只抓 taskId 前缀匹配的场次")
    ap.add_argument("--no-question-audio", action="store_true", help="不下载题干单句录音")
    a = ap.parse_args()
    if not a.state and not (a.user and a.password):
        ap.error("需要 --state 或 --user/--password")
    sys.exit(asyncio.run(run(a)))


if __name__ == "__main__":
    main()
