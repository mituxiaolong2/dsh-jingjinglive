# dsh-bilibili-B站（鲸鲸生活 · 扩展插件）

B站学习 / 刷B站 / 登录模块。**这就是 dsh-bilibili 插件本体**（同一样东西，不再单独放 5.插件 根下）。

> DSH 实际加载的是 `%USERPROFILE%\.dsh\plugins\dsh-bilibili`（link）；这里是工作区完整副本。
> **契约文件必须留本目录根**：`package.json` / `cordis.patch.yml` / `index.js` / `client.js` / `*.py` / `series-*`。

## 目录

```
dsh-bilibili-B站/
├─ package.json cordis.patch.yml index.js client.js define-tool.js   ← 插件契约
├─ bililearn.py          B站学习（API 模型精读）
├─ fun.py                刷B站（本地模型）
├─ series-*.json/jsonl   系列合集
├─ docs/design/          技术路线
└─ tests/smoke_test.py   冒烟
```
