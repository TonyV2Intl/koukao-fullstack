# 平台结构与反爬实测笔记（jkpt.koukao.cn）

> 全部结论来自 2026-11 在云端沙箱的实测，不是推测。含接口、选择器、签名形态、
> 以及所有踩过的坑。DOM 会随版本变化，接口不会那么快变 —— 优先走接口拿结构，
> 只有「下载按钮 / 查看解析」这类动作才必须走 UI。

## 目录

1. 域名与应用划分
2. 登录与极验
3. 考试列表（接口）
4. 学生报告页（关键路由）
5. 试卷结构（接口）
6. 页面 DOM 选择器
7. 录音下载链路与 6 分钟签名
8. 题干图片/视频
9. 参考答案
10. 坑位清单
11. 听力段（Ⅰ-Section A/B）

## 1. 域名与应用划分

| 入口 | 作用 | 说明 |
|---|---|---|
| `/passport/login` | 登录（极验 v4） | 登录成功跳 `/its/portal/main` |
| `/its/portal/*` | 主门户（SPA，hash 路由） | 左侧导航：首页 / 模拟考试 / 下载中心 |
| `/analysis/#/exam/report` | 单次考试报告列表 | 学生视角的历次考试 |
| `/analysis/#/exam/reportDetailStudent` | **学生个人报告**（关键页） | 需要 3 个参数，见 §4 |
| `/analysis/#/exam/reportDetail` | 教师/班级版报告 | 学生账号进去是空壳 + 「未公开」 |
| `/its/report/` | 另一套报告 SPA | 本次未用；`/report/` 是 404 |

一个反直觉点：在 `/analysis/` 页面里读 `#app.__vue__.$router` 拿到的是**门户**的路由表，
不是 analysis 的。analysis 是独立打包的 chunk，路由常量在 `exam.*.js` 里。
所以「读 router 猜路由」这条路走不通，只能靠实际跳转或翻 JS 常量。

## 2. 登录与极验

- 验证码是**极验 v4**（`gcaptcha4`），登录页会预注入两套 geetest 容器。
- **headless 必死**：无头模式下极验判定为机器，弹滑块/点选，脚本过不去。
- **headful + 抹指纹可以通过**：Chromium 在 Xvfb 上以有头模式运行，配合
  `--disable-blink-features=AutomationControlled`、
  `Object.defineProperty(navigator,'webdriver',{get:()=>undefined})`、
  真实 UA/locale/timezone，本账号连续 3 次实测均走**无感验证**直接放行
  （`gcaptcha4` 会 load，也请求了 `slide/bg` 与 `slide/slice`，但未要求交互）。
- 登录后 cookie 关键项：`CASTGC`、`SSO_R_SESSION_ID`、`JSESSIONID`、`deviceId`、
  `captcha_v4_user`。
- 证书：云端出口有中间人代理，浏览器会报 `ERR_CERT_AUTHORITY_INVALID`。
  必须 `ignore_https_errors=True` + `--ignore-certificate-errors`，
  否则连登录页都打不开（而 curl/requests 因为系统 CA 里有代理根证书反而正常）。

## 3. 考试列表（接口）

```
POST https://api.koukao.cn/jk/ems/complan/list/allPlan
body: {"startTime":"2026-08-15 00:00:00","endTime":"2027-08-14 23:59:59",
       "keyword":"","pageNum":1,"pageSize":20,"status":"7",
       "subjectCode":"03","selectRoleCode":"student"}
```

返回 `data.list[]`，关键字段：`taskId`、`schoolId`、`sourcePlanType`、`taskName`、
`createTime`、`score`、`fullScore`、`publishState`、`reportAuth`。

**必须带认证头**，否则一律 `{"statusCode":"QM-1001","message":"参数无效！"}`：

```
s-auth-token:      <uuid>
s-auth-appid:      qiming-pro-jkpt-platform-apply
s-auth-timestamp:  <13 位毫秒>
s-auth-deviceid:   20261122-0ITS-xxxx-xxxx-xxxxxxxxxxxx
s-auth-clienttype: web
s-auth-extinfo:    productType:base.platform.web;deviceId:...;roleCode:student;...
```

最省事的拿法：让页面自己发请求，监听 `response` 读 body；或先正常浏览一次，
从 `request.headers` 里取全套 `s-auth-*`，再用 `page.request.post()` 复用
（`page.request` 不受浏览器 CORS 限制，可以随便换 host）。

## 4. 学生报告页（关键路由）

```
https://jkpt.koukao.cn/analysis/#/exam/reportDetailStudent
    ?taskId=<complan.taskId>&schoolId=<complan.schoolId>&sourcePlanType=<complan.sourcePlanType>
```

- **三个参数缺一不可**。只给 `taskId` 会进入教师版空壳（显示「未公开」+ 空的「试卷讲解」）。
- 这个路由在 JS 里是 `path: roleCode===student ? examReport.reportDetailStudent : examReport.reportDetail`。
- 页面有两个 tab：`.tab-item`「统计分析」「试卷分析」，默认停在统计分析。
  必须点「试卷分析」才出现逐题内容。

## 5. 试卷结构（接口，比 DOM 可靠）

```
POST https://api.koukao.cn/jk/tas/jktas/mk/common/getTaskBase   {"taskId": <complan.taskId>}
POST https://api.koukao.cn/jk/tas/jktas/mk/common/getTaskPaper  {"taskId": <complan.taskId>}
```

`getTaskPaper` 返回：

```
data.paperList[0].paperId      # 试卷 id
data.paperStruct.sections[]    # [{displayTitle:"Ⅱ-Section C", questions:[{questionId,questionName,questionType,questionFullScore}]}]
```

用途：核对 UI 抓到的是不是完整的题量；`questionId`（如 `RSKAA`）与录音文件名里的
`RSKAA_user.mp3` 前缀一致，可用来交叉校验音频归属。

`/rop/open/v1/paper/findById`（airesapi）对学生角色返回 `403 RBAC: access denied`，别依赖它。

## 6. 页面 DOM 选择器

| 目标 | 选择器 | 备注 |
|---|---|---|
| 板块容器 | `.section-item` | 每个 section 一个 |
| 板块名 | `.section-title .rich-text-content` | 文本形如 `Ⅱ-Section C` |
| 板块得分 | `.score-text` | `1.3/2` |
| 逐题块 | `.item-container` / `[itemindex]` | **不可靠**：C/F 段多题共用一个容器 |
| 题目锚点 | `.download-text` | 每题一个「下载」，**按它切题最准** |
| 我的录音 | `.my-record-container` | 含播放器 + 下载 |
| 查看解析 | `.check-answer-item` | 展开后文字变「隐藏解析」 |
| 题干音视频 | `video` / `img` | `currentSrc` 才是带签名的真链 |

**按 `.download-text` 切题的正确姿势**：从按钮往上爬，取「最外层但仍只含这一个
下载按钮」的祖先。这样在多题共用容器的 section 里也能精确切出单题块
（内含题干、解析、媒体、得分）。详见 `koukao_fetch.py` 的 `SCRAPE_JS`。

## 7. 录音下载链路与 6 分钟签名

点击「下载」后发生两跳：

```
① https://files.koukao.cn/storage/auth/file?url=/jkpt/exam/oss/<区>/<校>/<日期>/<taskId>/Examinees/<学生id>/RSKAA_user.mp3&appkey=...
   → 302
② https://jkptossexam.oss-cn-beijing.aliyuncs.com/jkpt/exam/oss/.../RSKAA_user.mp3
   ?Expires=<unix秒>&OSSAccessKeyId=<临时AccessKeyId>&Signature=<签名>
```

实测数据：

- `Expires` 距签发约 **6 分钟**（抓到时剩 278 s = 4.6 min）。
- 该 URL **不需要任何 cookie**，`requests.get()` 直接 200，59,655 B，0.27 s。
- 与浏览器下载的 md5 完全一致。
- 把 `Signature` 改几个字符 → `403 SignatureDoesNotMatch`（签名真的在验）。
- 结论：**点一次、存一条**。绝不能先收集 URL 再批量下，队列一长就有一半过期。

音频规格实测：`mp3 / 16 kHz / 单声道 / 32 kbps`（与平台录音一致，不是 128kbps/44.1kHz；
早期文档里的写法是错的，以 ffprobe 为准）。

## 8. 题干图片/视频

```
https://airescdn.koukao.cn/rop/item/<hash>/<hash>.jpg?auth_key=1795338797-...
https://airescdn.koukao.cn/rop/item/<hash>/<hash>.mp4?auth_key=1795338797-...
```

- `auth_key` 形如 `<expires>-<sig>-jkpt-43-<userId>`，实测有效期约 **4 小时**，
  比 OSS 宽松得多，可以在抓完页面后统一下载。
- 这些是**签名直链**，不带 cookie 也能 GET。
- 扩展名可能骗人（PNG 写成 .jpg），落盘后按文件头校正。
- D 段看图说话是**单张四格漫画**（600×400）；E 段口语交际是**每题一个题干视频**
  （1118×320），4 题就是 4 个 mp4。

## 9. 参考答案

在「查看解析」面板里，展开后文本形如：

```
【第1小题参考答案】
     答案1：When will the school radio program begin? ...
     答案2：...
     答案3：...
隐藏解析
0.8/1.0分
```

- 用正则 `【[^】]*参考答案】([\s\S]*?)(?:隐藏解析|$)` 截取。
- 再按 `答案\s*(\d+)[：:]` 切分多套答案。
- F 段另有 `【话题】【关键信息参考】`，一并保留。
- **必须点开才有**。不点开，`innerText` 里只有题干和「查看解析」四个字。

## 10. 坑位清单（按踩坑顺序）

1. **headless 过不了极验** → 必须 Xvfb + headful。
2. **证书报错** → `ignore_https_errors=True` + `--ignore-certificate-errors`。
3. **`bounding_box()` 是视口坐标** → 元素在屏幕外时 `mouse.click` 会点到别处。
   必须先 `scroll_into_view_if_needed()` 再取 bbox。这是「查看解析点不开」的真凶，
   不是「JS click 无效」那么简单（两者都要防）。
4. **Vue hash 路由不触发 `pushState`** → 监听 `history.pushState` 抓不到跳转；
   直接改 `location.hash` 更可靠。
5. **点二级菜单「单次考试报告」会跳到登录页** → 那是路由守卫在重新做 SSO；
   直接走 `/analysis/#/exam/report` 即可，别点菜单。
6. **`reportDetail` 是教师版** → 学生要用 `reportDetailStudent` + 3 参数。
7. **`item-container` 不等于一题** → 按 `.download-text` 切。
8. **展开解析会让 DOM 变高** → 循环点击必须**从后往前**，并每次重新定位。
9. **题干视频无文字** → E 段 `prompt` 为空是正常的，交给 `--prompt-videos` 转写补齐。
10. **签名过期** → 点一次存一条，单题失败单独重试，不要整批复用 URL。

## 11. 听力段（Ⅰ-Section A/B）—— 2026-11 补充实测

### 11.1 之前为什么判断"未公开"

Ⅰ 段**没有 `.download-text` 按钮**。早期脚本按「下载按钮」找录音，找不到就记成
"听力未采集"。实际上听力的东西一样不少，只是入口不同：

- 页面上每题有个播放器（`00:00`）+ 一个 **「听力原文」** 按钮；
- 题干、选项、正确答案、学生作答、原文、音频，全在接口里。

**结论：听力不是没有，是没走接口。**

### 11.2 板块结构

`getTaskPaper` 的 `paperStruct.sections` 里，Ⅰ 段固定两节：

| 板块 | 题量 | 形态 |
|---|---|---|
| `I-Section A` | 10 | 短对话，一题一段材料 |
| `I-Section B` | 10 | 长对话/短文，**3 段材料 = 3+3+4 题**（item 数 3，题数 10） |

注意板块名用的是**拉丁大写 I**（`I-Section A`），不是罗马数字 `Ⅰ`。
写进 manifest 时要转成 `Ⅰ-Section A`，否则 `render_report.py` 的 `^Ⅰ` 匹配不到，
附录 A-2 会退化成"未包含听力"。

### 11.3 题目资产接口

```
POST https://airesapi.koukao.cn/rop/open/v1/item/findByIds
body: {"ids": ["ff11cbcb...", "05449a96...", ...]}     # 22 个 id，顺序即试卷顺序
```

返回 `data[]`，每项含 `content.groups[]`：

```
groups[0].content.innerText        # 听力原文（整段）
groups[0].audio.value              # 材料音频文件名，如 557947d5....mp3
groups[0].audio.duration           # 12.19
groups[0].questions[0].questionText.value   # 题干
groups[0].questions[0].choice[]             # [{type:"txt", value:"Curious."}, ...]
groups[0].questions[0].answer.value         # "3"（下标）或 "D"
groups[0].questions[0].questionAudio.value  # 题干单句录音
baseUrl                            # https://airescdn.koukao.cn/rop/item/<itemId>/
baseSign                           # ?auth_key=1795349226-...
```

**音频 URL = `baseUrl` + 文件名 + `baseSign`。** `auth_key` 有效期约 4 小时，
比口语录音的 6 分钟宽松，但仍建议抓完即下。

`ids` 从哪来：页面进「试卷分析」时会自己发一次 `item/findByIds`，监听 response 拿 body 即可。
**不要拿 `questionId`（LSPAAA）去推 item id**——两套编号（`LSPAAA` vs
`prod_mk_st_2603200000422`）没有映射关系，只能按返回顺序对应。

### 11.4 学生作答

```
POST https://api.koukao.cn/jk/tas/jktas/mk/class/getStudentScore
body: {"taskId":..., "classId":..., "studentId":..., "schoolId":...}
```

路径是 **`data.scoreDetail.sections[].questions[]`**，不是 `data.questionScore`
（`questionScore` 在本响应里是 `null`，别被字段名骗了）：

```
{"questionId":"LSPAAA","questionChoice":"D","questionScore":1.0,"isRejected":true}
```

`questionChoice` 是学生实际选项，`questionScore` 是该题得分。
正确答案在 `item/findByIds` 的 `answer.value`（下标），两者对比即得对错。

### 11.5 音频规格（与口语录音不同）

| | 听力材料 | 口语录音 |
|---|---|---|
| 采样率 | 44.1 kHz | 16 kHz |
| 码率 | ~193 kbps | 32 kbps |
| 声道 | 单声道 | 单声道 |

听力是**原始音源**，不是压缩后的学生录音，所以体积大（I-B 一段 2 MB / 约 1 分半）。
10 场全量约 115 MB。

### 11.6 坑

1. **`airescdn.koukao.cn` 必须 `verify=False`**。这个域名不在系统 CA 里，
   `requests.get()` 直接抛 `CERTIFICATE_VERIFY_FAILED`；而 OSS 的
   `jkptossexam.oss-*.aliyuncs.com` 反而正常。两个域名的证书情况不一样，别套用。
2. **一段材料多题**：I-B 的 3/3/4 题共用同一份 mp3，别按题下载三遍（10 场会多出 40 MB）。
   按 `(section, item序号)` 去重，小题记 `shared: true`。
3. **`item` 数 ≠ 题数**：I-A 是 10 item / 10 题，I-B 是 3 item / 10 题。
   切板块必须按**题数累加**，不能按 item 数切。
4. **参考答案有两种形态**：`answer.value` 可能是下标 `"3"`，也可能是字母 `"D"`，
   解析时都要兼容；页面「查看解析」里是 `【参考答案】D`，可用来交叉校验。
5. **页面不显示学生所选**。个人报告只给对错和得分，选项要从 `getStudentScore` 取，
   别在 DOM 里找"我的答案"（没有）。
