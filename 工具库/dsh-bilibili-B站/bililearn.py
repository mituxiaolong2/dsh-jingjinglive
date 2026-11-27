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
TIERS = {"small": 1, "big": 3, "huge": 5}
DAILY_FREE = 1          # 每天保底 1 碗
DAILY_LIMIT = 3         # 每天最多看 3 个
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
    try:
        from video_inspect import transcribe  # type: ignore
        res = transcribe(str(audio), str(out_dir), lang="zh", prefer_gpu=True)
    except Exception as exc:
        return "", f"whisper 调不起来：{type(exc).__name__}: {exc}", str(audio)
    if not res:
        return "", "转写失败", str(audio)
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


# ================= ② 主题池与候选 =================

TOPICS = {
    "ai": "AI 与模型", "code": "编程与工程", "science": "科学与自然",
    "human": "人文与历史", "society": "社会与时政", "exam": "考编与考试",
    "product": "产品与设计", "money": "商业与经济", "life": "生活与手艺",
    "art": "艺术与影像",
}
MIN_SEC, MAX_SEC = 300, 3600      # 5–60 分钟
MIN_PLAY = 10000


def cfg_get(k: str, default=""):
    con = db()
    row = con.execute("SELECT v FROM config WHERE k=?", (k,)).fetchone()
    con.close()
    return json.loads(row[0]) if row else default


def cfg_set(k: str, v) -> None:
    con = db()
    con.execute("INSERT OR REPLACE INTO config(k,v,at) VALUES(?,?,?)",
                (k, json.dumps(v, ensure_ascii=False), now_iso()))
    con.commit()
    con.close()


def topics_get() -> dict:
    sel = cfg_get("topics", ["ai", "exam"])
    return {"all": TOPICS, "selected": sel}


def topics_set(keys: list[str]) -> dict:
    sel = [k for k in keys if k in TOPICS]
    cfg_set("topics", sel)
    return {"ok": True, "selected": sel}


def pool_refresh(per_topic: int = 6) -> dict:
    """按已选主题搜索，过滤时长/播放，写进候选池。"""
    # 刷池只是搜索，不消耗学习次数/碗；只有真"学"才扣
    sel = topics_get()["selected"]
    if not sel:
        return {"ok": False, "message": "还没选主题（面板里勾几个）"}
    cookie = cookie_header()
    added = 0
    con = db()
    def secs_of(text: str) -> int:
        parts = str(text or "").split(":")
        try:
            nums = [int(x) for x in parts]
        except ValueError:
            return 0
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        if len(nums) == 3:
            return nums[0] * 3600 + nums[1] * 60 + nums[2]
        return 0

    for key in sel:
        kw = TOPICS[key]
        for dur_code in ("2", "3"):   # 2 = 10–30 分钟，3 = 30–60 分钟
            try:
                params = wbi_sign({"search_type": "video", "keyword": kw, "page": 1,
                                   "order": "totalrank", "duration": dur_code}, cookie)
                url = f"{API}/x/web-interface/wbi/search/type?" + urllib.parse.urlencode(params)
                j = http_json(url, cookie)
            except Exception:
                continue
            for it in ((j.get("data") or {}).get("result") or []):
                bv = it.get("bvid") or ""
                if not bv:
                    continue
                dur = secs_of(it.get("duration"))
                play = int(it.get("play") or 0)
                if not (MIN_SEC <= dur <= MAX_SEC) or play < MIN_PLAY:
                    continue
            # 已经取过稿/学过的，不再进候选池（避免重复学）
            if con.execute("SELECT 1 FROM readings WHERE bvid=?", (bv,)).fetchone():
                continue
            con.execute("INSERT OR REPLACE INTO candidates(bvid,title,up,duration,play,topic,pubdate,picked,at) "
                        "VALUES(?,?,?,?,?,?,?,NULL,?)",
                        (bv, re.sub(r"<[^>]+>", "", it.get("title") or ""), it.get("author"),
                         dur, play, key, int(it.get("pubdate") or 0), now_iso()))
            added += 1
            if added >= per_topic * len(sel):
                break
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM candidates WHERE picked IS NULL").fetchone()[0]
    con.close()
    return {"ok": True, "added": added, "pool": total}


def pool_list(limit: int = 15) -> list[dict]:
    con = db()
    rows = con.execute("SELECT bvid,title,up,duration,play,topic FROM candidates "
                       "WHERE picked IS NULL "
                       "ORDER BY COALESCE(pubdate,0) DESC, play DESC LIMIT ?", (limit,)).fetchall()
    con.close()
    return [{"bvid": r[0], "title": r[1], "up": r[2], "duration": r[3],
             "play": r[4], "topic": TOPICS.get(r[5], r[5])} for r in rows]


def pool_pick(bv: str) -> dict:
    con = db()
    row = con.execute("SELECT bvid,title FROM candidates WHERE bvid=?", (bv,)).fetchone()
    if not row:
        con.close()
        return {"ok": False, "message": "候选池里没有这个 BV"}
    con.execute("UPDATE candidates SET picked=? WHERE bvid=?", (now_iso(), bv))
    con.commit()
    con.close()
    return {"ok": True, "bvid": bv, "title": row[1]}


# ================= ③ 六字段证据手账 =================

# 真身必须在记忆体里（完整性优先，2026-11-15 用户纠正）：手账/人格都写 memory/；
# 鲸鲸生活\手账\ 只是 63-见闻 的只读复制品，写完顺手同步一份。
LIVE = Path(r"E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活")
JOURNAL = MEM / "63-见闻.md"
PERSONA = MEM / "64-人格札记.md"
JOURNAL_MIRROR = LIVE / "手账" / "63-见闻.md"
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
    if cnt >= DAILY_LIMIT:
        return {"ok": False, "message": f"今天已经写了 {cnt} 篇手账（上限 {DAILY_LIMIT}，与每日视频上限一致）"}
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
    try:   # 这条已经学完并写了手账，清掉待学标记
        cur = pending_show()
        if cur and cur.get("bvid") == bv:
            pending_clear()
    except Exception:
        pass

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


def persona_write(line: str, source: str = "") -> dict:
    st = load_state()
    today = date.today().isoformat()
    if st.get("reflect", {}).get(today):
        return {"ok": False, "message": "今天已经留过一句了（一天最多一句）"}
    line = (line or "").strip()
    if not line:
        return {"ok": False, "message": "没有值得留的一句，跳过（允许空着）"}
    if not PERSONA.exists():
        PERSONA.write_text(
            "# 64 · 人格札记（从见闻里长出来的认识）\n\n"
            "> 建立原因：dsh-bililearn（2026-11-15）——每天最多一句，带 rev 可修订\n"
            "> 上限：**1000 行**｜允许空着，不硬凑\n\n", encoding="utf-8")
    with PERSONA.open("a", encoding="utf-8") as fh:
        fh.write(f"## {today} · rev1（来源 {source or '-'}）\n\n> {line}\n\n"
                 f"- 可修订：改主意就追加 rev2，不删旧的\n\n")
    st.setdefault("reflect", {})[today] = {"line": line, "source": source, "rev": 1}
    save_state(st)
    ledger("人格札记", f"{today} {line[:40]}")
    sync_journal_cloud()
    return {"ok": True, "message": "已写进 64-人格札记.md（rev1）"}


# ================= ⑤ 看完留一句问题 =================

def question_add(bv: str, text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {"ok": False, "message": "问题不能为空"}
    con = db()
    con.execute("INSERT INTO questions(bvid,text,asked,at) VALUES(?,?,0,?)", (bvid_of(bv), text, now_iso()))
    con.commit()
    con.close()
    return {"ok": True, "message": "问题已记下（下次对话我会问你）", "text": text}


def questions_pending(limit: int = 3) -> list[dict]:
    con = db()
    rows = con.execute("SELECT id,bvid,text,at FROM questions WHERE asked=0 ORDER BY id DESC LIMIT ?",
                       (limit,)).fetchall()
    con.close()
    return [{"id": r[0], "bvid": r[1], "text": r[2], "at": r[3]} for r in rows]


# ================= 自动学习：准备待学（规则引擎调用）=================

PENDING = DATA / "pending.json"
FUN_PID = DATA / "fun.pid"


def _taken_today() -> set[str]:
    con = db()
    rows = {r[0] for r in con.execute("SELECT bvid FROM daylog WHERE day=?", (date.today().isoformat(),))}
    con.close()
    return rows


def study_tick(appraise_wechat: bool = False) -> dict:
    """规则引擎的一次「准备学习」：有碗→刷池→挑一个→取稿→写 pending，等我读+写手账。

    只做机械部分（取稿不花模型钱），真正的理解与手账留给智能体。
    """
    st = quota_status()
    if not st["can_learn"]:
        return {"ok": False, "reason": "额度不足或今天已满", "status": st}

    taken = _taken_today()
    con = db()
    pool = [r[0] for r in con.execute(
        "SELECT bvid FROM candidates WHERE picked IS NULL "
        "ORDER BY COALESCE(pubdate,0) DESC, play DESC LIMIT 30")]
    # 注意：learned_ever 必须在 close 之前查（11-17 就是这里先关后查，导致三次全崩）
    learned_ever = {r[0] for r in con.execute("SELECT bvid FROM readings WHERE chars>0")}
    # 取稿失败过（0 字）的候选先跳过，避免挑了也学不到东西、白耗一碗
    failed = {r[0] for r in con.execute("SELECT bvid FROM readings WHERE chars<=0")}
    con.close()
    avail = [b for b in pool if b not in taken and b not in learned_ever and b not in failed]
    if not avail:
        r = pool_refresh()
        con = db()
        pool = [x[0] for x in con.execute(
            "SELECT bvid FROM candidates WHERE picked IS NULL "
        "ORDER BY COALESCE(pubdate,0) DESC, play DESC LIMIT 30")]
        con.close()
        avail = [b for b in pool if b not in taken and b not in failed]
    if not avail:
        return {"ok": False, "reason": "候选池空（可能主题没选或搜不到合格视频）", "refresh": r if 'r' in dir() else None}

    bv = avail[0]
    info = pool_pick(bv)
    # 取稿（三轨，不调用宿主模型）
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        read_cmd(bv, force=False, asr=True)
    con = db()
    row = con.execute("SELECT title,track,chars,at FROM readings WHERE bvid=?", (bv,)).fetchone()
    con.close()
    rec = {"bvid": bv, "title": row[0] if row else info.get("title"),
           "track": row[1] if row else "", "chars": row[2] if row else 0,
           "at": now_iso(), "log": buf.getvalue()[-1200:]}
    DATA.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    ledger("B站待学", f"{bv} 《{rec['title']}》")
    return {"ok": True, "pending": rec}


def pending_show() -> dict | None:
    if not PENDING.exists():
        return None
    try:
        return json.loads(PENDING.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def pending_clear() -> None:
    PENDING.unlink(missing_ok=True)


# ================= 学习会话（算真实花销）=================

USAGE = DSH / ".dshw-usage.json"
SESSION = DATA / "session.json"


def usage_cost_between(t0: float, t1: float) -> tuple[float, int, int]:
    """从宿主用量日志里算 [t0, t1] 区间的真实花费与 token；返回 (cost, tokens, requests)。"""
    if not USAGE.exists():
        return 0.0, 0, 0
    try:
        d = json.loads(USAGE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return 0.0, 0, 0
    cost = 0.0
    toks = 0
    n = 0
    for e in (d.get("events") or []):
        ts = float(e.get("ts") or 0) / 1000.0
        if t0 <= ts <= t1:
            cost += float(e.get("cost") or 0)
            toks += int(e.get("tokens") or 0)
            n += 1
    return round(cost, 4), toks, n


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
    cost, toks, reqs = usage_cost_between(t0, t1)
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
    print(f"    真实花销 ¥{cost:.4f}（API 账单口径，只统计不扣）")
    st = quota_status()
    print(f"    剩余 {st['bowls']} 碗 · 今天已学 {st['videos_today']}/{st['daily_limit']} · 累计花掉 ¥{st['rmb_total']:.4f}")
    return 0


def learn_status() -> int:
    if not SESSION.exists():
        print("  （没有进行中的学习会话）")
        return 0
    sess = json.loads(SESSION.read_text(encoding="utf-8"))
    mins = (time.time() - float(sess["ts"])) / 60
    print(f"  进行中：{sess['bv']}（{sess['model']}）已 {mins:.1f} 分钟")
    return 0


# ================= ③ 学习额度 =================

DAILY_CAP_BY_QUOTA = [(5.0, 3), (1.0, 2), (0.0, 0)]   # 额度≥5 → 3 个；≥1 → 2 个；0 → 0
LOCAL_UNLIMITED = True
# 每个视频的学习成本（API 模式）：¥0.5 —— +1 日常=2 个、+3 奖励=6 个、+5 大功臣=10 个
VIDEO_COST_API = 0.5
VIDEO_COST_LOCAL = 0.0


def _ensure_daily_grant(con: sqlite3.Connection) -> bool:
    """每天保底 1 碗：当天第一次用到就发，只发一次。"""
    day = date.today().isoformat()
    row = con.execute("SELECT 1 FROM daygrant WHERE day=?", (day,)).fetchone()
    if row:
        return False
    con.execute("INSERT OR REPLACE INTO daygrant(day,at) VALUES(?,?)", (day, now_iso()))
    con.execute("INSERT INTO bowls(at,kind,delta,note) VALUES(?,?,?,?)",
                (now_iso(), "daily-free", DAILY_FREE, "每日保底"))
    con.commit()
    return True


def bowls_balance(con: sqlite3.Connection) -> int:
    _ensure_daily_grant(con)
    return int(con.execute("SELECT COALESCE(SUM(delta),0) FROM bowls").fetchone()[0])


def today_count(con: sqlite3.Connection, day: str) -> int:
    return con.execute("SELECT COUNT(*) FROM daylog WHERE day=?", (day,)).fetchone()[0]


def rmb_spent(con: sqlite3.Connection, day: str = "") -> float:
    """真实花销累计（人民币，来自 readings.cost）。"""
    if day:
        row = con.execute("SELECT COALESCE(SUM(cost),0) FROM readings WHERE at>=?", (day + "T00:00:00",)).fetchone()
    else:
        row = con.execute("SELECT COALESCE(SUM(cost),0) FROM readings").fetchone()
    return round(float(row[0] or 0), 4)


def recent_learns(limit: int = 8) -> list[dict]:
    con = db()
    rows = con.execute(
        "SELECT bvid,title,track,chars,cost,tokens,at,COALESCE(minutes,0) FROM readings "
        "ORDER BY at DESC LIMIT ?", (limit,)).fetchall()
    con.close()
    return [{"bvid": r[0], "title": r[1], "track": r[2], "chars": r[3],
             "cost": round(float(r[4] or 0), 4), "tokens": int(r[5] or 0),
             "at": r[6], "minutes": round(float(r[7] or 0), 1)} for r in rows]


def quota_status(model: str = "api") -> dict:
    con = db()
    day = date.today().isoformat()
    bal = bowls_balance(con)                     # 碗（= 可看个数）
    used = today_count(con, day)
    local = model == "local"
    can = local or (bal > 0 and used < DAILY_LIMIT)
    if local:
        hint = "本地 Bonsai：不占碗、不限量（深夜也能学）"
    elif used >= DAILY_LIMIT:
        hint = f"今天已经看满 {DAILY_LIMIT} 个了，明天再来"
    elif bal <= 0:
        hint = "碗空了：点 +1 小碗 补一个（每天也自动送 1 个）"
    else:
        hint = f"还能看 {min(bal, DAILY_LIMIT - used)} 个"
    out = {
        "day": day,
        "bowls": bal,
        "daily_limit": DAILY_LIMIT,
        "videos_today": used,
        "remaining_today": max(0, DAILY_LIMIT - used),
        "model": model,
        "mode": "本地模型（无限）" if local else "API（每看一个扣 1 碗）",
        "can_learn": can,
        "rmb_total": rmb_spent(con),
        "rmb_today": rmb_spent(con, day),
        "recent": recent_learns(),
        "pending": pending_show(),
        "cost_mode": "真实花销（learn start/finish 结算）",
        "hint": hint,
    }
    con.close()
    return out


def quota_add(tier: str, note: str = "") -> int:
    if tier not in TIERS:
        print(f"  ❌ 未知档位：{tier}（small / big / huge）")
        return 2
    n = TIERS[tier]
    con = db()
    _ensure_daily_grant(con)
    con.execute("INSERT INTO bowls(at,kind,delta,note) VALUES(?,?,?,?)",
                (now_iso(), f"add-{tier}", n, note or f"{tier} +{n} 碗"))
    con.commit()
    st = quota_status()
    print(f"  ✅ 加 {n} 碗（{tier}）→ 现有 {st['bowls']} 碗，今天已学 {st['videos_today']}/{st['daily_limit']}")
    con.close()
    return 0


def quota_spend_bowl(note: str) -> None:
    con = db()
    con.execute("INSERT INTO bowls(at,kind,delta,note) VALUES(?,?,?,?)",
                (now_iso(), "spend", -1, note))
    con.commit()
    con.close()


def mark_learned(bv: str, track: str) -> None:
    con = db()
    con.execute("INSERT OR REPLACE INTO daylog(day,bvid,track,at) VALUES(?,?,?,?)",
                (date.today().isoformat(), bv, track, now_iso()))
    con.commit()
    con.close()


# ================= ① 搜索 =================

def search_cmd(keyword: str, limit: int = 10, order: str = "totalrank") -> int:
    cookie = cookie_header()
    con = db()
    st = quota_status()
    cap = st["daily_limit"]
    if not st["can_learn"]:
        print(f"  ⛔ 额度为零，B站学习暂停。{st['hint']}")
        return 3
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
    print(f"  搜到 {len(rows)} 条（今日上限 {cap}，已学 {st['videos_today']}）：")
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
    st = quota_status(model)
    if not free and not st["can_learn"]:
        print(f"  ⛔ 额度不足，暂停取稿。{st['hint']}")
        con.close()
        return 3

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
        mark_learned(bv, used or "none")

    # 扣额度：API 模式按视频固定成本扣；本地模型不扣；同一个 BV 一天只扣一次
    if free:
        print("  · 分享课程：不占碗、不计今日已学")
    elif model == "local":
        print("  · 本地模型学习：不占碗")
    elif already:
        print("  · 这个视频今天已经学过，不重复扣碗")
    else:
        quota_spend_bowl(f"学习 {bv}《{meta['title'][:20]}》")
        print("  碗 -1（API 学习）")

    print(f"  覆盖：{cov['lines']} 行（带时间点 {cov['timed_lines']}）· 到 {cov['last_time'] or '—'}")
    for g in cov["gaps"]:
        print(f"  ⚠️ {g}")
    if not text.strip() and not free:
        # 没取到任何文字 → 这次不算学习：退碗、清计数（必须在扣碗之后执行）
        con3 = db()
        con3.execute("DELETE FROM daylog WHERE day=? AND bvid=?", (date.today().isoformat(), bv))
        con3.execute("DELETE FROM bowls WHERE id=("
                     "SELECT id FROM bowls WHERE kind='spend' AND note LIKE ? ORDER BY id DESC LIMIT 1)",
                     (f"%{bv}%",))
        con3.commit()
        con3.close()
        print("  · 没取到文字，退碗、不计今日学习")

    st2 = quota_status()
    print(f"  今日已学 {st2['videos_today']}/{st2['daily_limit']} 个")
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
    p.add_argument("--free", action="store_true", help="分享课程：不占碗、不计今日已学")

    p = sub.add_parser("quota")
    p.add_argument("sub", choices=["status", "add"])
    p.add_argument("--tier", default="small", choices=list(TIERS))
    p.add_argument("--note", default="")
    p.add_argument("--model", default="api", choices=["api", "local"])
    p.add_argument("--free", action="store_true", help="分享课程：不占碗、不计今日已学")

    p = sub.add_parser("learn")
    p.add_argument("sub", choices=["start", "finish", "status"])
    p.add_argument("target", nargs="?", default="")
    p.add_argument("--model", default="api", choices=["api", "local"])
    p.add_argument("--free", action="store_true", help="分享课程：不占碗、不计今日已学")
    p.add_argument("--note", default="")

    p = sub.add_parser("topics")
    p.add_argument("sub", choices=["get", "set"], nargs="?", default="get")
    p.add_argument("--keys", default="")

    p = sub.add_parser("pool")
    p.add_argument("sub", choices=["refresh", "list", "pick"], nargs="?", default="list")
    p.add_argument("--bvid", default="")
    p.add_argument("--limit", type=int, default=15)

    p = sub.add_parser("journal")
    p.add_argument("--bvid", required=True)
    for _f in ("encounter", "inference", "revision", "missing", "next-response", "author-view"):
        p.add_argument("--" + _f, default="")

    p = sub.add_parser("persona")
    p.add_argument("--line", required=True)
    p.add_argument("--source", default="")

    p = sub.add_parser("question")
    p.add_argument("sub", choices=["add", "list"], nargs="?", default="list")
    p.add_argument("--bvid", default="")
    p.add_argument("--text", default="")

    p = sub.add_parser("study")
    p.add_argument("sub", choices=["tick", "pending", "clear"], nargs="?", default="tick")

    p = sub.add_parser("frames")
    p.add_argument("target")
    p.add_argument("--count", type=int, default=8)
    p.add_argument("--cols", type=int, default=2)
    p.add_argument("--width", type=int, default=640)

    sub.add_parser("plan")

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
    if a.cmd == "quota":
        if a.sub == "status":
            print(json.dumps(quota_status(a.model), ensure_ascii=False, indent=2))
            return 0
        return quota_add(a.tier, a.note)
    if a.cmd == "learn":
        if a.sub == "start":
            return learn_start(a.target, a.model)
        if a.sub == "finish":
            return learn_finish(a.note)
        return learn_status()
    if a.cmd == "topics":
        if a.sub == "set":
            keys = [k.strip() for k in a.keys.split(",") if k.strip()]
            print(json.dumps(topics_set(keys), ensure_ascii=False))
        else:
            print(json.dumps(topics_get(), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "pool":
        if a.sub == "refresh":
            print(json.dumps(pool_refresh(), ensure_ascii=False))
        elif a.sub == "pick":
            print(json.dumps(pool_pick(a.bvid), ensure_ascii=False))
        else:
            for r in pool_list(a.limit):
                print(f"  {r['bvid']}  {r['duration']//60:>2}分 {r['play']:>8}  {r['topic']:<8} {r['title'][:36]}")
        return 0
    if a.cmd == "journal":
        print(json.dumps(journal_write(a.bvid, {
            "encounter": a.encounter, "inference": a.inference, "revision": a.revision,
            "missing": a.missing, "next_response": a.next_response, "author_view": a.author_view,
        }), ensure_ascii=False))
        return 0
    if a.cmd == "persona":
        print(json.dumps(persona_write(a.line, a.source), ensure_ascii=False))
        return 0
    if a.cmd == "question":
        if a.sub == "add":
            print(json.dumps(question_add(a.bvid, a.text), ensure_ascii=False))
        else:
            print(json.dumps(questions_pending(), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "study":
        if a.sub == "tick":
            print(json.dumps(study_tick(), ensure_ascii=False))
        elif a.sub == "pending":
            print(json.dumps(pending_show(), ensure_ascii=False, indent=2))
        else:
            pending_clear()
            print(json.dumps({"ok": True, "message": "待学已清"}))
        return 0
    if a.cmd == "frames":
        print(json.dumps(frames_of(a.target, a.count, a.cols, a.width), ensure_ascii=False))
        return 0
    if a.cmd == "plan":
        st = quota_status()
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
