"""归并（D14 第 1 条）：把新候选对到库里已有条目，决定「更新哪条 / 新建」。

两段：
1. 用字符二元组 Jaccard 找候选（便宜、可解释）；
2. 把候选与新条目一起交给模型判断同不同一件事（语义判定，模型擅长，Jaccard 不擅长）。
"""
from __future__ import annotations

import json
import logging

from ..config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, LLM_PROVIDER
from . import similar

log = logging.getLogger("memory.merge")

# 低于这个相似度不送模型判断，直接当新条目：避免把明显无关的东西塞进 prompt 干扰判断
CANDIDATE_FLOOR = 0.12
TOP_K = 5

MERGE_PROMPT = """你在把一个团队知识库的新条目合并进已有条目。只输出 JSON。

已有条目（id | 主体 | 关系 | 结论）：
%s

本次候选：
%s

对每个候选判断：
- 若它与某条已有条目讲的是**同一件事**（只是措辞、粒度或粒度不同），选 merge，给出目标 id。
- 若是不同的知识，选 new。
- 若与目标条目**内容矛盾**（同一件事但结论相反），选 merge 并标 conflict=true。

判定原则：
- 「同一件事」看的是**主题**是否相同，而不是字面是否相似。
  例：「触发机制/双触发源」和「session 收尾触发/实现方式」是同一主题下不同粒度的描述，算同一件事。
- 只有确认无关时才 new。宁可合并，也不要制造重复条目。

输出格式：
{"decisions":[{"candidate":0,"op":"merge","target_id":12,"conflict":false},{"candidate":1,"op":"new"}]}
"""


def _fmt_existing(rows) -> str:
    return "\n".join(
        f"[{r['id']}] {r['subject']} | {r['predicate']} | {r['value'][:180]}"
        for r in rows
    )


def _fmt_candidates(pairs) -> str:
    return "\n".join(
        f"[{i}] {c['subject']} | {c['predicate']} | {c['value'][:180]}"
        for i, (c, _rows) in enumerate(pairs)
    )


def _llm_decide(prompt: str) -> list[dict]:
    import httpx

    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY 未设置")
    r = httpx.post(
        f"{DEEPSEEK_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json={"model": DEEPSEEK_MODEL,
              "messages": [{"role": "user", "content": prompt}],
              "temperature": 0.0,
              "response_format": {"type": "json_object"}},
        timeout=120,
    )
    r.raise_for_status()
    data = json.loads(r.json()["choices"][0]["message"]["content"])
    if isinstance(data, dict):
        data = data.get("decisions") or []
    return [d for d in data if isinstance(d, dict)]


def _stub_decide(pairs, active_rows) -> list[dict]:
    """离线：只做相似度判定，阈值取高一点，保证测试可复现。"""
    out = []
    for i, (c, rows) in enumerate(pairs):
        best, best_score = None, 0.0
        for r in rows:
            s = similar.score(c, r)
            if s > best_score:
                best, best_score = r, s
        if best is not None and best_score >= 0.35:
            out.append({"candidate": i, "op": "merge", "target_id": best["id"], "conflict": False})
        else:
            out.append({"candidate": i, "op": "new"})
    return out


def decide(conn, candidates: list[dict], provider: str | None = None,
           repo: str | None = None) -> list[dict]:
    """返回与 candidates 等长的决策列表：[{"op":"merge","target_id":N} | {"op":"new"}]

    repo 非空时只在**同一个项目**内找合并目标——跨项目合并会把不同仓的知识搅在一起。
    """
    provider = provider or LLM_PROVIDER
    if not candidates:
        return []

    if repo:
        active = conn.execute(
            "SELECT id, subject, predicate, value FROM claims WHERE state='active' AND repo=?", (repo,)
        ).fetchall()
    else:
        active = conn.execute(
            "SELECT id, subject, predicate, value FROM claims WHERE state='active'"
        ).fetchall()
    pairs = []
    for c in candidates:
        scored = [(r, similar.score(c, r)) for r in active]
        picked = [r for r, s in sorted(scored, key=lambda x: -x[1]) if s >= CANDIDATE_FLOOR][:TOP_K]
        pairs.append((c, picked))

    # 完全没有候选的，直接 new，不必调模型
    need = [(i, p) for i, p in enumerate(pairs) if p[1]]
    decisions: dict[int, dict] = {i: {"op": "new"} for i, _ in enumerate(pairs)}
    if not need:
        return [decisions[i] for i in range(len(pairs))]

    flat_rows = [r for _, (_, rows) in need for r in rows]
    # 去重保持顺序
    seen, uniq = set(), []
    for r in flat_rows:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        uniq.append(r)

    # 候选下标需要重映射成紧凑索引
    compact = [(orig_idx, c, rows) for orig_idx, (c, rows) in need]
    prompt = MERGE_PROMPT % (
        _fmt_existing(uniq),
        "\n".join(f"[{k}] {c['subject']} | {c['predicate']} | {c['value'][:200]}"
                  for k, (_, c, _rows) in enumerate(compact)),
    )

    try:
        if provider == "stub":
            raw = _stub_decide([(c, rows) for _, c, rows in compact], None)
        else:
            raw = _llm_decide(prompt)
    except Exception as e:
        log.warning("merge decision failed, falling back to new: %s", e)
        return [decisions[i] for i in range(len(pairs))]

    valid_ids = {r["id"] for r in uniq}
    for d in raw:
        k = d.get("candidate")
        if not isinstance(k, int) or not (0 <= k < len(compact)):
            continue
        orig_idx = compact[k][0]
        if d.get("op") == "merge" and d.get("target_id") in valid_ids:
            decisions[orig_idx] = {"op": "merge", "target_id": d["target_id"],
                                   "conflict": bool(d.get("conflict"))}
        else:
            decisions[orig_idx] = {"op": "new"}

    return [decisions[i] for i in range(len(pairs))]
