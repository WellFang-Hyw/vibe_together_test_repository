"""锚点提取：纯程序、零 LLM 成本（D7 / §5.2）。

输入是标准事件格式（§4.7）：
  {"type":"message","role":"user|assistant","text":"..."}
  {"type":"tool_call","name":"read","args":{...},"is_error":false,"result":"..."}
"""
from __future__ import annotations

import re

WRITE_TOOLS = {"write", "edit", "create", "apply_patch", "multiedit", "notebook_edit"}
READ_TOOLS = {"read", "view", "cat", "grep", "glob", "search", "list_dir", "ls"}
SHELL_TOOLS = {"pwsh", "bash", "shell", "command", "run", "terminal"}
# 「真的跑了验证」的判据：测试 / 构建 / 实际打接口。安装依赖不算。
VERIFY_RE = re.compile(r"\b(pytest|vitest|jest|mocha|build|curl|wget|go\s+test|cargo\s+test|make\s+test|npm\s+test|pnpm\s+test)\b", re.I)

PATH_KEYS = ("file_path", "path", "file", "target_file", "notebook_path")
CMD_KEYS = ("command", "cmd", "script")


def _first(d: dict, keys) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


def extract(events: list[dict]) -> dict:
    read: list[str] = []
    written: list[str] = []
    commands: list[str] = []
    tests: list[str] = []
    skipped: list[str] = []

    for ev in events:
        if ev.get("type") != "tool_call":
            continue
        name = str(ev.get("name") or ev.get("tool") or "").lower()
        args = ev.get("args") or ev.get("arguments") or {}
        if isinstance(args, str):
            import json
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if not isinstance(args, dict):
            args = {}

        p = _first(args, PATH_KEYS)
        if p:
            if name in WRITE_TOOLS or any(w in name for w in ("write", "edit", "create")):
                written.append(p)
            elif name in READ_TOOLS or any(w in name for w in ("read", "view", "grep", "glob", "list")):
                read.append(p)

        if name in SHELL_TOOLS or "shell" in name or "command" in name or name in {"pwsh", "bash"}:
            cmd = _first(args, CMD_KEYS)
            if cmd:
                flat = " ".join(line.strip() for line in cmd.splitlines() if line.strip())[:400]
                commands.append(flat)

    # 从命令里识别「真的跑了验证」
    for c in commands:
        if VERIFY_RE.search(c):
            tests.append(c[:200])

    return {
        "files_read": sorted(set(read)),
        "files_written": sorted(set(written)),
        "commands": sorted(set(commands)),
        "test_setups": sorted(set(tests)),
        "skipped": skipped,
    }
