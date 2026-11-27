# -*- coding: utf-8 -*-
"""行为决策引擎冒烟：日常活动 + 三自引擎"""
import subprocess
import sys
from pathlib import Path

RE = Path(__file__).resolve().parents[1]
LAUNCHER = Path(r"E:\DSH_tools\launcher")


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def main() -> int:
    r = run([sys.executable, "-X", "utf8", str(RE / "src" / "日常活动" / "life_engine.py"), "--status"])
    assert r.returncode == 0, r.stderr
    assert "行为决策引擎状态" in r.stdout
    print("✅ 日常活动 --status 通过")

    r = run([sys.executable, "-X", "utf8", str(LAUNCHER / "three_engines.py"), "--status"])
    assert r.returncode == 0, r.stderr
    print("✅ 三自引擎 --status 通过")
    print("✅ 行为决策引擎冒烟全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
