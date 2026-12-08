"""缺陷（issue）：claim 记事实，task 记状态（D16 的分工）。

一个 bug 天然横跨两半：
- 「什么条件下会失效、成因是什么」是可复用的知识 → fact claim
- 「待修 / 在修 / 已修、谁负责」是状态 → task

硬塞进 claim 会让读者把它当既定事实接受，不知道这里还欠一个修复。
"""
from __future__ import annotations


def create_issue(conn, claim_id: int, subject: str, predicate: str, value: str,
                 owner_id: int | None = None) -> int | None:
    """给一条缺陷 claim 建 task；同一 claim 已有未关闭的 task 时不重复建。"""
    exists = conn.execute(
        """SELECT t.id FROM tasks t JOIN task_claims tc ON tc.task_id=t.id
           WHERE tc.claim_id=? AND t.status IN ('todo','doing','review') LIMIT 1""",
        (claim_id,)).fetchone()
    if exists:
        return None
    title = f"{subject} — {value[:60]}"
    tid = conn.execute(
        "INSERT INTO tasks (title,module,status,owner_id) VALUES (?,?,'todo',?)",
        (title, predicate, owner_id)).lastrowid
    conn.execute("INSERT INTO task_claims (task_id,claim_id) VALUES (?,?)", (tid, claim_id))
    return tid


def list_open_issues(conn, repo: str | None = None, limit: int = 100) -> list[dict]:
    sql = """SELECT t.id AS task_id, t.status, t.module, t.owner_id, t.updated_at,
                    c.id AS claim_id, c.subject, c.predicate, c.value, c.scope,
                    c.verify_strength, c.blast_radius, c.repo
             FROM tasks t
             JOIN task_claims tc ON tc.task_id = t.id
             JOIN claims c ON c.id = tc.claim_id
             WHERE t.status IN ('todo','doing','review')"""
    args: list = []
    if repo:
        sql += " AND c.repo = ?"
        args.append(repo)
    sql += " ORDER BY c.blast_radius DESC, t.id DESC LIMIT ?"
    args.append(limit)
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def resolve(conn, task_id: int) -> dict:
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        return {"ok": False, "reason": "task not found"}
    conn.execute("UPDATE tasks SET status='done', updated_at=datetime('now') WHERE id=?", (task_id,))
    return {"ok": True, "task_id": task_id, "previous": row["status"]}
