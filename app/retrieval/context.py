"""注入上下文（D15）：pinned 全给 + 按 score 取预算内条目 + 其余给目录。"""
from __future__ import annotations

from ..config import BLAST_INJECT_ALLOW, CATALOG_MAX, CTX_MAX_CLAIMS, CTX_TOKEN_BUDGET, blast_key
from ..db import loads


def _score(row, want: set[str]) -> float:
    ref = loads(row["code_ref"]) or {}
    f = (ref.get("file") or "").lower()
    if f and f in want:
        rel = 10
    elif f and want and any(f.rsplit("/", 1)[0] == w.rsplit("/", 1)[0] for w in want):
        rel = 5
    elif f and any(w.startswith(f.rsplit("/", 1)[0]) for w in want):
        rel = 3
    else:
        rel = 1
    conf = {"强": 1.0, "弱": 0.5, "未验证": 0.3}.get(row["verify_strength"], 0.3)
    fresh = 1.0 if row["state"] != "stale" else 0.1
    return rel * conf * fresh


def _brief(r) -> dict:
    return {"id": r["id"], "subject": r["subject"], "predicate": r["predicate"],
            "summary": r["value"][:80], "kind": r["kind"], "scope": r["scope"],
            "verify_strength": r["verify_strength"], "blast_radius": r["blast_radius"],
            "repo": r["repo"]}


def build_context(conn, files: list[str] | None = None, limit: int | None = None,
                  repo: str | None = None) -> dict:
    sql = "SELECT * FROM claims WHERE state IN ('active','stale')"
    args: list = []
    if repo:
        sql += " AND repo=?"
        args.append(repo)
    rows = conn.execute(sql, args).fetchall()
    # 注入侧按 blast 档位过滤（MEMORY_BLAST_INJECT）
    rows = [r for r in rows if blast_key(r["blast_radius"]) in BLAST_INJECT_ALLOW]

    want = {f.lower().replace("\\", "/") for f in (files or []) if f}
    ordered = sorted(rows, key=lambda r: (-(r["pinned"] or 0), -_score(r, want)))
    pinned = [r for r in ordered if r["pinned"]]
    rest = [r for r in ordered if not r["pinned"]]

    picked, used = [], 0
    cap = limit or CTX_MAX_CLAIMS
    for r in rest:
        cost = max(1, len(r["value"]) // 4)
        if len(picked) >= cap or used + cost > CTX_TOKEN_BUDGET:
            break
        picked.append(r)
        used += cost

    start = len(pinned) + len(picked)
    return {
        "pinned": [_brief(r) for r in pinned],
        "context": [_brief(r) for r in picked],
        "catalog": [_brief(r) for r in ordered[start:start + CATALOG_MAX]],
        "budget": {"max_claims": cap, "used_claims": len(picked),
                   "max_tokens": CTX_TOKEN_BUDGET, "est_tokens": used},
    }


def get_claims(conn, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT * FROM claims WHERE id IN ({ph})", ids).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["code_ref"] = loads(r["code_ref"])
        out.append(d)
    return out
