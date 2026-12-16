# koukao-fullstack

> 英语听说测试分析 · Agent Skill
> 输入账号密码，输出一份带证据链的听说分析报告 —— 抓取、转写、判分、排版全在云端完成。

本仓库是一个 [Agent Skill](https://www.workbuddy.cn/)（`SKILL.md` + `scripts/` + `references/`），面向讯飞英语智慧教学平台（`jkpt.koukao.cn`）的英语听说测试，把「登录 → 抓取 → 转写 → 分析 → 出报告」串成一条可复现的流水线。

---

## 能做什么

| 能力 | 说明 |
|---|---|
| 口语抓取 | 自动登录，逐场抓取 C/D/E/F 板块的录音、题干图片与视频、参考答案 |
| 听力抓取 | 走接口拿 20 道题的题干、选项、正确答案、学生所选、原文与原始音频 |
| 语音转写 | faster-whisper `large-v3-turbo`，输出低置信词与复听时间点，不猜内容 |
| 口语判定 | 切题 / 完整 / 逻辑 / 词汇 / 语法 五维，结论必须挂原文证据 |
| 听力归因 | 细节定位 / 否定委婉 / 主旨概括 / 言外之意 / 字面干扰 / 习语短语 六类 |
| 报告产出 | `manifest → dataset.json → HTML → DOCX`，支持多套汇总与趋势对比 |
| 错题卡内联 | 只列错题，每题紧跟「我的作答 + 平台全部参考答案示例 + 分析 + 建议」，不设附录（`scripts/build_mistake_cards.py`） |

## 安装

技能目录直接可用，把仓库克隆到你的 skills 目录即可（目录名必须与 `SKILL.md` 的 `name` 一致）：

```bash
git clone https://github.com/TonyV2Intl/koukao-fullstack.git ~/.codebuddy/skills/koukao-fullstack
```

首次运行前准备环境（会装 Xvfb、ffmpeg、Playwright Chromium、faster-whisper 与约 1.6 GB 模型）：

```bash
bash scripts/setup_env.sh
```

## 使用

```bash
export KK_USER='你的账号'
export KK_PWD='你的密码'      # 建议只放环境变量，避免进入 shell 历史与进程列表

python scripts/koukao_fetch.py     --outdir work --limit 1    # 口语
python scripts/koukao_listening.py --outdir work/listening --all  # 听力
```

产物结构：

```
work/<taskId>/
├── package/
│   ├── manifest.json          # 抓取结果清单
│   ├── audio/                 # 口语录音 mp3
│   └── media/                 # 题干图片 / 视频
└── listening.json             # 听力 20 题（题干 / 选项 / 作答 / 原文）
```

后续转写与报告生成见 `SKILL.md` 第 3–5 节。

## 目录结构

```
.
├── SKILL.md                  # 技能主文档：流程、口径、避坑
├── scripts/
│   ├── setup_env.sh           # 环境准备
│   ├── preflight.py           # 依赖与模型自检
│   ├── koukao_fetch.py        # 口语抓取（headful + Xvfb）
│   ├── koukao_listening.py    # 听力抓取（接口）
│   ├── asr_pipeline.py        # ASR + 疑似点
│   ├── build_dataset.py       # manifest → dataset
│   ├── render_report.py       # dataset → HTML
│   ├── html_to_docx.py        # HTML → DOCX
│   ├── aggregate.py           # 多套汇总
│   └── media_probe.py         # 媒体体检
└── references/
    ├── platform-notes.md      # 接口、选择器、签名形态、踩坑记录
    ├── manifest_schema.md     # 数据包契约
    ├── analysis-rules.md      # 五维定义 + 听力六类错因
    ├── report-spec.md         # 报告结构
    └── troubleshooting.md     # 故障对照表
```

## 技术要点

- **必须是有头模式**：平台用极验 v4，无头浏览器会被判定为机器。脚本自动拉起 `Xvfb`，并抹掉 `navigator.webdriver`、使用真实 UA/locale/timezone。
- **录音链接 6 分钟过期**：边点边下，不要先收集 URL 再批量下载。
- **两套域名证书策略不同**：`airescdn.koukao.cn` 需 `verify=False`，OSS 域名正常。
- **不保存凭据**：账号密码只在进程内存中使用；登录态可选导出为 `state.json`（已在 `.gitignore` 中）。

## 免责声明

> **请在下载、安装或使用前阅读。使用本仓库即表示你已知悉并同意以下条款。**

1. **用途限制**：本项目仅用于**本人账号**或**已获得明确授权**的账号，对**自己的**考试成绩与作答数据做学习分析。不得用于代他人抓取、批量采集他人录音、商业用途或任何形式的二次分发。
2. **合规责任**：使用者应自行确认其使用行为符合所在学校的规章制度、平台用户协议及当地法律法规。因违反上述规定产生的后果由使用者自行承担。
3. **隐私保护**：抓取到的录音、题干、作答与成绩属于个人数据。请勿公开传播他人数据；本仓库不收集、不上传、不回传任何使用者的账号、密码或抓取结果。
4. **无关联声明**：本项目为个人学习与效率工具，与讯飞、`koukao.cn` 平台运营方及任何学校**无任何隶属、合作或背书关系**。文中涉及的平台名称、接口与页面结构仅用于技术说明。
5. **无担保**：软件按「现状」提供，不附带任何明示或暗示的担保。平台接口与页面结构可能随时变更，导致功能失效；作者不对准确性、完整性或特定用途适用性作出承诺。
6. **风险自担**：自动化访问可能触发平台风控。请合理控制调用频率，因使用本项目导致的账号受限、数据丢失或其他损失，作者不承担责任。
7. **侵权处理**：如权利人认为本项目侵犯其合法权益，请通过 Issue 联系，作者将在核实后及时处理。

## 许可

[MIT](LICENSE) © 2026 TonyV2Intl
