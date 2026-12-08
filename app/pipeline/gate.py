"""入库门禁（§5.0）：用锚点判断，不用 LLM。

门槛故意设低 —— 碰过项目文件或有 commit 就蒸馏。
门禁是控噪的，不是省钱的；设太高会漏掉零 commit 的高价值会话。
"""
from __future__ import annotations

from pathlib import Path


def _under(path: str, roots: list[str]) -> bool:
    try:
        p = Path(path)
    except Exception:
        return False
    for r in roots:
        if not r:
            continue
        try:
            p.relative_to(r)
            return True
        except Exception:
            continue
    return False


def should_distill(anchors: dict, repo_roots: list[str], commits: int = 0) -> tuple[bool, str]:
    roots = [r for r in repo_roots if r]
    touched = [*anchors.get("files_read", []), *anchors.get("files_written", [])]
    # 只跑过命令（比如纯 bash 排查）也算碰了项目——否则会漏掉零文件读写的排查类会话
    has_cmd = bool(anchors.get("commands"))
    if not roots:
        # 不知道仓库在哪：只要碰过任何文件 / 跑过命令就算（宁可多蒸，后面靠 D10/D15 控噪）
        return (bool(touched) or has_cmd or commits > 0), "no_repo_hint"
    hit = [t for t in touched if _under(t, roots)]
    if hit or has_cmd or commits > 0:
        return True, f"project_files={len(hit)},cmds={len(anchors.get('commands') or [])},commits={commits}"
    return False, "no_project_touch"
