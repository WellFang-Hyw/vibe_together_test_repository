"""API 层测试：用 FastAPI TestClient 打真实路由，DB 用临时文件。

注意：这里跑的是完整链路（脱敏 → 锚点 → 门禁 → 蒸馏(stub) → 归并 → 发布），
只是把模型换成 stub，所以不需要网络。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.db as dbmod
import app.main as mainmod

REPO = "https://github.com/WellFang-Hyw/vibe_together_test_repository"
KEY = "github.com/wellfang-hyw/vibe_together_test_repository"


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setattr(dbmod, "DB_PATH", db)
    monkeypatch.setattr(mainmod, "connect", lambda *a, **k: dbmod.connect(db))
    monkeypatch.setattr(mainmod, "init_db", lambda *a, **k: dbmod.init_db(db))
    dbmod.init_db(db)
    with TestClient(mainmod.app) as c:
        yield c


def _payload(text: str, **over) -> dict:
    body = {
        "author": "alice",
        "agent_app": "dsh",
        "capture_mode": "plugin",
        "cwd": r"D:\work\repo",
        "remote": REPO,
        "trigger": "manual",
        "events": [
            {"type": "tool_call", "name": "read", "args": {"file_path": r"D:\work\repo\src\a.ts"}},
            {"type": "message", "role": "assistant", "text": text},
        ],
    }
    body.update(over)
    return body


CLAIM = "[claim] fact | 构建 | 命令 | pnpm -w build | 全环境 | verified | high"


# ── 入参校验 ────────────────────────────────────────────────

def test_ingest_rejects_empty_events(client):
    r = client.post("/api/sessions", json={"remote": REPO, "events": []})
    assert r.status_code == 400


def test_ingest_rejects_missing_project(client):
    """D19：没有项目归属一律拒收，不是"收了再隔离"。"""
    body = _payload(CLAIM)
    body.pop("remote")
    r = client.post("/api/sessions", json=body)
    assert r.status_code == 400
    assert "项目归属" in r.json()["detail"]


def test_ingest_rejects_unmerged_commit(client):
    """D21：未合入主干的改动不允许入库。"""
    r = client.post("/api/sessions", json=_payload(CLAIM, head_sha="abc", merged=False))
    assert r.status_code == 409
    assert "合入主干" in r.json()["detail"]


def test_ingest_allows_zero_change_session(client):
    """零改动的排查会话不受主干门槛限制。"""
    r = client.post("/api/sessions", json=_payload(CLAIM))
    assert r.status_code == 200
    assert r.json()["gated_out"] is False


# ── 正常入库 ────────────────────────────────────────────────

def test_ingest_publishes_claim(client):
    r = client.post("/api/sessions", json=_payload(CLAIM, head_sha="abc", merged=True))
    assert r.status_code == 200
    out = r.json()
    assert out["claims"], "应该产出 claim"
    assert out["claims"][0]["bind_type"] if "bind_type" in out["claims"][0] else True

    claims = client.get("/api/claims").json()["items"]
    assert len(claims) == 1
    c = claims[0]
    assert c["subject"] == "构建"
    assert c["repo"] == KEY
    assert c["commit_sha"] == "abc"
    assert c["bind_type"] == "commit"


def test_gate_blocks_chat_only_session(client):
    body = _payload("随便聊聊 three.js")
    body["events"] = [{"type": "message", "role": "user", "text": "three.js 是什么"}]
    r = client.post("/api/sessions", json=body)
    assert r.status_code == 200
    assert r.json()["gated_out"] is True


def test_preview_does_not_touch_active(client):
    """总结（preview）只读不写：已有 active 不能被改。"""
    client.post("/api/sessions", json=_payload(CLAIM))
    before = client.get("/api/claims").json()["items"]
    assert len(before) == 1

    body = _payload("[claim] fact | 构建 | 命令 | pnpm -w build | 全环境 | verified | high")
    body["preview"] = True
    r = client.post("/api/sessions", json=body)
    assert r.status_code == 200

    after = client.get("/api/claims").json()["items"]
    assert len(after) == 1, "preview 不应产生新的 active"
    assert after[0]["current_rev"] == 1, "preview 不应改动已有条目"


# ── 读取侧 ──────────────────────────────────────────────────

def test_context_endpoint_shape(client):
    client.post("/api/sessions", json=_payload(CLAIM))
    r = client.get("/api/context", params={"files": "src/a.ts"})
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {"pinned", "context", "catalog", "budget"}
    assert d["budget"]["max_claims"] >= 1


def test_export_endpoint_markdown(client):
    client.post("/api/sessions", json=_payload(CLAIM))
    r = client.get("/api/export", params={"repo": REPO})
    assert r.status_code == 200
    assert "text/markdown" in r.headers["content-type"]
    assert "项目记忆" in r.text and "pnpm -w build" in r.text


def test_metrics_endpoint(client):
    client.post("/api/sessions", json=_payload(CLAIM))
    d = client.get("/api/metrics").json()
    assert d["claims"]["total"] == 1
    assert "撤回率" in d["rates"]


# ── 缺陷 ────────────────────────────────────────────────────

def test_issue_created_and_resolved_via_api(client):
    issue_claim = "[claim] fact | 幂等 | 多实例 | 进程内 Map 会重复 | 多实例部署 | | high | issue"
    r = client.post("/api/sessions", json=_payload(issue_claim))
    assert r.status_code == 200
    assert r.json()["claims"][0]["issue_task_id"]

    items = client.get("/api/issues").json()["items"]
    assert len(items) == 1
    tid = items[0]["task_id"]

    assert client.post(f"/api/issues/{tid}/resolve").status_code == 200
    assert client.get("/api/issues").json()["count"] == 0
    assert client.post("/api/issues/9999/resolve").status_code == 404


# ── 其他入口 ────────────────────────────────────────────────

def test_commit_hook_requires_project(client):
    assert client.post("/api/hooks/commit", json={"commits": []}).status_code == 400


def test_console_page_renders(client):
    assert client.get("/console").status_code == 200


def test_board_layers(client):
    """无 repo → 只出第一层；带 repo → 出 claim/task 两视图。"""
    client.post("/api/sessions", json=_payload(CLAIM))

    l1 = client.get("/").text
    assert "选择项目" in l1 and "选择视图" not in l1

    l2 = client.get("/", params={"repo": KEY, "view": "claim"}).text
    assert "选择视图" in l2 and "kcard" in l2

    l3 = client.get("/", params={"repo": KEY, "view": "task"}).text
    assert "任务与缺陷" in l3


# ── 心跳与覆盖率（M2）────────────────────────────────────────

def test_heartbeat_requires_client_id(client):
    assert client.post("/api/heartbeats", json={"author": "a"}).status_code == 400


def test_heartbeat_upsert_and_coverage(client):
    """同一 client+session 重复心跳只更新 last_seen，不会产生多行。"""
    body = {"client_id": "c1", "author": "alice", "session_key": "s1", "cwd": "C:/repo"}
    first = client.post("/api/heartbeats", json=body).json()
    assert first["total"] == 1 and first["coverage"] == 0.0

    second = client.post("/api/heartbeats", json=body).json()
    assert second["total"] == 1, "重复心跳不应新增行"

    items = client.get("/api/heartbeats").json()["items"]
    assert len(items) == 1 and items[0]["session_key"] == "s1"
    assert items[0]["reported_session_id"] is None


def test_ingest_marks_heartbeat_reported(client):
    """会话上报后，覆盖率应把它算作已上报（否则永远算漏）。"""
    client.post("/api/heartbeats", json={"client_id": "c1", "author": "alice",
                                         "session_key": "s1", "cwd": "/repo"})
    body = _payload(CLAIM, client_id="c1", session_key="s1")
    assert client.post("/api/sessions", json=body).status_code == 200

    items = client.get("/api/heartbeats").json()["items"]
    assert items[0]["reported_session_id"] is not None
    m = client.get("/api/metrics").json()
    assert m["rates"]["覆盖率"] == 1.0
