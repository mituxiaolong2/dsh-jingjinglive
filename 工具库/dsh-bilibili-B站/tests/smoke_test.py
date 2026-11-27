# -*- coding: utf-8 -*-
"""B站插件冒烟：关键 Python 能编译 + 契约文件齐全"""
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    for name in ("bililearn.py", "fun.py"):
        f = ROOT / name
        assert f.exists(), f"缺 {name}"
        py_compile.compile(str(f), doraise=True)
        print(f"✅ {name} 编译通过")
    for name in ("package.json", "cordis.patch.yml", "index.js", "client.js"):
        assert (ROOT / name).exists(), f"缺 {name}"
    print("✅ B站插件冒烟通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
