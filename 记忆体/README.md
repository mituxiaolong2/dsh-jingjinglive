> 设计文档版本序列：`docs/design/记忆体V1.0 → V1.1 → V1.2 → V1.3 → V1.4 → V2.0 → V2.1`（2026-11-28 从归档恢复，历史版本不删）

# 记忆体（鲸鲸生活 · 记忆体 V2.1）

三层记忆 + 旁挂元数据 + 调度 + 备份。**这一目录同时是 `dsh-memory` 插件的本体**
（DSH 实际加载 `%USERPROFILE%\.dsh\plugins\dsh-memory`，link 到插件形态）。

## 目录

```
记忆体/
├─ package.json cordis.patch.yml index.js client.js   ← DSH 插件契约（勿动）
├─ src/                     记忆体脚本（bm25/audit/scheduler/backup/digest/model_gate…）
├─ docs/design/             记忆体 V1.0 → V2.1 演进 + 设计与实现
└─ tests/smoke_test.py      冒烟（脚本编译 + 插件契约齐全）
```

> 运行脚本实际在 `E:\DSH_tools\launcher`（计划任务指向那里），这里是副本。
