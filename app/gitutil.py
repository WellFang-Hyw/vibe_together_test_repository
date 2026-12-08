"""主干判定：一个 commit 是否已合入主干。

这是 claim 能否入库的硬门槛（D21）：未合并分支上的结论只在该分支成立，
让全组 agent 依赖它 = 把半成品当成事实。
"""
from __future__ import annotations

import subprocess

DEFAULT_BASES = ("origin/main", "origin/master", "main", "master")


def _git(path: str, *args: str) -> tuple[int, str]:
    try:
        out = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=15)
        return out.returncode, (out.stdout or "").strip()
    except Exception:
        return 1, ""


def resolve_base(path: str, base: str | None = None) -> str | None:
    """确定主干分支名：显式指定 > origin/HEAD > 常见默认名。"""
    if base:
        code, _ = _git(path, "rev-parse", "--verify", base)
        return base if code == 0 else None
    code, out = _git(path, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if code == 0 and out:
        return out
    for cand in DEFAULT_BASES:
        code, _ = _git(path, "rev-parse", "--verify", cand)
        if code == 0:
            return cand
    return None


def is_merged(path: str, sha: str, base: str | None = None) -> bool | None:
    """sha 是否在 base 的历史里。路径/sha 不可用时返回 None（无法判定）。"""
    if not (path and sha):
        return None
    b = resolve_base(path, base)
    if not b:
        return None
    code, _ = _git(path, "merge-base", "--is-ancestor", sha, b)
    if code == 0:
        return True
    if code == 1:
        return False
    return None


def current_head(path: str) -> str | None:
    code, out = _git(path, "rev-parse", "HEAD")
    return out if code == 0 else None
