from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from .db import connect, dumps, init_db, loads
from . import gitutil
from .config import (BLAST_INJECT_ALLOW, BLAST_PUBLISH_ALLOW, CATALOG_MAX, CTX_MAX_CLAIMS,
                     CTX_TOKEN_BUDGET, ROOT, blast_key)
from .export import export_markdown
from . import issues as issues_mod
from .metrics import compute as compute_metrics
from .pipeline import anchor as anchor_mod
from .pipeline import gate as gate_mod
from .pipeline import lifecycle as lifecycle_mod
from .pipeline import merge as merge_mod
from .pipeline import publish as publish_mod
from .pipeline import verify as verify_mod
from .pipeline.extract import extract_claims
from .pipeline.redact import redact_obj
from .pipeline.verify import verify_repo
from .project import local_folder, normalize_remote, project_host, project_name
from .retrieval.context import build_context

app = FastAPI(title="memory-hub", version="0.1.0")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "web" / "templates"))


@app.on_event("startup")
def _startup() -> None:
    init_db()


def _author_id(conn, name: str) -> int:
    row = conn.execute("SELECT id FROM users WHERE name=?", (name,)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO users (name) VALUES (?)", (name,)).lastrowid


def _local(ts: str | None) -> str | None:
    """SQLite 的 datetime('now') 是 UTC，展示时换成 +08:00。"""
    if not ts:
        return None
    try:
        return (datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
                + timedelta(hours=8)).strftime("%m-%d %H:%M")
    except Exception:
        return ts[:16]


def _anchor_counts(anchors: dict) -> dict:    return {
        "files_read": len(anchors.get("files_read") or []),
        "files_written": len(anchors.get("files_written") or []),
        "commands": len(anchors.get("commands") or []),
        "test_setups": len(anchors.get("test_setups") or []),
    }


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/api/sessions")
def ingest(payload: dict) -> dict:
    """客户端（插件/CLI）已经解压并裁剪过，这里只收标准事件格式（§4.7）。"""
    events = payload.get("events") or []
    if not events:
        raise HTTPException(400, "events 为空")

    # 项目身份取自**远端仓地址**，不是本地路径（每人 clone 位置不同）
    remote_raw = payload.get("remote") or payload.get("repo_url") or payload.get("repo")
    project_key = normalize_remote(remote_raw)

    # ── 隐私红线：没有项目归属的会话一律拒收 ─────────────────────
    # 不是隔离，是根本不收。一旦接收就意味着：用户的全量对话已离开本机、
    # 已存储、且会被发给第三方模型。这是收集行为，撤销不了。
    # 用户装了插件不等于同意被监控全部聊天。
    if not project_key:
        raise HTTPException(
            400,
            "拒绝接收：缺少项目归属（git remote）。未绑定项目的会话不得上传——"
            "这属于收集用户个人会话，需要明确授权。请在仓库目录下运行，或用 --remote 指定所在仓。",
        )

    session_meta = {
        "author": payload.get("author") or "anonymous",
        "agent_app": payload.get("agent_app") or "dsh",
        "capture_mode": payload.get("capture_mode") or "plugin",
        "cwd": payload.get("cwd"),
        "remote": remote_raw,
        "repo": project_key,
        "trigger": payload.get("trigger") or "manual",
    }

    # 1) 脱敏必须发生在落盘前（D7）
    cleaned, redaction_hits = [], []
    for ev in events:
        cleaned_ev = redact_obj(ev, redaction_hits)
        cleaned.append(cleaned_ev)

    # 2) 锚点：纯程序
    anchors = anchor_mod.extract(cleaned)

    # 3) 合入主干校验（D21）：有代码修改的会话，commit 必须已在主干历史里。
    #    零改动的排查类会话不受此限（它不涉及未合并分支），commit_sha 记空。
    commits = payload.get("commits") or []
    head_sha = payload.get("head_sha")
    base_branch = payload.get("base_branch")
    merged = payload.get("merged")
    has_changes = bool(head_sha or commits)
    if has_changes:
        if merged is None:
            probe = session_meta["cwd"] or payload.get("git_path")
            merged = gitutil.is_merged(probe, head_sha, base_branch) if (probe and head_sha) else None
        if merged is not True:
            raise HTTPException(
                409,
                "拒绝接收：该会话的改动没有合入主干（或无法确认）。未合并分支上的结论只在该分支成立，"
                "不能进团队知识库。合并到目标分支后再总结。",
            )

    # 3) 门禁：用本地 cwd 做路径归属判断（project key 不是路径）
    keep, gate_reason = gate_mod.should_distill(
        anchors, [session_meta["cwd"]] if session_meta["cwd"] else [], len(commits)
    )

    with connect() as conn:
        author_id = _author_id(conn, session_meta["author"])
        sid = conn.execute(
            """INSERT INTO sessions
               (author_id,agent_app,capture_mode,cwd,repo,remote,git_path,head_sha,base_branch,merged,
                binding_src,lifecycle,status,trigger,last_chunk_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (author_id, session_meta["agent_app"], session_meta["capture_mode"],
             session_meta["cwd"], session_meta["repo"], session_meta["remote"],
             payload.get("git_path"), head_sha, base_branch,
             (1 if merged is True else 0 if merged is False else None),
             "git_remote" if project_key else "unknown",
             "closed", "received" if keep else "gated_out", session_meta["trigger"]),
        ).lastrowid

        # 心跳对账：这个会话已经上报过了，覆盖率里不再算漏
        if payload.get("client_id"):
            conn.execute(
                """UPDATE heartbeats SET reported_session_id=?
                   WHERE client_id=? AND session_key IS ?""",
                (sid, payload.get("client_id"), payload.get("session_key")))

        conn.execute(
            """INSERT INTO session_anchors
               (session_id,files_read,files_written,commands,test_setups,skipped,extracted_by)
               VALUES (?,?,?,?,?,?,?)""",
            (sid, dumps(anchors["files_read"]), dumps(anchors["files_written"]),
             dumps(anchors["commands"]), dumps(anchors["test_setups"]),
             dumps(anchors["skipped"]), "program"),
        )
        for c in commits:
            conn.execute(
                "INSERT OR IGNORE INTO session_commits (session_id,commit_sha,repo,bind_strength) VALUES (?,?,?,?)",
                (sid, c.get("sha"), c.get("repo") or session_meta["repo"] or "", c.get("strength") or "strong"),
            )

        if not keep:
            conn.execute("UPDATE sessions SET error=? WHERE id=?", (f"gated_out: {gate_reason}", sid))
            return {"session_id": sid, "gated_out": True, "reason": gate_reason,
                    "anchors": _anchor_counts(anchors), "claims": []}

        # 4) 蒸馏 + 归并 + 发布
        claims, errors = extract_claims(cleaned)
        # 孤儿会话（无 remote）不做归并：没有项目坐标系，合并等于乱并
        repo_key = session_meta.get("repo")
        preview = bool(payload.get("preview"))
        # 预览阶段不归并：不读也不改已有 claim，等上传时再决定合并到哪条
        decisions = (merge_mod.decide(conn, claims, repo=repo_key)
                     if (claims and repo_key and not preview) else [])
        results = (publish_mod.publish_claims(sid, author_id, claims, anchors,
                                              conn=conn, decisions=decisions,
                                              repo=session_meta.get("repo"),
                                              preview=preview, commit_sha=head_sha)
                   if claims else [])
        # 三态要分清：模型没抽到 / 调用失败 / 正常入库
        status = ("summarized" if any(r.get("action") == "previewed" for r in results)
                  else "published" if claims else ("received" if errors else "discarded"))
        conn.execute(
            "UPDATE sessions SET status=?, distilled_at=datetime('now'), error=? WHERE id=?",
            (status, ("; ".join(errors)[:1000] or None), sid),
        )

    return {
        "session_id": sid,
        "gated_out": False,
        "orphan": not project_key,
        "project": project_key,
        "gate": gate_reason,
        "redaction_hits": sorted(set(redaction_hits)),
        "anchors": {
            "files_read": len(anchors["files_read"]),
            "files_written": len(anchors["files_written"]),
            "commands": len(anchors["commands"]),
            "test_setups": len(anchors["test_setups"]),
        },
        "claims": results,
        "errors": errors,
    }


@app.get("/api/claims")
def list_claims(state: str = "active", q: str | None = None, limit: int = 200) -> dict:
    sql = "SELECT * FROM claims WHERE state=?"
    args: list = [state]
    if q:
        sql += " AND (subject LIKE ? OR predicate LIKE ? OR value LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY updated_at DESC LIMIT ?"
    args.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, args).fetchall()
    return {"count": len(rows), "items": [
        {**dict(r), "code_ref": loads(r["code_ref"])} for r in rows
    ]}


@app.get("/api/claims/{claim_id}")
def get_claim(claim_id: int) -> dict:
    with connect() as conn:
        row = conn.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "not found")
        revs = conn.execute("SELECT * FROM claim_revisions WHERE claim_id=? ORDER BY rev", (claim_id,)).fetchall()
        evs = conn.execute(
            """SELECT e.*, s.agent_app, u.name AS author FROM claim_evidence e
               JOIN sessions s ON s.id=e.session_id JOIN users u ON u.id=s.author_id
               WHERE e.claim_id=? ORDER BY e.id""", (claim_id,)).fetchall()
    return {"claim": {**dict(row), "code_ref": loads(row["code_ref"])},
            "revisions": [dict(r) for r in revs], "evidence": [dict(e) for e in evs]}


@app.post("/api/sessions/{session_id}/assign")
def assign_project(session_id: int, payload: dict) -> dict:
    """给孤儿会话指派项目，把它的 claim 重新激活。不重跑蒸馏，不花 LLM。"""
    key = normalize_remote(payload.get("remote"))
    if not key:
        raise HTTPException(400, "remote 无法归一化，需形如 https://host/owner/repo")
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            raise HTTPException(404, "session not found")
        conn.execute(
            "UPDATE sessions SET repo=?, remote=?, binding_src='manual' WHERE id=?",
            (key, payload.get("remote"), session_id),
        )
        ids = [r["claim_id"] for r in conn.execute(
            "SELECT DISTINCT claim_id FROM claim_evidence WHERE session_id=?", (session_id,))]
        n = 0
        for cid in ids:
            cur = conn.execute(
                "UPDATE claims SET repo=?, state='active', updated_at=datetime('now') "
                "WHERE id=? AND state='orphan'", (key, cid))
            n += cur.rowcount
    return {"session_id": session_id, "project": key, "reactivated": n}


def _git_remote(path: str | None) -> str | None:
    """服务端读路径的 origin（控制台与平台同机时可用）。"""
    if not path:
        return None
    try:
        out = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            return out.stdout.strip() or None
    except Exception:
        return None
    return None


@app.post("/api/sessions/{session_id}/gitpath")
def set_git_path(session_id: int, payload: dict) -> dict:
    """显式指定会话所属 git 路径。未设置 = 不激活（不总结、不上传）。"""
    path = (payload.get("path") or "").strip()
    with connect() as conn:
        s = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "session not found")
        if not path:
            conn.execute("UPDATE sessions SET git_path=NULL, binding_src=NULL WHERE id=?", (session_id,))
            return {"ok": True, "active": False, "project": None}
        raw = _git_remote(path)
        key = normalize_remote(raw)
        if not key:
            raise HTTPException(400, f"该路径取不到 git remote：{path}")
        cwd_raw = _git_remote(s["cwd"]) if s["cwd"] else None
        cwd_key = normalize_remote(cwd_raw)
        conn.execute(
            "UPDATE sessions SET git_path=?, repo=?, remote=?, binding_src='manual' WHERE id=?",
            (path, key, raw, session_id),
        )
        shadowed = [dict(r) for r in conn.execute(
            "SELECT id, subject, predicate FROM claims WHERE repo=? AND state='active'", (key,))]
    return {
        "ok": True, "active": True,
        "project": key, "project_name": project_name(key),
        "cwd_project": cwd_key,
        "matches_cwd": None if not cwd_key else cwd_key == key,
        "existing_claims": len(shadowed),
    }


@app.post("/api/sessions/{session_id}/upload")
def upload_preview(session_id: int) -> dict:
    """把「总结」产出的 preview claim 正式写入该 git 仓对应的项目。"""
    with connect() as conn:
        s = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "session not found")
        if not s["git_path"] or not s["repo"]:
            raise HTTPException(409, "未设置 git 路径：插件处于未激活状态，不会上传")

        # 校验：会话实际改的代码，必须与设置的 git 路径属于同一个仓
        cwd_key = normalize_remote(_git_remote(s["cwd"])) if s["cwd"] else None
        if cwd_key and cwd_key != s["repo"]:
            raise HTTPException(
                409,
                f"git 路径不一致：设置的是 {s['repo']}，而会话所在目录属于 {cwd_key}。"
                "拒绝写入，避免把知识写到错误的项目。",
            )

        ids = [r["claim_id"] for r in conn.execute(
            """SELECT DISTINCT e.claim_id FROM claim_evidence e
               JOIN claims c ON c.id=e.claim_id
               WHERE e.session_id=? AND c.state='preview'""", (session_id,))]
        if not ids:
            return {"session_id": session_id, "project": s["repo"], "activated": 0,
                    "filtered": 0, "total": 0}

        # 把 preview 行还原成候选，走正常发布路径（含归并），再废弃旧的 preview 行。
        # 这样"上传"才真正决定：合并到已有条目 / 新建。
        cands = [dict(r) for r in conn.execute(
            f"SELECT * FROM claims WHERE id IN ({','.join('?' * len(ids))})", ids)]
        candidates = [{
            "kind": c["kind"], "subject": c["subject"], "predicate": c["predicate"],
            "value": c["value"], "scope": c["scope"],
            "blast_radius": c["blast_radius"],
            "code_ref": loads(c["code_ref"]),
            "verified": False,
        } for c in cands]
        decisions = merge_mod.decide(conn, candidates, repo=s["repo"])
        anchors_row = conn.execute(
            "SELECT * FROM session_anchors WHERE session_id=?", (session_id,)).fetchone()
        anchors = {
            "files_read": loads(anchors_row["files_read"]) or [] if anchors_row else [],
            "files_written": loads(anchors_row["files_written"]) or [] if anchors_row else [],
            "commands": loads(anchors_row["commands"]) or [] if anchors_row else [],
            "test_setups": loads(anchors_row["test_setups"]) or [] if anchors_row else [],
            "skipped": [],
        }
        results = publish_mod.publish_claims(session_id, s["author_id"], candidates, anchors,
                                             conn=conn, decisions=decisions, repo=s["repo"],
                                             commit_sha=s["head_sha"])
        for cid in ids:
            conn.execute("UPDATE claims SET state='discarded', updated_at=datetime('now') WHERE id=?", (cid,))
        conn.execute("UPDATE sessions SET status='published' WHERE id=?", (session_id,))

    activated = sum(1 for r in results if r["action"] == "created")
    filtered = sum(1 for r in results if r["action"] == "filtered")
    return {"session_id": session_id, "project": s["repo"], "activated": activated,
            "filtered": filtered, "total": len(results),
            "merged": sum(1 for r in results if r["action"] == "merged")}


@app.get("/console", response_class=HTMLResponse)
def console(request: Request):
    with connect() as conn:
        sessions = [dict(r) for r in conn.execute(
            """SELECT s.*, u.name AS author FROM sessions s LEFT JOIN users u ON u.id=s.author_id
               ORDER BY s.id DESC LIMIT 30""").fetchall()]
        for s in sessions:
            s["project_name"] = project_name(s.get("repo"))
            s["local_folder"] = local_folder(s.get("cwd"))
            s["preview_count"] = conn.execute(
                """SELECT COUNT(*) c FROM claims c WHERE c.state='preview' AND c.id IN
                   (SELECT claim_id FROM claim_evidence WHERE session_id=?)""", (s["id"],)).fetchone()["c"]
    return TEMPLATES.TemplateResponse(request, "console.html", {"sessions": sessions})


@app.get("/api/issues")
def list_issues(repo: str | None = None) -> dict:
    """未修复的缺陷（task 未关闭）。缺陷的事实是 claim，状态是 task。"""
    with connect() as conn:
        items = issues_mod.list_open_issues(conn, normalize_remote(repo) if repo else None)
    return {"count": len(items), "items": items}


@app.post("/api/issues/{task_id}/resolve")
def resolve_issue(task_id: int) -> dict:
    with connect() as conn:
        r = issues_mod.resolve(conn, task_id)
    if not r.get("ok"):
        raise HTTPException(404, r.get("reason") or "not found")
    return r


@app.post("/api/heartbeats")
def heartbeat(payload: dict) -> dict:
    """客户端心跳：只报「我起来了、在哪个目录、哪个会话」，不上报任何内容。

    用途是覆盖率对账——没有它就无法知道漏了多少会话（D13）。
    """
    client_id = (payload.get("client_id") or "").strip()
    if not client_id:
        raise HTTPException(400, "需要 client_id")
    session_key = payload.get("session_key")
    author = payload.get("author") or "anonymous"
    agent_app = payload.get("agent_app") or "dsh"
    with connect() as conn:
        aid = _author_id(conn, author)
        conn.execute(
            """INSERT INTO heartbeats (client_id,author_id,agent_app,session_key,first_seen,last_seen)
               VALUES (?,?,?,?,datetime('now'),datetime('now'))
               ON CONFLICT(client_id,session_key) DO UPDATE SET last_seen=datetime('now')""",
            (client_id, aid, agent_app, session_key),
        )
        total = conn.execute("SELECT COUNT(*) c FROM heartbeats").fetchone()["c"]
        reported = conn.execute(
            "SELECT COUNT(*) c FROM heartbeats WHERE reported_session_id IS NOT NULL").fetchone()["c"]
    return {"ok": True, "total": total, "reported": reported,
            "coverage": round(reported / total, 3) if total else None}


@app.get("/api/heartbeats")
def list_heartbeats(missing: bool = False) -> dict:
    sql = "SELECT * FROM heartbeats"
    if missing:
        sql += " WHERE reported_session_id IS NULL"
    sql += " ORDER BY last_seen DESC LIMIT 100"
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(sql).fetchall()]
    return {"count": len(rows), "items": rows}


@app.get("/api/metrics")
def metrics() -> dict:
    with connect() as conn:
        return compute_metrics(conn)


@app.get("/api/export")
def export(repo: str):
    """导出 agent 中立上下文包（D4）。"""
    key = normalize_remote(repo) or repo
    with connect() as conn:
        md = export_markdown(conn, key)
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


@app.post("/api/hooks/commit")
def commit_hook(payload: dict) -> dict:
    """提交触发（CI / webhook）：记录 commit 绑定并触发该项目的 code_ref 重校验。"""
    key = normalize_remote(payload.get("repo") or payload.get("remote"))
    if not key:
        raise HTTPException(400, "需要可识别的项目（git remote）")
    commits = payload.get("commits") or []
    bound = 0
    with connect() as conn:
        author = payload.get("author") or "ci"
        row = conn.execute("SELECT id FROM users WHERE name=?", (author,)).fetchone()
        aid = row["id"] if row else conn.execute("INSERT INTO users (name) VALUES (?)", (author,)).lastrowid
        sid = conn.execute(
            """INSERT INTO sessions (author_id,agent_app,capture_mode,repo,status,trigger,lifecycle)
               VALUES (?,?,'ci',?,'received','commit','closed')""", (aid, "ci", key)).lastrowid
        for c in commits:
            sha = c.get("sha") or c.get("id")
            if not sha:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO session_commits (session_id,commit_sha,repo,bind_strength) VALUES (?,?,?,?)",
                (sid, sha, key, c.get("strength") or "strong"))
            bound += 1
        result = verify_mod.verify_repo(conn, key)
    return {"ok": True, "project": key, "bound": bound, "verify": result}


@app.post("/api/projects/verify")
def verify_project(payload: dict) -> dict:
    key = normalize_remote(payload.get("repo") or payload.get("remote"))
    if not key:
        raise HTTPException(400, "需要可识别的项目（git remote）")
    with connect() as conn:
        return verify_mod.verify_repo(conn, key)


@app.post("/api/admin/scan")
def admin_scan() -> dict:
    """生命周期巡检：归档僵尸 stale、关闭超时 disputes。"""
    with connect() as conn:
        return lifecycle_mod.run(conn)


@app.post("/api/sessions/{session_id}/summarize")
def summarize(session_id: int, payload: dict, request: Request) -> dict:
    """总结：把会话文件蒸馏成 preview（不入库）。需要已设置 git 路径。

    实现上是调用本地 CLI（解压 zstd 在 Node 侧），因此要求平台与客户端同机。
    """
    file = (payload.get("file") or "").strip()
    if not file:
        raise HTTPException(400, "需要 session 文件路径")
    if not Path(file).exists():
        raise HTTPException(400, f"文件不存在：{file}")
    with connect() as conn:
        s = conn.execute(
            """SELECT s.*, u.name AS author FROM sessions s LEFT JOIN users u ON u.id=s.author_id
               WHERE s.id=?""", (session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "session not found")
        if not s["git_path"] or not s["repo"]:
            raise HTTPException(409, "未设置 git 路径：插件处于未激活状态，不会总结")

    url = payload.get("url") or str(request.base_url).rstrip("/")
    cmd = ["node", "tools/ingest.mjs", "--file", file, "--author", s["author"] or "anonymous",
           "--remote", s["remote"] or s["repo"], "--url", url, "--preview"]
    with connect() as conn:
        prev_max = conn.execute("SELECT COALESCE(MAX(id),0) m FROM sessions").fetchone()["m"]
    try:
        out = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "总结超时")
    if out.returncode != 0:
        raise HTTPException(500, (out.stderr or out.stdout)[-500:])

    with connect() as conn:
        row = conn.execute(
            "SELECT id, status FROM sessions WHERE id>? ORDER BY id DESC LIMIT 1", (prev_max,)).fetchone()
        if not row:
            return {"ok": True, "claims": 0, "session_id": None,
                    "note": (out.stdout or "").strip()[-400:]}
        new_id = row["id"]
        # 预览会话继承源会话的 git 路径绑定，否则上传时会被判为未激活
        conn.execute(
            "UPDATE sessions SET git_path=?, repo=?, remote=?, binding_src='manual' WHERE id=?",
            (s["git_path"], s["repo"], s["remote"], new_id),
        )
        n = conn.execute(
            """SELECT COUNT(*) c FROM claims WHERE state='preview' AND id IN
               (SELECT claim_id FROM claim_evidence WHERE session_id=?)""", (new_id,)).fetchone()["c"]
    return {"ok": True, "claims": n, "session_id": new_id if n else None,
            "status": row["status"], "log": (out.stdout or "").strip()[-400:]}


@app.post("/api/sessions/{session_id}/withdraw")
def withdraw(session_id: int, payload: dict | None = None) -> dict:
    """D17：24h 撤回窗口。产出置 discarded，不删。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise HTTPException(404, "session not found")
        ids = [r["claim_id"] for r in conn.execute(
            "SELECT DISTINCT claim_id FROM claim_evidence WHERE session_id=?", (session_id,)).fetchall()]
        for cid in ids:
            conn.execute("UPDATE claims SET state='discarded', updated_at=datetime('now') WHERE id=?", (cid,))
            conn.execute(
                """INSERT INTO claim_revisions (claim_id,rev,prev_value,new_value,prev_state,new_state,by_session,why)
                   SELECT id, current_rev+1, value, value, state, 'discarded', ?, '作者撤回'
                   FROM claims WHERE id=?""", (session_id, cid))
        conn.execute("UPDATE sessions SET status='withdrawn' WHERE id=?", (session_id,))
    return {"session_id": session_id, "discarded_claims": len(ids)}


@app.get("/api/context")
def context(files: str | None = None, limit: int | None = None, repo: str | None = None) -> dict:
    """注入预览（D15）。MCP 的 memory_load_context 走同一套逻辑。"""
    with connect() as conn:
        return build_context(conn, files=[f for f in (files or "").split(",") if f.strip()],
                             limit=limit, repo=normalize_remote(repo) if repo else None)


@app.get("/", response_class=HTMLResponse)
def index(request: Request, repo: str | None = None, view: str = "claim",
          kind: str | None = None, state: str | None = None,
          status: str | None = None, blast: str | None = None, q: str | None = None):
    """三层结构：项目 → (claim|task) → 网格。"""
    if repo == "__orphan__":
        repo = None
    with connect() as conn:
        claims = [dict(r) for r in conn.execute(
            "SELECT * FROM claims ORDER BY updated_at DESC, id DESC").fetchall()]
        sessions = [dict(r) for r in conn.execute(
            "SELECT * FROM sessions ORDER BY id DESC").fetchall()]
        tasks = [dict(r) for r in conn.execute(
            """SELECT t.id AS task_id, t.status, t.title, t.module, t.updated_at,
                      c.id AS claim_id, c.subject, c.value, c.scope, c.blast_radius,
                      c.verify_strength, c.kind, c.repo
               FROM tasks t
               JOIN task_claims tc ON tc.task_id=t.id
               JOIN claims c ON c.id=tc.claim_id
               ORDER BY t.id DESC""").fetchall()]
        authors = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM users")}

    # ── 第一层：项目 ──
    projects: dict[str, dict] = {}
    for c in claims:
        k = c.get("repo") or ""
        pj = projects.setdefault(k, {"key": k, "name": project_name(k), "host": project_host(k),
                                     "claims": 0, "active": 0, "tasks": 0, "sessions": 0,
                                     "people": set()})
        pj["claims"] += 1
        if c["state"] == "active":
            pj["active"] += 1
    for t in tasks:
        k = t.get("repo") or ""
        if k in projects:
            projects[k]["tasks"] += 1
    for s in sessions:
        k = s.get("repo") or ""
        if k in projects:
            projects[k]["sessions"] += 1
    for s in sessions:
        k = s.get("repo") or ""
        if k in projects and s.get("author_id") in authors:
            projects[k]["people"].add(authors[s["author_id"]])
    for pj in projects.values():
        pj["people"] = sorted(pj["people"])
    project_list = sorted(projects.values(), key=lambda p: -p["active"])

    selected = next((p for p in project_list if p["key"] == repo), None) if repo else None
    if repo and not selected:
        selected = None

    ctx: dict = {
        "projects": project_list,
        "selected": selected,
        "view": view if view in ("claim", "task") else "claim",
        "total_claims": len(claims),
        "total_tasks": len(tasks),
        "blast_publish": ",".join(sorted(BLAST_PUBLISH_ALLOW)),
        "blast_inject": ",".join(sorted(BLAST_INJECT_ALLOW)),
        "ctx_budget": CTX_MAX_CLAIMS,
        "f": {"kind": kind or "", "state": state or "", "status": status or "",
              "blast": blast or "", "q": q or ""},
    }

    if selected:
        k = selected["key"]
        # ── 第二层/第三层：claim 或 task ──
        view_claims = [c for c in claims if (c.get("repo") or "") == k]
        if kind:
            view_claims = [c for c in view_claims if c["kind"] == kind]
        if state:
            view_claims = [c for c in view_claims if c["state"] == state]
        if blast:
            view_claims = [c for c in view_claims if c.get("blast_radius") == blast]
        if q:
            n = q.lower()
            view_claims = [c for c in view_claims
                           if n in f"{c['subject']}{c['predicate']}{c['value']}".lower()]
        else:
            if not state:
                view_claims = [c for c in view_claims if c["state"] == "active"]

        authors_of: dict[int, list[str]] = {}
        with connect() as conn:
            for r in conn.execute(
                    """SELECT DISTINCT e.claim_id, u.name FROM claim_evidence e
                       JOIN sessions s ON s.id=e.session_id JOIN users u ON u.id=s.author_id"""):
                authors_of.setdefault(r["claim_id"], []).append(r["name"])
        for c in view_claims:
            c["authors"] = authors_of.get(c["id"], [])

        view_tasks = [t for t in tasks if (t.get("repo") or "") == k]
        if status:
            view_tasks = [t for t in view_tasks if t["status"] == status]

        ctx.update({
            "claims": view_claims,
            "tasks": view_tasks,
            "counts": {"claims": len(view_claims), "tasks": len(view_tasks)},
        })
    return TEMPLATES.TemplateResponse(request, "board.html", ctx)
