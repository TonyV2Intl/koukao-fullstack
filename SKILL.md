---
name: koukao-fullstack
display_name: 英语听说测试分析
display_name_en: English Listening & Speaking Test Analysis
description: 讯飞英语智慧教学平台（jkpt.koukao.cn）英语听说测试的云端全链路分析：给定账号密码，自动登录抓取学生个人报告（口语录音、听力题干/选项/作答/原文/音频、题干图片/视频、参考答案），用 faster-whisper 转写并定位吞音疑似点，逐题做五维分析，产出 HTML/DOCX 报告。适用于「分析某次/历次听说考试成绩」「生成口语分析报告」「定位失分原因」「多套趋势对比」。触发词：听说分析、口语分析、听力分析、试卷分析、koukao、讯飞、jkpt、录音转写、看图说话、情景问答。
description_zh: 抓取讯飞英语智慧教学平台的听说测试个人报告，转写口语录音并逐题做五维分析，同时汇总听力作答与错因，产出可直接交付的 Word 分析报告。
description_en: Fetches a student's listening and speaking test reports from the iFLYTEK smart teaching platform (jkpt.koukao.cn), transcribes speaking recordings with faster-whisper, scores each speaking item on five dimensions, aggregates listening answers and error types, and produces DOCX analysis reports.
examples_zh: ["分析一下我最近一次听说测试", "把 11 套口语成绩做个趋势对比", "整理一份听力专项分析报告"]
examples_en: ["Analyze my most recent listening and speaking test", "Compare my speaking scores across the last 11 tests", "Build a listening-focused analysis report"]
version: 1.2.0
author: TonyV2Intl
agent_created: true
---

# koukao-fullstack · 听说测试云端全链路

**输入账号密码，输出一份带证据链的分析报告。** 抓取、转写、判定、排版都在云端完成，
不依赖本地电脑，不需要人工点验证码（详见 §2）。

```
登录 → 拉考试列表 → 逐场抓取（录音/图片/视频/答案） → ASR 转写 → 疑似点定位
     → 逐题五维分析 → 错题卡内联 → HTML → DOCX →（可选）多套汇总
```

平台结构与接口细节见 `references/platform-notes.md`；判定口径见 `references/analysis-rules.md`；
分析 JSON 结构见 `references/report-spec.md`。

---

## 1. 环境准备（第一次必跑）

```bash
bash scripts/setup_env.sh
```

它做四件事：装 `xvfb`/`ffmpeg`、建 venv 装 `playwright`+`faster-whisper`、
装 Chromium、下 `large-v3-turbo` 模型。

**装 faster-whisper 时必须带证书变量**（云端出口是中间人代理，certifi 不认代理根证书）：

```bash
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export REQUESTS_CA_BUNDLE=$SSL_CERT_FILE
export PIP_CERT=$SSL_CERT_FILE
pip install faster-whisper
```

不设这三个变量，`pip` 会直接报 `SSLCertVerificationError`，看起来像网络不通，其实是证书。

自检：

```bash
python scripts/preflight.py --model ~/.cache/koukao/models/large-v3-turbo
```

## 2. 抓取（云端，headed）

```bash
export KK_USER='你的账号'
export KK_PWD='你的密码'          # 只放环境变量，不要写进脚本或命令历史

python scripts/koukao_fetch.py --outdir work/2026-11-16 --limit 1
```

> 账号密码可以用 `--user`/`--password` 显式传，但更推荐环境变量：命令行参数会留在
> `history` 和 `ps` 里。技能本身不保存、不上传任何凭据，登录态只在内存与可选的
> `state.json` 中。

- `--limit N` 抓最近 N 场；`--all` 抓全部；`--sections C,D,E,F` 选板块。
- 产物：`work/<场次>/package/`（录音 mp3、题干 jpg/mp4、`manifest.json`）。
- 默认自动拉起 `Xvfb`，不需要桌面环境。

### 为什么必须是有头模式

平台的验证码是**极验 v4**。无头 Chromium 会被判定为机器，弹滑块，脚本过不去——
这正是早期失败的根因。改用 `Xvfb + headful + 抹掉 navigator.webdriver + 真实 UA`
之后，实测连续多次走「无感验证」直接放行，不需要人工介入。

所以：**不要试图把 `headless=False` 改成 `True` 来省资源**，那会让整条链路卡在登录。

如果某天真的弹了滑块（风控升级、异地登录），`koukao_fetch.py` 会保存
`login_failed.png` 并以退出码 2 结束。此时可以在同一台机器上开 VNC 接管
（`Xvfb :99` + `x11vnc -display :99` + noVNC），人工滑一次；
但注意云端沙箱通常没有公网入口，VNC 只能在有端口映射的环境里用。
更省事的办法是**注入 `storageState`**：本地登录后导出 cookie，云端
`new_context(storage_state="state.json")` 直接复用（`--state-out` 可反向导出）。

## 2.5 听力段（Ⅰ-Section A/B）

**听力是有数据的**，只是没有「下载」按钮——早期因此误判为"平台未公开"，已推翻。
真正入口是接口：

```bash
python scripts/koukao_listening.py --outdir work/listening --all
```

产物（每场一个目录）：

```
work/listening/<taskId>/
  listening.json          # 20 题：题干/选项/正解/学生所选/对错/分值/原文/话题
  audio/
    I-A-1_material.mp3    # 短对话材料
    I-A-1_question.mp3    # 题干单句录音
    I-B-1_material.mp3    # 长材料，I-B-1~3 共用（shared: true）
```

字段对应关系（写报告/并入 dataset 时用）：

| listening.json | manifest `listening` 字段 |
|---|---|
| `prompt` | `question` |
| `choices[]` | `options`（A/B/C/D 映射） |
| `answer` | `standard` |
| `my_choice` | `my_choice` |
| `correct` | `correct` |
| `transcript` | 原文，写错因时引用 |
| `score` / `full_score` | 逐题得分 |

三个必须知道的点：

1. **音频域名要 `verify=False`**。`airescdn.koukao.cn` 的证书链云端不认，
   不开会直接 `CERTIFICATE_VERIFY_FAILED`（OSS 那个域名反而正常，别套用）。
2. **学生所选在 `getStudentScore`**，路径是 `data.scoreDetail.sections[].questions[].questionChoice`。
   页面 DOM 里没有"我的答案"。
3. **I-B 是一段材料 3–4 题**，按 `(section, item序号)` 去重，别按题下三遍。

听力不参与 ASR 流程（原文平台已给，不需要转写）；它走「作答比对 + 错因归类」，
与口语的五维分析是两条线。

## 3. ASR 转写 + 疑似点

```bash
python scripts/asr_pipeline.py \
    --manifest work/2026-11-16/package/manifest.json \
    --outdir work/2026-11-16/asr \
    --prompt-videos \
    --model ~/.cache/koukao/models/large-v3-turbo
```

- `--prompt-videos` 会额外转写 E 段题干视频，把「无文字的题干」补出来。
- 每题输出：`transcript`、词级时间戳、`stats`（语速/起声/停顿）、`asr_suspects`。
- 疑似点规则 R1–R4 见 `references/analysis-rules.md`。

### 避坑 ①：Whisper 会吞音，不能把断句当停顿

large-v3 在长停顿、气声、重复起头处会**直接跳过**，转写看起来「很干净」，
但学生其实卡了 2 秒。所以：

- 语法维度**只出「疑似清单 + 复听时间点」**，不下「语法错误」的定论；
- 用 `asr_pipeline.py` 的长停顿检测（R1 单音节 >0.6 s、R2 词间 gap >0.8 s）兜底，
  这些点会在 `review_packet.md` 里逐条列出，供人工复听；
- 中文幻觉（输出汉字）会自动关 VAD 重解一次，`params.escalation="no_vad_retry"`。

## 4. 汇总客观数据 + 生成材料包

```bash
python scripts/build_dataset.py \
    --manifest work/2026-11-16/package/manifest.json \
    --asr-out work/2026-11-16/asr \
    --out work/2026-11-16/dataset.json
```

产出 `dataset.json` 与 **`review_packet.md`**。后者是逐题材料包：
题干、参考答案、转写、疑似点、指标（语速/起声/词数）、图片路径。

**分析只读 `review_packet.md` 这一份**，不要再去翻 segment 级 JSON——
那些断句噪声会让人把 ASR 的切分误当成学生的停顿。

### 避坑 ③：判「内容切题」必须看参考答案和题干素材

平台的题目分三类，判分依据完全不同：

| 题型 | 依据 | 只读文本会怎样 |
|---|---|---|
| C 情景问答 | `reference_answer.answers`（多套答案） | 不知道要问几个问题，会漏判「只问了一问」 |
| D 看图说话 | `prompt_media` 四格漫画 + 参考答案 | 题干只有一句 "It was the school's science fair day."，看不到图就无法判「有没有讲完四格」 |
| E 口语交际 | 题干视频（`--prompt-videos` 转写）+ 参考答案 | 题干是视频，文本为空，纯靠 ASR 会以为是自由发言 |
| F 话题表达 | 题干文字 + 参考答案 + `topic` | 容易漏掉「举两个例子」这类硬性要求 |

所以：**读 `reference_answer` 与 `prompt_media` 之后再判切题，不能凭转写瞎猜。**
D 段先看图（`files[]` 里的图片），E 段先读题干转写（`prompt_src=prompt_video_asr`）。

## 5. 逐题分析

照 `review_packet.md` 写 `analysis.json`（结构见 `references/report-spec.md`）。
判定词只能取四个：**达标 / 部分达标 / 未达标 / 无法判定**。

- 正文逐题分析只写扣分题（满分题在板块表与附录里体现）。
- 每条判定都要挂证据：时间点、原词、或参考答案示例的对应项；说「缺哪个角度」时要能对上 `ref` 里具体某条。
- 每个板块的分析都要**对照平台参考答案示例**：平台对口语开放题随题返回 1～3 条参考答案示例（`dataset.json items[].ref`），这是判断「内容切题/覆盖面」的依据，不许凭感觉写「不够完整」。
- 语法维度写「疑似」，`risk` 标 `high` 的片段不作结论。

## 6. 出报告

```bash
python scripts/render_report.py --dataset work/2026-11-16/dataset.json \
    --analysis work/2026-11-16/analysis.json --out work/2026-11-16/report.html
python scripts/html_to_docx.py work/2026-11-16/report.html work/2026-11-16/report.docx
```

报告含：成绩概览、板块得分表、听力总述、口语错题逐题订正、语言错误清单、与上一场对比、下一步、口径说明。

**错题卡内联（硬性要求，见 `references/report-spec.md` §2.2）**：

- **只放错题**：口语 `earned < max`、听力 `correct == false`。满分题不进正文，只在板块得分表出现。
- **不设附录**：错题卡直接放在对应板块（Ⅱ-C / Ⅱ-D / Ⅱ-E / Ⅱ-F）小节内，文末不再有逐题对照附录。
- 每张错题卡固定顺序：**题面**（听力含四选项；看图说话含四格图）→ **我的作答** → **标准答案示例**
  （平台 `ref` 全部照录、编号；听力写「我选 X ｜ 正解 Y」+ 原文）→ **分析**（对照示例说差距，
  引原词）→ **建议**（给可执行句式/动作）。
- 看图说话的四格漫画嵌在题卡题面处；朗读段（Ⅱ-A/Ⅱ-B）只记分不列题。

```bash
python3 scripts/build_mistake_cards.py \
    --dataset work/2026-11-16/dataset.json \
    --listening work/listening/<taskId>/listening.json \
    --out work/2026-11-16/mistakes.md
```

脚本只生成错题数据骨架，分析与建议由撰写者补写（占位 `（待填）` 不得留到交付）。

## 7. 多套汇总（可选）

```bash
python scripts/aggregate.py --sets "work/*/dataset.json" --out work/aggregate
```

输出跨套均值、极差、板块得分率、零满分题位、趋势结论。

---

## 8. 产物结构

```
work/
  2026-11-16/
    package/
      manifest.json              # 契约（schema 见 references/manifest_schema.md）
      Ⅱ-Section C_第1题.mp3      # 学生录音
      D-1_1.jpg                  # 题干图片（四格漫画）
      E-1_1.mp4                  # 题干视频
    asr/
      <学生>/*.json              # 逐题转写
      PROMPT/*.json              # 题干视频转写
      _index.json                # 汇总索引
    dataset.json                 # 客观指标 + 参考答案示例 + 图片路径
    review_packet.md             # ★ 分析唯一输入
    analysis.json                # 逐题判定
    mistakes.md                  # 错题卡骨架（build_mistake_cards.py）
    report.html / report.docx
```

## 9. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| 登录后停在登录页、`login_failed.png` 是滑块 | 风控升级 / 异地 | 用 `--state-out` 复用登录态，或有端口映射时 VNC 手滑 |
| `ERR_CERT_AUTHORITY_INVALID` | 云端中间人代理 | 代码已带 `ignore_https_errors=True`；自己写脚本别忘了 |
| `pip install` 报 SSL | 同上 | 三个证书环境变量（§1） |
| 抓到 0 题 | 没点「试卷分析」tab | 检查 `goto_report` 返回；或页面改版 |
| 只抓到部分题 | 多题共用一个容器 | 已按 `.download-text` 切题；若改版需重看 `SCRAPE_JS` |
| 下载 403 `SignatureDoesNotMatch` | 签名过期（6 分钟） | 已逐题即时下载；失败单题重试即可 |
| E 段题干为空 | 题干是视频 | 加 `--prompt-videos` |
| 图片打不开 | 扩展名伪装 | `media_probe.py sniff` 按魔数校正 |
| docx 表格里出现 `<b>` | HTML 标签进了单元格 | `render_report.py` 已清；自写模板要用 `tcell()` |

## 10. 账号与合规

- 账号密码只经命令行参数传入，不写进 manifest、不写进报告、不落日志。
- manifest 只保留 OSS/CDN 的 `path`，**已剥离签名 query**，避免泄漏与过期失效。
- 抓取仅限本人/已授权账号的报告数据。
