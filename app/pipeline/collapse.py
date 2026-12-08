"""库内归并（collapse）：把已有 active claim 里「讲同一件事」的收敛成一条。

和 merge.decide 的区别：
- merge.decide 在入库时把新条目对到已有条目（一次一条）
- collapse 在库内做批量收敛，专门治「同一主题被拆成 6 条」这种历史遗留

两者都用同一个判据：主题相同即同一件事，粒度不同也算。
"""
from __future__ import annotations

import json
import logging

from ..config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, LLM_PROVIDER
from . import similar

log = logging.getLogger("memory.collapse")

CLUSTER_THRESHOLD = 0.28

COLLAPSE_PROMPT = """下面是从同一个团队知识库里挑出来的一组条目，它们可能是同一件事的不同说法。

%s

请判断：它们是否在讲同一件事？
- 是：把它们合并成一条，保留全部有效信息（结论、适用条件、理由），不要丢细节。
- 否：输出 same=false。

只输出 JSON：
{"same": true, "merged": {"kind":"fact|decision|open","subject":"...","predicate":"...","value":"...","scope":"..."}}
或
{"same": false}
"""


def cluster(rows, threshold: float = CLUSTER_THRESHOLD):
    """贪心聚类：与簇代表的相似度 ≥ threshold 就归入该簇。"""
    clusters: list[list] = []
    reps: list = []
    for r in rows:
        best_i, best_s = None, 0.0
        for i, rep in enumerate(reps):
            s = similar.jaccard(similar.row_key(r), similar.row_key(rep))
            if s > best_s:
                best_i, best_s = i, s
        if best_i is not None and best_s >= threshold:
            clusters[best_i].append(r)
        else:
            reps.append(r)
            clusters.append([r])
    return clusters


def _fmt(rows) -> str:
    return "\n".join(
        f"[{r['id']}] kind={r['kind']} | {r['subject']} / {r['predicate']}\n"
        f"     结论：{r['value']}\n     scope：{r['scope']}"
        for r in rows
    )


def _llm(prompt: str) -> dict:
    import httpx
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY 未设置")
    r = httpx.post(
        f"{DEEPSEEK_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json={"model": DEEPSEEK_MODEL, "messages": [{"role": "user", "content": prompt}],
              "temperature": 0.0, "response_format": {"type": "json_object"}},
        timeout=120,
    )
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])


def _stub(rows) -> dict:
    """离线：直接把最长的一条当结果，用于测试。"""
    best = max(rows, key=lambda r: len(r["value"]))
    return {"same": True, "merged": {
        "kind": best["kind"], "subject": best["subject"],
        "predicate": best["predicate"], "value": best["value"], "scope": best["scope"],
    }}


def decide_cluster(rows, provider: str | None = None) -> dict:
    provider = provider or LLM_PROVIDER
    if len(rows) < 2:
        return {"same": False}
    try:
        return _stub(rows) if provider == "stub" else _llm(COLLAPSE_PROMPT % _fmt(rows))
    except Exception as e:
        log.warning("collapse failed for ids=%s: %s", [r["id"] for r in rows], e)
        return {"same": False}


GROUP_PROMPT = """下面是一个团队知识库里的条目。请把**在讲同一件事**的条目分到一组（粒度、措辞不同也算同一件事）。

%s

要求：
- 每条最多出现在一个组里；单独一条、没有同类的不要输出。
- 对每个组给出合并后的结果，保留全部有效信息（理由、适用条件、边界），不要丢细节。
- 判定标准是**主题是否相同**，不是字面是否相似。
  例：「触发机制 / 双触发源」和「session 收尾触发 / 实现方式」属于同一主题下的不同细节，应合并。

只输出 JSON：
{"groups":[{"ids":[1,2,3],"merged":{"kind":"fact|decision|open","subject":"...","predicate":"...","value":"...","scope":"..."}}]}
如果没有需要合并的，输出 {"groups":[]}
"""


def group_by_llm(rows, batch: int = 25):
    """让模型直接分组。比字符相似度可靠：同一主题的不同措辞，Jaccard 会漏。"""
    groups = []
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        if len(chunk) < 2:
            continue
        body = "\n".join(
            f"[{r['id']}] {r['subject']} / {r['predicate']} — {r['value'][:160]}（scope: {r['scope']}）"
            for r in chunk
        )
        try:
            d = _llm(GROUP_PROMPT % body)
        except Exception as e:
            log.warning("grouping batch %s failed: %s", i, e)
            continue
        for g in d.get("groups") or []:
            ids = [x for x in (g.get("ids") or []) if isinstance(x, int)]
            if len(ids) >= 2 and g.get("merged"):
                groups.append((ids, g["merged"]))
    return groups


def run(conn, provider: str | None = None, apply: bool = False) -> list[dict]:
    provider = provider or LLM_PROVIDER
    rows = conn.execute(
        "SELECT id,repo,kind,subject,predicate,value,scope,current_rev FROM claims "
        "WHERE state='active' ORDER BY id"
    ).fetchall()

    # 只在同一个项目内收敛：跨项目的相似主题是不同知识
    by_repo: dict[str, list] = {}
    for r in rows:
        by_repo.setdefault(r["repo"] or "", []).append(r)

    pairs: list[tuple[list[int], dict | None]] = []
    for _key, group in by_repo.items():
        if provider == "stub":
            for cl in cluster(group):
                if len(cl) < 2:
                    continue
                d = _stub(cl)
                pairs.append(([r["id"] for r in cl], d.get("merged")))
        else:
            pairs.extend(group_by_llm(group))

    by_id = {r["id"]: r for r in rows}
    out = []
    used: set[int] = set()
    for ids, merged in pairs:
        ids = [i for i in ids if i in by_id and i not in used]
        if len(ids) < 2:
            continue
        used.update(ids)
        rep = min(ids)
        members = [i for i in ids if i != rep]
        out.append({"ids": ids, "action": "merged", "into": rep,
                    "subject": merged.get("subject"), "value": (merged.get("value") or "")[:80]})
        if apply:
            conn.execute(
                """UPDATE claims SET kind=?,subject=?,predicate=?,value=?,scope=?,
                   current_rev=current_rev+1, updated_at=datetime('now') WHERE id=?""",
                (merged.get("kind") or by_id[rep]["kind"],
                 merged.get("subject") or by_id[rep]["subject"],
                 merged.get("predicate") or by_id[rep]["predicate"],
                 merged.get("value") or by_id[rep]["value"],
                 merged.get("scope") or by_id[rep]["scope"], rep),
            )
            for mid in members:
                conn.execute(
                    "UPDATE claims SET state='superseded', superseded_by=?, updated_at=datetime('now') WHERE id=?",
                    (rep, mid),
                )
    return out
