# -*- coding: utf-8 -*-
"""记忆体冒烟：脚本能编译 + DSH 插件契约齐全"""
import json
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    for n in ("memory_bm25.py", "memory_audit.py", "memory_scheduler.py", "dsh-memory-backup.py"):
        f = ROOT / "src" / n
        assert f.exists(), f"缺 src/{n}"
        py_compile.compile(str(f), doraise=True)
        print(f"✅ src/{n} 编译通过")
    for n in ("package.json", "cordis.patch.yml", "index.js", "client.js"):
        p = ROOT / n
        assert p.exists(), f"缺插件契约 {n}"
        print(f"✅ 契约 {n} 在")
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert "dsh" in pkg, "package.json 缺 dsh 段"
    print("✅ 记忆体冒烟通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
