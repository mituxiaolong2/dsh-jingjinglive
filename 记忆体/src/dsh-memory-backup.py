#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
鲸鲸记忆库备份 —— 把 AI 助手「鲸鲸」的人格与记忆安全地存起来。

设计原则：
  1. 记忆库是鲸鲸的"人格"，宁可备份失败并报警，也绝不拿坏数据覆盖好备份。
  2. 双物理盘冗余：C:/E: 在同一块盘上（盘1），所以另存一份到 F:（盘0）。
  3. 每次备份都留快照（zip），可回滚；镜像目录永远是最新一份，方便直接带走。
  4. 每个文件算 SHA-256，备份后立刻回读校验。

用法：
  python dsh-memory-backup.py              # 强制备份一次
  python dsh-memory-backup.py --if-due 12  # 距上次成功备份超过 12 小时才备（给定时任务/agent 用）
  python dsh-memory-backup.py --check      # 只看状态，不动文件
  python dsh-memory-backup.py --verify     # 校验镜像与源是否一致
  python dsh-memory-backup.py --list       # 列出历史快照
  python dsh-memory-backup.py --restore <快照名|当前>   # 还原到旁路目录，绝不覆盖现役记忆
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

# ── 路径 ────────────────────────────────────────────────────────────────
HOME = Path.home()
DSH_HOME = HOME / ".dsh"
SRC_AGENTS = DSH_HOME / "AGENTS.md"
SRC_MEMDIR = DSH_HOME / "memory"

PRIMARY = Path(r"E:\DSH_work\1.鲸鲸")      # 主副本：在工作区，方便直接带走
SECONDARY = Path(r"F:\鲸鲸记忆")          # 异盘副本：盘0，防单块 SSD 故障

# ── 第三路：异地云备份（有道云笔记）─────────────────────────────────────
CLOUD_FOLDER_NAME = "0.鲸鲸记忆"
CLOUD_FOLDER_ID = "WEB7ef39b35b14aa50c2eab28c7c115e613"
CLOUD_NOTE_TITLE = "鲸鲸记忆-完整备份.md"
CLOUD_EXE_CANDIDATES = ("youdaonote", r"E:\DSH_tools\youdaonote\youdaonote.exe")
CLOUD_TIMEOUT = 180

MIRROR = "当前"
HISTORY = "历史"
LOG_NAME = "备份日志.txt"
MANIFEST_NAME = "校验清单.txt"
MIGRATION_NAME = "迁移说明.md"
STATE_NAME = ".backup-state.json"

MIN_MEMORY_FILES = 6      # 少于这个数就认为源不完整，拒绝备份
KEEP_SNAPSHOTS = 30       # 历史快照保留个数
STAMP_FMT = "%Y%m%d-%H%M%S"

# ── 迁移说明（随备份一起走，工具无关）────────────────────────────────────
MIGRATION_DOC = """# 鲸鲸 · 记忆与人格（迁移包）

这不是普通备份。这是一套 AI 助手「鲸鲸」的人格与长期记忆。
**纯 Markdown 文本，不依赖任何特定工具、模型或操作系统。**

---

## 一、这里面的东西（`当前/` 目录）

| 文件 | 作用 |
|---|---|
| `AGENTS.md` | 人格核心：身份、说话方式、红线、加载规则、文件地图 |
| `memory/00-索引.md` | 记忆地图（只作导航，不参与检索）|
| `memory/11-近三天.md` | 近三天会话摘要（实时层）|
| `memory/20-主人.md` | 关于主人「用户」（用户）的事实与偏好 |
| `memory/21-约定.md` | 约定与红线（带版本）|
| `memory/22-健康.md` | 健康相关 |
| `memory/30-时间线.md` | 里程碑 |
| `memory/31-生活.md` | 日常记录（摘要下沉落这里）|
| `memory/32-见闻.md` | 学习手账（六字段）|
| `memory/40-项目.md` | 家当台账 / 机器现状 |
| `memory/41-项目档案.md` | 项目明细（带日期）|
| `memory/50-教训.md` | 踩过的坑 |
| `memory/51-技能与工具.md` | 工具与命令速查 |
| `memory/52-人格札记.md` | 人格侧写 |
| `memory/70-完成.md` / `71-归档.md` | 完成区 / 归档区 |
| `memory/90-遗忘.md` | 遗忘区（不进常规检索）|
| `memory/.meta.jsonl` | 条目元数据（旁挂，机器用）|
| `校验清单.txt` | 每个文件的 SHA-256 |
| `迁移说明.md` | 本文件 |

## 二、备份目录（`1.鲸鲸/`）里各是什么

| 目录 | 内容 | 要不要带走 |
|---|---|---|
| `当前/` | **最新记忆 + AGENTS.md + 校验清单 + 本说明** | ✅ **拷这个** |
| `全量备份/` | 每天 12:50 的全量 zip（留 3 份）| 可选 |
| `历史/` | 每次改动后的快照 zip（保留最近若干）| 可选 |
| `架构快照/` | 改记忆架构时的「架构说明 md + zip」| 建议带（小）|
| `whale-backup/`、`*.json`、`备份日志.txt` | 备份工具账本与日志 | 不用带 |

## 三、装回 DSH（原环境）

1. `AGENTS.md` → `C:\\Users\\<用户名>\\.dsh\\AGENTS.md`
2. `memory\\` 整个文件夹 → `C:\\Users\\<用户名>\\.dsh\\memory\\`
3. 开任意 DSH 会话，AGENTS.md 会自动注入

## 四、换成别的 AI 工具

- 支持 AGENTS.md 的（Claude Code / Codex / Cursor）→ 放项目根或家目录
- 只认 CLAUDE.md 的 → 复制改名
- 纯聊天工具（ChatGPT / 豆包 / Kimi）→ 贴 `AGENTS.md` + `memory/00-索引.md` 进自定义指令
- 只换模型 → 内容不变

> **`AGENTS.md` 是"我是谁"，`memory/` 是"我知道什么"。**

## 五、验证记忆没坏

对照 `校验清单.txt` 里的 SHA-256：

```powershell
Get-FileHash .\\AGENTS.md -Algorithm SHA256
```

## 六、怎么继续维护

1. **现役**：`C:\\Users\\<用户名>\\.dsh\\`
2. **本地两份**：`1.鲸鲸\\当前\\` + `F:\\鲸鲸记忆\\`
3. **云端明文**：有道云「0.鲸鲸记忆」，由 `whale_backup.py` 全量备份负责（每日 12:50）；
   镜像备份不再上云，避免重复

> 最后更新见 `校验清单.txt` 顶部时间戳。
"""


# ── 基础工具 ────────────────────────────────────────────────────────────
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    """写日志文件（永远）+ 打印到控制台（有控制台时）。"""
    line = f"[{now_text()}] {msg}"
    for root in (PRIMARY, SECONDARY):
        try:
            root.mkdir(parents=True, exist_ok=True)
            with (root / LOG_NAME).open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            break
        except OSError:
            continue
    try:
        if sys.stdout is not None and sys.stdout.isatty():
            print(line)
        elif sys.stdout is not None:
            print(line)
    except Exception:
        pass


def collect_sources() -> list[tuple[Path, str]]:
    """返回 [(源文件, 相对路径)]。相对路径里 AGENTS.md 在根，记忆文件在 memory/ 下。"""
    items: list[tuple[Path, str]] = []
    if not SRC_AGENTS.is_file():
        raise SystemExit(f"致命：找不到 {SRC_AGENTS} —— 拒绝备份（源缺失）")
    items.append((SRC_AGENTS, "AGENTS.md"))
    mems = sorted(SRC_MEMDIR.glob("*.md")) if SRC_MEMDIR.is_dir() else []
    if len(mems) < MIN_MEMORY_FILES:
        raise SystemExit(
            f"致命：{SRC_MEMDIR} 只有 {len(mems)} 个记忆文件，少于安全下限 {MIN_MEMORY_FILES}。\n"
            f"      疑似源被破坏或清空，拒绝用坏数据覆盖好备份。"
            f"确要认真要这么做，请先手工确认并加 --force。"
        )
    for p in mems:
        items.append((p, f"memory/{p.name}"))
    # 旁挂元数据也带上（换机后不用重建；缺失不算致命）
    meta = SRC_MEMDIR / ".meta.jsonl"
    if meta.is_file():
        items.append((meta, "memory/.meta.jsonl"))
    return items


def read_state(root: Path) -> dict:
    f = root / STATE_NAME
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(root: Path, state: dict) -> None:
    try:
        (root / STATE_NAME).write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def human(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1024.0
    return f"{n:.1f}MB"


# ── 备份 ────────────────────────────────────────────────────────────────
def sync_mirror(root: Path, items: list[tuple[Path, str]], stamp: str) -> dict[str, str]:
    """把源同步进 root/当前/，返回 {相对路径: sha256}。"""
    dest_root = root / MIRROR
    dest_root.mkdir(parents=True, exist_ok=True)

    hashes: dict[str, str] = {}
    for src, rel in items:
        dst = dest_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        hashes[rel] = sha256(src)

    # 清理镜像里源已不存在的记忆文件（限定在 memory/ 内，不碰说明类文件）
    keep = {rel for _, rel in items}
    mem_dest = dest_root / "memory"
    if mem_dest.is_dir():
        for stale in mem_dest.glob("*.md"):
            rel = f"memory/{stale.name}"
            if rel not in keep:
                stale.unlink()
                log(f"注意：删除镜像中的失效文件 {rel}")

    # 迁移说明 + 校验清单
    (dest_root / MIGRATION_NAME).write_text(MIGRATION_DOC, encoding="utf-8")

    lines = [
        "# 校验清单",
        f"生成时间: {stamp}",
        f"来源目录: {DSH_HOME}",
        f"文件数: {len(hashes)}",
        "",
    ]
    for rel in sorted(hashes):
        lines.append(f"{hashes[rel]}  {rel}")
    lines.append("")
    lines.append(f"{sha256(dest_root / MIGRATION_NAME)}  {MIGRATION_NAME}")
    manifest = "\n".join(lines) + "\n"
    (dest_root / MANIFEST_NAME).write_text(manifest, encoding="utf-8")
    return hashes


def make_snapshot(root: Path, stamp: str) -> Path:
    """把 当前/ 打成 zip 存进 历史/，并清理超龄快照。"""
    hist = root / HISTORY
    hist.mkdir(parents=True, exist_ok=True)
    name = f"鲸鲸记忆-{stamp}.zip"
    target = hist / name
    cur = root / MIRROR
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(cur.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(cur).as_posix())
    # 保留最近 N 个
    snaps = sorted(hist.glob("鲸鲸记忆-*.zip"))
    for old in snaps[:-KEEP_SNAPSHOTS] if len(snaps) > KEEP_SNAPSHOTS else []:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def verify_mirror(root: Path, hashes: dict[str, str]) -> list[str]:
    """回读镜像，返回不一致清单。"""
    dest_root = root / MIRROR
    bad: list[str] = []
    for rel, want in hashes.items():
        p = dest_root / rel
        if not p.is_file():
            bad.append(f"{rel}: 缺失")
            continue
        got = sha256(p)
        if got != want:
            bad.append(f"{rel}: 哈希不符")
    return bad


# ── 第三路：有道云笔记（异地）──────────────────────────────────────────
def _cloud_exe() -> str:
    for cand in CLOUD_EXE_CANDIDATES:
        if os.path.isabs(cand):
            if Path(cand).is_file():
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    raise FileNotFoundError(
        "找不到 youdaonote CLI（既不在 PATH，也不在 E:\\DSH_tools\\youdaonote\\）"
    )


def _cloud_run(args: list[str]) -> tuple[int, str, str]:
    """执行一条 CLI 命令。绝不用 shell，输出一律按 UTF-8 解码。"""
    cmd = [_cloud_exe(), "-s", "ydn", *args]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=CLOUD_TIMEOUT, env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"CLI 超时（>{CLOUD_TIMEOUT}s）：{' '.join(args[:2])}")
    return (
        proc.returncode,
        (proc.stdout or b"").decode("utf-8", "replace"),
        (proc.stderr or b"").decode("utf-8", "replace"),
    )


def _cloud_find_note() -> str | None:
    """在目标文件夹里找已有的备份笔记；找不到返回 None。"""
    rc, out, err = _cloud_run(["list", "-f", CLOUD_FOLDER_ID])
    if rc != 0:
        raise RuntimeError(f"列出云目录失败：{(err or out).strip()[:200]}")
    for line in out.splitlines():
        if CLOUD_NOTE_TITLE not in line:
            continue
        # 形如：📄 WEBxxxx\t笔记标题.txt
        head = line.split("\t")[0].split()
        if len(head) >= 2:
            return head[-1]
    return None


def _cloud_body(items: list[tuple[Path, str]], stamp: str) -> str:
    """把 7 个文件拼成一篇完整笔记：可读、可校验、可还原。"""
    lines: list[str] = [
        "# 鲸鲸记忆 · 完整备份",
        "",
        f"- 生成时间：{stamp}",
        f"- 来源目录：`{DSH_HOME}`",
        f"- 文件数：{len(items)}",
        "",
        "> 本笔记由 `dsh-memory-backup.py` **自动生成并原地更新**，请勿手工编辑。",
        "> 每个文件用 `<!-- FILE:BEGIN 路径 -->` / `<!-- FILE:END 路径 -->` 包裹，",
        "> 按标记切分即可完整还原。macOS/Linux/Windows 通用。",
        "",
    ]
    for src, rel in items:
        lines.append(f"<!-- FILE:BEGIN {rel} -->")
        lines.append(src.read_text(encoding="utf-8").rstrip("\n"))
        lines.append(f"<!-- FILE:END {rel} -->")
        lines.append("")

    lines += ["## 校验清单（SHA-256）", "", "```"]
    for src, rel in items:
        lines.append(f"{sha256(src)}  {rel}")
    lines.append(f"{hashlib.sha256(MIGRATION_DOC.encode('utf-8')).hexdigest()}  迁移说明.md")
    lines += ["```", "", "## 迁移说明", "", MIGRATION_DOC]
    return "\n".join(lines) + "\n"


def cloud_backup(items: list[tuple[Path, str]], stamp: str) -> tuple[str, str]:
    """上传/更新云笔记。返回 (动作描述, fileId)。"""
    body = _cloud_body(items, stamp)
    tmpdir = Path(os.environ.get("TEMP") or str(HOME))
    tmp_body = tmpdir / "whale-memory-body.md"
    tmp_json = tmpdir / "whale-memory-payload.json"
    # 显式 UTF-8 无 BOM，避免中文被写坏
    tmp_body.write_bytes(body.encode("utf-8"))

    fid = _cloud_find_note()
    if fid:
        rc, out, err = _cloud_run(["update", fid, "--file", str(tmp_body)])
        if rc != 0:
            raise RuntimeError(f"更新云笔记失败：{(err or out).strip()[:200]}")
        return f"已更新（{len(body)} 字符）", fid

    payload = {
        "title": CLOUD_NOTE_TITLE,
        "type": "md",
        "contentFile": str(tmp_body),
        "parentId": CLOUD_FOLDER_ID,
    }
    tmp_json.write_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    rc, out, err = _cloud_run(["save", "--file", str(tmp_json), "--json"])
    if rc != 0:
        raise RuntimeError(f"新建云笔记失败：{(err or out).strip()[:200]}")
    m = re.search(r'"fileId"\s*:\s*"([0-9A-Fa-f]+)"', out)
    if not m:
        raise RuntimeError(f"新建成功但解析不到 fileId：{out.strip()[:200]}")
    return f"已新建（{len(body)} 字符）", m.group(1)


def do_backup(force: bool = False, no_cloud: bool = False) -> int:
    stamp = datetime.now().strftime(STAMP_FMT)
    pretty = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    try:
        items = collect_sources()
    except SystemExit as e:
        log(f"FAIL 源检查未通过：{e}")
        return 2

    total = sum(p.stat().st_size for p, _ in items)
    results: list[str] = []
    ok_any = False

    for root, tag in ((PRIMARY, "主副本"), (SECONDARY, "异盘副本")):
        if root.drive and not Path(root.drive + "\\").exists():
            log(f"SKIP {tag} 目标盘不存在：{root.drive}")
            results.append(f"{tag}: 盘不存在")
            continue
        try:
            hashes = sync_mirror(root, items, pretty)
            bad = verify_mirror(root, hashes)
            if bad:
                log(f"FAIL {tag} 校验失败：{'; '.join(bad)}")
                results.append(f"{tag}: 校验失败")
                continue
            snap = make_snapshot(root, stamp)
            write_state(root, {
                "last_ok": datetime.now().isoformat(timespec="seconds"),
                "files": len(items),
                "bytes": total,
                "snapshot": snap.name,
            })
            log(f"OK   {tag} {len(items)} 文件 {human(total)} → {root}  快照 {snap.name}")
            results.append(f"{tag}: OK")
            ok_any = True
        except Exception:
            log(f"FAIL {tag} 异常：\n{traceback.format_exc()}")
            results.append(f"{tag}: 异常")

    # ── 第三路：有道云笔记 ──
    cloud_ok = False
    if no_cloud:
        results.append("云备份: 已跳过")
    else:
        try:
            action, fid = cloud_backup(items, pretty)
            log(f"OK   云备份 有道云笔记「{CLOUD_FOLDER_NAME}」{action}  fileId={fid}")
            results.append("云备份: OK")
            cloud_ok = True
            st = read_state(PRIMARY)
            st["cloud_ok"] = True
            st["cloud_note_id"] = fid
            st["cloud_at"] = datetime.now().isoformat(timespec="seconds")
            write_state(PRIMARY, st)
        except Exception as e:
            log(f"FAIL 云备份：{e}")
            results.append(f"云备份: {e}")
            st = read_state(PRIMARY)
            st["cloud_ok"] = False
            st["cloud_error"] = str(e)[:200]
            write_state(PRIMARY, st)

    if ok_any:
        log(f"DONE 备份完成 {pretty}  {len(items)} 文件 {human(total)}  结果 {' / '.join(results)}")
        # 本地成功但云备份失败 → 返回 3，让计划任务的可读结果非 0
        if not no_cloud and not cloud_ok:
            return 3
        return 0
    log(f"FAIL 全部目标均失败：{' / '.join(results)}")
    return 1


def check_status() -> int:
    items = collect_sources()
    total = sum(p.stat().st_size for p, _ in items)
    print(f"源目录 : {DSH_HOME}")
    print(f"文件数 : {len(items)}   合计 {human(total)}")
    for p, rel in items:
        print(f"         {rel:<28} {p.stat().st_size:>7} B")
    print()
    for root, tag in ((PRIMARY, "主副本"), (SECONDARY, "异盘副本")):
        st = read_state(root)
        if not st:
            print(f"{tag} {root}: 从未备份")
            continue
        last = st.get("last_ok", "?")
        age_h = float("nan")
        try:
            age_h = (datetime.now() - datetime.fromisoformat(last)).total_seconds() / 3600
        except Exception:
            pass
        snaps = len(list((root / HISTORY).glob("鲸鲸记忆-*.zip"))) if (root / HISTORY).is_dir() else 0
        print(f"{tag} {root}: 上次 {last}（{age_h:.1f} 小时前） 快照 {snaps} 个")
    st = read_state(PRIMARY)
    if st.get("cloud_at"):
        flag = "✓" if st.get("cloud_ok") else "✗ 上次失败"
        print(f"云备份 {CLOUD_FOLDER_NAME}: 上次 {st['cloud_at']} {flag}  fileId={st.get('cloud_note_id', '?')}")
        if st.get("cloud_error"):
            print(f"         错误：{st['cloud_error']}")
    else:
        print(f"云备份 {CLOUD_FOLDER_NAME}: 从未备份")
    return 0


def due(hours: float) -> bool:
    st = read_state(PRIMARY)
    # 上次云备份失败 → 立即重试，不必等满 HOURS
    if st.get("cloud_ok") is False:
        return True
    last = st.get("last_ok")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= timedelta(hours=hours)
    except ValueError:
        return True


def list_snapshots() -> int:
    for root, tag in ((PRIMARY, "主副本"), (SECONDARY, "异盘副本")):
        hist = root / HISTORY
        snaps = sorted(hist.glob("鲸鲸记忆-*.zip")) if hist.is_dir() else []
        print(f"== {tag} {root} == {len(snaps)} 个快照")
        for s in snaps[-15:]:
            print(f"   {s.name:<32} {human(s.stat().st_size):>8}")
        if len(snaps) > 15:
            print(f"   ...（另有 {len(snaps) - 15} 个更早的）")
    return 0


def restore(which: str) -> int:
    """还原到旁路目录，绝不覆盖现役记忆。"""
    target = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = DSH_HOME / f"memory-restored-{target}"
    src_dir = None

    root = PRIMARY
    if which in ("当前", "mirror", "latest"):
        src_dir = root / MIRROR
    else:
        name = which if which.endswith(".zip") else f"鲸鲸记忆-{which}.zip"
        cand = root / HISTORY / name
        if not cand.is_file() and (SECONDARY / HISTORY).is_dir():
            cand = SECONDARY / HISTORY / name
        if not cand.is_file():
            print(f"找不到快照：{name}（用 --list 看看有哪些）")
            return 2
        out.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(cand) as z:
            z.extractall(out)
        print(f"已解到旁路目录：{out}")
        print("核对无误后，手工把 AGENTS.md 和 memory\\ 搬回 ~/.dsh\\")
        return 0

    if not src_dir.is_dir():
        print(f"找不到镜像目录：{src_dir}")
        return 2
    shutil.copytree(src_dir, out)
    print(f"已复制到旁路目录：{out}")
    print("核对无误后，手工把 AGENTS.md 和 memory\\ 搬回 ~/.dsh\\")
    return 0


def verify() -> int:
    items = collect_sources()
    expect = {rel: sha256(p) for p, rel in items}
    rc = 0
    for root, tag in ((PRIMARY, "主副本"), (SECONDARY, "异盘副本")):
        if not (root / MIRROR).is_dir():
            print(f"{tag}: 镜像不存在")
            rc = 1
            continue
        bad = verify_mirror(root, expect)
        if bad:
            print(f"{tag}: ✗ 不一致 → {bad}")
            rc = 1
        else:
            print(f"{tag}: ✓ 与源完全一致（{len(expect)} 文件）")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description="鲸鲸记忆库备份")
    ap.add_argument("--if-due", type=float, metavar="HOURS", help="距上次成功备份超过 HOURS 才执行")
    ap.add_argument("--check", action="store_true", help="只看状态")
    ap.add_argument("--verify", action="store_true", help="校验镜像与源一致")
    ap.add_argument("--list", action="store_true", help="列出历史快照")
    ap.add_argument("--restore", metavar="SNAP", help="还原到旁路目录")
    ap.add_argument("--force", action="store_true", help="源文件数不足时仍然备份（危险）")
    ap.add_argument("--no-cloud", action="store_true", help="跳过有道云笔记异地备份")
    ap.add_argument("--cloud", action="store_true",
                    help="仍上传云端（默认关闭：云端明文由 whale_backup.py 全量备份接管，别重复传）")
    args = ap.parse_args()

    if args.check:
        return check_status()
    if args.verify:
        return verify()
    if args.list:
        return list_snapshots()
    if args.restore:
        return restore(args.restore)

    if args.if_due is not None and not due(args.if_due):
        st = read_state(PRIMARY)
        print(f"未到期，跳过（上次 {st.get('last_ok')}，阈值 {args.if_due}h）")
        return 0

    if args.force:
        global MIN_MEMORY_FILES
        MIN_MEMORY_FILES = 1

    if not args.no_cloud and not args.cloud:
        args.no_cloud = True   # 云端明文已由 whale_backup.py 全量备份覆盖，默认不再重复上传
    return do_backup(force=args.force, no_cloud=args.no_cloud)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        log(f"FATAL 未捕获异常：\n{traceback.format_exc()}")
        raise SystemExit(1)
