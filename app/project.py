"""项目身份：远程仓地址归一化。

为什么要归一化：同一个仓，每个人本地路径不同（D:\\work\\repo、/home/x/repo），
按本地路径分类会把知识拆散。所以项目 key 必须取自远端地址：
    git@github.com:Owner/Repo.git            -> github.com/owner/repo
    https://github.com/Owner/Repo.git        -> github.com/owner/repo
    https://gitcode.com/Jihhn_/RCABot        -> gitcode.com/jihhn_/rcabot
    ssh://git@gitlab.corp:2222/team/app.git  -> gitlab.corp/team/app
本地路径只作为「这个会话在哪台机器哪个目录」的辅助信息，不参与归集。
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

_UNKNOWN = "未归属项目"


def normalize_remote(url: str | None) -> str | None:
    """把各种形态的 git remote 归一成 `host/owner/repo`（全小写）。失败返回 None。"""
    if not url:
        return None
    s = url.strip().strip('"').strip("'")
    if not s:
        return None

    host = path = ""  # type: ignore[assignment]
    if "://" in s:
        u = urlparse(s)
        host = u.hostname or ""
        path = u.path.lstrip("/")
    elif "@" in s and ":" in s.split("@", 1)[1]:
        # scp-like: git@github.com:owner/repo.git（也可能带端口 host:2222/owner/repo）
        after = s.split("@", 1)[1]
        host, path = after.split(":", 1)
        if "/" in path and path.split("/", 1)[0].isdigit():
            # host:2222/owner/repo -> 去掉端口段
            path = path.split("/", 1)[1]
    elif "/" in s:
        host, path = s.split("/", 1)
    else:
        return None

    path = re.sub(r"\.git$", "", path.strip("/"), flags=re.I)
    path = re.sub(r"/+", "/", path)
    if not host or not path:
        return None
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    return "/".join([host.lower()] + [p.lower() for p in parts])


def project_name(key: str | None) -> str:
    """展示用短名：owner/repo（去掉 host）。"""
    if not key:
        return _UNKNOWN
    parts = key.split("/")
    return "/".join(parts[1:]) if len(parts) > 1 else key


def project_host(key: str | None) -> str:
    if not key or key == _UNKNOWN:
        return ""
    return key.split("/", 1)[0]


def local_folder(path: str | None) -> str:
    """本地目录名，仅作辅助展示，不参与归集。"""
    if not path:
        return ""
    p = path.rstrip("\\/").replace("/", "\\")
    return p.split("\\")[-1] or p
