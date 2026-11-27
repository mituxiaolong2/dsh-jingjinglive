# 行为决策引擎（日常行为 + 三自引擎）

> **总设计见 [`docs/design/设计方案-V1.0.md`](docs/design/设计方案-V1.0.md)**（2026-11-24）

| 部分 | 做什么 | 代码 |
|---|---|---|
| **日常行为** | 到点提醒（天气/日记/翻笔记/自学习），静默时段与每日配额 | `src/日常活动/life_engine.py` |
| **三自引擎** | 自主时间决策：自抉择 / 自学习 / 自遗忘 | `src/三自引擎/three_engines.py` |

## 目录

```
行为决策引擎/
├─ src/日常活动/life_engine.py     日常行为（--tick/--status/--force/--dry-run）
├─ src/三自引擎/three_engines.py   三自引擎（--cycle/--status/--forget-due）
├─ config/rules.json               六条规则表（当前全关）
├─ config/state.json               上次执行 / 今日主动计数
├─ scripts/tick_life.vbs           计划任务入口（实际在 E:\DSH_tools\launcher）
├─ docs/design/
│  ├─ 设计方案-V1.0.md             ★ 总设计（三自引擎 + 日常行为）
│  ├─ 三引擎-v1-实装.md            三自引擎实装记录（2026-11-14）
│  └─ 三引擎草案-v0.md             早期方向稿
├─ docs/pm/learning/               规则复盘（2026-11-13 起）
└─ tests/smoke_test.py             冒烟
```

## 快速命令

```powershell
python -X utf8 src\日常活动\life_engine.py --status
python -X utf8 src\日常活动\life_engine.py --dry-run
python -X utf8 E:\DSH_tools\launcher\three_engines.py --status
```
