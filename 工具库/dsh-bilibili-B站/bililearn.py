#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bililearn.py —— B站内容学习 · 第一部分：能拿到视频 + 账号 + 三轨取稿 + 学习额度

设计三条线（2026-11-15 用户定）：
  ① 能力线：账号状态 / WBI 签名 → 字幕（A1）/ 搜索
  ② 取稿线：A1 字幕轨 → A2 官方AI文字 → A3 本地 ASR，**每一轨都写覆盖说明**
  ③ 额度线：API 学习额度（¥）+ 本地模型（无限）；每天最多 1–3 个视频

用法：
  python bililearn.py login --sessdata "xxx"     # 保存登录态（也可 --from-browser chrome）
  python bililearn.py whoami                     # 账号状态
  python bililearn.py search "关键词" --limit 10  # 搜高质量候选
  python bililearn.py read BVxxxx [--asr] [--force]   # 三轨制取稿
  python bililearn.py quota status               # 额度与今日学习进度
  python bililearn.py quota add --tier daily     # +1 日常（¥1）
  python bililearn.py quota add --tier reward    # +3 奖励（¥3）
  python bililearn.py quota add --tier hero      # +5 大功臣（¥5）
  python bililearn.py plan                       # 今天还能学几个
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess

CREATE_NO_WINDOW = 0x08000000  # 子进程不弹黑窗
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

HOME = Path.home()
DSH = HOME / ".dsh"
DATA = DSH / "bililearn"
DB = DATA / "bililearn.db"
COOKIE = DATA / "credential.json"
SESSION = DATA / "session.json"
USAGE = DSH / ".dshw-usage.json"
READINGS = DATA / "readings"
MEM = DSH / "memory"

API = "https://api.bilibili.com"
UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"),
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}

# 额度是"零食"不是钱：单位 = 碗（1 碗 = 1 个视频）
BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")

# 取稿三轨
TRACK_A1 = "A1-字幕轨"
TRACK_A2 = "A2-官方AI文字"
TRACK_A3 = "A3-本地ASR"


# ================= 基础 =================

def ensure() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    READINGS.mkdir(parents=True, exist_ok=True)


def db() -> sqlite3.Connection:
    ensure()
    con = sqlite3.connect(DB)
    con.execute("PRAGMA journal_mode=WAL")
    # 老库平滑迁移：readings 补 cost / tokens 两列
    cols = {r[1] for r in con.execute("PRAGMA table_info(readings)")}
    if cols and "cost" not in cols:
        con.execute("ALTER TABLE readings ADD COLUMN cost REAL DEFAULT 0")
        con.execute("ALTER TABLE readings ADD COLUMN tokens INTEGER DEFAULT 0")
        con.commit()
    if cols and "minutes" not in cols:
        con.execute("ALTER TABLE readings ADD COLUMN minutes REAL DEFAULT 0")
        con.commit()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS credential(
        k TEXT PRIMARY KEY, v TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS readings(
        bvid TEXT PRIMARY KEY, title TEXT, up TEXT, duration INTEGER,
        track TEXT, chars INTEGER, coverage TEXT, payload TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS bowls(
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, delta INTEGER, note TEXT);
    CREATE TABLE IF NOT EXISTS daygrant(day TEXT PRIMARY KEY, at TEXT);
    CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY, v TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS candidates(
        bvid TEXT PRIMARY KEY, title TEXT, up TEXT, duration INTEGER, play INTEGER,
        topic TEXT, pubdate INTEGER, picked TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS questions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, bvid TEXT, text TEXT, asked INTEGER DEFAULT 0, at TEXT);
    CREATE TABLE IF NOT EXISTS quota(
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, amount REAL, note TEXT);
    CREATE TABLE IF NOT EXISTS daycap(
        day TEXT PRIMARY KEY, cap INTEGER, at TEXT);
    CREATE TABLE IF NOT EXISTS daylog(
        day TEXT, bvid TEXT, track TEXT, at TEXT, PRIMARY KEY(day, bvid));
    """)
    return con


def sync_journal_cloud() -> None:
    """把手账同步到有道云（失败不影响写手账）。"""
    try:
        import subprocess as _sp
        _sp.run([sys.executable, "-X", "utf8",
                 r"E:\DSH_tools\launcher\journal_sync.py"],
                capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=180)
    except Exception:
        pass


def ledger(kind: str, text: str) -> None:
    """写进鲸鲸的哈希链（失败不影响主流程）。"""
    try:
        subprocess.run([sys.executable, "-X", "utf8",
                        r"E:\DSH_tools\launcher\whale_core.py",
                        "log", "--type", kind, "--text", text],
                       capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=60)
    except Exception:
        pass


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load_credential() -> dict:
    if not COOKIE.exists():
        return {}
    try:
        return json.loads(COOKIE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def cookie_header(c: dict | None = None) -> str:
    c = c if c is not None else load_credential()
    parts = []
    if c.get("sessdata"):
        parts.append(f"SESSDATA={c['sessdata']}")
    if c.get("bili_jct"):
        parts.append(f"bili_jct={c['bili_jct']}")
    if c.get("buvid3"):
        parts.append(f"buvid3={c['buvid3']}")
    return "; ".join(parts)


def http_json(url: str, cookie: str = "", timeout: int = 20) -> dict:
    headers = dict(UA)
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def bvid_of(target: str) -> str:
    m = BV_RE.search(target or "")
    if m:
        return m.group(1)
    raise SystemExit("  ❌ 不认识的 BV/URL")


# ================= ① 账号 / WBI 签名 =================

MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


def _mixin_key(img_key: str, sub_key: str) -> str:
    raw = img_key + sub_key
    return "".join(raw[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def wbi_keys(cookie: str = "") -> dict:
    """取 wbi_img（img_key/sub_key），带缓存 10 分钟。"""
    con = db()
    row = con.execute("SELECT v, at FROM credential WHERE k='wbi'").fetchone()
    if row:
        try:
            cached = json.loads(row[0])
            if time.time() - float(cached.get("at", 0)) < 600 and cached.get("img_key"):
                return cached
        except json.JSONDecodeError:
            pass
    j = http_json(f"{API}/x/web-interface/nav", cookie)
    d = j.get("data") or {}
    wi = (d.get("wbi_img") or {})
    # 匿名访问 nav 会返回 code=-101，但 data.wbi_img 依然可用 —— 不能因为 code 非 0 就放弃
    if not wi:
        raise RuntimeError(f"取 wbi 失败：{j.get('message')}")
    img = (wi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (wi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    out = {"img_key": img, "sub_key": sub, "at": time.time()}
    con.execute("INSERT OR REPLACE INTO credential(k,v,at) VALUES('wbi',?,?)",
                (json.dumps(out), now_iso()))
    con.commit()
    con.close()
    return out


def wbi_sign(params: dict, cookie: str = "") -> dict:
    """WBI 签名：参数排序 + mixin_key + w_rid/wts。"""
    import hashlib
    keys = wbi_keys(cookie)
    mixin = _mixin_key(keys["img_key"], keys["sub_key"])
    p = dict(params)
    p["wts"] = int(time.time())
    q = urllib.parse.urlencode(sorted(p.items()))
    p["w_rid"] = hashlib.md5((q + mixin).encode()).hexdigest()
    return p


def login_sessdata(sessdata: str = "", bili_jct: str = "", buvid3: str = "",
                   from_browser: str = "") -> int:
    """保存登录态。--from-browser 用 yt-dlp 的 cookie 导出能力补全。"""
    ensure()
    cred = load_credential()
    if from_browser:
        got = cookies_from_browser(from_browser)
        if not got:
            print(f"  ❌ 没从 {from_browser} 取到 B站 Cookie（浏览器没登录 / 需要关闭浏览器再试）")
            return 2
        cred.update(got)
    if sessdata:
        cred["sessdata"] = sessdata.strip()
    if bili_jct:
        cred["bili_jct"] = bili_jct.strip()
    if buvid3:
        cred["buvid3"] = buvid3.strip()
    if not cred.get("sessdata"):
        print("  ❌ 没有 SESSDATA：请 `login --sessdata <值>` 或 `login --from-browser chrome`")
        return 2

    COOKIE.write_text(json.dumps(cred, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        who = whoami(quiet=True)
    except Exception as exc:
        print(f"  ⚠️ 已保存，但验证失败：{type(exc).__name__}: {exc}")
        return 3
    if not who.get("isLogin"):
        print("  ⚠️ Cookie 已保存，但 B站说未登录（可能过期）")
        return 3
    print(f"  ✅ 已登录：{who.get('uname')}（UID {who.get('mid')}，等级 {who.get('level')}）")
    return 0


def cookies_from_browser(browser: str) -> dict:
    """用 yt-dlp 读浏览器 Cookie，只取我们需要的三个字段。"""
    ytdlp = _find_ytdlp()
    if not ytdlp:
        return {}
    try:
        cmd = [ytdlp, "--cookies-from-browser", browser, "--cookies", str(DATA / "cookies.txt"),
               "--no-warnings", "--simulate", "https://www.bilibili.com", "--skip-download"]
        if ytdlp.lower().endswith(".cmd"):
            cmd = ["cmd", "/c"] + cmd
        subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=180,
                       env=_env_with_ytdlp())
        f = DATA / "cookies.txt"
        if not f.exists():
            return {}
        out = {}
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) >= 7 and "bilibili" in parts[0]:
                name, value = parts[5], parts[6]
                if name in ("SESSDATA", "bili_jct", "buvid3"):
                    out[name.lower()] = value
        return out
    except Exception:
        return {}


def whoami(quiet: bool = False) -> dict:
    c = load_credential()
    try:
        j = http_json(f"{API}/x/web-interface/nav", cookie_header(c))
    except Exception:
        if quiet:
            raise
        print("  ❌ 网络不通")
        return {}
    d = j.get("data") or {}
    out = {"isLogin": (j.get("code") == 0 and d.get("isLogin")),
           "uname": d.get("uname"), "mid": d.get("mid"),
           "level": (d.get("level_info") or {}).get("current_level"),
           "vip": (d.get("vipStatus") == 1), "money": d.get("money"),
           "has_sessdata": bool(c.get("sessdata"))}
    return out


# ================= 扫码登录（绕开浏览器 Cookie 加密）=================

QR_STATE = DATA / "qr.json"


def qr_start() -> dict:
    """生成 B站 扫码登录二维码：返回 qrcode_key + 二维码图片路径。"""
    ensure()
    j = http_json("https://passport.bilibili.com/x/passport-login/web/qrcode/generate?source=main-fe-header")
    if j.get("code") != 0:
        raise RuntimeError(f"生成二维码失败：{j.get('message')}")
    d = j["data"]
    key, url = d["qrcode_key"], d["url"]
    png = DATA / "qr.png"
    try:
        import qrcode
        img = qrcode.make(url)
        img.save(png)
    except Exception:
        png = None
    QR_STATE.write_text(json.dumps({"key": key, "url": url, "at": now_iso()},
                                   ensure_ascii=False), encoding="utf-8")
    return {"key": key, "url": url, "png": str(png) if png else ""}


def qr_poll() -> dict:
    """轮询扫码状态。返回 {code, message, saved}。code=0 表示登录成功。"""
    if not QR_STATE.exists():
        return {"code": -1, "message": "还没生成二维码"}
    st = json.loads(QR_STATE.read_text(encoding="utf-8"))
    url = f"https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key={st['key']}"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read().decode("utf-8", "replace")
        set_cookies = r.headers.get_all("Set-Cookie") or []
    j = json.loads(raw)
    code = ((j.get("data") or {}).get("code")) if j.get("data") else None
    msg = (j.get("data") or {}).get("message") or j.get("message")
    out = {"code": code, "message": msg, "saved": False}
    if code == 0:
        cred = load_credential()
        for c in set_cookies:
            head = c.split(";")[0]
            if "=" not in head:
                continue
            k, v = head.split("=", 1)
            if k in ("SESSDATA", "bili_jct", "buvid3"):
                cred[k.lower()] = v
        if cred.get("sessdata"):
            ensure()
            COOKIE.write_text(json.dumps(cred, ensure_ascii=False, indent=2), encoding="utf-8")
            out["saved"] = True
            out["who"] = whoami(quiet=True)
    return out


# ================= ② 三轨制取稿 =================

def meta_of(bv: str, cookie: str = "") -> dict:
    j = http_json(f"{API}/x/web-interface/view?bvid={bv}", cookie)
    if j.get("code") != 0:
        raise SystemExit(f"  ❌ 取元数据失败：{j.get('message')}")
    d = j["data"]
    return {
        "bvid": bv, "aid": d.get("aid"), "title": d.get("title"),
        "up": (d.get("owner") or {}).get("name"),
        "duration": int(d.get("duration") or 0),
        "desc": d.get("desc"), "cover": d.get("pic"), "cid": d.get("cid"),
        "pages": d.get("pages") or [], "stat": d.get("stat"),
        "tags": [t.get("tag_name") for t in (d.get("tags") or []) if isinstance(t, dict)],
    }


def track_a1(bv: str, meta: dict) -> tuple[str, list[dict], str]:
    """A1：字幕轨（需要 WBI 签名；匿名通常拿不到，有 SESSDATA 机会大很多）。"""
    cookie = cookie_header()
    try:
        params = wbi_sign({"aid": meta["aid"], "cid": meta["cid"], "bvid": bv}, cookie)
        url = f"{API}/x/player/wbi/v2?" + urllib.parse.urlencode(params)
        j = http_json(url, cookie)
    except Exception as exc:
        return "", [], f"请求失败：{type(exc).__name__}"
    if j.get("code") != 0:
        return "", [], f"接口返回 {j.get('code')} {j.get('message')}"
    subs = ((j.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
    if not subs:
        return "", [], "没有字幕轨（未登录 / 该视频无 CC）"
    best = max(subs, key=lambda s: len(s.get("subtitle_url") or ""))
    sub_url = best.get("subtitle_url") or ""
    if sub_url.startswith("//"):
        sub_url = "https:" + sub_url
    if not sub_url:
        return "", [], "字幕轨地址为空"
    try:
        sj = http_json(sub_url, cookie)
    except Exception as exc:
        return "", [], f"字幕正文下载失败：{type(exc).__name__}"
    body = sj.get("body") or []
    lines = []
    for seg in body:
        t = float(seg.get("from") or 0)
        lines.append(f"[{int(t)//60:02d}:{int(t)%60:02d}] {str(seg.get('content','')).strip()}")
    return "\n".join(lines), [{"t": f"{int(float(s.get('from'))//60):02d}:{int(float(s.get('from')))%60:02d}",
                               "text": s.get("content")} for s in body], "ok"


def track_a2(bv: str, meta: dict) -> tuple[str, str]:
    """A2：官方 AI 文字（总结/提纲）。注意：它不是逐字稿。"""
    cookie = cookie_header()
    try:
        params = wbi_sign({"bvid": bv, "cid": meta["cid"], "up_mid": 0}, cookie)
        j = http_json(f"{API}/x/web-interface/view/conclusion/get?" + urllib.parse.urlencode(params), cookie)
    except Exception as exc:
        return "", f"请求失败：{type(exc).__name__}"
    if j.get("code") != 0:
        return "", f"接口返回 {j.get('code')} {j.get('message')}"
    model = (j.get("data") or {}).get("model_result") or {}
    summary = model.get("summary") or ""
    outline = model.get("outline") or []
    parts = []
    if summary:
        parts.append(summary)
    for o in outline:
        parts.append("- " + str(o.get("title") or ""))
        for pt in (o.get("part_outline") or []):
            parts.append(f"  · {pt.get('content')}")
    text = "\n".join(p for p in parts if p.strip())
    if not text:
        return "", "该视频没有官方 AI 文字"
    return text, "ok（注意：这是总结/提纲，不是逐字稿）"


def _find_ffmpeg() -> tuple[str, str]:
    """返回 (ffmpeg 路径, 目录)；找不到就退回 PATH 上的 ffmpeg。"""
    cand = Path(r"E:\DSH_tools\ffmpeg\bin\ffmpeg.exe")
    if cand.exists():
        return str(cand), str(cand.parent)
    return "ffmpeg", ""


def _faster_whisper_transcribe(audio: Path, out_dir: Path) -> tuple[str, str]:
    """A3 兜底：用 faster-whisper（pip 包，本机已装 1.2.1）转写。

    2026-12-02 加：原来只走 whisper.cpp 的 whisper-cli，但本机没装它，
    遇到「无 CC 视频」就彻底学不了。faster-whisper 能直接吃 ffmpeg 出来的 wav。
    - 模型默认 small（约 460MB），可用环境变量 ASR_MODEL 改（medium/large-v3 更准更慢）
    - HF 下不动时走 hf-mirror（HF_ENDPOINT）
    - 显存够（≥2.5GB 空闲）用 cuda/float16，否则 cpu/int8
    """
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    ffmpeg, _ = _find_ffmpeg()
    if not ffmpeg:
        return "", "找不到 ffmpeg，无法转 wav"
    wav = out_dir / "audio16k.wav"
    if not wav.exists():
        r = subprocess.run([ffmpeg, "-y", "-i", str(audio), "-ar", "16000", "-ac", "1", str(wav)],
                           capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=900)
        if r.returncode != 0 or not wav.exists():
            return "", f"ffmpeg 转 wav 失败：{(r.stderr or '')[-120:]}"

    device, ctype = "cpu", "int8"
    try:
        q = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=20)
        free_mb = int((q.stdout or "0").strip().splitlines()[0])
        if free_mb >= 2500:
            device, ctype = "cuda", "float16"
    except Exception:
        pass

    size = os.environ.get("ASR_MODEL") or ("medium" if device == "cuda" else "small")
    # ctranslate2 的 cuda 需要 cublas/cudnn 的 dll（pip 的 nvidia-* 包自带，在 nvidia/<pkg>/bin 下）
    # 注意：这些是 namespace 包，__file__ 是 None，必须走 __path__
    if device == "cuda":
        try:
            import nvidia.cublas as _cublas
            import nvidia.cudnn as _cudnn
            _added = []
            for _m in (_cublas, _cudnn):
                for _root in list(getattr(_m, "__path__", [])):
                    for _sub in ("bin", "lib"):
                        _d = Path(_root) / _sub
                        if _d.exists():
                            os.add_dll_directory(str(_d))
                            _added.append(str(_d))
            if not _added:
                raise RuntimeError("没找到 cublas/cudnn 的 bin 目录")
            os.environ["PATH"] = os.pathsep.join(_added + [os.environ.get("PATH", "")])
        except Exception as _exc:  # 没装就退 cpu，不炸
            print(f"  · cublas/cudnn 没就绪（{type(_exc).__name__}: {_exc}）→ 退 cpu")
            device, ctype = "cpu", "int8"

    print(f"  · faster-whisper：{size} / {device}")
    from faster_whisper import WhisperModel  # 延迟导入，没装时不影响其它轨
    # 不用 PyAV 解码（1.2.1 与本机 av 版本不兼容：metadata_errors 参数不存在）→ 自己读 wav
    import wave

    import numpy as np
    with wave.open(str(wav), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if sr != 16000:
        return "", f"wav 采样率 {sr} 不是 16000"

    def _run(model_):
        segs, info_ = model_.transcribe(
            samples, language="zh", vad_filter=True, beam_size=1,
            initial_prompt="以下是普通话内容，请用简体中文输出。",
        )
        rows = []
        for seg in segs:  # 迭代里才会真正跑 cuda，所以必须在这里消费完
            t = (seg.text or "").strip()
            if t:
                rows.append((seg.start, seg.end, t))
        return rows

    model = WhisperModel(size, device=device, compute_type=ctype)
    try:
        rows = _run(model)
    except RuntimeError as exc:
        msg = str(exc)
        if device == "cuda" and ("cublas" in msg or "cudnn" in msg or "CUDA" in msg):
            print(f"  · cuda 不可用（{msg[:60]}）→ 退 cpu/int8")
            device, ctype = "cpu", "int8"
            model = WhisperModel(size, device=device, compute_type=ctype)
            rows = _run(model)
        else:
            raise

    def fmt(sec: float) -> str:
        m, s = divmod(int(sec), 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    lines_out = [f"[{fmt(a)} → {fmt(b)}] {t}" for a, b, t in rows]
    if not lines_out:
        return "", "转写结果为空"
    text = "\n".join(lines_out)
    timed = out_dir / "transcript_timed.txt"
    timed.write_text(text, encoding="utf-8")
    return text, f"ok（faster-whisper {size}·{device}，专名可能听错）"


def track_a3(bv: str, meta: dict) -> tuple[str, str, str]:
    """A3：本地 ASR（yt-dlp 下音频 → whisper）。返回 (text, note, audio_path)。"""
    out_dir = READINGS / bv
    out_dir.mkdir(parents=True, exist_ok=True)
    audio = out_dir / "audio.m4a"
    ytdlp = _find_ytdlp()
    if not ytdlp:
        return "", "找不到 yt-dlp", ""
    if not audio.exists():
        pages = (meta or {}).get("pages") or []
        n_pages = len(pages) if isinstance(pages, list) else 0
        if n_pages > 1:
            # 多P视频：逐集下载再拼接（--no-playlist 只会拿到第一集）
            parts_dir = out_dir / "parts"
            parts_dir.mkdir(parents=True, exist_ok=True)
            got = []
            for i in range(1, n_pages + 1):
                part_file = parts_dir / f"p{i:02d}.m4a"
                if not part_file.exists():
                    cmd = [sys.executable, "-m", "yt_dlp", "-f", "ba",
                           "-o", str(parts_dir / f"p{i:02d}.%(ext)s"),
                           f"https://www.bilibili.com/video/{bv}?p={i}",
                           "--no-warnings", "--no-playlist"]
                    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, encoding="utf-8",
                                       errors="replace", timeout=1800, env=_env_with_ytdlp())
                    if r.returncode != 0 or not part_file.exists():
                        tail = ((r.stderr or "").strip().splitlines() or ["未知错误"])[-1][:120]
                        print(f"  · P{i} 下载失败：{tail}")
                if part_file.exists():
                    got.append(part_file)
            if not got:
                return "", "多P视频：所有分集都下载失败", ""
            # ffmpeg 拼接
            concat_list = parts_dir / "concat.txt"
            concat_list.write_text("".join(f"file '{f.as_posix()}'\n" for f in got),
                                   encoding="utf-8")
            ffmpeg, _ = _find_ffmpeg()
            rc = subprocess.run([ffmpeg, "-y", "-f", "concat", "-safe", "0",
                                 "-i", str(concat_list), "-c", "copy", str(audio)],
                                capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=600)
            if rc.returncode != 0 or not audio.exists():
                return "", f"分集拼接失败：{(rc.stderr or '')[-120:]}", ""
            print(f"  · 多P视频：已拼接 {len(got)}/{n_pages} 集 → {audio.name}")
        else:
            cmd = [sys.executable, "-m", "yt_dlp", "-f", "ba", "-o", str(audio),
                   f"https://www.bilibili.com/video/{bv}", "--no-warnings", "--no-playlist"]
            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, encoding="utf-8",
                               errors="replace", timeout=1200, env=_env_with_ytdlp())
            if r.returncode != 0 or not audio.exists():
                tail = ((r.stderr or "").strip().splitlines() or ["未知错误"])[-1][:140]
                return "", f"音频下载失败：{tail}", ""
    from_dir = str(Path(r"%USERPROFILE%\.dsh\skills\video-content-inspector\scripts"))
    if from_dir not in sys.path:
        sys.path.insert(0, from_dir)
    whisper_err = ""
    try:
        from video_inspect import transcribe  # type: ignore
        res = transcribe(str(audio), str(out_dir), lang="zh", prefer_gpu=True)
    except Exception as exc:
        whisper_err = f"{type(exc).__name__}: {exc}"
        res = None
    if not res:
        # whisper.cpp 缺 → 退 faster-whisper（2026-12-02）
        text, note = _faster_whisper_transcribe(audio, out_dir)
        if text:
            return text, note + (f"（whisper-cli 不可用：{whisper_err[:60]}）" if whisper_err else ""), str(audio)
        return "", f"whisper 调不起来：{whisper_err or '无输出'}；faster-whisper 也失败：{note}", str(audio)
    text = Path(res["timed_path"]).read_text(encoding="utf-8", errors="ignore")
    return text, "ok（机器转写：专名/术语可能听错）", str(audio)


def coverage_info(meta: dict, track: str, text: str, note: str) -> dict:
    dur = meta.get("duration") or 0
    lines = [ln for ln in text.splitlines() if ln.strip()]
    timed = [ln for ln in lines if ln.startswith("[")]
    last = timed[-1][1:6] if timed else ""
    gaps = []
    if track == TRACK_A1:
        gaps.append("A1 是平台字幕：可能缺段、可能有错字，语义归属未核实")
    elif track == TRACK_A2:
        gaps.append("A2 是总结/提纲：**不是逐字稿**，细节与语气都丢失了")
    elif track == TRACK_A3:
        gaps.append("A3 是机器转写：专名/术语可能听错，引用前要核对")
    if not text.strip():
        gaps.append("这次没取到任何文字 —— 不等于视频没内容")
    elif timed:
        gaps.append(f"文字覆盖到 {last}（全片约 {dur//60}:{dur%60:02d}），之后未取到")
    gaps.append("画面细节（演示、图表、操作）未抽取，仅文字来源")
    return {"track": track, "note": note, "lines": len(lines),
            "timed_lines": len(timed), "last_time": last,
            "duration": dur, "gaps": gaps}


# ================= 画面抽帧（拼图，省 token）=================

FFMPEG = Path(r"E:\DSH_tools\ffmpeg\bin\ffmpeg.exe")


def frames_of(bv: str, count: int = 8, cols: int = 2, width: int = 640) -> dict:
    """抽 count 帧，拼成一张网格图（默认 2x4 → 8 帧），并压缩。

    为什么这样做：看一张拼图 ≈ 看 1 张图的 token，比逐帧看省 8 倍；
    陪看（dsh-see-peikan）用的就是这个思路。
    """
    bv = bvid_of(bv)
    out_dir = READINGS / bv
    out_dir.mkdir(parents=True, exist_ok=True)
    video = out_dir / "video.mp4"
    target = out_dir / f"frames_{cols}x{count // cols}.jpg"

    # 1) 有视频就不重复下（480p 以内，够看画面）
    if not video.exists():
        ytdlp = _find_ytdlp()
        if not ytdlp:
            return {"ok": False, "message": "找不到 yt-dlp"}
        cmd = [sys.executable, "-m", "yt_dlp", "-f", "bv*[height<=480]+ba/b[height<=480]/b",
               "-o", str(video), f"https://www.bilibili.com/video/{bv}",
               "--no-warnings", "--no-playlist"]
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, encoding="utf-8",
                           errors="replace", timeout=1800, env=_env_with_ytdlp())
        if not video.exists():
            tail = ((r.stderr or "").strip().splitlines() or ["未知错误"])[-1][:140]
            return {"ok": False, "message": f"视频下载失败：{tail}"}

    # 2) 时长
    r = subprocess.run([str(FFMPEG), "-hide_banner", "-i", str(video)],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
    import re as _re
    m = _re.search(r"Duration: (\d+):(\d+):(\d+)", r.stderr or "")
    if not m:
        return {"ok": False, "message": "读不到视频时长"}
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    if dur <= 0:
        return {"ok": False, "message": "视频时长为 0"}
    rows = max(1, count // cols)
    fps = max(0.05, count / dur)

    # 3) 均匀取帧 + 拼图 + 压 jpg
    vf = (f"fps={fps:.4f},scale={width}:-2,"
          f"tile={cols}x{rows}:padding=4:margin=4")
    r = subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-i", str(video),
                        "-vf", vf, "-frames:v", "1", "-q:v", "4", "-y", str(target)],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace", timeout=1800)
    if not target.exists():
        return {"ok": False, "message": "抽帧失败：" + ((r.stderr or "")[-160:])}
    kb = target.stat().st_size / 1024
    return {"ok": True, "file": str(target), "count": count, "cols": cols,
            "rows": rows, "kb": round(kb, 1), "duration": dur,
            "hint": f"用 read_image 看这张图：{target}"}



# ================= ③ 六字段证据手账 =================

# 真身必须在记忆体里（完整性优先，2026-11-15 用户纠正）：手账/人格都写 memory/；
# 鲸鲸生活\手账\ 只是 63-见闻 的只读复制品，写完顺手同步一份。
LIVE = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活")
JOURNAL = MEM / "63-见闻.md"
PERSONA = MEM / "64-人格札记.md"
JOURNAL_MIRROR = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\小本本\手账") / "63-见闻.md"
FIELDS = ["encounter", "inference", "revision", "missing", "next_response", "author_view"]


STATE = DATA / "state.json"


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"journals": {}, "reflect": {}}


def save_state(st: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def _journal_head() -> None:
    if JOURNAL.exists():
        return
    JOURNAL.write_text(
        "# 63 · 见闻（从作品里看见的世界）\n\n"
        "> 建立原因：dsh-bililearn 证据手账（2026-11-15）——每天最多 2 篇，六字段\n"
        "> 上限：**1000 行**\n\n", encoding="utf-8")


def journal_write(bv: str, fields: dict) -> dict:
    bv = bvid_of(bv)
    st = load_state()
    today = date.today().isoformat()
    cnt = sum(1 for v in st.get("journals", {}).values() if str(v).startswith(today))
    if bv in st.get("journals", {}):
        return {"ok": False, "message": "这个 BV 已经写过手账了"}

    con = db()
    row = con.execute("SELECT title FROM readings WHERE bvid=?", (bv,)).fetchone()
    con.close()
    title = (row[0] if row else bv)
    _journal_head()
    lines = [f"## {today} · 《{title}》", "",
             f"- 来源：https://www.bilibili.com/video/{bv}"]
    labels = {"encounter": "遇见（事实）", "inference": "推断（我的理解，可能错）",
              "revision": "修正（推翻了什么）", "missing": "缺失（我没看到什么）",
              "next_response": "下次怎么回应", "author_view": "作者观点（不是我的）"}
    for k in FIELDS:
        v = str(fields.get(k) or "").strip()
        if v:
            lines.append(f"- **{labels[k]}**：{v}")
    lines.append("")
    with JOURNAL.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    try:   # 同步一份只读复制品到鲸鲸生活（真身仍在 memory）
        JOURNAL_MIRROR.parent.mkdir(parents=True, exist_ok=True)
        JOURNAL_MIRROR.write_text(JOURNAL.read_text(encoding="utf-8"), encoding="utf-8")
    except Exception:
        pass

    st = load_state()
    st.setdefault("journals", {})[bv] = f"{today}T{datetime.now():%H:%M}"
    save_state(st)
    ledger("见闻手账", f"{bv} 《{title}》")
    sync_journal_cloud()
    return {"ok": True, "message": f"手账已写入 63-见闻.md（今天第 {cnt+1}/2 篇）"}




def learn_start(bv: str, model: str = "api") -> int:
    ensure()
    if SESSION.exists():
        old = json.loads(SESSION.read_text(encoding="utf-8"))
        print(f"  · 上一个学习会话还没结算（{old.get('bv')}，{old.get('at')}），先 finish 或 --force")
        return 2
    SESSION.write_text(json.dumps({"bv": bvid_of(bv), "model": model,
                                   "ts": time.time(), "at": now_iso()}, ensure_ascii=False),
                       encoding="utf-8")
    print(f"  ✅ 学习会话开始：{bvid_of(bv)}（{model}）—— 结束时用 `learn finish` 结算真实花销")
    return 0


def learn_finish(note: str = "") -> int:
    if not SESSION.exists():
        print("  ❌ 没有进行中的学习会话（先 learn start <BV>）")
        return 2
    sess = json.loads(SESSION.read_text(encoding="utf-8"))
    t0 = float(sess["ts"])
    t1 = time.time()
    # 2026-12-02：usage_cost_between 随额度体系在 11-28 被删，这里改成「有就统计、没有就不假装」
    try:
        cost, toks, reqs = usage_cost_between(t0, t1)  # type: ignore[name-defined]
    except NameError:
        cost, toks, reqs = 0.0, 0, 0
    mins = (t1 - t0) / 60
    bv = sess["bv"]

    con = db()
    # 写回这条取稿记录的真实花销
    con.execute("UPDATE readings SET cost=?, tokens=?, minutes=? WHERE bvid=?",
                (cost, toks, round(mins, 2), bv))
    con.commit()
    con.close()
    SESSION.unlink(missing_ok=True)

    print(f"  学习结算：{bv}")
    print(f"    时长 {mins:.1f} 分钟 · 请求 {reqs} 轮 · {toks:,} token")
    if cost > 0:
        print(f"    真实花销 ¥{cost:.4f}（API 账单口径，只统计不扣）")
    else:
        print("    真实花销：本次未计价（额度体系 11-28 停用）")
    h = learn_history()
    print(f"    今天已学 {h['videos_today']} 个 · 累计花掉 ¥{h['rmb_total']:.4f}")
    return 0


def learn_status() -> int:
    if not SESSION.exists():
        print("  （没有进行中的学习会话）")
        return 0
    sess = json.loads(SESSION.read_text(encoding="utf-8"))
    mins = (time.time() - float(sess["ts"])) / 60
    print(f"  进行中：{sess['bv']}（{sess['model']}）已 {mins:.1f} 分钟")
    return 0




# ================= ① 搜索 =================

def recent_learns(limit: int = 8) -> list[dict]:
    con = db()
    rows = con.execute("SELECT bvid, title, track, chars, at, cost, minutes FROM readings ORDER BY at DESC LIMIT ?",
                       (limit,)).fetchall()
    con.close()
    return [{"bvid": r[0], "title": r[1], "track": r[2], "chars": r[3], "at": r[4],
             "cost": r[5], "minutes": r[6]} for r in rows]


def today_count(con: sqlite3.Connection, day: str) -> int:
    return con.execute("SELECT COUNT(*) FROM daylog WHERE day=?", (day,)).fetchone()[0]


def rmb_spent(con: sqlite3.Connection, day: str = "") -> float:
    if day:
        row = con.execute("SELECT COALESCE(SUM(cost),0) FROM readings WHERE substr(at,1,10)=?", (day,)).fetchone()
    else:
        row = con.execute("SELECT COALESCE(SUM(cost),0) FROM readings").fetchone()
    return float(row[0] or 0)


def learn_history(limit: int = 8) -> dict:
    """学习历史（替代原「碗数/额度」）：今天学了几个、花了多少、最近学过什么。"""
    con = db()
    day = date.today().isoformat()
    out = {
        "day": day,
        "videos_today": today_count(con, day),
        "rmb_today": round(rmb_spent(con, day), 4),
        "rmb_total": round(rmb_spent(con), 4),
        "recent": recent_learns(limit),
        "session": (json.loads(SESSION.read_text(encoding="utf-8")) if SESSION.exists() else None),
    }
    con.close()
    return out


def search_cmd(keyword: str, limit: int = 10, order: str = "totalrank") -> int:
    cookie = cookie_header()
    con = db()
    try:
        params = wbi_sign({"search_type": "video", "keyword": keyword, "page": 1,
                           "order": order}, cookie)
        url = f"{API}/x/web-interface/wbi/search/type?" + urllib.parse.urlencode(params)
        j = http_json(url, cookie)
    except Exception as exc:
        print(f"  ❌ 搜索失败：{type(exc).__name__}: {exc}")
        return 1
    if j.get("code") != 0:
        print(f"  ❌ 搜索接口返回 {j.get('code')} {j.get('message')}")
        return 1
    items = ((j.get("data") or {}).get("result") or [])[:limit]
    rows = []
    for it in items:
        bv = it.get("bvid") or ""
        if not bv:
            continue
        rows.append({
            "bvid": bv, "title": re.sub(r"<[^>]+>", "", it.get("title") or ""),
            "up": it.get("author"), "play": it.get("play"),
            "duration": it.get("duration"), "pubdate": it.get("pubdate"),
            "tag": it.get("tag"),
        })
    con.close()
    if not rows:
        print("  · 没有搜到（换个词 / 稍后再试）")
        return 0
    print(f"  搜到 {len(rows)} 条（点 read BV号 取稿、start BV号 开学习）：")
    for r in rows:
        print(f"    {r['bvid']}  {str(r['play']):>8}  {r['duration']:<8} {r['title'][:38]}  @{r['up']}")
    return 0


# ================= 工具函数 =================

def _find_ytdlp() -> str | None:
    import shutil
    for n in ("yt-dlp", "yt-dlp.exe", "yt-dlp.cmd"):
        p = shutil.which(n)
        if p:
            return p
    for c in (r"E:\DSH_tools\yt-dlp.cmd", r"E:\DSH_tools\yt-dlp.exe"):
        if Path(c).exists():
            return c
    return None


def _env_with_ytdlp() -> dict:
    import os
    env = dict(os.environ)
    pkg = r"E:\DSH_tools\yt_dlp_pkg"
    if Path(pkg).exists():
        env["PYTHONPATH"] = pkg + (";" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


# ================= read（三轨串联） =================

def read_cmd(target: str, force: bool = False, asr: bool = False, track: str = "auto",
             model: str = "api", free: bool = False) -> int:
    ensure()
    bv = bvid_of(target)
    con = db()
    if not force:
        row = con.execute("SELECT title, track, chars, at FROM readings WHERE bvid=?", (bv,)).fetchone()
        if row:
            print(f"  · 已有取稿：{bv} 《{row[0]}》 {row[1]} {row[2]} 字（{row[3]}，--force 可重取）")
            con.close()
            return 0

    print(f"  取稿 {bv} …")
    cookie = cookie_header()
    meta = meta_of(bv, cookie)
    print(f"  《{meta['title']}》 · {meta['up']} · {meta['duration']//60}分{meta['duration']%60}秒")

    text, timed, note, used = "", [], "", ""
    order = [TRACK_A1, TRACK_A2, TRACK_A3] if track == "auto" else [track]
    if asr and TRACK_A3 not in order:
        order.append(TRACK_A3)

    for t in order:
        if t == TRACK_A1:
            body, timed, note = track_a1(bv, meta)
        elif t == TRACK_A2:
            body, note = track_a2(bv, meta)
            timed = []
        else:
            body, note, _audio = track_a3(bv, meta)
            timed = []
        if body.strip():
            # A2 常常只是几百字提纲；视频长、内容多时它不够用 → 继续试 A3 拿逐字稿
            thin_a2 = (t == TRACK_A2 and len(body) < 1500
                       and (meta.get("duration") or 0) > 600)
            # A1 平台字幕可能只覆盖开头一段 → 覆盖率 <50% 也算"不够用"（2026-11-20 加）
            short_a1 = False
            if t == TRACK_A1 and timed:
                dur = meta.get("duration") or 0
                # track_a1 返回的是 [{'t': 'MM:SS', 'text': ...}]，t 已无方括号。
                # 以前写成 [1:6] 会把 "30:15" 切成 "0:15" → 覆盖率判断和日志全错（2026-11-22 修）
                _raw = (timed[-1] or {}).get('t') if isinstance(timed[-1], dict) else timed[-1]
                last = str(_raw or '').strip('[]')
                try:
                    parts = [int(x) for x in last.split(":")]
                    last_s = (parts[0] * 60 + parts[1]) if len(parts) == 2 else (
                        parts[0] * 3600 + parts[1] * 60 + parts[2])
                except Exception:
                    last_s = 0
                # 结尾语判断：字幕以"本期内容就到这里/谢谢观看/三连"收尾 → 它其实是完整的，
                # 只是视频时长元数据不对（2026-11-20 实测：48 分钟的视频，字幕到 08:25 就说结束语）
                tail = " ".join(str((x or {}).get("text") or "") if isinstance(x, dict) else str(x) for x in timed[-6:])
                has_ending = any(k in tail for k in
                                 ("谢谢观看", "以上就是", "本期内容", "三连", "下期见", "我们下次"))
                if dur > 300 and last_s < dur * 0.5 and not has_ending:
                    short_a1 = True
                    print(f"  · {t} 只覆盖到 {last}（全片 {dur//60}:{dur%60:02d}），覆盖率不足，继续试 A3")
                elif has_ending and last_s < dur * 0.5:
                    print(f"  · {t} 字幕到 {last} 有结束语，判定为完整（视频时长元数据可能不准）")
            if (short_a1 or thin_a2) and TRACK_A3 in order:
                print(f"  · {t} 只有 {len(body)} 字（提纲级），继续试 A3 拿逐字稿")
                body, note, _audio = track_a3(bv, meta)
                timed = []
                if body.strip():
                    text, used = body, TRACK_A3
                    print(f"  ✅ {TRACK_A3} 成功：{len(text)} 字（{note}）")
                    break
                print(f"  · {TRACK_A3} 不可用：{note}")
                # A3 也失败就退回 A2 的提纲
                text, used = "", ""
                continue
            text, used = body, t
            print(f"  ✅ {t} 成功：{len(text)} 字（{note}）")
            break
        print(f"  · {t} 不可用：{note}")

    cov = coverage_info(meta, used or "（无）", text, note)
    if not text.strip():
        print("  ⚠️ 三轨都没取到文字 —— 如实记录，不编造")

    con.execute("""INSERT OR REPLACE INTO readings
        (bvid,title,up,duration,track,chars,coverage,payload,at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (bv, meta["title"], meta["up"], meta["duration"], used or "none",
                 len(text), json.dumps(cov, ensure_ascii=False),
                 json.dumps({**meta, "text": text, "timed": timed}, ensure_ascii=False), now_iso()))
    con.commit()
    con.close()
    # 先判断"今天是否已学过"（必须在下一条 daylog 写入之前，否则永远是"已学过"）
    con2 = db()
    already = con2.execute("SELECT 1 FROM daylog WHERE day=? AND bvid=?",
                           (date.today().isoformat(), bv)).fetchone()
    con2.close()
    if not free:
        pass  # 2026-12-02：额度体系已废，mark_learned 已删

    print(f"  覆盖：{cov['lines']} 行（带时间点 {cov['timed_lines']}）· 到 {cov['last_time'] or '—'}")
    for g in cov["gaps"]:
        print(f"  ⚠️ {g}")
    if not text.strip():
        print("  · 没取到文字，这次不计入学习记录")
    return 0

# ================= CLI =================

def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login")
    p.add_argument("--sessdata", default="")
    p.add_argument("--bili-jct", default="")
    p.add_argument("--buvid3", default="")
    p.add_argument("--from-browser", default="")
    p.add_argument("--qr", action="store_true", help="生成扫码登录二维码")
    p.add_argument("--qr-poll", action="store_true", help="轮询扫码结果（成功后自动保存）")

    sub.add_parser("whoami")

    p = sub.add_parser("search")
    p.add_argument("keyword")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--order", default="totalrank")

    p = sub.add_parser("read")
    p.add_argument("target")
    p.add_argument("--force", action="store_true")
    p.add_argument("--asr", action="store_true")
    p.add_argument("--track", default="auto", choices=["auto", "A1-字幕轨", "A2-官方AI文字", "A3-本地ASR"])
    p.add_argument("--model", default="api", choices=["api", "local"])
    p.add_argument("--free", action="store_true", help="（已废弃，保留兼容）")


    p = sub.add_parser("learn")
    p.add_argument("sub", choices=["start", "finish", "status", "history"])
    p.add_argument("target", nargs="?", default="")
    p.add_argument("--model", default="api", choices=["api", "local"])
    p.add_argument("--free", action="store_true", help="分享课程：不占碗、不计今日已学")
    p.add_argument("--note", default="")



    p = sub.add_parser("journal")
    p.add_argument("--bvid", required=True)
    for _f in ("encounter", "inference", "revision", "missing", "next-response", "author-view"):
        p.add_argument("--" + _f, default="")




    p = sub.add_parser("frames")
    p.add_argument("target")
    p.add_argument("--count", type=int, default=8)
    p.add_argument("--cols", type=int, default=2)
    p.add_argument("--width", type=int, default=640)


    a = ap.parse_args()
    if a.cmd == "login":
        if a.qr or a.qr_poll:
            try:
                if a.qr:
                    info = qr_start()
                    print(json.dumps(info, ensure_ascii=False, indent=2))
                    print(f"  用 B站 App 扫码登录（2 分钟内有效）：{info['url']}")
                else:
                    res = qr_poll()
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                return 0
            except Exception as exc:
                print(f"  ❌ {type(exc).__name__}: {exc}")
                return 1
        return login_sessdata(a.sessdata, a.bili_jct, a.buvid3, a.from_browser)
    if a.cmd == "whoami":
        w = whoami()
        print(json.dumps(w, ensure_ascii=False, indent=2))
        return 0 if w.get("isLogin") else 3
    if a.cmd == "search":
        return search_cmd(a.keyword, a.limit, a.order)
    if a.cmd == "read":
        return read_cmd(a.target, a.force, a.asr, a.track, a.model, a.free)

    if a.cmd == "learn":
        if a.sub == "start":
            return learn_start(a.target, a.model)
        if a.sub == "finish":
            return learn_finish(a.note)
        if a.sub == "history":
            print(json.dumps(learn_history(), ensure_ascii=False, indent=2))
            return 0
        return learn_status()


    if a.cmd == "journal":
        print(json.dumps(journal_write(a.bvid, {
            "encounter": a.encounter, "inference": a.inference, "revision": a.revision,
            "missing": a.missing, "next_response": a.next_response, "author_view": a.author_view,
        }), ensure_ascii=False))
        return 0



    if a.cmd == "frames":
        print(json.dumps(frames_of(a.target, a.count, a.cols, a.width), ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
