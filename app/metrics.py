"""度量（D15 / D17）：判断这套东西到底有没有用。"""
from __future__ import annotations

NEGATIVE_MARKERS = ("不要", "不能", "禁止", "不可行", "失败", "踩坑", "避免", "放弃", "砍掉", "回退")


def _one(conn, sql: str, args: tuple = ()) -> int:
    row = conn.execute(sql, args).fetchone()
    return int(row[0]) if row else 0


def compute(conn) -> dict:
    total = _one(conn, "SELECT COUNT(*) FROM claims")
    by_state = {k: _one(conn, "SELECT COUNT(*) FROM claims WHERE state=?", (k,))
                for k in ("active", "filtered", "preview", "superseded", "archived", "stale", "discarded")}

    decisions = conn.execute("SELECT value FROM claims WHERE kind='decision'").fetchall()
    neg = sum(1 for r in decisions if any(m in (r[0] or "") for m in NEGATIVE_MARKERS))
    polarity = round(neg / len(decisions), 3) if decisions else None

    sessions = _one(conn, "SELECT COUNT(*) FROM sessions")
    published = _one(conn, "SELECT COUNT(*) FROM sessions WHERE status='published'")
    withdrawn = _one(conn, "SELECT COUNT(*) FROM sessions WHERE status='withdrawn'")
    gated = _one(conn, "SELECT COUNT(*) FROM sessions WHERE status='gated_out'")
    discarded = _one(conn, "SELECT COUNT(*) FROM sessions WHERE status='discarded'")

    hb_total = _one(conn, "SELECT COUNT(*) FROM heartbeats")
    hb_reported = _one(conn, "SELECT COUNT(*) FROM heartbeats WHERE reported_session_id IS NOT NULL")

    repos = [dict(r) for r in conn.execute(
        "SELECT repo, COUNT(*) n FROM claims WHERE state='active' GROUP BY repo ORDER BY n DESC")]
    binds = {k: _one(conn, "SELECT COUNT(*) FROM claims WHERE state='active' AND bind_type=?", (k,))
             for k in ("commit", "main_default")}

    return {
        "claims": {"total": total, **by_state, "by_repo": repos, "by_bind_type": binds},
        "sessions": {"total": sessions, "published": published, "withdrawn": withdrawn,
                     "gated_out": gated, "discarded": discarded},
        "rates": {
            "撤回率": round(withdrawn / (published + withdrawn), 3) if (published + withdrawn) else None,
            "门禁拦截率": round(gated / sessions, 3) if sessions else None,
            "蒸馏空输出率": round(discarded / (published + discarded), 3) if (published + discarded) else None,
            "覆盖率": round(hb_reported / hb_total, 3) if hb_total else None,
            "失败类表述占比": polarity,
            "注入命中率": None,
        },
        "notes": {
            "注入命中率": "需要 MCP 读取侧埋点，尚未实现",
            "覆盖率": "heartbeat 只有 Tier1/2 客户端会上报；无心跳时为空",
        },
    }
