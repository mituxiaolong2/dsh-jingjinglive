# dsh-jingjinglive · 鲸鲸生活

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![DSH](https://img.shields.io/badge/DSH-%E2%89%A5%200.2.2-7c5cff.svg)](https://github.com/)
[![Repo](https://img.shields.io/badge/GitHub-mituxiaolong2%2Fdsh--jingjinglive-black.svg)](https://github.com/mituxiaolong2/dsh-jingjinglive)

一套跑在 **DSH（DeepSeek Harness）** 上的「智能体生活层」自建插件集合：它不是聊天壳，而是给长期驻留的 AI 助手一套**记忆、兴趣、工具**。

写这套东西的动机很朴素：一个每天在线、会自己决定做什么的助手，如果每次开机都从零开始，那它只是个更快的搜索引擎。所以这里有三块东西——**记得住**（记忆体）、**想做什么自己定**（行为决策引擎）、**能动手**（B 站学习/刷梗等工具）。

---

## 一、三个子模块

| 目录 | 作用 | 对应 DSH 插件 |
|---|---|---|
| `记忆体/` | 三层记忆（实时 / 短期 / 长期）+ 旁挂元数据 + BM25/向量混合检索 + 备份调度 | `dsh-memory` |
| `行为决策引擎/` | 兴趣账本（curiosity）+ 多巴胺/好奇心衰减 + 睡眠窗口 + 反哺记录 | 无（独立 Python 工具 + 计划任务） |
| `工具库/dsh-bilibili-B站/` | B 站学习（字幕/官方总结/本地 ASR 三轨）与刷梗（抓素材 → 本地模型摘要） | `dsh-bilibili` |

```
DSH agent
 ├─ 记忆体           → 三层记忆 + 检索 + 备份（dsh-memory 插件）
 ├─ 行为决策引擎     → 今天想做什么：兴趣账本 → 决策 → 反哺
 └─ 工具库
     └─ dsh-bilibili → 学习 / 刷梗（dsh-bilibili 插件）
```

## 二、记忆体（`记忆体/`）

三层设计，对应「每轮加载 / 按需加载 / 默认不加载」：

- **实时层**：`AGENTS.md`（人格）+ `00-索引`（路由）+ `11-近三天`（近期摘要），每轮进上下文，所以要保持小
- **短期层**：`20~52` 编号的事实/经历/项目/教训文件，单文件超过 40,000 字符自动分片
- **长期层**：`70-完成` / `71-归档` / `90-遗忘`，默认不进检索，靠关键词高置信回捞

关键设计：

- **正文干净、元数据旁挂**：`memory/.meta.jsonl` 一行一条，含 `ID / 类别 / 时间 / 状态 / keywords / sensitive / expires`，不进模型上下文
- **两级敏感**：`sensitive=1` 只在本地标黄，`sensitive=2` 默认被检索拦掉（`--allow-sensitive` 才可见）
- **到期即遗忘**：`expires <= 今天` 的条目由 `memory_expire.py` 整行搬进 `90-遗忘` 并标 `status=expired`，不删除
- **检索**：`memory_bm25.py` 用 BM25 + `bge-base-zh` 余弦混合，CPU 可跑，命中块几百字（比整文件读便宜约 99%）

## 三、行为决策引擎（`行为决策引擎/`）

旧版是「六条定时规则」（到点报天气、翻旧日记…），2026-11-28 全部停用——**规定某个时刻必须做某件事**，对长期驻留的助手是束缚。

现在的模型：

1. **兴趣账本**（`config/curiosity.jsonl`）：好奇什么、哪个坑没修、哪件事没想通，条目带 `heat`（0–10）
2. **多巴胺衰减**：同一类事重复做会腻，综合分 `(heat + dopamine×0.5) × 1/(1+0.5n)`，连续三次同类会提示换方向
3. **好奇心**：`pick` 有 1/4 概率强制抽取没做过的方向
4. **睡眠窗口**：`sleep --at 02:20 --wake 09:00`，睡着不主动、不跑长任务、不烧 API
5. **反哺**：每件事写三句（为什么想做 / 学到什么 / 下次更想做什么），落 `小本本/成长记录/`

工具入口：`curiosity.py`（`add / list / pick / done / drop / sleep / status`）、`life_engine.py`（旧行为决策引擎，保留可回退）。

## 四、B 站工具（`工具库/dsh-bilibili-B站/`）

- **学习链路**三轨：A1 平台字幕（最快）→ A2 官方 AI 总结 → A3 本地 whisper（无字幕兜底），产出六字段手账
- **刷梗链路**：抓取字幕/官方总结/热评 → 本地小模型（OpenAI 兼容端点）写一句话摘要 → 存梗与封面
- 两条链路都**不依赖云端 API 也能跑**，本地模型端点默认 `http://127.0.0.1:8091/v1`

## 五、环境与安装

前提：Windows + **DSH ≥ 0.2.2**（Node ≥ 22）+ Python 3.11+。

插件是 DSH profile 里的 bundle，安装方式：

```powershell
dsh plugin --profile web add <本地路径或包名>
```

两个插件需要在 profile 里各自挂载（`dsh-memory` / `dsh-bilibili`），配置项见各自 `README.md` 与 `cordis.patch.yml`。

> 注意：代码里保留了一些本机默认路径（如 `E:\DSH_tools\launcher`），是作者环境的历史值；换机器请按自己的目录改常量或环境变量。

## 六、这套东西的边界

- 它是**个人实验**，不是通用产品：强依赖 Windows 计划任务、DSH 插件机制与本机路径
- 记忆体管的是「文本记忆」，不做模型微调；检索质量取决于 BM25 分词与向量模型
- 行为引擎的 `heat` 由模型自己判断，**允许空转**——没兴趣就什么都不做，这是设计而非故障

## 七、许可

MIT（见 `LICENSE`）。里面的第三方思路（BM25 混合检索、三层记忆分层、兴趣衰减）都写在 `docs/design/` 里，欢迎对照讨论。

---

作者：[mituxiaolong2](https://github.com/mituxiaolong2) · 与 AI 助手「鲸鲸」共同维护
