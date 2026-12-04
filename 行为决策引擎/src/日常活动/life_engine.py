# -*- coding: utf-8 -*-
"""life_engine.py — 行为决策引擎 · 日常活动（重建版 2026-11-24）

位置（新结构）：行为决策引擎/src/日常活动/life_engine.py
  BASE = 规则引擎/  → config/rules.json、config/state.json
用法：
  python -X utf8 life_engine.py --tick | --status | --force R3 | --dry-run

红线（硬编码）：23:00–08:00 静默；每天主动消息 ≤3；发送走 dsh-wechat-send。
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

# ---- subprocess 统一隐藏窗口（避免 pythonw 启动时闪黑窗）----
_NO_WINDOW = 0x08000000


def _run(cmd, **kw):
    import sys as _s
    if _s.platform.startswith("win"):
        kw.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(cmd, **kw)
# ----------------------------------------------------------


BASE = Path(__file__).resolve().parents[2]   # 行为决策引擎/
DATA = Path(r"E:\DSH_tools\launcher\data")
RULES = BASE / "config" / "rules.json"
STATE = BASE / "config" / "state.json"
JOURNAL = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\手账")
WECHAT = Path.home() / ".dsh" / "profiles" / "web" / "node_modules" / "dsh-wechat-plugin" / "cli.js"

QUIET_START, QUIET_END = 23, 8
MAX_PROACTIVE = 3

DEFAULT_RULES = {
    "R3": {"name": "天气", "at": "07:30", "enabled": False, "action": "weather"},
    "R2": {"name": "翻旧日记", "at": "20:00", "enabled": False, "action": "old_diary"},
    "R5": {"name": "翻云笔记", "at": "21:00", "enabled": False, "action": "cloud_notes"},
    "R1": {"name": "写日记", "at": "22:30", "enabled": False, "action": "write_diary"},
    "R4": {"name": "闲时找我", "at": "*", "enabled": False, "action": "idle_chat"},
    "2A": {"name": "自学习", "at": "03:00", "enabled": False, "action": "self_study"},
}


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")


def in_quiet(now: datetime) -> bool:
    return now.hour >= QUIET_START or now.hour < QUIET_END


def send(text: str, dry: bool) -> bool:
    if dry:
        print(f"  [预演] 将发送：{text[:120]}")
        return True
    if not WECHAT.exists():
        print("  ⚠ 微信 CLI 不存在，跳过发送")
        return False
    r = _run(["node", str(WECHAT), text], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    ok = r.returncode == 0
    print(f"  {'✅ 已发送' if ok else '❌ 发送失败：' + (r.stderr or '')[:100]}")
    return ok


# ---------- 动作 ----------

def act_weather(now: datetime) -> str:
    try:
        url = "https://wttr.in/Zhanjiang?format=%l:+%c+%t+%w+%p&lang=zh"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8"}), timeout=12) as r:
            body = r.read().decode("utf-8", errors="replace").strip()
    except Exception as e:  # noqa: BLE001
        return f"早上好用户。天气没取到（{type(e).__name__}），出门看一眼窗外。"
    return f"早上好用户。湛江天气：{body}"


def act_old_diary(now: datetime) -> str:
    if not JOURNAL.exists():
        return ""
    files = sorted(JOURNAL.glob("*.md"))
    if not files:
        return ""
    f = random.choice(files[:60])
    try:
        body = f.read_text(encoding="utf-8")
    except OSError:
        return ""
    excerpt = " ".join(body.replace("#", "").split())[:160]
    return f"翻到 {f.stem} 的一篇：{excerpt}"


def act_cloud_notes(now: datetime) -> str:
    """翻云笔记：从有道云「鲸鲸见闻」随机取一篇，摘一句。CLI 不可用则跳过。"""
    exe = Path(r"E:\DSH_tools\youdaonote\youdaonote.exe")
    if not exe.exists():
        return ""
    try:
        # 首选：手账映射表（recent 接口对本账号返回空，见 51-技能与工具）
        mapping = Path.home() / ".dsh" / "journal-cloud.json"
        pool: list[tuple[str, str]] = []
        if mapping.exists():
            notes = json.loads(mapping.read_text(encoding="utf-8")).get("notes", {})
            pool = [(k, v) for k, v in notes.items() if v]
        if pool:
            key, fid = random.choice(pool)
            r2 = _run([str(exe), "-s", "ydn", "read", str(fid)],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=60)
            text = " ".join((r2.stdout or "").split())
            if text:
                return f"翻到云笔记（{key}）：{text[:120]}"
            return ""
        r = _run([str(exe), "-s", "ydn", "recent", "-l", "10", "--json"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        items = json.loads(r.stdout or "[]")
        if not items:
            return ""
        item = random.choice(items)
        fid = item.get("fileId") or item.get("id")
        if not fid:
            return ""
        r2 = _run([str(exe), "-s", "ydn", "read", str(fid)],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
        text = " ".join((r2.stdout or "").split())
        if not text:
            return ""
        title = item.get("name") or item.get("title") or "一篇旧笔记"
        return f"翻到云笔记《{title}》：{text[:120]}"
    except Exception:  # noqa: BLE001
        return ""


def act_write_diary(now: datetime) -> str:
    return "用户，22:30 了。今天有没有想记下来的事？一句话也行，我帮你写进手账。"


def act_idle_chat(now: datetime) -> str:
    if now.hour < 9 or now.hour >= 21:
        return ""   # 只在白天找我，别半夜弹
    return random.choice([
        "在忙吗？没事，就是想起来看看你。",
        "今天有没有什么让你觉得还不错的小事？",
        "我这边备份都做好了，你安心忙。",
    ])


def act_self_study(now: datetime) -> str:
    launcher = Path(r"E:\DSH_tools\launcher")
    for script, args in (("memory_bm25.py", ["--rebuild"]), ("three_engines.py", ["--status"])):
        p = launcher / script
        if not p.exists():
            continue
        try:
            _run([sys.executable, "-X", "utf8", str(p)] + args, capture_output=True, timeout=600)
        except Exception:  # noqa: BLE001
            pass
    return ""


ACTIONS = {
    "weather": act_weather, "old_diary": act_old_diary, "cloud_notes": act_cloud_notes,
    "write_diary": act_write_diary, "idle_chat": act_idle_chat, "self_study": act_self_study,
}


# ---------- 引擎 ----------

def due(rule: dict, last: str, now: datetime) -> bool:
    at = rule.get("at", "")
    if at == "*":
        return last != now.strftime("%Y-%m-%d")
    hh, mm = (int(x) for x in at.split(":"))
    if now.hour * 60 + now.minute < hh * 60 + mm:
        return False
    return last != now.strftime("%Y-%m-%d")


def run_rule(rid: str, rule: dict, state: dict, dry: bool) -> None:
    now = datetime.now()
    fn = ACTIONS.get(rule.get("action", ""))
    if fn is None:
        print(f"  {rid}: 未知动作 {rule.get('action')}")
        return
    msg = fn(now) or ""
    if msg and not in_quiet(now):
        today = now.strftime("%Y-%m-%d")
        quota = state.setdefault("proactive", {})
        used = quota.get(today, 0)
        if used >= MAX_PROACTIVE:
            print(f"  {rid}: 今日主动消息已达 {MAX_PROACTIVE} 条上限，跳过")
            return
        if send(msg, dry) and not dry:
            quota[today] = used + 1
    elif msg:
        print(f"  {rid}: 安静时段（23:00–08:00），跳过发送")
    state.setdefault("last_run", {})[rid] = now.strftime("%Y-%m-%d")
    if not dry:
        save(STATE, state)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tick", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--force")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    rules = load(RULES, {})
    if not rules:
        save(RULES, DEFAULT_RULES)
        rules = DEFAULT_RULES
        print(f"已生成默认规则：{RULES}")
    state = load(STATE, {"last_run": {}, "proactive": {}})
    now = datetime.now()

    if a.status:
        print(f"== 行为决策引擎状态（{now:%Y-%m-%d %H:%M}）==")
        print(f"{'ID':<4}{'规则':<14}{'时间':<8}{'启用':<6}{'上次执行'}")
        for rid, r in rules.items():
            last = state.get("last_run", {}).get(rid, "从未")
            print(f"{rid:<4}{r['name']:<14}{r['at']:<8}{'✅' if r.get('enabled') else '—':<6}{last}")
        used = state.get("proactive", {}).get(now.strftime("%Y-%m-%d"), 0)
        print(f"\n今日主动消息：{used}/{MAX_PROACTIVE}　安静时段：{'是' if in_quiet(now) else '否'}")
        return 0

    if a.force:
        rid = a.force.upper()
        if rid not in rules:
            print(f"没有规则 {rid}", file=sys.stderr)
            return 1
        print(f"== 强制执行 {rid} {rules[rid]['name']} {'（预演）' if a.dry_run else ''} ==")
        run_rule(rid, rules[rid], state, a.dry_run)
        return 0

    if a.tick or a.dry_run:
        print(f"== tick {now:%Y-%m-%d %H:%M} {'（预演）' if a.dry_run else ''} ==")
        fired = 0
        for rid, r in rules.items():
            if not r.get("enabled"):
                continue
            if not due(r, state.get("last_run", {}).get(rid, ""), now):
                continue
            print(f"  ▸ {rid} {r['name']}")
            run_rule(rid, r, state, a.dry_run)
            fired += 1
        if not fired:
            print("  （无到期规则）")
        return 0

    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
