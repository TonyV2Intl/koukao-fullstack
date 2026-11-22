#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
koukao_fetch.py — 讯飞英语智慧教学平台（jkpt.koukao.cn）云端抓取器

在无头/无桌面服务器上，用 Xvfb + Playwright(headful) 完成登录与抓取，
把「学生个人报告 → 试卷分析」里的口语录音、题干图片/视频、参考答案抓下来，
产出一份标准 manifest.json，交给 build_dataset.py / asr_pipeline.py 分析。

设计要点（都是踩过的坑）：
  1. 必须 headful。headless 会被极验 v4 判定为机器，弹滑块且过不去；
     headful + 抹掉 navigator.webdriver 后，本账号多次实测走「无感验证」直接放行。
  2. 云端出网经过中间人代理，证书链是替换过的，浏览器会报
     ERR_CERT_AUTHORITY_INVALID，必须 ignore_https_errors。
  3. OSS 预签名只有约 6 分钟：点一次「下载」立刻落盘，绝不先收集 URL 再批量下。
  4. 「查看解析」是 Vue 组件，必须真实鼠标事件（move/down/up），且必须先
     scrollIntoView —— bounding_box 给的是视口坐标，元素在屏幕外时点不到。
  5. 图片/视频可能是 PNG 改名 .jpg，下载后按魔数校正扩展名。

用法：
  python koukao_fetch.py --user <账号> --password '<密码>' \
      --outdir ../work --limit 1
  python koukao_fetch.py --user xxx --password xxx --outdir ../work --all
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta

TZ = timezone(timedelta(hours=8))
LOGIN_URL = "https://jkpt.koukao.cn/passport/login"
PORTAL = "**/its/portal/**"
ANALYSIS_ROOT = "https://jkpt.koukao.cn/analysis/#/exam/report"
REPORT_TPL = "https://jkpt.koukao.cn/analysis/#/exam/reportDetailStudent?taskId={tid}&schoolId={sid}&sourcePlanType={spt}"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SECTION_TYPE = {
    "A": "朗读（句子朗读）",
    "B": "单词朗读",
    "C": "情景问答",
    "D": "看图说话",
    "E": "口语交际",
    "F": "话题表达",
}

# 默认只抓口语板块（与分析口径一致）；A/B 为朗读题，平台给分逻辑不同
DEFAULT_SECTIONS = ("C", "D", "E", "F")

IMG_MAGIC = {
    b"\xff\xd8\xff": "jpg",
    b"\x89PNG\r\n\x1a\n": "png",
    b"GIF8": "gif",
    b"RIFF": "webp",   # 需再看 WEBP，这里够用
}


def log(msg):
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def guess_ext(data, fallback="bin"):
    for m, ext in IMG_MAGIC.items():
        if data.startswith(m):
            if ext == "webp" and data[8:12] != b"WEBP":
                continue
            return ext
    if data[4:8] == b"ftyp":
        return "mp4"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    return fallback


# ---------------------------------------------------------------- 环境

def ensure_display():
    """没有可用 DISPLAY 时自动拉起 Xvfb（headed 浏览器必须有 X server）。"""
    disp = os.environ.get("DISPLAY")
    if disp:
        r = subprocess.run(["xdpyinfo"], capture_output=True, env={**os.environ})
        if r.returncode == 0:
            return disp
    for n in range(99, 110):
        d = ":%d" % n
        try:
            subprocess.Popen(
                ["Xvfb", d, "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            raise SystemExit("缺少 Xvfb，请先 apt-get install -y xvfb")
        time.sleep(1.2)
        r = subprocess.run(["xdpyinfo"], capture_output=True,
                           env={**os.environ, "DISPLAY": d})
        if r.returncode == 0:
            os.environ["DISPLAY"] = d
            log("Xvfb 已启动 %s" % d)
            return d
    raise SystemExit("无法启动 Xvfb")


# ---------------------------------------------------------------- 浏览器动作

async def real_click(pg, loc, settle=250):
    """真实鼠标点击：先滚进视口，再取 bbox，再 move/down/up。

    Vue 组件的下拉、展开经常绑定 mousedown/mouseup 或依赖可信事件，
    locator.click() 偶尔无效，这里统一走鼠标序列。
    """
    try:
        await loc.scroll_into_view_if_needed(timeout=8000)
    except Exception:
        pass
    await pg.wait_for_timeout(120)
    bb = await loc.bounding_box()
    if not bb or bb["width"] == 0:
        return False
    x, y = bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2
    await pg.mouse.move(x, y)
    await pg.wait_for_timeout(60)
    await pg.mouse.down()
    await pg.wait_for_timeout(50)
    await pg.mouse.up()
    await pg.wait_for_timeout(settle)
    return True


async def login(pg, user, pwd, retries=2):
    for attempt in range(retries + 1):
        await pg.goto(LOGIN_URL, wait_until="networkidle", timeout=60000)
        await pg.wait_for_timeout(1200)
        await pg.fill("input[type=text]", user)
        await pg.fill("input[type=password]", pwd)
        await pg.wait_for_timeout(400)
        await pg.click(".login-btn")
        try:
            await pg.wait_for_url(PORTAL, timeout=35000)
            log("登录成功（第 %d 次尝试）" % (attempt + 1))
            return True
        except Exception:
            # 极验偶尔要求人工滑块：给出可操作的诊断信息，不盲目重试太多次
            has_slider = await pg.evaluate(
                "()=>document.querySelectorAll('.geetest_slider_button,.geetest_item_wrap').length")
            log("登录未跳转，检测到验证控件 %s 个（第 %d 次）" % (has_slider, attempt + 1))
            await pg.wait_for_timeout(3000)
    return False


async def goto_report(pg, task_id, school_id, spt=1):
    await pg.goto(ANALYSIS_ROOT, wait_until="networkidle", timeout=60000)
    await pg.wait_for_timeout(1200)
    await pg.evaluate("location.hash='#/exam/reportDetailStudent?taskId=%s&schoolId=%s&sourcePlanType=%s'"
                      % (task_id, school_id, spt))
    await pg.wait_for_timeout(4000)
    # 切到「试卷分析」
    tab = pg.locator("div.tab-item").filter(has_text="试卷分析").first
    if await tab.count():
        await real_click(pg, tab, settle=3000)
    return "试卷分析" in (await pg.inner_text("body"))


async def list_plans(pg, page_size=20):
    """让页面自己发 allPlan 请求，读它的响应（比自己 fetch 稳，带全套 s-auth 头）。"""
    holder = {}

    async def on_resp(r):
        if "complan/list/allPlan" in r.url and r.request.method == "POST":
            try:
                holder["d"] = json.loads(await r.text())
            except Exception:
                pass

    pg.on("response", lambda r: asyncio.create_task(on_resp(r)))
    await pg.goto(ANALYSIS_ROOT, wait_until="networkidle", timeout=60000)
    for _ in range(20):
        await pg.wait_for_timeout(500)
        if holder.get("d"):
            break
    d = holder.get("d") or {}
    lst = ((d.get("data") or {}).get("list") or [])
    return lst


async def expand_answers(pg):
    """展开全部「查看解析」。从后往前点，避免展开后 DOM 变高导致后续定位偏移。"""
    total = 0
    els = pg.locator(".check-answer-item")
    n = await els.count()
    for i in range(n - 1, -1, -1):
        el = els.nth(i)
        try:
            txt = (await el.inner_text()).strip()
        except Exception:
            continue
        if "隐藏解析" in txt:      # 已展开
            continue
        if await real_click(pg, el, settle=350):
            total += 1
    log("展开解析 %d/%d 处" % (total, n))
    return total


# ---------------------------------------------------------------- 抓取

SCRAPE_JS = r"""
() => {
  const clean = s => (s || '').replace(/\u00a0/g, ' ').replace(/\r/g, '')
                          .replace(/[ \t]+/g, ' ').trim();
  const secs = [...document.querySelectorAll('.section-item')];
  const out = [];
  for (const sec of secs) {
    const titleEl = sec.querySelector('.section-title .rich-text-content');
    const title = titleEl ? clean(titleEl.innerText) : '';
    if (!title) continue;
    const scoreEl = sec.querySelector('.score-text');
    const scoreRaw = scoreEl ? clean(scoreEl.innerText) : '';

    // 以一题一个「我的录音/下载」为锚：同一 item-container 里可能塞多道小题
    const dls = [...sec.querySelectorAll('.download-text')];
    const arr = [];
    dls.forEach((dl, idx) => {
      // 从按钮往上爬，取「最外层但仍只含这一个下载按钮」的祖先 —— 正好是一道小题的完整块
      let node = dl, block = dl.parentElement;
      while (node && node !== sec) {
        if (node.querySelectorAll('.download-text').length === 1 &&
            (node.innerText || '').length > 20) block = node;
        node = node.parentElement;
      }
      const media = [...block.querySelectorAll('video,img')].map(e => ({
        tag: e.tagName.toLowerCase(),
        src: e.currentSrc || e.src || e.getAttribute('src') || '',
        poster: e.poster || ''
      })).filter(m => m.src);
      arr.push({
        seq: idx + 1,
        text: clean(block.innerText),
        html_len: block.innerHTML.length,
        media: media,
        has_download: true
      });
    });
    // 没有下载按钮的 section（如听力）退化为按 itemindex 抓，便于旁证
    if (!arr.length) {
      const its = [...sec.querySelectorAll('[itemindex]')];
      its.forEach((it, idx) => arr.push({
        seq: idx + 1, text: clean(it.innerText), html_len: it.innerHTML.length,
        media: [], has_download: false
      }));
    }
    out.push({title: title, score: scoreRaw, items: arr});
  }
  return out;
}
"""


def parse_score(raw, text):
    """从 '0.8/1.0分' 或 '0.8/1.0' 里取分数。"""
    for src in (raw, text):
        m = re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", src or "")
        if m:
            return float(m.group(1)), float(m.group(2))
    return None, None


def parse_reference(text):
    """从题目文本里切出【…参考答案】到「隐藏解析」之间的内容。"""
    if not text:
        return None
    m = re.search(r"(【[^】]*参考答案】[\s\S]*?)(?:隐藏解析|$)", text)
    if not m:
        return None
    raw = m.group(1).strip()
    answers = []
    for mm in re.finditer(r"答案\s*(\d+)\s*[：:]\s*([\s\S]*?)(?=答案\s*\d+\s*[：:]|$)", raw):
        answers.append({"no": int(mm.group(1)), "text": mm.group(2).strip()})
    # F 段可能是【话题】【关键信息参考】
    topic = None
    kp = None
    tm = re.search(r"【话题】([\s\S]*?)(?=【|$)", raw)
    if tm:
        topic = tm.group(1).strip()
    km = re.search(r"【关键信息参考】([\s\S]*?)(?=【|$)", raw)
    if km:
        kp = km.group(1).strip()
    return {"answers": answers, "topic": topic, "key_points": kp,
            "source": "平台「查看解析」面板", "raw": raw}


def strip_prompt(text, seq):
    """从题目块文本里取题干：去掉题号、播放时间、我的录音、答案面板。"""
    if not text:
        return ""
    t = text
    t = t.split("我的录音")[0]
    t = re.split(r"【[^】]*参考答案】", t)[0]
    t = re.sub(r"^\s*%d\s*[.、]\s*" % seq, "", t)
    t = re.sub(r"\b\d{2}:\d{2}\b", " ", t)
    t = re.sub(r"^(听力原文|双击展示单词详情|失分词)\s*", "", t)
    t = re.sub(r"\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*分?", " ", t)   # 平台分数
    t = re.sub(r"Play\s*Video", " ", t, flags=re.I)
    t = re.sub(r"\b\d{2}:\d{2}\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:1200]


def _ptype(prompt, media):
    """prompt_type 取值与既有 11 套数据保持一致：text / text+image / text+video / video / none。"""
    has_video = any(m["tag"] == "video" for m in media)
    has_img = any(m["tag"] == "img" for m in media)
    if prompt:
        if has_img:
            return "text+image"
        if has_video:
            return "text+video"
        return "text"
    if has_video:
        return "video"      # 题干在视频里，交由 --prompt-videos 转写补齐
    if has_img:
        return "image"
    return "none"


def sec_code(title):
    m = re.search(r"Section\s+([A-F])", title or "")
    return m.group(1) if m else "?"


async def download_audio(pg, btn, dest, oss_holder):
    """点一次下载 → 立刻落盘；同时记录该次 302 后的 OSS path（去 query）。"""
    oss_holder.clear()
    for attempt in range(2):
        try:
            await btn.scroll_into_view_if_needed(timeout=8000)
            await pg.wait_for_timeout(150)
            bb = await btn.bounding_box()
            if not bb:
                return None
            async with pg.expect_download(timeout=20000) as di:
                await pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                await pg.wait_for_timeout(50)
                await pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
            dl = await di.value
            await dl.save_as(dest)
            return os.path.getsize(dest)
        except Exception as e:
            if attempt == 1:
                log("  下载失败: %s" % str(e)[:80])
                return None
            await pg.wait_for_timeout(800)
    return None


async def fetch_media(pg, url, dest_base):
    """题干图片/视频：带 auth_key 的 CDN 直链，直接 GET；按魔数校正扩展名。"""
    try:
        r = await pg.request.get(url, timeout=60000)
        if r.status != 200:
            return None
        data = await r.body()
        if not data:
            return None
        ext = guess_ext(data, os.path.splitext(dest_base)[1].lstrip(".") or "bin")
        dest = dest_base + "." + ext
        with open(dest, "wb") as f:
            f.write(data)
        return {"file": os.path.basename(dest), "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "declared_ext": os.path.splitext(dest_base)[1].lstrip("."),
                "actual_ext": ext}
    except Exception as e:
        log("  媒体下载失败: %s" % str(e)[:80])
        return None


# ---------------------------------------------------------------- 单场

async def fetch_one(pg, plan, outdir, sections=DEFAULT_SECTIONS, want_media=True, student_hint=""):
    tid = plan["taskId"]
    sid = plan.get("schoolId") or ""
    spt = plan.get("sourcePlanType") or 1
    name = plan.get("taskName") or tid
    log("== %s | %s" % (name, tid))

    pkg = os.path.join(outdir, "package")
    os.makedirs(pkg, exist_ok=True)
    errors = []

    ok = await goto_report(pg, tid, sid, spt)
    if not ok:
        log("  未进入试卷分析页")
        return None

    # 页面自报的学生名（兜底用登录后抓到的 hint）
    student = student_hint or await pg.evaluate(r"""()=>{
      const sels=['.user-name','.student-name','.header-user-name','.user-info .name'];
      for(const s of sels){const e=document.querySelector(s); if(e&&e.innerText.trim()) return e.innerText.trim();}
      const m=(document.body.innerText||'').match(/Hi[，,]\s*([^\s!！]+)\s*同学/);
      return m? m[1] : '';
    }""")

    await expand_answers(pg)
    raw = await pg.evaluate(SCRAPE_JS)

    sections_meta, items, skipped = [], [], []
    oss_holder = []

    async def on_req(r):
        if "jkptossexam" in r.url or "jkptossres" in r.url:
            oss_holder.append(r.url)

    pg.on("request", lambda r: asyncio.create_task(on_req(r)) if ("jkptoss" in r.url) else None)

    for sec in raw:
        title = sec["title"]
        code = sec_code(title)
        earned, mx = parse_score(sec["score"], "")
        sections_meta.append({
            "name": title,
            "type": SECTION_TYPE.get(code, ""),
            "score": sec["score"],
            "earned": earned,
            "max": mx,
        })
        if code not in sections and code != "?":
            skipped.append(title)
            continue

        # 重新定位该 section 的下载按钮（展开解析后 DOM 变了，必须重新取）
        sec_loc = pg.locator(".section-item").filter(has_text=title).first
        dls = sec_loc.locator(".download-text")
        n_dl = await dls.count()

        for i, it in enumerate(sec["items"]):
            seq = i + 1
            item_id = "%s-%d" % (code, seq)
            text = it["text"]
            earned_i, max_i = parse_score("", text)
            if max_i is None:
                max_i = mx
                if len(sec["items"]) == 1:
                    earned_i = earned
            ref = parse_reference(text)
            prompt = strip_prompt(text, seq)

            rec = {
                "id": item_id,
                "section": title,
                "section_type": SECTION_TYPE.get(code, ""),
                "index": seq,
                "prompt": prompt,
                "prompt_type": _ptype(prompt, it["media"]),
                "score": {"earned": earned_i, "max": max_i,
                          "raw": ("%s/%s" % (earned_i, max_i)) if max_i else None},
                "audio": {"file": None, "bytes": None, "format": "mp3", "mime": "audio/mpeg",
                          "oss_path": None},
                "asr": {"status": "pending", "transcript": None, "asr_risk": None},
                "reference_answer": ref,
            }

            # --- 录音
            if it["has_download"] and i < n_dl:
                fn = "%s_第%d题.mp3" % (title, seq)
                dest = os.path.join(pkg, fn)
                oss_holder.clear()
                nbytes = await download_audio(pg, dls.nth(i), dest, oss_holder)
                if nbytes:
                    path = ""
                    for u in oss_holder:
                        m = re.search(r"^(https?://[^?]+)", u)
                        if m:
                            path = re.sub(r"^https?://[^/]+", "", m.group(1))
                            break
                    rec["audio"] = {"file": fn, "bytes": nbytes, "format": "mp3",
                                    "mime": "audio/mpeg", "oss_path": path or None,
                                    "oss_query_stripped": True}
                    log("  %s 录音 %d B" % (item_id, nbytes))
                else:
                    errors.append("%s audio" % item_id)

            # --- 题干图片/视频
            if want_media and it["media"]:
                files = []
                for k, m in enumerate(it["media"]):
                    base = os.path.join(pkg, "%s_%d" % (item_id, k + 1))
                    got = await fetch_media(pg, m["src"], base)
                    if got:
                        cdn = re.sub(r"^https?://[^/]+", "", m["src"]).split("?")[0]
                        got.update({"role": "question_stimulus", "cdn_path": cdn,
                                    "cdn_query_stripped": True, "tag": m["tag"]})
                        files.append(got)
                        log("  %s 媒体 %s %d B" % (item_id, got["file"], got["bytes"]))
                if files:
                    mtype = "image" if files[0]["tag"] == "img" else "video"
                    rec["prompt_media"] = {
                        "type": mtype if len(files) == 1 else "mixed",
                        "role": "question_stimulus",
                        "file": files[0]["file"],
                        "files": files,
                        "note": "题干素材；判内容切题前需先做图像/视频理解",
                    }
            items.append(rec)

    return {
        "task_id": tid,
        "report": name,
        "student": student,
        "school_id": sid,
        "sections": sections_meta,
        "items": items,
        "skipped": skipped,
        "errors": errors,
        "exam_date": (plan.get("createTime") or "")[:10],
        "full_score": plan.get("fullScore"),
        "student_score": plan.get("score"),
    }


def write_manifest(res, outdir):
    pkg = os.path.join(outdir, "package")
    os.makedirs(pkg, exist_ok=True)
    now = datetime.now(TZ).isoformat(timespec="seconds")
    total_bytes = sum((it["audio"].get("bytes") or 0) for it in res["items"])
    media_items = [f for it in res["items"] for f in (it.get("prompt_media") or {}).get("files", [])]
    m = {
        "schema_version": "1.0",
        "generated_at": now,
        "task_id": res["task_id"],
        "source": {
            "platform": "jkpt.koukao.cn（讯飞英语智慧教学平台）",
            "report": res["report"],
            "exam_date": res["exam_date"],
            "student": res["student"] or "",
            "tab": "试卷分析",
            "url_sanitized": "https://jkpt.koukao.cn/analysis/#/exam/reportDetailStudent",
        },
        "collection": {
            "method": "云端 Playwright(headful)：每点一次「下载」即刻落盘，并立即读取该次请求的 OSS path",
            "url_policy": "OSS 预签名约 6 分钟；未缓存/未批量复用 URL，manifest 只保留 path（已去 query）",
            "audio_format": "mp3（MPEG-1 Layer III，实测 16 kHz / 单声道 / 32 kbps）",
            "total_items": len(res["items"]),
            "total_bytes": total_bytes,
            "missing_audio": [it["id"] for it in res["items"] if not it["audio"].get("file")],
            "skipped_sections": res["skipped"],
            "video_items": len([f for f in media_items if f.get("tag") == "video"]),
            "image_items": len([f for f in media_items if f.get("tag") == "img"]),
            "media_policy": "题干图片/视频为 airescdn 签名直链（auth_key，约 4 小时）；manifest 只保留 path",
            "reference_answers": len([it for it in res["items"] if it.get("reference_answer")]),
            "reference_policy": "抓自页面「查看解析」面板，逐条保留多套答案（答案1/2/3），原文不裁剪",
            "errors": res["errors"],
            "student_score": res["student_score"],
            "full_score": res["full_score"],
        },
        "sections": res["sections"],
        "items": res["items"],
    }
    p = os.path.join(pkg, "manifest.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    return p


# ---------------------------------------------------------------- main

async def run(a):
    from playwright.async_api import async_playwright

    ensure_display()
    outroot = os.path.abspath(a.outdir)
    os.makedirs(outroot, exist_ok=True)
    sections = tuple(x.strip().upper() for x in a.sections.split(",") if x.strip())

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=[
            "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--ignore-certificate-errors",
            "--window-size=1600,1000",
        ])
        ctx = await browser.new_context(
            viewport={"width": 1600, "height": 1000},
            user_agent=UA, locale="zh-CN", timezone_id="Asia/Shanghai",
            ignore_https_errors=True, accept_downloads=True,
        )
        await ctx.add_init_script("""
            Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
            window.chrome={runtime:{}};
            Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3]});
            Object.defineProperty(navigator,'languages',{get:()=>['zh-CN','zh','en']});
        """)
        pg = await ctx.new_page()

        student = ""
        if not await login(pg, a.user, a.password):
            await pg.screenshot(path=os.path.join(outroot, "login_failed.png"))
            log("登录失败，已保存 login_failed.png（若是滑块，用 x11vnc 接管 :99 手动滑）")
            await browser.close()
            return 2

        student = await pg.evaluate(r"""()=>{
          const m=(document.body.innerText||'').match(/Hi[，,]\s*([^\s!！]+)\s*同学/);
          if(m) return m[1];
          const e=document.querySelector('.user-name,.user-info .name,.header-user-name');
          return e? e.innerText.trim() : '';
        }""")
        log("学生：%s" % (student or "（页面未取到，可用 --student 指定）"))
        plans = await list_plans(pg)
        log("账号下共 %d 场考试" % len(plans))
        if not plans:
            await browser.close()
            return 3

        if not a.all:
            plans = plans[:a.limit]

        done = []
        for pl in plans:
            try:
                res = await fetch_one(pg, pl, outroot, sections, not a.no_media, student)
                if not res:
                    continue
                mp = write_manifest(res, outroot)
                log("  manifest → %s（%d 题）" % (mp, len(res["items"])))
                done.append(mp)
            except Exception as e:
                log("  单场异常: %s" % str(e)[:120])
                continue
            await pg.wait_for_timeout(1500)

        if a.state_out:
            await ctx.storage_state(path=a.state_out)
            log("登录态已存 %s（约 8 小时内可复用，免重登）" % a.state_out)

        await browser.close()

    print(json.dumps({"ok": True, "manifests": done}, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("KK_USER", ""), help="账号；缺省读环境变量 KK_USER")
    ap.add_argument("--password", default=os.environ.get("KK_PWD", ""), help="密码；缺省读环境变量 KK_PWD")
    ap.add_argument("--outdir", default="../work")
    ap.add_argument("--limit", type=int, default=1, help="抓最近 N 场（默认 1）")
    ap.add_argument("--all", action="store_true", help="抓全部场次")
    ap.add_argument("--sections", default="C,D,E,F", help="要抓的口语板块，如 C,D,E,F")
    ap.add_argument("--no-media", action="store_true", help="不下载题干图片/视频")
    ap.add_argument("--student", default="", help="学生姓名（页面取不到时手动指定）")
    ap.add_argument("--state-out", default=None, help="保存 storageState 以便复用登录态")
    a = ap.parse_args()
    if not (a.user and a.password):
        ap.error("需要 --user/--password，或先 export KK_USER / KK_PWD")
    sys.exit(asyncio.run(run(a)))


if __name__ == "__main__":
    main()
