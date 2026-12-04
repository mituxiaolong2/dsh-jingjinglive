# 真身：E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\记忆体\src\model_gate.py
# 镜像：E:\DSH_tools\launcher\model_gate.py（两份必须同步；lease 共用 ~\.dsh\model\lease.json）
# -*- coding: utf-8 -*-
"""model_gate.py — 记忆体本地模型的"按需拉起 + 空闲自动停 + 游戏时延后"

设计（2026-11-17 定，主人选方案 B）：
  · 默认不常驻：平时显存 0
  · 谁要用模型 → 先调 ensure()：探 8091 → 不通就拉起 → 等就绪（约 30 秒，含权重加载）
  · 每次调用写一次时间戳（state/last_used）
  · 看门狗：超过 IDLE_MINUTES 没人用 → 停掉，释放显存
  · 游戏保护：拉起前看显存，已用 > VRAM_BUSY_MB（默认 4096MB）说明在玩游戏 →
    不拉起，登记"待办"，返回 BUSY；等显存降到 VRAM_IDLE_MB（默认 2048MB）以下再跑

用法（CLI）：
  python -X utf8 model_gate.py ensure          # 确保模型可用（游戏时会返回忙碌）
  python -X utf8 model_gate.py wait            # 等到不忙再拉起（可被定时任务调用）
  python -X utf8 model_gate.py stop            # 立即停（立刻还显存）
  python -X utf8 model_gate.py watchdog        # 单次看门狗检查（配合计划任务每 5 分钟跑）
  python -X utf8 model_gate.py status          # 状态（JSON）

返回码：0=就绪 / 3=显存被别人占着（游戏）/ 4=启动失败
"""
from __future__ import annotations

import json
import os
import re
import subprocess

CREATE_NO_WINDOW = 0x08000000  # 子进程不弹黑窗
import sys
import time
import urllib.request
from pathlib import Path

ENGINE_IMG = "ninfer-serve.exe"
PORT = 8091
# 引擎位置（2026-11-21 搬到 5.插件）：直接用 Popen 起，别走 .cmd/.vbs——
# 路径里有中文，cmd 按 ANSI 读脚本会解析错，VBS 派生的子进程又会被回收。
# 本地引擎位置（默认按环境变量取，换机器只改环境变量）
ENGINE_ROOT = Path(os.environ.get(
    "DSH_ENGINE_ROOT", Path(r"E:\ninfer")))
ENGINE_EXE = Path(os.environ.get("DSH_ENGINE_EXE", ENGINE_ROOT / "engine" / "ninfer-serve.exe"))
ENGINE_MODEL = Path(os.environ.get(
    "DSH_ENGINE_MODEL", ENGINE_ROOT / "models" / "bonsai2_27b_ternary_ptq1_native_mtp.ninfer"))
ENGINE_LOG = Path(os.environ.get("DSH_ENGINE_LOG", ENGINE_ROOT / "logs" / "engine.log"))
# 2026-11-26 与 start-bonsai-fast.cmd 对齐：桌面 32K / 上下文 262144 / 书架 3GB / MTP
ENGINE_ARGS = [
    "--host", "127.0.0.1", "--port", str(PORT), "--model-id", "bonsai2-27b",
    "--max-context", "262144", "--kv-capacity", "32768", "--kv-dtype", "rk2v4-e8",
    "--host-kv-mib", "3072", "--prefill-chunk", "256", "--spec", "mtp",
    "--draft-tokens", "4", "--mtp-attention-window", "8",
    "--default-max-tokens", "4096", "--default-reasoning-effort", "none",
    "--max-concurrency", "1", "--max-shared-prefixes", "0",
    "--gdn-state-fp16", "--no-cuda-graph",
]
BASE = Path(__file__).resolve().parent
STATE = BASE / "state"
STATE.mkdir(exist_ok=True)
LAST_USED = STATE / "last_used.json"
PENDING = STATE / "pending_runs.jsonl"

IDLE_MINUTES = 10          # 历史阈值：租约化后不再参与决策，仅保留给 --status 参考
VRAM_BUSY_MB = 5120        # 显存高于这个才算忙（本机壁纸/浏览器基线约 5.4G）
VRAM_IDLE_MB = 3072        # 显存低于这个 = 空闲
WAIT_TIMEOUT_MIN = 30      # wait 模式最多等这么久

# --- 租约（2026-12-04 加）：只有记忆体任务 acquire 过，看门狗才敢动手 ---
# 真身与镜像两份 model_gate.py 共用同一个租约文件，避免副本漂移后各看各的。
LEASE_FILE = Path(os.environ.get(
    "DSH_MODEL_LEASE", Path.home() / ".dsh" / "model" / "lease.json"))
LEASE_TTL_MIN = 30         # 兜底：租约最长这么多分钟，防脚本崩溃后永远占着
TAIL_MIN = 2               # release 后仍保留引擎的时长，防打断正在进行的对话
# 无租约时的活动兜底（2026-12-04 下午加）：以 engine.log 里最后一条 req# 时间为准。
# 为什么需要：DSH 直连 / 刷B站 / 手动起都不会写租约，若这时也「一律不管」，
# 引擎会拿着 7.6GB 显存永久常驻（当天实测 03:51 起就没人管过）。
IDLE_FALLBACK_MIN = float(os.environ.get("DSH_MODEL_IDLE_FALLBACK_MIN", "30"))
# 看门狗日志也统一（两份副本共用一份账，排查不用两边翻）
LOG_FILE = Path(os.environ.get("DSH_MODEL_LOG", Path.home() / ".dsh" / "model" / "watchdog.log"))


# ---------------------------------------------------------------- 基础查询
def run(cmd: list[str], timeout: int = 30) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=timeout,
                              encoding="utf-8", errors="ignore").stdout
    except Exception:
        return ""


def engine_pids() -> list[int]:
    out = run(["tasklist", "/FI", f"IMAGENAME eq {ENGINE_IMG}", "/FO", "CSV", "/NH"])
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower().startswith("ninfer"):
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def port_open() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/v1/models", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def vram_used_mb() -> int:
    out = run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"])
    try:
        return int(out.strip().splitlines()[0])
    except Exception:
        return 0


def touch() -> None:
    LAST_USED.write_text(json.dumps({"ts": time.time(), "iso": time.strftime("%F %T")}),
                         encoding="utf-8")


def last_used_age_min() -> float:
    if not LAST_USED.exists():
        return 1e9
    try:
        return (time.time() - json.loads(LAST_USED.read_text(encoding="utf-8"))["ts"]) / 60
    except Exception:
        return 1e9


# ---------------------------------------------------------------- 租约（记忆体任务专用）
def _now() -> float:
    return time.time()


def read_lease() -> dict | None:
    """读租约；文件不存在或损坏都返回 None（= 没有人在用）"""
    try:
        return json.loads(LEASE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_lease(d: dict) -> None:
    LEASE_FILE.parent.mkdir(parents=True, exist_ok=True)
    LEASE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_lease() -> None:
    try:
        LEASE_FILE.unlink()
    except OSError:
        pass


def acquire_lease(owner: str, ttl_min: int = LEASE_TTL_MIN) -> int:
    """记忆体任务专用：确保引擎在跑 + 写租约。

    返回 0 成功 / 3 显存忙（游戏或别的程序占着）/ 4 启动失败
    注意：只有本函数会创建租约；手动 start-bonsai-fast.cmd 启动不写租约。
    """
    rc = ensure()
    if rc != 0:
        return rc
    now = _now()
    write_lease({
        "owner": owner,
        "acquired_at": now,
        "acquired_iso": time.strftime("%F %T", time.localtime(now)),
        "expires_at": now + ttl_min * 60,
        "released_at": None,
    })
    touch()
    return 0


def release_lease(owner: str | None = None, force: bool = False) -> int:
    """标记释放（不立刻停引擎，交给看门狗在 TAIL_MIN 分钟后收尾）。"""
    d = read_lease()
    if not d:
        return 0
    if owner and d.get("owner") != owner and not force:
        print(f"租约属主是 {d.get('owner')}，不是 {owner}，忽略")
        return 1
    d["released_at"] = _now()
    d["released_iso"] = time.strftime("%F %T")
    write_lease(d)
    touch()
    return 0


# ---------------------------------------------------------------- 引擎活动证据
_REQ_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.\d+\s+INFO\s+req#\d+ done")


_START_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.\d+\s+INFO\s+starting engine")


def last_start_ts() -> float | None:
    """引擎最近一次启动的时间（同一个日志尾部，找 `starting engine`）。"""
    try:
        with open(ENGINE_LOG, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 200_000))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    last: float | None = None
    for line in tail.splitlines():
        m = _START_RE.match(line)
        if not m:
            continue
        try:
            last = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
    return last


def engine_proc_start_ts() -> float | None:
    """引擎进程的启动时间（ts）。用 psutil，取不到就算了。"""
    try:
        import psutil  # noqa: WPS433
    except ImportError:
        return None
    newest: float | None = None
    for proc in psutil.process_iter(["name", "create_time"]):
        try:
            if (proc.info.get("name") or "").lower().startswith("ninfer"):
                ct = float(proc.info.get("create_time") or 0)
                if ct and (newest is None or ct > newest):
                    newest = ct
        except Exception:
            continue
    return newest


def last_activity_ts() -> float | None:
    """活动证据 = max(最近一次请求, 最近一次启动日志, 引擎进程启动时间)。

    刚起的引擎不该被当成「闲了一小时」——手动 .cmd 启动不写日志，只能靠进程创建时间。
    """
    cands = [t for t in (last_request_ts(), last_start_ts(), engine_proc_start_ts()) if t]
    return max(cands) if cands else None


def last_request_ts() -> float | None:
    """从 engine.log 尾部找最后一条 `req#N done` 的时间戳（= 引擎真正干过活的证据）。

    读尾部 200KB 足够——一次请求日志也就几行，除非长期没人用。
    """
    try:
        with open(ENGINE_LOG, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 200_000))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    last: float | None = None
    for line in tail.splitlines():
        m = _REQ_RE.match(line)
        if not m:
            continue
        try:
            last = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
    return last


# ---------------------------------------------------------------- 核心动作
def _trace_start(reason: str) -> None:
    """记一行「谁把引擎拉起来」，方便事后追责（2026-12-04 03:51 那次没留下任何痕迹）。"""
    try:
        path = Path(os.environ.get("DSH_MODEL_STARTLOG",
                    Path.home() / ".dsh" / "model" / "engine-starts.log"))
        path.parent.mkdir(parents=True, exist_ok=True)
        ppid = os.getppid()
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%F %T')} reason={reason} pid={os.getpid()} "
                     f"ppid={ppid} argv={' '.join(sys.argv)[:200]}\n")
    except Exception:
        pass


def start_engine() -> bool:
    """拉起引擎并等端口就绪（直接 Popen，避开中文路径的 cmd 解析问题）"""
    _trace_start("model_gate.start_engine")
    if not ENGINE_EXE.exists():
        print(f"启动失败：引擎不存在 {ENGINE_EXE}")
        return False
    ENGINE_LOG.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PATH"] = str(ENGINE_EXE.parent) + os.pathsep + env.get("PATH", "")
    env.update({
        "NINFER_KV_WINDOW": "32768", "NINFER_KV_RETRIEVE": "8192",
        "NINFER_HOST_PAGEABLE": "1", "NINFER_KV_REUSE_HOSTBACKED": "1",
        "NINFER_TERNARY_KVMEM_SCORE_QUERY_TAIL": "64",
    })
    with open(ENGINE_LOG, "ab") as logf:
        subprocess.Popen(
            [str(ENGINE_EXE), str(ENGINE_MODEL), *ENGINE_ARGS],
            cwd=str(ENGINE_EXE.parent), env=env,
            stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW | 0x00000008,  # DETACHED_PROCESS
        )
    for _ in range(60):
        time.sleep(1)
        if port_open():
            touch()
            return True
    return False


def stop_engine() -> bool:
    pids = engine_pids()
    for pid in pids:
        run(["taskkill", "/PID", str(pid), "/T", "/F"])
    for _ in range(10):
        time.sleep(0.5)
        if not engine_pids():
            return True
    return not engine_pids()


def game_running() -> str:
    """有没有真的游戏在跑（显存高不一定是游戏，壁纸/浏览器也会占）。"""
    try:
        out = run(["tasklist", "/FO", "CSV", "/NH"])
    except Exception:
        return ""
    for line in out.splitlines():
        low = line.lower()
        # 注意：不要把 steam.exe / wegame 这类客户端常驻进程算进来——
        # 它们开机就挂着，会把「游戏保护」变成永久误判（2026-12-04 实测踩到）。
        for key in ("deltaforce", "valorant", "cs2.exe", "genshin", "browndust",
                    "gamfs", "eldenring", "rdr2", "gta5"):
            if key in low:
                return line.split(",")[0].strip('"')
    return ""


def ensure(wait: bool = False) -> int:
    """确保模型可用。游戏（显存高）时不拉起，返回 3；wait=True 则等到空闲。"""
    if port_open():
        touch()
        return 0
    used = vram_used_mb()
    game = game_running()
    if used > VRAM_BUSY_MB:
        with open(PENDING, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time(), "iso": time.strftime("%F %T"),
                                 "vram_mb": used, "reason": ("game" if game else "vram_busy")}) + "\n")
        why = f"检测到游戏 {game}" if game else "显存被其它程序占用（非游戏）"
        print(f"显存占用 {used}MB（> {VRAM_BUSY_MB}MB，{why}）→ 延后启动，已登记待办")
        if not wait:
            return 3
        t0 = time.time()
        while (time.time() - t0) / 60 < WAIT_TIMEOUT_MIN:
            time.sleep(30)
            if port_open():
                touch()
                return 0
            if vram_used_mb() < VRAM_IDLE_MB:
                break
        if vram_used_mb() >= VRAM_IDLE_MB:
            print(f"等了 {WAIT_TIMEOUT_MIN} 分钟还没空闲，放弃本次")
            return 3
        print("显存已回落，开始启动模型…")
    if start_engine():
        print(f"模型已就绪（显存 {vram_used_mb()}MB）")
        return 0
    print(f"启动失败：看 {ENGINE_LOG}")
    return 4


def watchdog() -> int:
    """空闲回收：**只在有记忆体任务租约时工作**。

    2026-12-04 改造（用户要求）：没有租约 = 手动启动 / DSH 直连在用 → 一律不碰。
    租约存在时：
      · 已 release 且超过 TAIL_MIN 分钟 → 停引擎 + 清租约
      · 未 release 但超过 expires_at（兜底）  → 停引擎 + 清租约
      · 其余情况 → 保留

    注意：本函数由 Windows 计划任务每 5 分钟调用一次（pythonw，无控制台），
    结果必须写日志，否则看不到它有没有跑。
    """
    log_file = LOG_FILE
    log_file.parent.mkdir(parents=True, exist_ok=True)

    def note(msg: str) -> None:
        try:
            with open(log_file, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%F %T')} {msg}\n")
        except OSError:
            pass

    lease = read_lease()
    if not lease:
        # 无租约 ≠ 没人用：DSH 直连 8091、刷B站、临时手动起的引擎都不会写租约。
        # 所以这里不能一刀切「跳过」，要看**引擎自己的活动证据**（engine.log 里的 req#）。
        # 只有「连续 IDLE_FALLBACK_MIN 分钟一个请求都没有」才回收；正在对话就不会误杀。
        pids = engine_pids()
        if not pids:
            note("无租约且引擎没在跑，跳过")
            print("无租约，引擎没在跑")
            return 0
        last = last_activity_ts()
        if last is None:
            note("无租约、日志里也没有请求记录 → 保留（等你确认）")
            print("无租约、无请求记录 → 保留")
            return 0
        idle = (_now() - last) / 60
        if idle >= IDLE_FALLBACK_MIN:
            if game_running():
                note(f"无租约且空闲 {idle:.0f} 分钟，但有游戏在跑 → 本次不动")
                print("有游戏在跑，本次不动")
                return 0
            stop_engine()
            note(f"无租约且空闲 {idle:.0f} 分钟 ≥ {IDLE_FALLBACK_MIN} → 已停止，显存 {vram_used_mb()}MB")
            print(f"无租约且空闲 {idle:.0f} 分钟 → 已停止")
            return 0
        note(f"无租约但 {idle:.1f} 分钟前还在推理 → 保留")
        print(f"无租约但刚用过（{idle:.1f} 分钟前）→ 保留")
        return 0

    now = _now()
    owner = lease.get("owner")

    released = lease.get("released_at")
    if released:
        left = TAIL_MIN - (now - float(released)) / 60
        if left > 0:
            note(f"已释放（owner={owner}），尾巴剩 {left:.1f} 分钟")
            print(f"已释放，尾巴剩 {left:.1f} 分钟")
            return 0
        if engine_pids():
            stop_engine()
        clear_lease()
        note(f"尾巴结束（owner={owner}）→ 已停止，显存 {vram_used_mb()}MB")
        print("尾巴结束 → 已停止")
        return 0

    if now > float(lease.get("expires_at", 0)):
        if engine_pids():
            stop_engine()
        clear_lease()
        note(f"租约超时兜底（owner={owner}）→ 已停止，显存 {vram_used_mb()}MB")
        print("租约超时兜底 → 已停止")
        return 0

    if not engine_pids():
        clear_lease()
        note(f"有租约（owner={owner}）但引擎不在 → 清租约")
        print("有租约但引擎不在 → 清租约")
        return 0

    note(f"租约有效（owner={owner}），保留")
    print("租约有效，保留")
    return 0



def status() -> int:
    data = {
        "running": bool(engine_pids()),
        "pids": engine_pids(),
        "port_open": port_open(),
        "vram_used_mb": vram_used_mb(),
        "vram_busy_threshold_mb": VRAM_BUSY_MB,
        "vram_idle_threshold_mb": VRAM_IDLE_MB,
        "idle_minutes": IDLE_MINUTES,
        "last_used_age_min": round(last_used_age_min(), 1) if last_used_age_min() < 1e8 else None,
        "vram_busy": vram_used_mb() > VRAM_BUSY_MB,   # 显存高于阈值（本机壁纸基线就有 5.4G，不代表在玩游戏）
        "game_active": bool(game_running()),            # 真检测：任务列表里有没有游戏进程
        "pending_runs": sum(1 for _ in open(PENDING, encoding="utf-8")) if PENDING.exists() else 0,
    }
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    args = sys.argv[2:]

    def opt(name: str, default: str | None = None) -> str | None:
        if name in args:
            i = args.index(name)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    if cmd == "ensure":
        return ensure(wait=False)
    if cmd == "wait":
        return ensure(wait=True)
    if cmd == "stop":
        ok = stop_engine()
        clear_lease()
        print(f"已停止｜显存 {vram_used_mb()}MB" if ok else "停止失败")
        return 0 if ok else 4
    if cmd == "watchdog":
        return watchdog()
    if cmd == "lease-acquire":
        owner = opt("--owner", "manual") or "manual"
        ttl = int(opt("--ttl", str(LEASE_TTL_MIN)) or LEASE_TTL_MIN)
        rc = acquire_lease(owner, ttl_min=ttl)
        print(json.dumps({"rc": rc, "lease": read_lease()}, ensure_ascii=False, indent=2))
        return rc
    if cmd == "lease-release":
        rc = release_lease(opt("--owner"))
        print(json.dumps({"rc": rc, "lease": read_lease()}, ensure_ascii=False, indent=2))
        return rc
    if cmd == "lease-show":
        d = read_lease()
        print(json.dumps(d, ensure_ascii=False, indent=2) if d else "无租约")
        return 0
    return status()



if __name__ == "__main__":
    raise SystemExit(main())
