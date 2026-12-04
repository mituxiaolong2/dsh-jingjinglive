# dsh-bilibili · B站学习与刷梗

> 2026-11-28 改版：工具抽象为**两个事件** —— 「B站学习事件」与「刷B站事件」。
> 额度、主题池、人格提问、我在学什么、空闲自动触发，全部去掉；什么时候做由行为决策引擎决定。

## 两个事件

### ① B站学习事件（长视频 · 写手账）

自己挑 5 分钟以上的视频 → 三轨取稿 → 写六字段手账 → 结算。

| 能力 | 说明 |
|---|---|
| 登录 | 扫码（推荐）/ SESSDATA / 从浏览器取 Cookie |
| 三轨取稿 | A1 平台字幕 → A2 官方 AI 文字 → A3 本地 whisper（前两者失败才转写） |
| 手账 | 六字段（遇见/推断/修正/缺失/下次怎么回应/作者观点）写进 `~/.dsh/memory/63-见闻.md` |
| 历史 | `learn history` 看今天学了几个、花了多少、最近学过什么 |

**没有**：学习额度（碗/每日上限）、主题池、人格提问、「我在学什么」计划。

```powershell
python -X utf8 bililearn.py search "关键词" --limit 10
python -X utf8 bililearn.py read BV1xx411c7mD --asr
python -X utf8 bililearn.py journal --bvid BV1xx411c7mD --encounter "…" --inference "…"
python -X utf8 bililearn.py learn history
```

### ② 刷B站事件（短视频 · 记梗）

本地 Bonsai 看 5 分钟内短视频，遇到梗就解读收藏；不写手账、不花钱。

**触发方式**：由行为决策引擎/我自己决定何时调用 `fun.py loop --once`。
计划任务「鲸鲸-刷B站(空闲时)」已 **Disabled**（不再每 5 分钟自动采样）。

**两条物理闸**（不满足就延后，不报错）：

| 闸 | 判定 | 结果 |
|---|---|---|
| 打游戏 | 显存占用 > 4096MB（4GB，`FUN_GPU_BUSY_MIB` 可调；低于 4GB 不算打游戏） | `deferred: 显存 xxxMB > 4096MB（你大概在打游戏），延后` |
| 正在用电脑 | 键鼠空闲 < 10 分钟（`FUN_IDLE_MIN` 可调，2026-11-28 由 20 改 10） | `deferred: 你正在用电脑，延后` |

玩完游戏、人离开 10 分钟后，再调用就会正常刷。

```powershell
python -X utf8 fun.py status        # 看状态 + hint（为什么没刷/在刷什么）
python -X utf8 fun.py loop --once   # 刷一轮（决策层调用）
python -X utf8 fun.py stop          # 我要用电脑：立刻停 + 关本地模型
```

## 设置面板

保留：账号登录、学习历史、刷B站状态与「我要用电脑」按钮。
去掉：当前状态、直接读一个视频、学习额度、主题池、候选池、人格与提问、我在学什么。

## 数据落点

| 内容 | 路径 |
|---|---|
| 手账真身 | `~/.dsh/memory/63-见闻.md`（镜像到 `~/.dsh/journal/手账/`） |
| 刷B站流水 | `~/.dsh/bilibili/刷B站/YYYY-MM-DD.md` |
| 梗 | `~/.dsh/bilibili/B站梗/{memes.jsonl,YYYY-MM-DD.md}` |
| 本地模型调用流水 | `~/.dsh/bilibili/B站梗/bonsai-calls.jsonl` |
| 取稿数据库 | `~/.dsh/bililearn/bililearn.db` |

## 三部分

| 部分 | 干什么 | 用谁 |
|---|---|---|
| **① 能力底座** | 账号登录（扫码）、WBI 签名、搜索、三轨制取稿 | 工具层，随时可调 |
| **② B站内容学习** | 主题池 → 候选 → 取稿 → 六字段手账 → 人格札记 | **API 模型**（按碗、记人民币）|
| **③ 刷B站 + 收读梗** | 空闲时刷 5 分钟内高热度短视频，遇梗解读收藏、存表情包 | **本地 Bonsai**（不花钱、不限个数、限时间）|

---

## ① 能力底座

| 能力 | 命令 |
|---|---|
| 扫码登录（推荐） | `login --qr` → `login --qr-poll` |
| 直接给 SESSDATA | `login --sessdata xxx` |
| 账号状态 | `whoami` |
| 搜索（WBI 签名，匿名可用） | `search "关键词" --limit 10` |
| 三轨制取稿 | `read BVxxxx [--asr] [--force]` |

### 三轨制

```
A1 字幕轨   → 需要登录态；有 CC 就快而准
A2 官方AI文字 → 需要登录态；注意是总结/提纲，不是逐字稿
A3 本地 ASR  → yt-dlp 下音频 + whisper(large-v3-turbo/CUDA)
```

**每条取稿都记「覆盖说明」**：用了哪轨、覆盖到第几秒、哪段没取到、画面细节未抽。

> 2026-11-15 实测：登录后同一视频 A1 字幕 1834 字（更准），未登录只能走 A3 whisper 2300 字（有错字）。

---

## ② B站内容学习（用 API 模型）

```
主题池（10 类可多选）
  ↓ 规则引擎 10:30 / 15:30 / 20:30 各准备一次
候选池（时长 5–60 分钟 · 播放 > 1 万）
  ↓ 我挑一个：**按发布时间从新到旧优先**（2026-11-18 用户定），同日期再比播放量
三轨取稿 → 我通读 → 六字段手账 → 每天≤1 句人格札记
```

选片过滤（2026-11-18）：
- 跳过「今天已学」「历史已学」的
- 跳过取稿失败（readings.chars <= 0）的，避免白耗一碗
- A2 官方 AI 文字若少于 1500 字且视频 >10 分钟，自动继续跑 A3 本地 ASR 拿逐字稿
- 多P视频（B站分集）会逐集下载并用 ffmpeg 拼接后再转写

| 命令 | 干什么 |
|---|---|
| `topics get / set --keys "ai,exam"` | 主题池 |
| `pool refresh` / `pool list` / `pool pick --bvid BV…` | 候选池 |
| `study tick` / `study pending` | 准备待学（规则引擎调）|
| `journal --bvid … --encounter … --inference … --revision … --missing … --next-response … --author-view …` | 写六字段手账 |
| `persona --line "…" --source BV…` | 留一句人格 |
| `question add --bvid … --text "…"` | 留个问题问我（非强制）|
| `learn start` / `learn finish` | 学习会话（结算真实花销）|

### 六字段（少一个就不是证据手账）

| 字段 | 含义 | 缺了会怎样 |
|---|---|---|
| 遇见 | 视频讲了什么（事实）| 变成瞎聊 |
| 推断 | 我的理解 | 会被误当事实 |
| 修正 | 推翻了什么旧认知 | 学习没增量 |
| 缺失 | 我没看到什么 | 假装全懂 |
| 下次怎么回应 | 以后怎么做 | 学了不改变行为 |
| 作者观点 | 作者主张（不是我的）| 观点归属混乱 |

### 碗（额度）

- **1 碗 = 1 个视频**；每天自动送 1 碗；**每天最多 3 个**
- 按钮：**+1 小碗 / +3 大碗 / +5 超大碗**
- **人民币只统计不扣碗**（真实账单口径，面板显示累计）
- 同一个 BV 一天只扣一次
- 本地 Bonsai 模型不占碗

---

## ③ 刷B站 + 收读梗（本地 Bonsai）

```
空闲判定：20 分钟没有键盘鼠标操作
  ↓
启动本地 Bonsai → 弹控制小窗（状态 + 「我要用电脑」）
  ↓ 循环
刷 5 分钟内高热度短视频（时事 / 有趣好玩）
  ↓ 本地模型看素材
有梗 → 解读 + 收藏；封面 → 表情包候选
  ↓
点「我要用电脑」→ 立刻停刷 + 关本地模型 + 还电脑
```

| 命令 | 干什么 |
|---|---|
| `fun.py status` | 空闲？在刷？引擎开没开 |
| `fun.py loop [--once]` | 常驻刷 / 刷一轮 |
| `fun.py stop` / `reset` | 停（并关引擎）/ 允许重新开刷 |
| `fun.py window` | 单独弹控制小窗 |

**规则**：只看不写手账、不占碗、不花 API 钱；**只有点按钮才停**（不再用键鼠活动打断）。
**停的是"这一次"**：用户再离开 20 分钟，规则引擎会 `reset` 并重新开刷。

---

## 数据落点

| 内容 | 位置 |
|---|---|
| 登录态（SESSDATA） | `~/.dsh/bililearn/credential.json`（高敏）|
| 碗账本 / 取稿记录 | `~/.dsh/bililearn/bililearn.db`（SQLite）|
| 转写稿与音频 | `~/.dsh/bililearn/readings/<BV>/` |
| 刷B站状态/去重 | `~/.dsh/bilibili/` |
| **手账** | `鲸鲸生活\手账\63-见闻.md`（记忆目录有软链接）|
| **人格札记** | `鲸鲸生活\人格札记\64-人格札记.md`（软链接）|
| **梗库 / 封面** | `鲸鲸生活\B站梗\memes.jsonl`、`covers\` |
| 面板接口 | `/api/bililearn/{status,login,qr/*,topics,pool,journal,persona,questions,quota,read,fun}` |

---

## 工程结构

```
dsh-bilibili-B站/
├── bililearn.py      # ① 能力 + ② 学习（登录/签名/搜索/三轨/碗/六字段手账/人格）
├── fun.py            # ③ 刷B站（空闲检测/本地模型/梗收藏/控制小窗）
├── index.js          # 插件入口：3 个工具（status/login/learn）+ bili_fun + 路由
├── client.js         # 设置面板 UI
├── define-tool.js    # 宿主工具定义兼容层
├── package.json      # dsh.bundle + dsh.client
├── dsh.plugin.json
└── cordis.patch.yml
```

## 插件工具（4 个）

| 工具 | 干什么 |
|---|---|
| `bili_status` | 账号 / 碗 / 今日已学 / 累计花销 / 最近历史 |
| `bili_login` | 扫码 / 轮询 / SESSDATA |
| `bili_learn` | 一条龙：topics / refresh / pool / pick / read / journal / persona / question |
| `bili_fun` | 刷B站：status / round / stop |

---

## 踩过的坑

1. **PowerShell `Out-File` 写 BOM** → Node 解析 `package.json` 炸；清单必须无 BOM UTF-8
2. **profile 的 `bundles` 要 `dsh.bundle` 声明** → 否则 `declares no dsh.bundle`
3. **`import.meta.url` 的 pathname 是百分号编码** → 中文路径取 CLI 找不到，必须 `fileURLToPath`
4. **Edge/Chrome 新版 Cookie 用 App-Bound Encryption** → yt-dlp 解不开（DPAPI 失败），所以做扫码登录
5. **扫码图与 qrcode_key 必须同一次请求** → `/qr/start` 直接返回 base64 图
6. **扣碗顺序错** → 先读稿后校验，导致误读也扣碗（应在扣碗前做完所有前置检查）
7. **`study tick` 变量名 bug** → `pool_pick` 里写成 `bvid`，NameError

---

## 与规则引擎的对应

| 规则 | 内容 | 对应 |
|---|---|---|
| **R4** | B站内容学习（10:30/15:30/20:30 准备待学）| 本项目的**第二部分** |
| **R5** | 刷B站 + 收读梗（空闲 20 分钟 → 本地模型常驻刷）| 本项目的**第三部分** |
| **扩展** | `行为决策引擎\扩展\dsh-bilibilitool\`（工具快照，日常不用）| 本项目的**第一部分** |

## 现状（2026-11-26）

- **运行行为已定稿**，细则见 `docs/运行行为-20261126.md`（在 `E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\工具库\dsh-bilibili-B站\docs\`）。
- 触发：键鼠空闲 ≥20 分钟 + 未被停；计划任务「鲸鲸-刷B站(空闲时)」**每 5 分钟**判一次（原来 30 分钟，20 分钟阈值会被采样错开）。
- 小窗：真开刷才弹，**常驻**直到点「我要用电脑」（等价于关窗 X）；点后停引擎、关窗、**停 20 分钟**后自动恢复。
- 引擎：确认要刷才 `engine_start()`；只在真刷期间 `_gate_touch()` 续命（空跑不续命，否则引擎长期占 7.7GB）。
- 判定流水：`%USERPROFILE%\.dsh\bilibili\fun-run.log`（每次到点记一行跳过/开刷原因）。
- 排障一条命令：`python -X utf8 %USERPROFILE%\.dsh\plugins\dsh-bilibili\fun.py status`（看 `hint`）。
- 已知坑：`_gate()` 曾指向 `记忆体\tools`（现 `记忆体\src`）；`-X utf8` 下 `tasklist` 解 GBK 崩 → `errors="replace"`；`stopped_by_user` 必须带 `stopped_until`。
