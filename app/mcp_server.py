"""最小 MCP server（stdio，newline-delimited JSON-RPC）。

不依赖第三方 SDK：协议面只用到 initialize / tools/list / tools/call 三个方法，
手写可控、也能在没有 Node 的环境里跑。

启动：
    python -m app.mcp_server
客户端配置（Claude Code / Cursor 等）指向这条命令即可。
"""
from __future__ import annotations

import json
import sys

from .db import connect, loads
from .pipeline.publish import publish_claims
from .project import normalize_remote
from .retrieval.context import build_context, get_claims

SERVER_INFO = {"name": "memory-hub", "version": "0.1.0"}
PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "memory_load_context",
        "description": "开工时调用。返回项目红线（pinned）、高相关知识、以及其余条目的目录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "本次预计会改动的文件路径"},
                "repo": {"type": "string", "description": "项目 key，如 github.com/owner/repo"},
                "limit": {"type": "integer", "description": "最多返回多少条正文"},
            },
        },
    },
    {
        "name": "memory_search",
        "description": "按关键词检索项目知识。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "repo": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_get",
        "description": "按 id 展开条目全文（含 scope / 验证强度 / 影响面）。",
        "inputSchema": {
            "type": "object",
            "properties": {"ids": {"type": "array", "items": {"type": "integer"}}},
            "required": ["ids"],
        },
    },
    {
        "name": "memory_report",
        "description": "上报一条新知识。必须带 repo（项目 key）；无项目归属一律拒绝。"
                       "as_issue=true 时同时建一条待修缺陷（缺陷的事实进 claim，状态进 task）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "subject": {"type": "string"},
                "predicate": {"type": "string"},
                "value": {"type": "string"},
                "kind": {"type": "string", "enum": ["fact", "decision", "open"]},
                "scope": {"type": "string"},
                "blast_radius": {"type": "string", "enum": ["high", "low"]},
                "as_issue": {"type": "boolean", "description": "这是当前系统尚未修复的缺陷"},
            },
            "required": ["repo", "subject", "predicate", "value"],
        },
    },
    {
        "name": "memory_task_list",
        "description": "查看项目进度（独立于 claim 的 task 视图）。",
        "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}}},
    },
    {
        "name": "memory_handoff",
        "description": "取某个会话的交接包：改了什么 / 为什么 / 哪些没验证 / 卡点 / 下一步。",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "integer"}},
            "required": ["session_id"],
        },
    },
]

EMPTY_ANCHORS = {"files_read": [], "files_written": [], "commands": [], "test_setups": [], "skipped": []}


def _text(payload) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]}


def call_tool(name: str, args: dict) -> dict:
    repo = normalize_remote(args.get("repo")) if args.get("repo") else None

    if name == "memory_load_context":
        with connect() as conn:
            data = build_context(conn, files=args.get("files") or [], limit=args.get("limit"), repo=repo)
        return _text(data)

    if name == "memory_search":
        q = (args.get("query") or "").strip()
        if not q:
            return _text({"error": "query 不能为空"})
        with connect() as conn:
            sql = ("SELECT * FROM claims WHERE state IN ('active','stale') "
                   "AND (subject LIKE ? OR predicate LIKE ? OR value LIKE ?)")
            params: list = [f"%{q}%"] * 3
            if repo:
                sql += " AND repo=?"
                params.append(repo)
            sql += " ORDER BY updated_at DESC LIMIT ?"
            params.append(int(args.get("limit") or 20))
            rows = conn.execute(sql, params).fetchall()
        return _text({"count": len(rows), "items": [
            {"id": r["id"], "subject": r["subject"], "predicate": r["predicate"],
             "summary": r["value"][:120], "kind": r["kind"], "scope": r["scope"],
             "verify_strength": r["verify_strength"], "blast_radius": r["blast_radius"]}
            for r in rows]})

    if name == "memory_get":
        with connect() as conn:
            return _text({"items": get_claims(conn, args.get("ids") or [])})

    if name == "memory_report":
        if not repo:
            return _text({"error": "拒绝上报：缺少可识别的项目（repo 需要是 git remote 形式）"})
        claim = {
            "kind": args.get("kind") if args.get("kind") in {"fact", "decision", "open"} else "fact",
            "subject": args.get("subject"), "predicate": args.get("predicate"),
            "value": args.get("value"), "scope": args.get("scope") or "没想过",
            "blast_radius": args.get("blast_radius") or "low",
            "verified": False,   # agent 自述不算验证（D9）
            "code_ref": None,
            "is_issue": bool(args.get("as_issue")),
        }
        with connect() as conn:
            author = conn.execute(
                "SELECT id FROM users WHERE name='agent'").fetchone()
            aid = author["id"] if author else conn.execute(
                "INSERT INTO users (name) VALUES ('agent')").lastrowid
            sid = conn.execute(
                """INSERT INTO sessions (author_id,agent_app,capture_mode,repo,status,trigger,lifecycle)
                   VALUES (?,?, 'agent_report', ?, 'received', 'agent_report', 'closed')""",
                (aid, "mcp", repo)).lastrowid
            res = publish_claims(sid, aid, [claim], EMPTY_ANCHORS, conn=conn, repo=repo)
            conn.execute("UPDATE sessions SET status='published' WHERE id=?", (sid,))
        return _text({"ok": True, "result": res})

    if name == "memory_task_list":
        with connect() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY updated_at DESC LIMIT 50").fetchall()
        return _text({"count": len(rows), "items": [dict(r) for r in rows]})

    if name == "memory_handoff":
        with connect() as conn:
            row = conn.execute("SELECT * FROM handoffs WHERE session_id=? ORDER BY id DESC LIMIT 1",
                               (args.get("session_id"),)).fetchone()
        return _text({"handoff": dict(row) if row else None})

    return _text({"error": f"unknown tool: {name}"})


def handle(req: dict) -> dict | None:
    mid = req.get("id")
    method = req.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid,
                "result": {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                           "serverInfo": SERVER_INFO}}
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        try:
            result = call_tool(params.get("name"), params.get("arguments") or {})
        except Exception as e:  # 工具异常也要回成 MCP 错误，不能让进程挂掉
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method in ("ping",):
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"method not found: {method}"}}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700, "message": "parse error"}}), flush=True)
            continue
        resp = handle(req)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
