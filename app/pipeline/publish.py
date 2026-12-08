"""发布：把蒸馏产物写成 claim（合并 / 版本 / 证据），并算 verify_strength。"""
from __future__ import annotations

from ..db import connect, dumps
from ..config import BLAST_PUBLISH_ALLOW, blast_key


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
                   anchors: dict, conn=None, decisions: list[dict] | None = None,
                   repo: str | None = None) -> list[dict]:
    """decisions 与 claims 等长，来自 merge.decide()；缺省时退化为精确 key 匹配。"""
    results = []
    own = conn is None
    ctx = connect() if own else conn
    if own:
        conn = ctx.__enter__()
    try:
        test_run = _has_test_cmd(anchors)
        decisions = decisions or []
        for idx, c in enumerate(claims):
            subject = (c.get("subject") or "").strip()
            predicate = (c.get("predicate") or "").strip()
            value = (c.get("value") or "").strip()
            if not (subject and predicate and value):
                continue
            kind = c.get("kind") if c.get("kind") in {"fact", "decision", "open"} else "fact"
            scope = (c.get("scope") or "没想过").strip()
            code_ref = c.get("code_ref")
            blast = blast_key(c.get("blast_radius"))
            is_ver = bool(c.get("verified")) and test_run
            strength = calc_verify_strength(scope, is_ver, bool(code_ref))
            publish_ok = blast in BLAST_PUBLISH_ALLOW
            # 没有项目归属 = 孤儿。不激活：它无法被归并、无法按项目检索、
            # 无法绑代码坐标过期，进主库只会成为没人找得到的噪音。
            orphan = not repo

            # 先看归并决策；没有再退回精确 key 匹配
            decision = decisions[idx] if idx < len(decisions) else {"op": "new"}
            row = None
            if decision.get("op") == "merge" and decision.get("target_id"):
                row = conn.execute(
                    "SELECT * FROM claims WHERE id=? AND state='active'",
                    (decision["target_id"],),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM claims WHERE subject=? AND predicate=? AND state='active'",
                    (subject, predicate),
                ).fetchone()

            if row is None:
                state = "orphan" if orphan else ("active" if publish_ok else "filtered")
                cur = conn.execute(
                    """INSERT INTO claims (repo,subject,predicate,value,kind,scope,verify_strength,code_ref,blast_radius,state)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (repo, subject, predicate, value, kind, scope, strength, dumps(code_ref), blast, state),
                )
                claim_id, action, rev = cur.lastrowid, ("created" if state == "active" else state), 1
                why = ("首次入库" if state == "active"
                       else ("无项目归属，隔离为 orphan，指派项目后可激活" if orphan
                             else f"首次入库但影响面={blast}被过滤，未激活"))
                conn.execute(
                    """INSERT INTO claim_revisions (claim_id,rev,prev_value,new_value,new_state,by_session,why)
                       VALUES (?,?,?,?,?,?,?)""",
                    (claim_id, 1, None, value, state, session_id, why),
                )
            elif row["value"].strip() == value:
                claim_id, action, rev = row["id"], "unchanged", row["current_rev"]
                # 不变值也补证据，但不升置信度
            else:
                claim_id, action, rev = row["id"], "updated", row["current_rev"] + 1
                merged = decision.get("op") == "merge"
                # 归并时保留信息量更大的那条 value，避免用短句覆盖长句
                new_value = value if len(value) >= len(row["value"] or "") else row["value"]
                conn.execute(
                    """UPDATE claims
                       SET value=?, kind=?, scope=?, verify_strength=?, code_ref=?, blast_radius=?,
                           repo=COALESCE(repo, ?), current_rev=?, updated_at=datetime('now')
                       WHERE id=?""",
                    (new_value, kind, scope, strength, dumps(code_ref), blast, repo, rev, claim_id),
                )
                if merged:
                    action = "merged"
                # D11：合并成功 ≠ 结论正确，置信度不因「改了」而提升
                why = (f"归并到 #{claim_id}（原主体：{row['subject']} / {row['predicate']}）"
                       if merged and (row["subject"] != subject or row["predicate"] != predicate)
                       else ("归并（同主体）" if merged else "更新（无冲突）"))
                conn.execute(
                    """INSERT INTO claim_revisions
                       (claim_id,rev,prev_value,new_value,prev_state,new_state,by_session,why)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (claim_id, rev, row["value"], new_value, row["state"], "active", session_id, why),
                )

            conn.execute(
                """INSERT OR IGNORE INTO claim_evidence
                   (claim_id,session_id,extract_pos,is_verification) VALUES (?,?,?,?)""",
                (claim_id, session_id, f"rev{rev}", 1 if is_ver else 0),
            )
            results.append({"claim_id": claim_id, "action": action, "subject": subject,
                            "predicate": predicate, "verify_strength": strength,
                            "blast_radius": blast})
        return results
    finally:
        if own:
            ctx.__exit__(None, None, None)
