"""相似度：中文按字符二元组做 Jaccard，够用且无需外部依赖。

用途是给归并找候选——不是做最终判定，判定交给模型。
"""
from __future__ import annotations

import re

_PUNCT = re.compile(r"[\s\-_/\\.,:;|()（）\[\]「」【】、。，：；]+")


def bigrams(text: str) -> set[str]:
    s = _PUNCT.sub("", (text or "").lower())
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _key(subject: str, predicate: str, value: str) -> set[str]:
    # subject 重复一次，避免长 value 盖过主题
    return bigrams(subject) | bigrams(subject) | bigrams(predicate) | bigrams(value)


def claim_key(c: dict) -> set[str]:
    return _key(c.get("subject") or "", c.get("predicate") or "", c.get("value") or "")


def row_key(row) -> set[str]:
    return _key(row["subject"], row["predicate"], row["value"])


def score(candidate: dict, row) -> float:
    return jaccard(claim_key(candidate), row_key(row))
