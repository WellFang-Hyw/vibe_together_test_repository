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
