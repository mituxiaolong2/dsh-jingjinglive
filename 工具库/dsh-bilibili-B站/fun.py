#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fun.py —— 第三部分：刷 B站（本地 Bonsai 模型）+ 梗解读/收藏 + 空闲守卫

规则（2026-11-15 用户定）：
  · 只在**电脑空闲**时刷：20 分钟没有键盘鼠标操作才算空闲
  · 用**本地 Bonsai**（不花钱、不限个数），但**限时间**：你一用电脑就停
  · 只看 5 分钟内的短视频，优先高热度；看时事主流、有趣好玩
  · **不写手账**；有趣的梗就解读收藏，有趣的表情包下载进表情包库
  · 小窗口显示状态 + 「我要用电脑」按钮：按了就停刷、关掉本地模型

命令：
  python fun.py status             # 空闲？在刷？本地引擎开没开
  python fun.py loop [--once]      # 刷一轮（或常驻循环）
  python fun.py stop               # 停刷 + 关本地模型
  python fun.py window [--show]    # 控制小窗（含「我要用电脑」按钮）
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000  # 子进程不弹黑窗
WINDOW_LINGER = 45             # （历史）自动小窗停留秒数；现在窗口常驻，只点按钮才关
RESUME_AFTER_MIN = 10          # 点「我要用电脑」后停多久：你离开 10 分钟就恢复（2026-11-28 同步改 10）

HOME = Path.home()
DSH = HOME / ".dsh"
DATA = DSH / "bilibili"
STATE = DATA / "fun-state.json"
RUNLOG = DATA / "fun-run.log"      # 每次到点的判定流水（排查用，超 500KB 自动轮转）
LIVE = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活")
MEMES = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\B站梗") / "memes.jsonl"          # 梗库
BONSAI_LOG = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\B站梗") / "bonsai-calls.jsonl"  # 本地模型调用流水（prompt+素材+原文）
FUN_DIR = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\刷B站")                    # 刷B站：按日期分文件（与学习手账分开）
MEME_DIR = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\B站梗")          # 梗：每天一个 md（原始数据仍在 memes.jsonl）
MEMEPACK_DIR = Path(r"E:\DSH_work\5.插件\dsh-memepack-表情包")  # 表情包库（2026-11-26 独立项目，只存B站来源）
SEEN = DATA / "seen.json"             # 刷过的 BV，防重复
FUN_PID = DATA / "fun.pid"
WINDOW_PID = DATA / "fun-window.pid"   # 小窗进程（--once 轮次里弹的那个）           # 常驻刷的进程锁             # 刷过的 BV，防重复
IDLE_MIN = float(os.environ.get("FUN_IDLE_MIN", "10"))  # 你离开电脑多少分钟就可以刷（2026-11-28 由 20 改 10）
GAP_MIN = float(os.environ.get("FUN_GAP_MIN", "20"))     # 两轮之间至少隔多久（采样 5 分钟一次，但不必 5 分钟刷一轮）
DAILY_MAX_ROUNDS = int(os.environ.get("FUN_DAILY_MAX", "18"))  # 每天最多刷几轮（每轮 3 条，≈54 条/天封顶）
SHORT_MAX_SEC = 300                   # 只看 5 分钟内
LOCAL_API = "http://127.0.0.1:8091/v1/chat/completions"
LOCAL_MODEL = "bonsai2-27b"
MEMEPACK_OLD_REMOVED = True  # 旧 mempack.py 路径已在 2026-11-26 随插件清理移除
BILI = Path(__file__).with_name("bililearn.py")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122 Safari/537.36",
      "Referer": "https://www.bilibili.com/"}
BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")


# ---------------- 状态 ----------------

def load(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return default


def save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def state() -> dict:
    return load(STATE, {"enabled": True, "running": False, "stopped_by_user": False,
                        "stopped_until": "", "last_round": "", "rounds": 0, "engine": False})


def set_state(**kw) -> dict:
    s = state()
    s.update(kw)
    save(STATE, s)
    return s

def _next_morning(hour: int = 8) -> str:
    """下次 hour 点（默认 08:00）的 ISO 时间；已过则取明天。"""
    now = datetime.now()
    t = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if t <= now:
        t = t.replace(day=now.day) if False else t + timedelta(days=1)
    return t.isoformat(timespec="seconds")


def _pause_until_next_idle(minutes: int = None) -> str:
    """点了「我要用电脑」：停掉这一轮并关窗，然后等下一个空闲时段自动恢复。

    2026-11-26 用户定：不是停到明早，是「停到下一个空闲时段（约 20 分钟）」。
    实际恢复还要过 is_idle() 这一关（空闲≥20 分钟），所以不会你刚点完又立刻开刷。
    """
    mins = int(minutes or RESUME_AFTER_MIN)
    until = (datetime.now() + timedelta(minutes=mins)).isoformat(timespec="seconds")
    set_state(stopped_by_user=True, stopped_until=until, running=False, engine=False)
    return until


def _pause_until_next_morning() -> str:
    """点了「我要用电脑」：停到下一个 08:00 自动恢复，避免一直停着。"""
    until = _next_morning(8)
    set_state(stopped_by_user=True, stopped_until=until, running=False, enabled=False)
    return until



def _blocked() -> str:
    """返回停止原因；空串表示可以刷。过期的停止会自动解除。"""
    s = state()
    if not s.get("stopped_by_user"):
        return ""
    until = (s.get("stopped_until") or "").strip()
    if not until:
        # 旧状态兼容：没记时间的当作「停到明早 08:00」
        until = _next_morning(8)
        set_state(stopped_until=until)
    if until:
        try:
            if datetime.now() >= datetime.fromisoformat(until):
                set_state(stopped_by_user=False, stopped_until="", enabled=True)
                return ""
        except Exception:
            pass
    return "用户已点「我要用电脑」停止"


# ---------------- 空闲检测 ----------------

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """距最后一次键盘/鼠标操作的秒数（GetLastInputInfo，与 tick 计数无关）。"""
    try:
        li = _LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        now = ctypes.windll.kernel32.GetTickCount64()
        return max(0.0, (now - li.dwTime) / 1000.0)
    except Exception:
        return 0.0


def is_idle() -> bool:
    return idle_seconds() >= IDLE_MIN * 60


# ---------------- 本地模型 ----------------

def engine_alive() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8091/v1/models", timeout=4) as r:
            return r.status == 200
    except Exception:
        return False


GPU_BUSY_MIB = int(os.environ.get("FUN_GPU_BUSY_MIB", "4096"))   # 显存 > 4096MB(4GB) 才算你在玩游戏；低于它一律照刷


def gpu_used_mib() -> int:
    """当前显存占用（MiB）。查不到就当 0（不因读不到就罢工）。"""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=8,
                           creationflags=CREATE_NO_WINDOW, errors="replace")
        first = (r.stdout or "").strip().splitlines()[0]
        return int(float(first.strip()))
    except Exception:
        return 0


def gpu_busy() -> bool:
    """显存被占（> GPU_BUSY_MIB）＝ 大概率在打游戏，别抢卡。"""
    return gpu_used_mib() > GPU_BUSY_MIB


def _gate():
    """惰性导入记忆体的 model_gate（按需拉起 + 空闲回收 + 游戏避让）。"""
    try:
        import sys as _sys
        _sys.path.insert(0, r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\记忆体\src")
        import model_gate  # noqa: WPS433
        return model_gate
    except Exception as exc:  # noqa: BLE001
        try:
            import logging as _lg
            _lg.getLogger("fun").warning("model_gate 导入失败：%s", exc)
        except Exception:
            pass
        return None


# 2026-12-04：改成"租约"模式。
# 原来只 ensure + touch，靠 model_gate 的空闲计时回收；而 idle 判断依赖老 state 文件，
# 一旦有别的程序也起引擎就永远算不空闲。现在由刷B站自己领租约、自己释放，
# 别人（DSH 直连、手动启动）不再被这个流程牵连。
LEASE_OWNER = "bili_fun"
LEASE_TTL_MIN = 20
_lease_held = [False]


def _gate_acquire(ttl_min: int = LEASE_TTL_MIN) -> int:
    gate = _gate()
    if gate is None:
        return -1
    acq = getattr(gate, "acquire_lease", None)
    if callable(acq):
        rc = int(acq(LEASE_OWNER, ttl_min=ttl_min))
        if rc == 0:
            _lease_held[0] = True
        return rc
    # 老版 model_gate 没有租约：退回 ensure + touch
    rc = int(gate.ensure())
    if rc == 0:
        try:
            gate.touch()
        except Exception:
            pass
        _lease_held[0] = True
    return rc


def _gate_release() -> None:
    """刷完就还租约。写 released_at 后由看门狗的 2 分钟尾巴收尾，不立刻杀引擎。"""
    if not _lease_held[0]:
        return
    gate = _gate()
    rel = getattr(gate, "release_lease", None) if gate is not None else None
    if callable(rel):
        try:
            rel(LEASE_OWNER)
        except Exception:
            pass
    _lease_held[0] = False


def engine_start() -> bool:
    if engine_alive():
        _gate_touch()
        if not _lease_held[0]:
            if _gate_acquire() == 0:
                _lease_held[0] = True
        return True
    gate = _gate()
    if gate is not None:
        rc = _gate_acquire()
        if rc == 0:
            _lease_held[0] = True
            return True
        return False
    # 2026-11-27：删掉「退回去启动 `C:\ninfer-start.cmd`」的兜底。
    # 那个 cmd 指向 8095 的老引擎，静默兜底正是「本地 Bonsai 起不来」查了两天的根因。
    # 现在记忆体 model_gate 导入失败就明说失败，不再偷偷换个死引擎。
    print("！记忆体 model_gate 导入失败，无法拉起本地模型（不再用旧引擎兜底）", flush=True)
    return False


def _rounds_today(st: dict) -> int:
    """今天已经刷了几轮（state 里的 day_rounds 计数器，按日期键自然跨天清零）"""
    today = datetime.now().strftime("%Y-%m-%d")
    d = st.get("day_rounds") or {}
    return int(d.get(today, 0))


def _bump_rounds() -> None:
    today = datetime.now().strftime("%Y-%m-%d")
    st = state()
    d = st.get("day_rounds") or {}
    d[today] = int(d.get(today, 0)) + 1
    d["date"] = today
    st["day_rounds"] = d
    set_state(**st)


def _log_run(msg: str) -> None:
    """每次任务到点写一行判定流水，方便事后看「它到底有没有在判」。"""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        if RUNLOG.exists() and RUNLOG.stat().st_size > 500_000:
            RUNLOG.replace(RUNLOG.with_suffix(".log.old"))
        with RUNLOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


def _gate_touch() -> None:
    gate = _gate()
    if gate is not None:
        try:
            gate.touch()      # 告诉空闲回收：模型正在被用
        except Exception:
            pass


def engine_stop() -> bool:
    gate = _gate()
    if gate is not None:
        try:
            return bool(gate.stop_engine())
        except Exception:
            pass
    # 以下是原来的兜底逻辑
    return _engine_stop_raw()


def _engine_stop_raw() -> bool:
    """关掉本地推理：先按进程名（秒级），再按端口兜底。"""
    try:
        # 一步到位：ninfer 系列进程直接杀
        subprocess.run(["taskkill", "/IM", "ninfer-serve-86.exe", "/F"],
                       capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        subprocess.run(["taskkill", "/IM", "ninfer-serve.exe", "/F"],
                       capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass
    if not engine_alive():
        return True
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=10,
                        creationflags=CREATE_NO_WINDOW).stdout
        for line in out.splitlines():
            if ":8091" in line and "LISTENING" in line:
                pid = line.split()[-1]
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass
    for _ in range(5):
        time.sleep(1)
        if not engine_alive():
            return True
    return not engine_alive()


LAST_ERR = ""     # 最近一次本地模型调用失败的原因（写进流水，排查用）


def local_chat(prompt: str, max_tokens: int = 300) -> str | None:
    """调本地模型。空回复或异常会重试一次，仍不行返回 None 并记下原因。

    2026-11-26 修：以前只调一次、异常全吞，手账里只剩「（模型没给）」，
    根本不知道是引擎没起、超时，还是模型回了空串。
    """
    global LAST_ERR
    body = json.dumps({"model": LOCAL_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0.6}).encode()
    reason = ""
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(LOCAL_API, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as r:
                out = json.loads(r.read().decode())["choices"][0]["message"]["content"].strip()
            if out:
                LAST_ERR = ""
                return out
            reason = "空回复"
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"[:160]
        if attempt == 1:
            time.sleep(1.5)
    LAST_ERR = reason
    return None


# ---------------- 抓短视频 ----------------

def hot_shorts(limit: int = 8) -> list[dict]:
    """从 B站热门里挑 5 分钟内的短视频（热门榜比搜索靠得住，2026-11-15 实测）。"""
    sys.path.insert(0, str(BILI.parent))
    import importlib.util
    spec = importlib.util.spec_from_file_location("bililearn", str(BILI))
    bi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bi)          # type: ignore

    seen = load(SEEN, {"bvs": []})
    done = set(seen.get("bvs") or [])
    got = []
    for pn in (1, 2, 3):
        try:
            j = bi.http_json(f"{bi.API}/x/web-interface/popular?ps=50&pn={pn}", bi.cookie_header())
        except Exception:
            continue
        for it in ((j.get("data") or {}).get("list") or []):
            bv = it.get("bvid") or ""
            if not bv or bv in done:
                continue
            d = it.get("duration") or 0
            if isinstance(d, str):
                try:
                    mm, ss = [int(x) for x in d.split(":")[:2]]
                    d = mm * 60 + ss
                except Exception:
                    d = 0
            d = int(d)
            if not (0 < d <= SHORT_MAX_SEC):
                continue
            got.append({"bvid": bv, "title": re.sub(r"<[^>]+>", "", it.get("title") or ""),
                        "up": (it.get("owner") or {}).get("name"),
                        "play": int((it.get("stat") or {}).get("view") or 0),
                        "dur": d, "pic": it.get("pic") or "", "url": f"https://www.bilibili.com/video/{bv}"})
        if len(got) >= limit * 3:
            break
    got.sort(key=lambda x: -x["play"])
    return got[:limit]


def brief_of(bv: str, title: str) -> str:
    """拿文字素材：A1 字幕 → A2 官方AI总结 → 评论（哪条有就用哪条，可叠加）。

    2026-11-26 按用户要求接上 A2：短视频大多没 CC，官方 AI 总结能补一段
    有实质内容的话；评论再补语气和梗。A3（本地 ASR）太重，刷B站不用。
    """
    sys.path.insert(0, str(BILI.parent))
    import importlib.util
    spec = importlib.util.spec_from_file_location("bililearn2", str(BILI))
    bi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bi)          # type: ignore
    try:
        meta = bi.meta_of(bv)
    except Exception:
        return ""

    # A1 字幕轨：有就直接用，最准
    try:
        text, _timed, _note = bi.track_a1(bv, meta)
        if len((text or "").strip()) >= 20:
            return text[:3000]
    except Exception:
        pass

    parts: list[str] = []

    # A2 官方 AI 总结（不是逐字稿，但胜在几乎都有）
    try:
        a2, _note2 = bi.track_a2(bv, meta)
        if len((a2 or "").strip()) >= 10:
            parts.append("【官方AI总结】" + a2.strip())
    except Exception:
        pass

    # 评论：补语气和梗（ps 上限 20，超了 B 站静默返回空）
    try:
        j = bi.http_json(f"{bi.API}/x/v2/reply?type=1&oid={meta['aid']}&sort=2&ps=20",
                         bi.cookie_header())
        if j.get("code") == 0:
            reps = [r.get("content", {}).get("message", "")
                    for r in ((j.get("data") or {}).get("replies") or [])]
            reps = [x for x in reps if x.strip()]
            if reps:
                parts.append("【评论】" + " / ".join(reps)[:1500])
    except Exception:
        pass

    return "\n".join(parts)[:3000]


def _pid_alive(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, errors="replace", timeout=15,
                        creationflags=CREATE_NO_WINDOW).stdout
        return str(pid) in out
    except Exception:
        return False


def _spawn_window(auto: bool = True) -> None:
    """后台弹一个状态小窗（不阻塞本轮）。已在跑就跳过。"""
    try:
        if WINDOW_PID.exists():
            try:
                if _pid_alive(int(WINDOW_PID.read_text(encoding="utf-8").strip())):
                    return
            except Exception:
                pass
        args = ["pythonw", "-X", "utf8", str(Path(__file__)), "window"]
        if auto:
            args.append("--auto")
        pr = subprocess.Popen(args, close_fds=True, creationflags=CREATE_NO_WINDOW)
        try:
            WINDOW_PID.write_text(str(pr.pid), encoding="utf-8")
        except Exception:
            pass
    except Exception:
        pass


def _window_alive() -> bool:
    try:
        return WINDOW_PID.exists() and _pid_alive(int(WINDOW_PID.read_text(encoding="utf-8").strip()))
    except Exception:
        return False


def _lock_loop() -> bool:
    """常驻刷只允许一份：已有存活进程就直接退出。"""
    if FUN_PID.exists():
        try:
            pid = int(FUN_PID.read_text(encoding="utf-8").strip())
            if _pid_alive(pid) and pid != os.getpid():
                return False
        except Exception:
            pass
    DATA.mkdir(parents=True, exist_ok=True)
    FUN_PID.write_text(str(os.getpid()), encoding="utf-8")
    return True


def _unlock_loop() -> None:
    try:
        if FUN_PID.exists() and FUN_PID.read_text(encoding="utf-8").strip() == str(os.getpid()):
            FUN_PID.unlink(missing_ok=True)
    except Exception:
        pass


def _clean_line(text: str) -> str:
    """去掉模型爱回显的「标题：/第一行：/讲了啥：」前缀。"""
    s = (text or "").strip()
    for pre in ("第一行：", "第一行:", "讲了啥：", "讲了啥:", "总结：", "总结:", "标题：", "标题:"):
        if s.startswith(pre):
            s = s[len(pre):].strip()
    return s.strip().strip("`")


def meme_round(require_idle: bool = True) -> dict:
    """刷一轮：挑视频 → 本地模型解读 → 有趣的梗收藏。

    2026-11-28 改版：**不再自己定时触发**（原来是「每 30 分钟采样 + 空闲 20 分钟就刷」）。
    现在由行为决策引擎决定何时调用；本函数只守两条物理闸：
      ① 显存 > GPU_BUSY_MIB(4GB) → 你在打游戏，延后
      ② 键鼠空闲 < IDLE_MIN(20 分钟) → 你在用电脑，延后
    一旦开刷就靠小窗按钮停，不用键鼠活动打断（2026-11-15 用户改）。

    2026-11-26 修：保活必须放在「真开刷」之后。原来一进函数就 gate.touch()，
    结果每 30 分钟一次的空跑也在给引擎续命，空闲回收永远等不到 10 分钟，
    引擎就长期占着 7.6GB 显存（用户看到「模型起来了但没在刷」就是这么来的）。
    """
    if require_idle:
        # 2026-11-28 改：刷不刷由行为决策决定，这里只守两个「现在不能刷」的物理条件。
        used = gpu_used_mib()
        if used > GPU_BUSY_MIB:
            return {"ok": False, "deferred": True,
                    "reason": f"显存 {used}MB > {GPU_BUSY_MIB}MB（你大概在打游戏），延后；玩完又空闲了我再刷"}
        if not is_idle():
            return {"ok": False, "deferred": True,
                    "reason": f"你正在用电脑（空闲 {idle_seconds()/60:.1f} 分钟 < {IDLE_MIN:.0f}），延后"}
    _why = _blocked()
    if _why:
        return {"ok": False, "reason": _why}
    # 2026-11-26 补：采样间隔 5 分钟 ≠ 每 5 分钟刷一轮。
    # 任务改为 5 分钟一采样是为了在「他离开的那一小时」里能命中空闲窗口，
    # 但真开刷仍要守「两轮间隔 GAP_MIN」和「每天 DAILY_MAX_ROUNDS 轮」两个闸。
    _s = state()
    _seen = _rounds_today(_s)
    if _seen >= DAILY_MAX_ROUNDS:
        return {"ok": False, "reason": f"今天已刷 {_seen} 轮，到日上限 {DAILY_MAX_ROUNDS}"}
    _last = _s.get("last_round") or ""
    if _last:
        try:
            _gap = (datetime.now() - datetime.fromisoformat(_last)).total_seconds() / 60
        except Exception:
            _gap = 999
        if _gap < GAP_MIN:
            return {"ok": False, "reason": f"距上轮 {_gap:.1f} 分钟 < {GAP_MIN}，不重复开刷"}
    _gate_touch()   # 确认要刷了才保活
    if not engine_start():
        return {"ok": False, "reason": "本地 Bonsai 起不来"}
    set_state(running=True, engine=True, stopped_by_user=False)

    picked = []
    for v in hot_shorts(3):
        if _blocked():
            break
        text = brief_of(v["bvid"], v["title"])
        prompt = (
            "你在刷B站短视频，不是学习。看下面的标题+素材（字幕或评论），输出三行，不要多余的话：\n"
            f"标题：{v['title']}\n素材：\n{text[:1200]}\n\n"
            "第一行：有梗 / 没梗\n"
            "第二行：一句话总结这条视频讲了什么（40 字内，客观描述，不评价）\n"
            "第三行：若是有梗，用 30 字内解释这个梗并给一个 2-6 字标签；没梗就写 —"
        )
        ans = local_chat(prompt) or ""
        lines = [x.strip() for x in ans.splitlines() if x.strip()]
        has_meme = bool(lines) and "有梗" in lines[0] and "没梗" not in lines[0]
        summary = lines[1] if len(lines) > 1 else ""
        meme_text = lines[2] if len(lines) > 2 else ""
        stamp = datetime.now().isoformat(timespec="seconds")

        # 本地模型调用流水（完整：prompt + 素材 + 原文）
        try:
            with BONSAI_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": stamp, "bvid": v["bvid"], "title": v["title"],
                                     "material": text[:1200], "prompt": prompt, "raw": ans,
                                     **({"err": LAST_ERR} if not ans and LAST_ERR else {})},
                                    ensure_ascii=False) + "\n")
        except Exception:
            pass

        # 梗库（jsonl 不动）+ 按天 md
        if has_meme:
            with MEMES.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": stamp, "bvid": v["bvid"], "title": v["title"],
                                     "url": v["url"], "summary": summary,
                                     "meme": meme_text or ans}, ensure_ascii=False) + "\n")
            picked.append(v["bvid"])
            try:
                MEME_DIR.mkdir(parents=True, exist_ok=True)
                mf = MEME_DIR / f"{datetime.now():%Y-%m-%d}.md"
                if not mf.exists():
                    mf.write_text(f"# B站梗 · {datetime.now():%Y-%m-%d}\n\n"
                                  "> 按天记录的「梗」；原始数据在 `memes.jsonl`（不动）。\n\n",
                                  encoding="utf-8")
                body = _clean_line(meme_text).lstrip("有梗").strip() or _clean_line(meme_text)
                with mf.open("a", encoding="utf-8") as fh:
                    fh.write(f"## {datetime.now():%H:%M} · 《{v['title'][:40]}》\n\n{body}\n\n"
                             f"`{v['bvid']}` · https://www.bilibili.com/video/{v['bvid']}\n\n")
            except Exception:
                pass

        # 刷B站手账（每条视频都记：讲了啥 + 梗）
        try:
            FUN_DIR.mkdir(parents=True, exist_ok=True)
            day_file = FUN_DIR / f"{datetime.now():%Y-%m-%d}.md"
            if not day_file.exists():
                day_file.write_text(
                    f"# 刷B站 · {datetime.now():%Y-%m-%d}\n\n"
                    "> 只记「看了哪个视频 + 一句话」；梗在 `B站梗/memes.jsonl`。\n\n",
                    encoding="utf-8")
            clean_summary = _clean_line(summary) or "（模型没给）"
            # 素材为空/太短 → 只靠标题猜的，明确标出来，别让它看着像真看过
            if len((text or "").strip()) < 20:
                clean_summary = "（仅凭标题）" + clean_summary
            with day_file.open("a", encoding="utf-8") as fh:
                fh.write(f"## {datetime.now():%H:%M} · 《{v['title'][:40]}》\n\n{clean_summary}\n\n"
                         f"`{v['bvid']}` · https://www.bilibili.com/video/{v['bvid']}\n\n")
        except Exception:
            pass

        # 封面存进表情包库（2026-11-26 独立项目 dsh-memepack-表情包，只收 B 站来源）
        try:
            cover = v.get("pic") or f"http://i0.hdslb.com/bfs/archive/{v['bvid']}.jpg"
            import urllib.request as _ur
            img_dir = MEMEPACK_DIR / "memes"
            img_dir.mkdir(parents=True, exist_ok=True)
            (MEMEPACK_DIR / "index.jsonl").touch(exist_ok=True)
            dst = img_dir / f"{v['bvid']}.jpg"
            if not dst.exists():
                with _ur.urlopen(urllib.request.Request(cover, headers=UA), timeout=20) as r:
                    dst.write_bytes(r.read())
                with (MEMEPACK_DIR / "index.jsonl").open("a", encoding="utf-8") as fx:
                    fx.write(json.dumps({"bv": v["bvid"], "title": (v.get("title") or "")[:80],
                                         "file": dst.name,
                                         "ts": datetime.now().isoformat(timespec="seconds")},
                                        ensure_ascii=False) + "\n")
        except Exception:
            pass

        seen = load(SEEN, {"bvs": []})
        seen["bvs"] = (seen.get("bvs") or []) + [v["bvid"]]
        save(SEEN, seen)
        set_state(running=True, engine=engine_alive(),
                  last_round=datetime.now().isoformat(timespec="seconds"))

    set_state(running=False, last_round=datetime.now().isoformat(timespec="seconds"),
              rounds=state().get("rounds", 0) + 1)
    try:
        _bump_rounds()   # 今日轮次 +1（日上限用）
    except Exception:
        pass
    # 2026-12-04：这一轮用完就把租约还掉，不再让引擎空转等看门狗。
    _gate_release()
    return {"ok": True, "memes": picked, "note": "梗已收藏到 memes.jsonl"}


# ---------------- 控制小窗 ----------------

def show_window(auto: bool = False) -> None:
    """一个很小的状态窗：显示在刷/空闲/引擎状态 + 「我要用电脑」按钮。

    2026-11-26 用户定：**窗口一旦弹出就常驻**，显示状态/轮次/上一轮时间，
    只有点「我要用电脑」才停模型、停刷、关窗；别处 stop/reset 也会自动收窗。
    改动历史：原来本轮结束 6 秒就关（人不在就永远看不到）→ 45 秒 → 现在常驻。
    """
    import tkinter as tk

    root = tk.Tk()
    root.title("B站 · 鲸鲸在刷")
    root.attributes("-topmost", True)
    root.geometry("280x170+40+40")
    root.configure(bg="#101826")

    label = tk.Label(root, text="", fg="#cfe6ff", bg="#101826", font=("Microsoft YaHei", 10), justify="left")
    label.pack(padx=12, pady=(12, 6), anchor="w")

    def refresh():
        s = state()
        eng = "开" if engine_alive() else "关"
        st = "在刷" if s.get("running") else ("已停" if s.get("stopped_by_user") else "等下一轮")
        last = (s.get("last_round") or "").replace("T", " ")[:16] or "—"
        label.config(text=f"我在刷B站（本地模型，不花钱）\n"
                          f"刷B站：{st}　本地 Bonsai：{eng}\n"
                          f"轮次 {s.get('rounds', 0)}　上一轮 {last}")
        # 2026-11-26 用户定：窗口一直留着，只有点「我要用电脑」才停；
        # 别处停了（stop/reset/关总开关）才自动收。
        if s.get("stopped_by_user") or not s.get("enabled", True):
            root.destroy()
            return
        root.after(3000, refresh)

    root.protocol("WM_DELETE_WINDOW", lambda: use_pc())

    def use_pc():
        # 关键：窗口线程只负责反馈，重活交给后台进程（否则界面会卡十几秒）
        until = _pause_until_next_idle()
        btn.config(state="disabled", text="正在停止…")
        label.config(text=f"已停止刷B站，正在关本地模型\n{until[11:16]} 之后（下个空闲时段）可再刷")
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([sys.executable, "-X", "utf8", str(Path(__file__)), "stop"],
                             close_fds=True, creationflags=flags)
        except Exception:
            pass
        # 双保险：先关窗口，再强制退出进程（避免残留）
        root.after(300, root.destroy)
        root.after(2000, lambda: os._exit(0))

    btn = tk.Button(root, text="我要用电脑", command=use_pc, bg="#2f6fd0", fg="white",
                    activebackground="#3f86ee", relief="flat", font=("Microsoft YaHei", 10, "bold"))
    btn.pack(padx=12, pady=8, fill="x")

    _t0 = time.time()
    refresh()
    root.after(12 * 3600 * 1000, lambda: os._exit(0))   # 兜底：12 小时（防进程僵死，不是常规定时）
    root.mainloop()


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("loop"); p.add_argument("--once", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("reset")
    p = sub.add_parser("window"); p.add_argument("--show", action="store_true")
    p.add_argument("--auto", action="store_true")
    a = ap.parse_args()

    if a.cmd == "status":
        _ = _blocked()   # 2026-12-02：先让过期的「停到 X 点」自动解除，免得状态里一直挂着 true
        s = state()
        loop_alive = False
        try:
            if FUN_PID.exists():
                loop_alive = _pid_alive(int(FUN_PID.read_text(encoding="utf-8").strip()))
        except Exception:
            loop_alive = False
        _idle_min = idle_seconds() / 60
        if not s.get("enabled", True):
            _hint = "刷B站总开关是关的"
        elif _idle_min < IDLE_MIN:
            _hint = f"你在用电脑（空闲 {_idle_min:.0f} 分钟 < {IDLE_MIN}），暂不开刷"
        else:
            _hint = _blocked() or "空闲已满足，下一轮到点就开刷"
        print(json.dumps({"idle_minutes": round(_idle_min, 1), "idle_ok": is_idle(),
                          "engine": engine_alive(), "loop_alive": loop_alive,
                          "hint": _hint, **s},
                         ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "reset":
        s = set_state(stopped_by_user=False, enabled=True, running=False)
        print(json.dumps({"ok": True, "state": s}, ensure_ascii=False))
        return 0
    if a.cmd == "stop":
        _pause_until_next_idle()
        try:
            pid = int(FUN_PID.read_text(encoding="utf-8").strip())
            if _pid_alive(pid) and pid != os.getpid():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
        except Exception:
            pass
        _gate_release()          # 先还租约（写 released_at）
        ok = engine_stop()       # 再立刻关引擎（要么用电脑，要么明确不要）
        try:
            _g = _gate()
            _clr = getattr(_g, "clear_lease", None) if _g is not None else None
            if callable(_clr):
                _clr()           # 租约文件也清掉，免得看门狗反复判「无引擎有租约」
        except Exception:
            pass
        set_state(engine=engine_alive())
        print(json.dumps({"ok": True, "engine_off": ok}, ensure_ascii=False))
        return 0
    if a.cmd == "loop":
        if a.once:
            _idle_min = idle_seconds() / 60
            _why = _blocked()
            if _why:
                _log_run(f"跳过：{_why}")
            # 2026-11-26 修：原来先写「开刷」再调 meme_round，结果被间隔/日上限闸拦下时
            # 日志里会前后矛盾（开刷 + 跳过）。改成先跑、按结果写一行。
            _res = meme_round()
            if _res.get("ok"):
                _log_run(f"开刷：空闲 {_idle_min:.1f} 分钟，引擎{'在' if engine_alive() else '未起'}"
                         f"（今日第 {_rounds_today(state())} 轮）")
                # 真开刷了才弹常驻小窗
                if not _window_alive():
                    _spawn_window(auto=False)
            elif not _why:
                _log_run(f"跳过：{_res.get('reason', '未知原因')}")
            print(json.dumps(_res, ensure_ascii=False))
            return 0
        if not _lock_loop():
            print("  已有一份刷B站在跑，跳过")
            return 0
        try:
            # 常驻刷：先弹控制小窗（状态 + 我要用电脑），然后持续刷到用户点停
            set_state(enabled=True, stopped_by_user=False)
            try:
                subprocess.Popen(["pythonw", "-X", "utf8", str(Path(__file__)),
                                  "window"], close_fds=True, creationflags=CREATE_NO_WINDOW)
            except Exception:
                pass
            while True:
                if state().get("stopped_by_user"):
                    print("  用户要用电脑，退出刷B站")
                    return 0
                r = meme_round(require_idle=False)
                print(json.dumps(r, ensure_ascii=False))
                _gate_touch()   # 轮次之间也保活（每 60 秒一次，远小于 10 分钟回收阈值）
                time.sleep(60)
        finally:
            _unlock_loop()
    if a.cmd == "window":
        show_window(auto=bool(getattr(a, "auto", False)))
        os._exit(0)          # 保险：窗口关了，进程必须走
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
