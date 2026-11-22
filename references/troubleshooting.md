# 故障排查

按「现象 → 先查什么 → 怎么修」组织。多数问题在 `preflight.py` 阶段就能暴露，**先跑它**。

## 1. 环境与安装

| 现象 | 原因 | 修法 |
|---|---|---|
| `pip install faster-whisper` 报 `SSLCertVerificationError`，指向 `certifi` | 中间人代理，pip 用的 CA 不是系统 CA | 三个变量一起设：`SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` / `PIP_CERT` 指向 `/etc/ssl/certs/ca-certificates.crt`（macOS: `/etc/ssl/cert.pem`） |
| 模型下载卡在 0% 或 `ConnectionError` | 直连 HuggingFace 不通 | `export HF_ENDPOINT=https://hf-mirror.com` 后重试 |
| `WhisperModel(...)` 报找不到模型 | 路径下没有 `model.bin` | `preflight.py --model <dir>` 看缺哪个文件；重跑 `setup_env.sh` |
| `ffmpeg: command not found` | 没装 | `apt install ffmpeg`（需 ffprobe，二者同包） |
| 转写极慢（单题 >60 s） | `cpu_threads` 太低 / 用了 float32 | `--cpu-threads` 设到物理核数；`--compute-type int8` |
| 内存爆掉 | 并发跑多个模型实例 | 一个进程一个模型，串行跑；不要并行开多个 `asr_pipeline.py` |

## 2. ASR 结果异常

| 现象 | 原因 | 修法 |
|---|---|---|
| 转写里出现中文（`一`、`你好`） | Whisper 在低信噪比下的语言漂移 | 已内置兜底（检测 CJK → 关 VAD 重解）。若仍出现，`params.escalation` 会标 `no_vad_retry`，该题 `risk` 记 `high`，只列复听 |
| 转写为空但音频有声 | VAD 把整段判成静音；或音量极低 | 用 `--no-vad` 单跑该题对比；检查 `media_probe.py probe` 的时长与码率 |
| 文本异常通顺、明显少了词 | **正常现象**，模型吞掉了填充词 | 看 `asr_suspects` 的 R1/R2；不要试图"修复"文本 |
| 句子被切成很多碎片 | VAD 阈值偏激进 | 同上，`--no-vad` 对比一次，取句子更完整的那份 |
| 末尾一大段没转出来 | 学生没说完 / 录音提前结束 | 看 R4；报告写「可能未说完」，不写「内容缺失」 |
| 同一题两次结果不同 | `temperature=0` 已固定，差异来自 VAD 分支 | 固定参数后复现率极低；有差异时以后一次为准并记录 `params` |

## 3. 数据与媒体

| 现象 | 原因 | 修法 |
|---|---|---|
| `MISSING ...mp3` | `audio.file` 是相对路径但 manifest 被移动过 | 以 manifest 所在目录为基准；或改绝对路径 |
| 图片打不开 / docx 里是裂图 | 扩展名与真实格式不符 | `media_probe.py sniff` 看真实格式；`build_dataset.py` 已按魔数校正并告警 |
| ffprobe 时长与 ASR 时长差 >10% | 下载被截断 | 重新抓该条；本地 `validate_package.py` 会比对 `bytes` |
| 板块分与题目分对不上 | 平台有四舍五入 / 漏抓某题 | `dataset.json.warnings` 会提示；缺题必须回本地重抓，不能凑数 |
| `KeyError: 'index'` | 早期 manifest 用 `no` 而不是 `index` | 本技能兼容两者；新数据请统一 `index` |

## 4. 报告与转换

| 现象 | 原因 | 修法 |
|---|---|---|
| docx 表格里出现 `<b>` 字样 | 单元格没走过去标签函数 | 用 `render_report.py` 的 `tcell()`；自写模板时套一层 |
| 判定列没有 ✓/✗ | 判定词不在四档里 | 统一成 达标/部分达标/未达标/无法判定 |
| docx 里图片丢失 | HTML 用了相对路径且工作目录变了 | 用绝对路径（默认）或 `--embed-images` |
| 报告正文出现 `%!` 或格式错乱 | Python `%` 格式化与 CSS 的 `%` 冲突 | 模板里的 `width:92%` 写成 `%%`，或改用 f-string |
| 附录 A-2 明明有听力却写"未包含" | `section` 名不是以 `Ⅰ` 开头 | 板块名必须保留罗马数字前缀 `Ⅰ-Section A` |
| 中文文件名在 Windows 解压后乱码 | ZIP 未设 UTF-8 标志位 | 用 `zipfile` 显式写 `UTF-8` 文件名标志；或打包前改 ASCII 名 |

## 5. 分析口径类（不是 bug）

| 现象 | 说明 |
|---|---|
| 语法维度给不出"错几处" | 设计如此。只出疑似清单 + 复听区间 |
| `无法判定` 占比高 | 音频质量差或学生语速快。这是诚实的结果，不要为了"报告好看"降级成 `部分达标` |
| 听力板块永远缺 | 旧结论已推翻：Ⅰ 段无「下载」按钮，但走 `item/findByIds` 可拿题干/选项/原文/音频。用 `koukao_listening.py` 抓 |
| 满分题没有分析 | 规则要求跳过。概览里会列出题号 |

## 6. 什么时候该停下来问人

- 同一题连续三次转写结果互相矛盾，且 `avg_logprob` 均 < -1.0 → 音频本身有问题，找原始文件。
- `reference_answer` 与题干明显矛盾（如题干问"两个优点"、答案只给一个）→ 平台数据错误，标注后跳过该维度，不要替平台圆。
- 平台分数出现 0.5 分档但总分是整数 → 计分规则不明，先按数值加总并在附录 C 注明。
