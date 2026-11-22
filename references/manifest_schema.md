# manifest.json 数据交接协议 v1.0

> 抓取端（`scripts/koukao_fetch.py`）写，分析端（`scripts/build_dataset.py` 起）读。**这是两端唯一的耦合面**：
> 只要这份 JSON 合规，云端不需要知道平台长什么样；只要云端报错指出字段，本地就该能定位到抓取环节。

- 版本：`1.0`
- 编码：UTF-8，**无 BOM**
- 位置：`<数据包>/manifest.json`，媒体文件与它同目录（或子目录）
- 时间：ISO 8601 带时区，如 `2026-11-21T12:02:21+08:00`

---

## 1. 顶层结构

```jsonc
{
  "schema_version": "1.0",        // 必填，字符串，严格等于 "1.0"
  "generated_at": "2026-11-21T12:02:21+08:00",
  "task_id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",   // 平台 taskId，用于去重与追溯
  "source": { ... },              // 必填
  "collection": { ... },          // 选填，抓取过程元信息（不进分析）
  "sections": [ ... ],            // 必填，板块清单（含跳过的朗读板块）
  "items": [ ... ],               // 必填，逐题数据
  "missing": [ ... ]              // 选填，明确抓不到的东西
}
```

### 1.1 `source`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `platform` | string | 否 | 平台名，如 `jkpt.koukao.cn（讯飞英语智慧教学平台）` |
| `report` | string | 否 | 报告名，用于报告标题，如 `2026年9月第1次班级测试` |
| `exam_date` | string | **是** | `YYYY-MM-DD`。缺失时云端无法排序/做趋势，会直接报错 |
| `student` | string | **是** | 学生姓名，决定输出目录名 |
| `tab` | string | 否 | 如 `试卷分析` |
| `url_sanitized` | string | 否 | 去掉 query 的页面地址，仅用于追溯 |

### 1.2 `collection`（选填）

自由结构，云端不解析。建议记录：`method`、`audio_format`、`total_items`、`total_bytes`、`video_items`、`image_items`、`skipped_sections`、`url_policy`。

用途只有一个：**出问题时能复盘当时怎么抓的**。

### 1.3 `sections[]`

```json
{"name":"Ⅱ-Section D","type":"看图说话","score":"0.9/1.5","items":1,
 "status":"collected","reason":null}
```

| 字段 | 说明 |
|---|---|
| `name` | **必须与 `items[].section` 完全一致**（含 `Ⅰ`/`Ⅱ` 罗马数字和空格） |
| `type` | 题型中文名：情景问答 / 看图说话 / 快速应答 / 听后回答 / 句子朗读 / 短文朗读 |
| `score` | `"得分/满分"` 字符串，与 items 求和一致 |
| `status` | `collected` / `skipped` / `partial` |
| `reason` | `skipped` 时必填，如 `朗读板块，按规则跳过` |

> 朗读板块（Ⅱ-A/Ⅱ-B）也**要列**，标 `skipped`。云端据此在报告里写「按规则跳过」，而不是误认为漏抓。

### 1.4 `items[]`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | **是** | 全局唯一，建议 `板块字母-题号`，如 `C-1`、`D-1`、`E-3` |
| `section` | string | **是** | 与 `sections[].name` 一致 |
| `section_type` | string | 否 | 冗余一份题型，便于单条自解释 |
| `index` | int | **是** | 板块内题号，从 1 开始 |
| `prompt` | string \| null | 否 | 文字题干。**E 段（题干为视频）填 `null`** |
| `prompt_type` | string | 否 | `text` / `image` / `text+image` / `text+video` / `video`（题干仅在视频里）/ `none` |
| `score` | object | **是** | 见 1.4.1 |
| `audio` | object | **是** | 见 1.4.2 |
| `reference_answer` | object | 强烈建议 | 见 1.4.3 |
| `prompt_media` | object | 按需 | 见 1.4.4 |
| `listening` | object | 按需 | 见 1.4.5，听力题专用 |
| `note` | string | 否 | 给人看的备注，云端会原样带进材料包 |

#### 1.4.1 `score`

```json
{"earned": 0.4, "max": 1.0, "raw": "0.4/1.0"}
```

- `earned` / `max` 必须是**数字**，不是字符串 —— 云端要累加，`"0.4"` 会炸。
- `raw` 保留平台原文（可能带 `分` 字）。`raw` 与数值不一致时，以数值为准并告警。
- 满分题（`earned == max`）云端自动跳过分析，但仍参与板块统计。

#### 1.4.2 `audio`

```json
{"file":"Ⅱ-Section C_第1题.mp3","bytes":79675,"format":"mp3","mime":"audio/mpeg",
 "oss_path":"/jkpt/exam/oss/311***/.../RSKAA_user.mp3","oss_query_stripped":true}
```

- `file`：**相对 manifest 所在目录**的路径，正斜杠。绝对路径也接受，但不可移植。
- 文件名建议 `"<板块>_第<N>题.mp3"`，与平台下载名一致便于人工核对。
- `oss_path` / `cdn_path`：**只留 path，必须剥掉 query**（`Expires`、`Signature`、`OSSAccessKeyId`、`auth_key` 全部禁止落盘）。
- `bytes` 用于完整性核对；`format` 是**实际**格式（可能被改名，见 3.3）。

#### 1.4.3 `reference_answer`

```json
{"answers":[{"no":1,"text":"..."},{"no":2,"text":"..."}],
 "topic":"人与自我-个人及周边的人-工作与职业",
 "key_points":"...", "source":"平台「查看解析」面板", "raw":"【参考答案】..."}
```

- `answers[]`：平台常给 2–3 套平行答案，**全部保留**，`no` 从 1 开始。
- `text` 要去掉尾部夹带的 UI 文案（`隐藏解析`、`0.6/1.0分`）。云端也会清洗一遍，但源头干净更好。
- `key_points`：F 段「关键信息参考」、D 段要点，比参考答案更贴近评分点。
- **没有参考答案的题，`reference_answer` 整体省略**，不要写空对象冒充。

#### 1.4.4 `prompt_media`

```json
{"type":"image","role":"question_stimulus","file":"D-1_1.jpg","bytes":192967,
 "mime":"image/jpeg","format":"jpg",
 "cdn_path":"/rop/item/629c.../93b4....jpg","cdn_query_stripped":true,
 "files":[{"file":"D-1_1.jpg","bytes":192967,"format":"jpg","sha256":"..."}],
 "note":"看图说话的题干图片；云端需先做图像理解，再判内容切题"}
```

- `type`：`image` / `video`。
- `files[]`：**多图必须全列**（四格漫画就是 4 张）。单图时可省略，`file` 仍然必填。
- `file` 同样是相对路径。
- `role`：`question_stimulus`（题干）/ `reference`（参考素材）。

#### 1.4.5 `listening`（听力题专用）

```json
{"question":"How does the man feel about his new job?",
 "options":{"A":{"text":"Curious.","class":"choice-item","icon":""},
            "B":{"text":"Stressed.","class":"choice-item wrong","icon":"#icon-wrong_question"}},
 "my_choice":"B","standard":"A","correct":false,
 "icon_semantics":"single_marker",
 "cross_check":{"stat_score":0,"consistent":true},
 "reason":"细节未听清"}
```

- `my_choice` 为 `null` 表示未作答；**判不出来就整条省略或标 `needs_review`，不要填 `"unknown"` 冒充结论**。
- `reason` 是错因归类，取值见 `analysis-rules.md` §4.5 六类（细节定位 / 否定委婉 / 主旨概括 / 言外之意 / 字面干扰 / 习语短语），未作答单列；抓取端可留空，分析端必填。
- 听力条目通常还带三个可选字段：
  - `transcript`：该段材料原文（I-B 一段材料多题时各条相同）；
  - `audio`：材料音频相对路径（同材料多题指向同一文件，另一条标 `shared: true`）；
  - `topic`：平台给的话题标签（如「人与自我-工作与职业」），缺失时省略。

---

## 2. 不变量（违反即视为数据包不合格）

1. `schema_version == "1.0"`。
2. `items[].id` 全局唯一；`(section, index)` 唯一。
3. 每个 `items[].section` 都能在 `sections[].name` 里找到。
4. `Σ items.score.earned`（按板块）== `sections[].score` 的分子（容差 0.05）。
5. 所有 `file` 指向的文件真实存在，且大小与 `bytes` 相差 < 1%。
6. `oss_path` / `cdn_path` / `url_sanitized` 中**不含** `Expires=`、`Signature=`、`OSSAccessKeyId=`、`auth_key=`。
7. 媒体文件的**扩展名可能与真实格式不符**（平台把 PNG 存成 `.jpg`）—— 允许，但 `format` 字段必须写真实格式。
8. 无凭据：不含密码、cookie、token、完整签名 URL。
9. 满分题也要在 `items[]` 里（云端靠它算板块分），只是不分析。

---

## 3. 两端各自的义务

### 3.1 本地（fetcher）必须做

- 每抓一条立刻写盘、立刻记录 `bytes` 与 path（不许先攒 URL 后下载，签名 6 分钟过期）。
- 抓完跑 `validate_package.py`，全绿再交付。
- `sections` 与 `items` 的得分必须对得上（对数 × 单题分值反算）。

### 3.2 云端（analyzer）必须做

- 读之前先 `media_probe.py sniff`，用**文件头**判真实格式，不信扩展名。
- `build_dataset.py` 会校验 2–9 条并输出 `warnings`；`--strict` 时非零退出。
- 不修改 manifest（只读）。任何补充信息写进 `dataset.json`，不回写源文件。

### 3.3 已知的"合法异常"

| 现象 | 是否合规 | 处理 |
|---|---|---|
| 图片扩展名 `.jpg`、实际 PNG | 合规 | `format` 写 `png`，云端按实际格式解码 |
| E 段 `prompt` 为 `null` | 合规 | 云端用 `prompt_media` 视频转写补题干 |
| `sections` 里 `score` 与 items 求和差 0.1 | 不合规 | 四舍五入误差，本地应统一到 1 位小数 |
| 某题 `audio.file` 缺失 | 不合规 | 该题不得写入 items；写进 `missing[]` |

---

## 4. 版本演进

- **加字段**：不改版本号。读端必须忽略不认识的字段（前向兼容）。
- **改语义或删字段**：升到 `1.1`，并在本文件追加变更记录；读端遇到不认识的 `schema_version` 应拒绝并提示升级。
- 永远不要复用旧字段名表达新含义。

---

## 5. 最小示例（口语套）

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-09-20T21:10:00+08:00",
  "task_id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
  "source": {"platform":"jkpt.koukao.cn","report":"2026年9月第1次班级测试",
             "exam_date":"2026-09-15","student":"张三","tab":"试卷分析",
             "url_sanitized":"https://jkpt.koukao.cn/analysis/#/exam/reportDetailStudent"},
  "sections": [
    {"name":"Ⅱ-Section C","type":"情景问答","score":"0.4/1.0","items":1,"status":"collected"},
    {"name":"Ⅱ-Section D","type":"看图说话","score":"0.9/1.5","items":1,"status":"collected"}
  ],
  "items": [
    {"id":"C-1","section":"Ⅱ-Section C","section_type":"情景问答","index":1,
     "prompt":"Questions 1~2: Your neighbor suggests you help with a community garden project. Ask her two questions about it.",
     "prompt_type":"text",
     "score":{"earned":0.4,"max":1.0,"raw":"0.4/1.0"},
     "audio":{"file":"Ⅱ-Section C_第1题.mp3","bytes":79675,"format":"mp3","mime":"audio/mpeg",
              "oss_path":"/jkpt/exam/oss/311***/2300****/2026/09/15/0f1e2d3c/Examinees/1500****/RSKAA_user.mp3",
              "oss_query_stripped":true},
     "reference_answer":{"answers":[
        {"no":1,"text":"What kind of plants will we grow? Who else will join us?"},
        {"no":2,"text":"When shall we start? Do I need to bring any tools?"}],
        "source":"平台「查看解析」面板"}},
    {"id":"D-1","section":"Ⅱ-Section D","section_type":"看图说话","index":1,
     "prompt":"This is Mike's first trip to Beijing.","prompt_type":"text+image",
     "score":{"earned":0.9,"max":1.5,"raw":"0.9/1.5"},
     "audio":{"file":"Ⅱ-Section D_第1题.mp3","bytes":239664,"format":"mp3","mime":"audio/mpeg"},
     "prompt_media":{"type":"image","role":"question_stimulus","file":"D-1_1.jpg",
                     "bytes":192967,"format":"png","mime":"image/png",
                     "files":[{"file":"D-1_1.jpg","bytes":192967,"format":"png"}],
                     "note":"四格漫画；扩展名与真实格式不符，已按魔数校正"},
     "reference_answer":{"answers":[{"no":1,"text":"Mike gets lost ... they become good friends."}],
                         "source":"平台「查看解析」面板"}}
  ]
}
```

## 6. 校验清单（交付前逐条打勾）

- [ ] `schema_version` 正确，无 BOM
- [ ] `source.exam_date` / `source.student` 非空
- [ ] 每题 `id` 唯一，`(section,index)` 唯一
- [ ] 每题 `earned`/`max` 是数字
- [ ] 板块分 = 题目分之和（±0.05）
- [ ] 每个 `file` 存在，`bytes` 对得上
- [ ] 所有 path 已剥 query，无 `Signature`/`auth_key`
- [ ] 图片 `format` 是真实格式（跑过魔数校验）
- [ ] 朗读板块以 `skipped` 列出
- [ ] `reference_answer.answers` 至少 1 条（若平台有）
- [ ] 抓不到的东西写进 `missing[]`，不是悄悄留空
