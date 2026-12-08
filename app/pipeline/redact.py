"""脱敏：在接收侧、落盘前完成（D7）。"""
from __future__ import annotations

import re

# 只做「一定不能落盘」的高置信模式；低置信的交给人工/后续模型抽检
PATTERNS = [
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED:api_key]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED:github_token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws_key]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-\._~\+/]{20,}=*"), "Bearer [REDACTED:token]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\b\s*[:=]\s*['\"]?[^\s'\"]{6,}"),
     r"\1=[REDACTED:secret]"),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED:email]"),
    (re.compile(r"\b(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b"), "[REDACTED:internal_ip]"),
]


def redact(text: str) -> tuple[str, list[str]]:
    hits: list[str] = []
    out = text
    for pat, repl in PATTERNS:
        new, n = pat.subn(repl, out)
        if n:
            hits.append(f"{pat.pattern[:40]}x{n}")
            out = new
    return out, hits


def redact_obj(obj, _hits: list[str] | None = None):
    """递归脱敏任意 JSON 结构。"""
    hits = _hits if _hits is not None else []
    if isinstance(obj, str):
        return redact(obj)[0]
    if isinstance(obj, list):
        return [redact_obj(x, hits) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v, hits) for k, v in obj.items()}
    return obj
