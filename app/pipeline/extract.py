"""蒸馏：把裁剪后的会话事件抽成 claim 候选。

两种 provider：
  stub     —— 离线确定性抽取，认 assistant 文本里的 [claim] 标记行。
             仅用于 M0 打通链路与回归测试，不代表真实蒸馏质量。
  deepseek —— 真调模型（OpenAI 兼容接口），走 D6 的反向提问法。
"""
from __future__ import annotations

import json
import re

from ..config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, LLM_PROVIDER

CLAIM_KINDS = {"fact", "decision", "open"}
_MARK = re.compile(r"\[claim\]\s*(?P<body>.+?)\s*$", re.M)


def _segments(events: list[dict], max_chars: int = 24000) -> list[list[dict]]:
    """按累积字符数切段（§5.3 map 阶段）。"""
    segs, cur, size = [], [], 0
    for ev in events:
        s = len(str(ev.get("text", ""))) + len(str(ev.get("args", ""))) + len(str(ev.get("result", "")))
        if cur and size + s > max_chars:
            segs.append(cur)
            cur, size = [], 0
        cur.append(ev)
        size += s
    if cur:
        segs.append(cur)
    return segs


def _render(seg: list[dict]) -> str:
    out = []
    for ev in seg:
        t = ev.get("type")
        if t == "message":
            who = "用户" if ev.get("role") == "user" else "助手"
            out.append(f"<{who}> {ev.get('text', '')}")
        elif t == "tool_call":
            out.append(f"<工具 {ev.get('name')}> {json.dumps(ev.get('args') or {}, ensure_ascii=False)[:800]}")
            if ev.get("result"):
                out.append(f"<结果> {str(ev['result'])[:600]}")
    return "\n".join(out)


def _stub(seg: list[dict]) -> list[dict]:
    """离线抽取器：只认显式标记，保证测试可复现。

    标记格式（写在助手消息里）：
        [claim] fact | 构建命令 | 用 pnpm | 全环境 | verified
    """
    claims = []
    for ev in seg:
        if ev.get("type") != "message" or ev.get("role") != "assistant":
            continue
        for m in _MARK.finditer(ev.get("text") or ""):
            parts = [p.strip() for p in m.group("body").split("|")]
            if len(parts) < 4:
                continue
            kind, subject, predicate, value = parts[0], parts[1], parts[2], parts[3]
            scope = parts[4] if len(parts) > 4 and parts[4] else "没想过"
            verified = len(parts) > 5 and parts[5].lower() in {"verified", "true", "yes"}
            if kind not in CLAIM_KINDS:
                kind = "fact"
            claims.append({
                "kind": kind, "subject": subject, "predicate": predicate,
                "value": value, "scope": scope, "verified": verified,
                "code_ref": None,
            })
    return claims


PROMPT = """你在从一次开发会话中抽取可复用的项目知识。只输出 JSON 数组。

规则：
1. 只抽「下次做同类事时会用到」的结论，不抽过程叙述。
2. 每条必须填 scope（适用条件）。填不出具体条件就写「没想过」，不要编造。
3. 对每条结论回答：「这条如果错了，最可能错在哪个假设？这个假设在本会话里被验证过吗？」
   没被验证过就填 verified=false。
4. kind 三选一：fact（可验证事实）/ decision（当时的取舍与理由）/ open（多个合理判断并存）。
5. 不要为「看起来完整」而补全。没提到的就是没提到。
6. 如果没有关于本项目的、可复用的结论，返回空数组 []。

输出每项的字段：
{"kind","subject","predicate","value","scope","verified","code_ref"}
code_ref 形如 {"file":"相对路径","symbol":"可选"}，没有就给 null。

--- 会话片段 ---
%s
"""


def _deepseek(seg: list[dict]) -> list[dict]:
    import httpx

    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY 未设置；可用 MEMORY_LLM_PROVIDER=stub 先跑离线链路")

    body = {
        "model": DEEPSEEK_MODEL,
        "messages": [{"role": "user", "content": PROMPT % _render(seg)}],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    r = httpx.post(
        f"{DEEPSEEK_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json=body, timeout=120,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    data = json.loads(content)
    if isinstance(data, dict):
        data = data.get("claims") or data.get("items") or []
    out = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict):
            continue
        kind = c.get("kind") if c.get("kind") in CLAIM_KINDS else "fact"
        out.append({
            "kind": kind,
            "subject": str(c.get("subject") or "")[:200],
            "predicate": str(c.get("predicate") or "")[:200],
            "value": str(c.get("value") or "")[:2000],
            "scope": str(c.get("scope") or "没想过")[:200],
            "verified": bool(c.get("verified")),
            "code_ref": c.get("code_ref") or None,
        })
    return out


def extract_claims(events: list[dict], provider: str | None = None) -> list[dict]:
    provider = provider or LLM_PROVIDER
    fn = _deepseek if provider == "deepseek" else _stub
    claims: list[dict] = []
    for seg in _segments(events):
        try:
            claims.extend(fn(seg))
        except Exception as e:  # 单段失败不影响其他段
            claims.append({"_error": str(e)})
    # 每批上限 15 条（§5.5），保留前 15 条，避免一次吐一堆低质噪音
    return [c for c in claims if "_error" not in c][:15]
