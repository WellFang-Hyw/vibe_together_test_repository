"""库内归并 CLI。

用法：
  python tools/collapse.py            # 预演，只打印会合并哪些簇
  python tools/collapse.py --apply    # 真合并（被并掉的置 superseded，不删除）
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.db import connect
from app.pipeline import collapse


def main() -> int:
    apply = "--apply" in sys.argv
    with connect() as conn:
        before = conn.execute("SELECT COUNT(*) c FROM claims WHERE state='active'").fetchone()["c"]
        report = collapse.run(conn, apply=apply)
        after = conn.execute("SELECT COUNT(*) c FROM claims WHERE state='active'").fetchone()["c"]

    merged = [r for r in report if r["action"] == "merged"]
    apart = [r for r in report if r["action"] == "kept_apart"]
    print(f"clusters: {len(report)}  merged={len(merged)}  kept_apart={len(apart)}")
    print(f"active claims: {before} -> {after}" + ("" if apply else "  (dry-run，未写入)"))
    for r in merged:
        print(f"  merge {r['ids']} -> #{r['into']}  {r['subject']} :: {r['value']}")
    for r in apart:
        print(f"  keep  {r['ids']}  （判定为不同主题）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
