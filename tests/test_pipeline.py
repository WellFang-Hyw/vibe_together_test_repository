"""M0 单元测试：只测确定性逻辑，不依赖网络与 LLM。"""
from app.pipeline import anchor, gate, publish
from app.pipeline.redact import redact
from app.pipeline.extract import extract_claims, _segments


def test_redact_catches_keys():
    out, hits = redact("key sk-abcdefghijklmnop1234 and password=hunter2 token:abcdefgh")
    assert "sk-abcdefghijklmnop1234" not in out
    assert "hunter2" not in out
    assert hits


def test_redact_keeps_normal_text():
    out, hits = redact("pnpm -w build --filter=api")
    assert out == "pnpm -w build --filter=api"
    assert hits == []


def test_anchor_classifies_read_write_and_commands():
    events = [
        {"type": "tool_call", "name": "write", "args": {"file_path": r"D:\repo\src\a.ts"}},
        {"type": "tool_call", "name": "read", "args": {"file_path": r"D:\repo\src\b.ts"}},
        {"type": "tool_call", "name": "pwsh", "args": {"command": "pnpm -w build"}},
        {"type": "tool_call", "name": "pwsh", "args": {"command": "pnpm install"}},
        {"type": "tool_call", "name": "read", "args": {"file_path": r"C:\other\x.ts"}},
    ]
    a = anchor.extract(events)
    assert a["files_written"] == [r"D:\repo\src\a.ts"]
    assert r"D:\repo\src\b.ts" in a["files_read"]
    assert len(a["commands"]) == 2
    # 只有 build 类命令算「验证」，install 不算
    assert len(a["test_setups"]) == 1


def test_gate_blocks_pure_chat():
    a = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    keep, reason = gate.should_distill(a, [r"D:\repo"])
    assert not keep and reason == "no_project_touch"


def test_gate_passes_command_only_session():
    """零文件读写的排查类会话必须能入库（D13 的关键用例）。"""
    a = {"files_read": [], "files_written": [], "commands": ["nginx -t"], "test_setups": []}
    keep, _ = gate.should_distill(a, [r"D:\repo"])
    assert keep


def test_gate_ignores_files_outside_repo():
    a = {"files_read": [r"C:\unrelated\x.ts"], "files_written": [], "commands": [], "test_setups": []}
    keep, _ = gate.should_distill(a, [r"D:\repo"])
    assert not keep


def test_verify_strength_rules():
    # scope=没想过 -> 最高只能是「弱」（D6）
    assert publish.calc_verify_strength("没想过", True, True, True) == "弱"
    # 有验证 + 有代码坐标 + 代码校验通过 -> 强
    assert publish.calc_verify_strength("全环境", True, True, True) == "强"
    # 有验证但没有代码坐标 -> 弱
    assert publish.calc_verify_strength("全环境", True, False) == "弱"
    # 什么证据都没有 -> 未验证
    assert publish.calc_verify_strength("全环境", False, False) == "未验证"


def test_stub_extractor_parses_markers():
    events = [{"type": "message", "role": "assistant",
               "text": "说明\n[claim] fact | 构建 | 命令 | pnpm -w build | 全环境 | verified"}]
    claims, errors = extract_claims(events, provider="stub")
    assert errors == []
    assert len(claims) == 1
    c = claims[0]
    assert (c["kind"], c["subject"], c["predicate"]) == ("fact", "构建", "命令")
    assert c["verified"] is True


def test_stub_extractor_returns_nothing_without_marker():
    events = [{"type": "message", "role": "assistant", "text": "Three.js 是一个 WebGL 库。"}]
    claims, errors = extract_claims(events, provider="stub")
    assert claims == [] and errors == []


def test_segments_split_on_size():
    events = [{"type": "message", "role": "assistant", "text": "x" * 10000} for _ in range(6)]
    segs = _segments(events, max_chars=24000)
    assert len(segs) >= 3
    assert sum(len(s) for s in segs) == 6


def test_similar_same_topic_scores_higher_than_unrelated():
    from app.pipeline import similar
    base = {"subject": "session 蒸馏触发", "predicate": "触发源", "value": "双触发源：收尾触发 + 提交触发"}
    close = {"subject": "session 蒸馏触发", "predicate": "触发源与 commit 绑定", "value": "双触发源与 commit 绑定"}
    far = {"subject": "注入预算", "predicate": "分层", "value": "pinned / 开工加载 / 按需检索"}

    class Row(dict):
        def __getitem__(self, k):
            return dict.__getitem__(self, k)

    row = Row(id=1, subject=base["subject"], predicate=base["predicate"], value=base["value"])
    assert similar.score(close, row) > similar.score(far, row)


def test_merge_decide_merges_same_topic(tmp_path):
    """stub 模式下，相似度够高的候选应被判为 merge 到已有条目。"""
    from app.db import init_db, connect
    from app.pipeline import merge

    db = tmp_path / "t.db"
    init_db(db)
    with connect(db) as conn:
        cid = conn.execute(
            """INSERT INTO claims (subject,predicate,value,kind,scope,verify_strength)
               VALUES ('session 蒸馏触发','触发源','双触发源：收尾触发 + 提交触发','decision','全环境','弱')"""
        ).lastrowid
        cands = [{"subject": "session 蒸馏触发", "predicate": "触发源",
                  "value": "双触发源：收尾触发 + 提交触发", "kind": "decision",
                  "scope": "全环境", "verified": False, "code_ref": None}]
        decisions = merge.decide(conn, cands, provider="stub")
    assert decisions[0]["op"] == "merge"
    assert decisions[0]["target_id"] == cid


def test_publish_merge_keeps_single_row(tmp_path):
    """归并后同一主题不应产生第二条 active claim。"""
    from app.db import init_db, connect
    from app.pipeline import publish

    db = tmp_path / "t.db"
    init_db(db)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    with connect(db) as conn:
        conn.execute("INSERT INTO users (id,name) VALUES (1,'u')")
        sid = conn.execute(
            "INSERT INTO sessions (author_id,agent_app,capture_mode,status) VALUES (1,'dsh','plugin','received')"
        ).lastrowid
        first = [{"kind": "decision", "subject": "触发", "predicate": "来源",
                  "value": "双触发源", "scope": "全环境", "verified": False}]
        publish.publish_claims(sid, 1, first, anchors, conn=conn, repo="github.com/o/r")
        second = [{"kind": "decision", "subject": "触发机制", "predicate": "分层设计",
                   "value": "双触发源：收尾 + 提交，共四层", "scope": "全环境", "verified": False}]
        decisions = [{"op": "merge", "target_id": 1}]
        publish.publish_claims(sid, 1, second, anchors, conn=conn, decisions=decisions,
                               repo="github.com/o/r")
        n = conn.execute("SELECT COUNT(*) c FROM claims WHERE state='active'").fetchone()["c"]
        row = conn.execute("SELECT * FROM claims WHERE id=1").fetchone()
    assert n == 1
    assert row["current_rev"] == 2
    # 归并保留信息量更大的那条
    assert row["value"].startswith("双触发源：收尾 + 提交")


def test_blast_key_normalises_chinese():
    from app.config import blast_key
    assert blast_key("高") == "high"
    assert blast_key("high") == "high"
    assert blast_key("低") == "low"
    assert blast_key(None) == "low"


def test_blast_filter_keeps_data_but_marks_filtered(tmp_path, monkeypatch):
    """不在 PUBLISH 允许集里的条目仍要落库，只是 state='filtered'——不丢数据。"""
    from app.db import init_db, connect
    from app.pipeline import publish

    monkeypatch.setattr(publish, "BLAST_PUBLISH_ALLOW", {"high"})
    db = tmp_path / "t.db"
    init_db(db)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    with connect(db) as conn:
        conn.execute("INSERT INTO users (id,name) VALUES (1,'u')")
        sid = conn.execute(
            "INSERT INTO sessions (author_id,agent_app,capture_mode,status) VALUES (1,'dsh','plugin','received')"
        ).lastrowid
        claims = [
            {"kind": "fact", "subject": "A", "predicate": "p", "value": "高影响面",
             "scope": "全环境", "verified": False, "blast_radius": "high"},
            {"kind": "fact", "subject": "B", "predicate": "p", "value": "低影响面",
             "scope": "全环境", "verified": False, "blast_radius": "低"},
        ]
        res = publish.publish_claims(sid, 1, claims, anchors, conn=conn, repo="github.com/o/r")
        rows = {r["subject"]: r for r in conn.execute("SELECT * FROM claims")}
    assert res[0]["action"] == "created"
    assert res[1]["action"] == "filtered"
    assert rows["A"]["state"] == "active"
    assert rows["B"]["state"] == "filtered"
    assert rows["B"]["blast_radius"] == "low"


def _seed(tmp_path, repo="github.com/o/r"):
    import sqlite3
    from app.db import init_db
    db = tmp_path / "t.db"
    init_db(db)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO users (id,name) VALUES (1,'u')")
    conn.execute("INSERT INTO sessions (id,author_id,agent_app,capture_mode,status) "
                 "VALUES (1,1,'dsh','plugin','published')")
    for s, p, v, kind, blast in [
        ("构建", "命令", "pnpm -w build", "fact", "high"),
        ("部署", "注意事项", "改完必须 reload", "decision", "high"),
        ("order 模块", "是否拆分", "团队有分歧", "open", "low"),
    ]:
        conn.execute(
            "INSERT INTO claims (repo,subject,predicate,value,kind,scope,verify_strength,blast_radius,state)"
            " VALUES (?,?,?,?,?,'全环境','弱',?,'active')", (repo, s, p, v, kind, blast))
    conn.commit()
    return conn


def test_build_context_respects_budget(tmp_path):
    from app.retrieval.context import build_context
    conn = _seed(tmp_path)
    ctx = build_context(conn, files=[], limit=2)
    assert len(ctx["context"]) <= 2
    assert ctx["budget"]["used_claims"] == len(ctx["context"])


def test_export_markdown_contains_sections(tmp_path):
    from app.export import export_markdown
    conn = _seed(tmp_path)
    md = export_markdown(conn, "github.com/o/r")
    assert "项目记忆" in md and "事实" in md and "决策" in md
    assert "pnpm -w build" in md
    assert "适用条件" in md


def test_verify_marks_missing_file_stale(tmp_path):
    from app.db import connect
    from app.pipeline.verify import verify_repo
    conn = _seed(tmp_path)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    conn.execute("INSERT INTO sessions (author_id,agent_app,capture_mode,repo,git_path,status) "
                 "VALUES (1,'dsh','plugin','github.com/o/r',?,'published')", (str(checkout),))
    conn.execute("UPDATE claims SET code_ref=? WHERE subject='构建'",
                 ('{"file": "src/a.ts"}',))
    conn.commit()
    r = verify_repo(conn, "github.com/o/r")
    assert r["skipped"] is False
    assert r["stale"] == 1
    row = conn.execute("SELECT state, stale_count FROM claims WHERE subject='构建'").fetchone()
    assert row["state"] == "stale" and row["stale_count"] == 1


def test_lifecycle_archives_repeatedly_stale(tmp_path, monkeypatch):
    from app.pipeline import lifecycle
    conn = _seed(tmp_path)
    conn.execute("UPDATE claims SET state='stale', stale_count=5 WHERE subject='构建'")
    conn.commit()
    res = lifecycle.run(conn)
    assert res["archived"] >= 1
    assert conn.execute("SELECT state FROM claims WHERE subject='构建'").fetchone()["state"] == "archived"


def test_metrics_computes_rates(tmp_path):
    from app.metrics import compute
    conn = _seed(tmp_path)
    conn.execute("INSERT INTO sessions (author_id,agent_app,capture_mode,status) VALUES (1,'dsh','plugin','published')")
    conn.execute("INSERT INTO sessions (author_id,agent_app,capture_mode,status) VALUES (1,'dsh','plugin','gated_out')")
    conn.commit()
    m = compute(conn)
    assert m["claims"]["total"] == 3
    assert m["claims"]["active"] == 3
    s = m["sessions"]
    assert s["gated_out"] == 1
    assert m["rates"]["门禁拦截率"] == round(s["gated_out"] / s["total"], 3)
    assert m["rates"]["失败类表述占比"] is not None


def test_mcp_initialize_and_tools_list(tmp_path, monkeypatch):
    from app import db as dbmod
    db = tmp_path / "t.db"
    dbmod.init_db(db)
    monkeypatch.setattr("app.mcp_server.connect", lambda *a, **k: dbmod.connect(db))
    from app.mcp_server import handle
    init = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["serverInfo"]["name"] == "memory-hub"
    tools = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in tools["result"]["tools"]]
    assert "memory_load_context" in names and "memory_report" in names


def test_mcp_report_rejects_without_repo(tmp_path, monkeypatch):
    from app import db as dbmod
    db = tmp_path / "t.db"
    dbmod.init_db(db)
    monkeypatch.setattr("app.mcp_server.connect", lambda *a, **k: dbmod.connect(db))
    from app.mcp_server import call_tool
    out = call_tool("memory_report", {"subject": "x", "predicate": "y", "value": "z"})
    assert "拒绝上报" in out["content"][0]["text"]


def test_issue_creates_task_and_can_resolve(tmp_path):
    """缺陷：事实进 claim，状态进 task；重复上报不重复建。"""
    from app.db import connect
    from app.pipeline import publish
    from app import issues

    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    claim = {"kind": "fact", "subject": "webhook 幂等", "predicate": "多实例下",
             "value": "去重状态在进程内 Map，多实例失效", "scope": "多实例部署",
             "verified": False, "blast_radius": "high", "is_issue": True}
    res = publish.publish_claims(1, 1, [claim], anchors, conn=conn, repo="github.com/o/r")
    assert res[0]["issue_task_id"]

    opens = issues.list_open_issues(conn)
    assert len(opens) == 1
    assert opens[0]["claim_id"] == res[0]["claim_id"]

    # 同一 claim 再上报一次，不应重复建 task
    publish.publish_claims(1, 1, [claim], anchors, conn=conn, repo="github.com/o/r")
    assert len(issues.list_open_issues(conn)) == 1

    r = issues.resolve(conn, opens[0]["task_id"])
    assert r["ok"] and issues.list_open_issues(conn) == []


def test_issue_not_created_in_preview(tmp_path):
    from app.pipeline import publish
    from app import issues
    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    claim = {"kind": "fact", "subject": "缺陷A", "predicate": "触发", "value": "v",
             "scope": "全环境", "verified": False, "blast_radius": "low", "is_issue": True}
    publish.publish_claims(1, 1, [claim], anchors, conn=conn, repo="github.com/o/r", preview=True)
    assert issues.list_open_issues(conn) == []


def _git(repo, *args):
    import subprocess
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        capture_output=True, text=True)


def test_gitutil_detects_unmerged_branch(tmp_path):
    """未合并的分支头，is_merged 必须是 False；合入后变 True。"""
    import subprocess
    from app.gitutil import is_merged

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "a.txt").write_text("a", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")

    _git(repo, "checkout", "-qb", "feature")
    (repo / "b.txt").write_text("b", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "feat")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    assert is_merged(str(repo), head, "main") is False

    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature")
    assert is_merged(str(repo), head, "main") is True


def test_publish_stores_commit_sha(tmp_path):
    from app.pipeline import publish
    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    claim = {"kind": "fact", "subject": "构建", "predicate": "命令", "value": "pnpm -w build",
             "scope": "全环境", "verified": False, "blast_radius": "high"}
    publish.publish_claims(1, 1, [claim], anchors, conn=conn, repo="github.com/o/r",
                           commit_sha="deadbeef")
    row = conn.execute("SELECT commit_sha, bind_type FROM claims WHERE subject='构建'").fetchone()
    assert row["commit_sha"] == "deadbeef"
    assert row["bind_type"] == "commit"


# ── 注入预算 ────────────────────────────────────────────────

def test_context_pinned_always_included(tmp_path, monkeypatch):
    """pinned 不吃预算，永远注入。"""
    from app.retrieval import context as ctxmod
    conn = _seed(tmp_path)
    conn.execute("UPDATE claims SET pinned=1 WHERE subject='部署'")
    conn.commit()
    monkeypatch.setattr(ctxmod, "CTX_MAX_CLAIMS", 1)
    ctx = ctxmod.build_context(conn, files=[], limit=1)
    assert [p["subject"] for p in ctx["pinned"]] == ["部署"]


def test_context_respects_limit(tmp_path):
    from app.retrieval.context import build_context
    conn = _seed(tmp_path)
    ctx = build_context(conn, files=[], limit=1)
    assert len(ctx["context"]) == 1
    # 超出预算的进目录，一条都不丢
    assert len(ctx["catalog"]) == 3 - 1 - len(ctx["pinned"])


def test_context_filters_by_repo(tmp_path):
    from app.retrieval.context import build_context
    conn = _seed(tmp_path)
    conn.execute("UPDATE claims SET repo='github.com/other/x' WHERE subject='部署'")
    conn.commit()
    ctx = build_context(conn, files=[], repo="github.com/o/r")
    subjects = [c["subject"] for c in ctx["context"]]
    assert "部署" not in subjects and "构建" in subjects


def test_context_excludes_filtered_blast(tmp_path, monkeypatch):
    """注入侧按 INJECT 档位过滤：只放 high 时，low 的影响面不该出现。"""
    from app.retrieval import context as ctxmod
    conn = _seed(tmp_path)
    monkeypatch.setattr(ctxmod, "BLAST_INJECT_ALLOW", {"high"})
    ctx = ctxmod.build_context(conn, files=[])
    subjects = [c["subject"] for c in ctx["context"]]
    assert "order 模块" not in subjects


# ── 其他单元 ────────────────────────────────────────────────

def test_export_marks_main_default(tmp_path):
    from app.export import export_markdown
    from app.pipeline import publish
    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    publish.publish_claims(1, 1, [{"kind": "fact", "subject": "零改", "predicate": "p",
                                   "value": "v", "scope": "全环境", "verified": False,
                                   "blast_radius": "low"}], anchors, conn=conn, repo="github.com/o/r")
    md = export_markdown(conn, "github.com/o/r")
    assert "主干默认" in md


def test_verify_passes_when_file_exists(tmp_path):
    from app.pipeline.verify import verify_repo
    conn = _seed(tmp_path)
    checkout = tmp_path / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "src" / "a.ts").write_text("x", encoding="utf-8")
    conn.execute("INSERT INTO sessions (author_id,agent_app,capture_mode,repo,git_path,status) "
                 "VALUES (1,'dsh','plugin','github.com/o/r',?,'published')", (str(checkout),))
    conn.execute("UPDATE claims SET code_ref=? WHERE subject='构建'", ('{"file":"src/a.ts"}',))
    conn.commit()
    r = verify_repo(conn, "github.com/o/r")
    assert r["passed"] == 1 and r["stale"] == 0
    assert conn.execute("SELECT state FROM claims WHERE subject='构建'").fetchone()["state"] == "active"


def test_verify_skips_without_checkout(tmp_path):
    from app.pipeline.verify import verify_repo
    conn = _seed(tmp_path)
    r = verify_repo(conn, "github.com/o/r")
    assert r["skipped"] is True and r["reason"] == "no_local_checkout"


def test_lifecycle_closes_overdue_dispute(tmp_path):
    from app.pipeline.lifecycle import dispute_timeout
    conn = _seed(tmp_path)
    conn.execute("UPDATE claims SET state='disputed', dispute_deadline=datetime('now','-1 day') "
                 "WHERE subject='部署'")
    conn.commit()
    assert dispute_timeout(conn)["closed_disputes"] == 1
    assert conn.execute("SELECT state FROM claims WHERE subject='部署'").fetchone()["state"] == "archived"


def test_merge_candidates_scoped_to_repo(tmp_path):
    """跨项目的相似主题不能被合并——它们是不同仓的知识。"""
    from app.pipeline import merge
    conn = _seed(tmp_path)
    conn.execute("UPDATE claims SET repo='gitcode.com/other/x' WHERE subject='部署'")
    conn.commit()
    cand = [{"subject": "部署", "predicate": "注意事项", "value": "改完必须 reload",
             "kind": "decision", "scope": "全环境", "verified": False}]
    decisions = merge.decide(conn, cand, provider="stub", repo="github.com/o/r")
    assert decisions[0]["op"] == "new"


def test_project_helpers():
    from app.project import local_folder, normalize_remote, project_host, project_name
    key = normalize_remote("https://github.com/Owner/Repo.git")
    assert project_host(key) == "github.com"
    assert project_name(key) == "owner/repo"
    assert local_folder(r"D:\work\myrepo") == "myrepo"
    assert local_folder("") == ""


def test_issues_filtered_by_repo(tmp_path):
    from app.pipeline import publish
    from app import issues
    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    for repo in ("github.com/o/r", "github.com/o/other"):
        publish.publish_claims(1, 1, [{"kind": "fact", "subject": f"缺陷-{repo}", "predicate": "p",
                                       "value": "v", "scope": "全环境", "verified": False,
                                       "blast_radius": "high", "is_issue": True}],
                               anchors, conn=conn, repo=repo)
    assert len(issues.list_open_issues(conn, "github.com/o/r")) == 1


def test_redact_catches_internal_ip():
    from app.pipeline.redact import redact
    out, hits = redact("连 192.168.1.20:5432 试试")
    assert "192.168.1.20" not in out and hits


def test_extract_caps_claims_per_segment(monkeypatch):
    """每段条数上限不能被绕过（长会话易在单段吐一堆低质条目）。"""
    from app.pipeline import extract as ex
    monkeypatch.setattr(ex, "MAX_CLAIMS_PER_SEGMENT", 2)
    ev = [{"type": "message", "role": "assistant",
           "text": "\n".join(f"[claim] fact | s{i} | p | v | 全环境 | " for i in range(10))}]
    claims, errors = ex.extract_claims(ev, provider="stub")
    assert len(claims) == 2 and errors == []


def test_mcp_get_and_unknown_method(tmp_path, monkeypatch):
    from app import db as dbmod
    db = tmp_path / "t.db"
    dbmod.init_db(db)
    monkeypatch.setattr("app.mcp_server.connect", lambda *a, **k: dbmod.connect(db))
    from app.mcp_server import call_tool, handle

    out = call_tool("memory_get", {"ids": [1]})
    assert out["content"][0]["type"] == "text"

    bad = handle({"jsonrpc": "2.0", "id": 9, "method": "no/such"})
    assert bad["error"]["code"] == -32601


def test_zero_change_claim_is_main_default(tmp_path):
    """零改动会话（无 commit）产出的 claim 记 main_default，且之后被 commit 确认会升级。"""
    from app.pipeline import publish
    conn = _seed(tmp_path)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}

    def make(v):
        return {"kind": "fact", "subject": "排查结论", "predicate": "nginx",
                "value": v, "scope": "全环境", "verified": False, "blast_radius": "high"}

    publish.publish_claims(1, 1, [make("改完要 reload")], anchors, conn=conn, repo="github.com/o/r")
    row = conn.execute("SELECT commit_sha, bind_type FROM claims WHERE subject='排查结论'").fetchone()
    assert row["commit_sha"] is None
    assert row["bind_type"] == "main_default"

    # 同一条结论后来被一个已合入主干的 commit 再次确认 → 升级为 commit 绑定
    publish.publish_claims(1, 1, [make("改完要 reload")], anchors, conn=conn,
                           repo="github.com/o/r", commit_sha="cafe")
    row = conn.execute("SELECT commit_sha, bind_type FROM claims WHERE subject='排查结论'").fetchone()
    assert row["commit_sha"] == "cafe" and row["bind_type"] == "commit"


def test_normalize_remote_variants():
    from app.project import normalize_remote, project_name
    assert normalize_remote("git@github.com:Owner/Repo.git") == "github.com/owner/repo"
    assert normalize_remote("https://github.com/Owner/Repo.git") == "github.com/owner/repo"
    assert normalize_remote("https://gitcode.com/Jihhn_/RCABot") == "gitcode.com/jihhn_/rcabot"
    assert normalize_remote("ssh://git@gitlab.corp:2222/team/app.git") == "gitlab.corp/team/app"
    # 本地路径永远不能当项目身份
    assert normalize_remote(r"D:\Resources\dsh_huawei_workspace") is None
    assert normalize_remote("") is None
    assert project_name("github.com/owner/repo") == "owner/repo"


def test_publish_without_repo_is_rejected(tmp_path):
    """没有项目归属的 claim 不能入库——这是隐私红线，不是"隔离一下"。"""
    import pytest
    from app.db import init_db, connect
    from app.pipeline import publish

    db = tmp_path / "t.db"
    init_db(db)
    anchors = {"files_read": [], "files_written": [], "commands": [], "test_setups": []}
    with connect(db) as conn:
        conn.execute("INSERT INTO users (id,name) VALUES (1,'u')")
        sid = conn.execute(
            "INSERT INTO sessions (author_id,agent_app,capture_mode,status) VALUES (1,'dsh','plugin','received')"
        ).lastrowid
        with pytest.raises(ValueError):
            publish.publish_claims(sid, 1, [{
                "kind": "fact", "subject": "孤儿", "predicate": "p", "value": "v",
                "scope": "全环境", "verified": False, "blast_radius": "high"}], anchors, conn=conn)
        assert conn.execute("SELECT COUNT(*) c FROM claims").fetchone()["c"] == 0
