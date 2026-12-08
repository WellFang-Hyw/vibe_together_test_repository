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
