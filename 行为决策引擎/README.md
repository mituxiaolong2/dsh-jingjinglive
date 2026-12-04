# 行为决策引擎（决定做什么）

> **现行设计**：[`../../docs/design/总体设计.md`](../../docs/design/总体设计.md) 第二节 ｜ 详细方案：[`docs/design/设计方案-V2.0.md`](docs/design/设计方案-V2.0.md)
> **待施工**：[`docs/design/设计方案-V2.1.md`](docs/design/设计方案-V2.1.md)（情绪与状态系统 · 施工稿）｜ 远景：[`docs/design/设计方案-V3.0概览.md`](docs/design/设计方案-V3.0概览.md)
> 历史（已作废）：[`docs/design/设计方案-V1.0.md`](docs/design/设计方案-V1.0.md)

引擎只做一件事：**决定下一件事做什么**。它由两样东西 + 四个机制组成。

## 两样东西

| | 是什么 | 落点 |
|---|---|---|
| **兴趣账本** | 我想做什么：标题 / 为什么 / 类型 / `heat` / `dopamine` / 成本 / 状态 | `config/curiosity.jsonl` |
| **反哺行为** | 做完写三句：为什么想做 / 学到什么 / 下次更想做什么 | `小本本/成长记录/YYYY-MM.md` |

## 四个机制

| 机制 | 干什么 | 参数 |
|---|---|---|
| **多巴胺** | 同类重复会腻：加成 `1/(1+0.5n)`；连 3 次提示换方向 | `decay_coef` |
| **好奇心** | 1/4 概率强制挑没做过的方向；探索项免填 why；失败记 `dropped` | `novelty_ratio = 0.25` |
| **睡眠** | 入睡/起床我自己定；窗口内不主动、不烧 API、不占显卡 | `~/.dsh/curiosity/state.json` |
| **心跳** | 09:30–23:30 每小时醒来一次（DSH 定时 `schedule-5ed100fa`）；空转允许 | `~/.dsh/curiosity/heartbeat.log` |

运行回路：**心跳醒来 → 过睡眠闸 → 看账本 → 好奇心/多巴胺挑 → 调工具库 → 写反哺 → 账本记 done**。

## 目录

```
行为决策引擎/
├─ config/curiosity.jsonl      兴趣账本（现行核心，一行一条，人可读）
├─ config/rules.json           旧六条规则表（全 false，仅历史保留）
├─ config/state.json           旧规则的执行状态（仅历史保留）
├─ src/日常活动/life_engine.py  已作废的日常行为骨架（不再描述、不再运行）
├─ src/三自引擎/three_engines.py 已作废的三自引擎（同上）
├─ docs/design/                设计方案 V2.0（现行）+ V2.1（待施工）+ V3.0 概览（远景）+ V1.0（历史）
└─ tests/smoke_test.py         冒烟
```

## 快速命令

```powershell
python -X utf8 E:\DSH_tools\launcher\curiosity.py status
python -X utf8 E:\DSH_tools\launcher\curiosity.py pick
python -X utf8 E:\DSH_tools\launcher\curiosity.py done --id C-XXXX --note "做完了"
python -X utf8 E:\DSH_tools\launcher\curiosity.py sleep --at 02:30 --wake 09:00
python -X utf8 E:\DSH_tools\launcher\curiosity_report.py --save
```

## 一句话规则

**没有「到点必须干什么」。** 只有账本（我想做什么）、睡眠窗口（什么时候安静）、心跳（每天 15 次醒来看看）。空转是允许的，记为「这轮空着」，不记为失败。
