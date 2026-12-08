"""导出 agent 中立上下文包（D4）：markdown，任何 Agent 都能读。

不做 session 格式转换器——那是追厂商迭代、必然坏。导出的是一份
可以直接放进 `AGENTS.md` / `CLAUDE.md` 的项目认知片段。
"""
from __future__ import annotations

from .db import loads
from .project import project_host, project_name

KIND_TITLE = {"fact": "事实", "decision": "决策", "open": "待定的分歧"}


def export_markdown(conn, repo: str, limit: int = 60) -> str:
    rows = conn.execute(
        "SELECT * FROM claims WHERE repo=? AND state='active' "
        "ORDER BY pinned DESC, blast_radius DESC, updated_at DESC LIMIT ?", (repo, limit)).fetchall()

    pinned = [r for r in rows if r["pinned"]]
    rest = [r for r in rows if not r["pinned"]]

    lines = [
        f"# 项目记忆 · {project_name(repo)}",
        "",
        f"> 来源：共享记忆平台。项目 `{repo}`，共 {len(rows)} 条 active。",
        "> 每条都带 **适用条件（scope）** 和 **验证强度**。",
        "> 验证强度为「弱 / 未验证」的条目不要直接当事实用，先自己确认。",
        "",
    ]

    if pinned:
        lines += ["## 红线（务必遵守）", ""]
        for r in pinned:
            lines.append(f"- **{r['subject']}**：{r['value']}")
        lines.append("")

    for kind in ("fact", "decision", "open"):
        group = [r for r in rest if r["kind"] == kind]
        if not group:
            continue
        lines += [f"## {KIND_TITLE[kind]}", ""]
        for r in group:
            ref = loads(r["code_ref"]) or {}
            where = f"（`{ref.get('file')}`）" if ref.get("file") else ""
            lines.append(f"- **{r['subject']} / {r['predicate']}**{where}")
            lines.append(f"  {r['value']}")
            lines.append(f"  <sub>适用条件：{r['scope']} · 验证：{r['verify_strength']} · 影响面：{r['blast_radius']}"
                         f"{' · 主干默认（无 commit 证据）' if r['bind_type'] == 'main_default' else ''}</sub>")
        lines.append("")

    host = project_host(repo)
    lines += ["---", f"由 memory-hub 生成 · {host}"]
    return "\n".join(lines)
