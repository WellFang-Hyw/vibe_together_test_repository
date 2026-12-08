"""代码校验（D3）：把 claim 绑到真实的代码坐标上，验证不过就标 stale。

这是平台从「幻觉看板」变成「可校验库」的分水岭——也是唯一不依赖人自觉的过期机制。
"""
from __future__ import annotations

from pathlib import Path

from ..db import loads


def local_path_for(conn, repo: str) -> str | None:
    row = conn.execute(
        "SELECT git_path FROM sessions WHERE repo=? AND git_path IS NOT NULL "
        "ORDER BY id DESC LIMIT 1", (repo,)).fetchone()
    return row["git_path"] if row else None


def verify_repo(conn, repo: str) -> dict:
    """校验该项目下所有带 code_ref 的 active claim。"""
    root = local_path_for(conn, repo)
    if not root or not Path(root).exists():
        return {"repo": repo, "skipped": True, "reason": "no_local_checkout", "checked": 0}

    rows = conn.execute(
        "SELECT id, code_ref FROM claims WHERE repo=? AND state='active' AND code_ref IS NOT NULL",
        (repo,)).fetchall()
    passed = failed = 0
    for r in rows:
        ref = loads(r["code_ref"]) or {}
        rel = ref.get("file")
        if not rel:
            continue
        if (Path(root) / rel).exists():
            passed += 1
            conn.execute("UPDATE claims SET stale_count=0 WHERE id=?", (r["id"],))
        else:
            failed += 1
            conn.execute(
                "UPDATE claims SET stale_count=stale_count+1, state='stale', "
                "updated_at=datetime('now') WHERE id=?", (r["id"],))
    return {"repo": repo, "skipped": False, "checked": len(rows),
            "passed": passed, "stale": failed, "root": root}
