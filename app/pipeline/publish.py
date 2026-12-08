"""发布：把蒸馏产物写成 claim（合并 / 版本 / 证据），并算 verify_strength。"""
from __future__ import annotations

from ..db import connect, dumps


def calc_verify_strength(scope: str, has_verification: bool, has_code_ref: bool,
                         code_verified: bool = False) -> str:
    """D6：确定性规则，不由模型自评。"""
    if (scope or "").strip() in {"", "没想过"}:
        return "弱"
    if has_verification and has_code_ref and code_verified:
        return "强"
    if has_verification or has_code_ref:
        return "弱"
    return "未验证"


def _has_test_cmd(anchors: dict) -> bool:
    """验证动作由锚点判定，不信模型自述（D9）。"""
    return bool(anchors.get("test_setups"))


def publish_claims(session_id: int, author_id: int, claims: list[dict],
                   anchors: dict, conn=None) -> list[dict]:
    results = []
    own = conn is None
    ctx = connect() if own else conn
    if own:
        conn = ctx.__enter__()
    try:
        test_run = _has_test_cmd(anchors)
        for c in claims:
            subject = (c.get("subject") or "").strip()
            predicate = (c.get("predicate") or "").strip()
            value = (c.get("value") or "").strip()
            if not (subject and predicate and value):
                continue
            kind = c.get("kind") if c.get("kind") in {"fact", "decision", "open"} else "fact"
            scope = (c.get("scope") or "没想过").strip()
            code_ref = c.get("code_ref")
            is_ver = bool(c.get("verified")) and test_run
            strength = calc_verify_strength(scope, is_ver, bool(code_ref))

            row = conn.execute(
                "SELECT * FROM claims WHERE subject=? AND predicate=? AND state='active'",
                (subject, predicate),
            ).fetchone()

            if row is None:
                cur = conn.execute(
                    """INSERT INTO claims (subject,predicate,value,kind,scope,verify_strength,code_ref,state)
                       VALUES (?,?,?,?,?,?,?,'active')""",
                    (subject, predicate, value, kind, scope, strength, dumps(code_ref)),
                )
                claim_id, action, rev = cur.lastrowid, "created", 1
                conn.execute(
                    """INSERT INTO claim_revisions (claim_id,rev,prev_value,new_value,new_state,by_session,why)
                       VALUES (?,?,?,?,?,?,?)""",
                    (claim_id, 1, None, value, "active", session_id, "首次入库"),
                )
            elif row["value"].strip() == value:
                claim_id, action, rev = row["id"], "unchanged", row["current_rev"]
                # 不变值也补证据，但不升置信度
            else:
                claim_id, action, rev = row["id"], "updated", row["current_rev"] + 1
                conn.execute(
                    """UPDATE claims
                       SET value=?, kind=?, scope=?, verify_strength=?, code_ref=?,
                           current_rev=?, updated_at=datetime('now')
                       WHERE id=?""",
                    (value, kind, scope, strength, dumps(code_ref), rev, claim_id),
                )
                # D11：合并成功 ≠ 结论正确，置信度不因「改了」而提升
                conn.execute(
                    """INSERT INTO claim_revisions
                       (claim_id,rev,prev_value,new_value,prev_state,new_state,by_session,why)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (claim_id, rev, row["value"], value, row["state"], "active", session_id, "更新（无冲突）"),
                )

            conn.execute(
                """INSERT OR IGNORE INTO claim_evidence
                   (claim_id,session_id,extract_pos,is_verification) VALUES (?,?,?,?)""",
                (claim_id, session_id, f"rev{rev}", 1 if is_ver else 0),
            )
            results.append({"claim_id": claim_id, "action": action, "subject": subject,
                            "predicate": predicate, "verify_strength": strength})
        return results
    finally:
        if own:
            ctx.__exit__(None, None, None)
