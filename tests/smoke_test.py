# -*- coding: utf-8 -*-
"""母项目冒烟：跑子模块自测"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    for sub in ("行为决策引擎", "记忆体"):
        t = ROOT / sub / "tests" / "smoke_test.py"
        assert t.exists(), f"缺 {t}"
        r = subprocess.run([sys.executable, "-X", "utf8", str(t)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(f"--- {sub} ---")
        print((r.stdout or r.stderr).strip())
        if r.returncode != 0:
            return 1
    print("✅ 母项目冒烟通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
