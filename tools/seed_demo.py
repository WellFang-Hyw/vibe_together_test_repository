"""灌演示数据：把一批声明式 claim 直接写库，不调模型、不花钱。

用途只有一个——把看板填满，方便演示和验收界面。
所有数据都标成 `main_default`（没有 commit 证据），作者记为 `demo`，便于识别和清理。
**锚点也是构造的**——为了让「验证强度」有层次（弱 / 未验证），不代表真实验证过。

    python tools/seed_demo.py            # 灌入
    python tools/seed_demo.py --reset    # 先删掉 demo 数据再灌
    python tools/seed_demo.py --purge    # 只删
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.db import connect, init_db
from app.issues import create_issue
from app.pipeline.publish import publish_claims
from app.project import normalize_remote

DEFAULT_REPO = "https://github.com/WellFang-Hyw/vibe_together_test_repository"
AUTHOR = "demo"

# (kind, subject, predicate, value, scope, blast, verified, is_issue)
DEMO = [
    ("fact", "构建", "命令", "monorepo 里用 pnpm -w build；子包构建要带 --filter，例如 --filter=api。用 npm 会破坏 workspace 的 lockfile。",
     "全环境", "high", True, False),
    ("fact", "nginx 配置生效", "需要显式 reload", "改完 nginx.conf 必须 reload 或 restart，否则 worker 继续用旧配置，表现为「配置改了但没生效」。nginx -t 只校验语法，不代表已加载。",
     "所有使用 nginx 的环境", "high", True, False),
    ("fact", "支付回调", "幂等实现", "按 orderId 去重；但去重状态存在进程内 Map（processedOrders），仅在单实例部署下有效。",
     "单进程/单实例部署", "high", False, True),
    ("decision", "支付回调", "重试策略", "同步处理在 2 万 QPS 下会超时，改为异步队列 + 指数退避；队列积压时降级为直接拒绝而不是排队。",
     "高并发场景（>1 万 QPS）", "high", True, False),
    ("decision", "会话存储", "选 claim 还是 session 做版本单元", "版本化单元取 claim，不取 session：session 不可 diff，只能作为不可变证据；claim 是原子单元，可 diff、有 revision。",
     "设计存储模型时", "low", False, False),
    ("fact", "DSH 会话文件", "编码格式", "`session.v4.jsonl.zstd` 是多个 zstd 帧首尾相接（每批追加压一帧）。直接整文件解压只得到第一帧，必须按 magic 逐帧解。",
     "解析 ~/.dsh/sessions/**/*.zstd 时", "high", True, False),
    ("fact", "DSH 会话字段", "user/message 的正文路径", "正文在 `data.content[].text`，不是 `data.message.content`；`agent/inbox/spliced` 与 `user/message` 内容有重叠，解析时要去重。",
     "写会话解析器时", "low", True, False),
    ("decision", "知识库过期", "判定依据", "每条 fact 绑定代码坐标，代码变更即自动标 stale 降权——这是唯一不依赖人自觉的过期手段；靠人工复审一个月就废。",
     "claim 含可验证事实时", "low", False, False),
    ("open", "order 模块", "是否拆分", "团队有两种主张：拆成独立服务，或保持单体内模块。前者利于独立部署，后者省掉跨服务事务。暂未决。",
     "未决", "low", False, False),
    ("open", "claude_sdk 多轮闭环", "是否可用", "单轮调用已验证通过；多轮 agent loop（工具调用、hook、长会话）尚未跑过，属于未知而非不可行。",
     "准备用它跑真实修复任务前", "high", False, False),
    ("fact", "curl 健康检查", "返回体", "`/api/health` 返回空 JSON `{}`，不是带 ok:true 的对象；脚本里别按后者断言。",
     "所有环境的健康检查", "high", True, True),
    ("decision", "注入了多少知识", "预算分配", "注入分三层：pinned 红线不占预算；开工加载 ≤40 条；其余只给目录让 agent 自己展开。超预算不砍条目，改成给标题。",
     "设计读取侧时", "low", False, False),
    ("fact", "WSL 下访问服务", "地址要用 127.0.0.1", "Windows 侧访问 WSL 内服务要用 127.0.0.1 而不是 localhost；镜像网络下 localhost 会解析到 ::1 导致超时。",
     "Windows 访问 WSL 内服务时", "high", True, False),
    ("fact", "测试命令", "跑法", "单测 `python -m pytest`；集成链路要先删 `var/memory.db` 再起 uvicorn，否则旧 claim 残留会让结果不可比。",
     "本地验证时", "low", False, False),
    ("decision", "未合入主干的改动", "是否入库", "不入库：未合并分支上的结论只在该分支成立，落 active 会被全组当主干事实用。改为 claim 绑 commit，合并后才收。",
     "有代码改动的会话", "high", False, False),
]

# 演示用：给 issue 类 claim 配不同的 task 状态
TASK_STATUS_CYCLE = ["todo", "doing", "review", "done"]


def purge(conn) -> int:
    ids = [r["id"] for r in conn.execute(
        "SELECT c.id FROM claims c JOIN claim_evidence e ON e.claim_id=c.id "
        "JOIN sessions s ON s.id=e.session_id WHERE s.capture_mode='demo'")]
    if not ids:
        return 0
    ph = ",".join("?" * len(ids))
    conn.execute(f"DELETE FROM task_claims WHERE claim_id IN ({ph})", ids)
    conn.execute("DELETE FROM tasks WHERE id NOT IN (SELECT task_id FROM task_claims)")
    conn.execute(f"DELETE FROM claim_evidence WHERE claim_id IN ({ph})", ids)
    conn.execute(f"DELETE FROM claim_revisions WHERE claim_id IN ({ph})", ids)
    conn.execute(f"DELETE FROM claims WHERE id IN ({ph})", ids)
    conn.execute("DELETE FROM sessions WHERE capture_mode='demo'")
    return len(ids)


def seed(conn) -> dict:
    repo = normalize_remote(DEFAULT_REPO)
    aid = conn.execute("SELECT id FROM users WHERE name=?", (AUTHOR,)).fetchone()
    aid = aid["id"] if aid else conn.execute(
        "INSERT INTO users (name) VALUES (?)", (AUTHOR,)).lastrowid

    sid = conn.execute(
        """INSERT INTO sessions (author_id,agent_app,capture_mode,repo,status,trigger,lifecycle)
           VALUES (?, 'seed', 'demo', ?, 'published', 'demo', 'closed')""", (aid, repo)).lastrowid

    claims = [{
        "kind": k, "subject": s, "predicate": p, "value": v, "scope": sc,
        "blast_radius": b, "verified": ver, "is_issue": iss, "code_ref": None,
    } for (k, s, p, v, sc, b, ver, iss) in DEMO]

    publish_claims(sid, aid, claims, {"files_read": ["package.json"],
                                      "files_written": [],
                                      "commands": ["pnpm -w build"],
                                      "test_setups": ["pnpm -w build"],  # 构造的锚点，仅演示
                                      "skipped": []},
                   conn=conn, repo=repo)

    # 让 task 状态有层次，看板才看得出颜色区别
    rows = conn.execute(
        """SELECT t.id FROM tasks t JOIN task_claims tc ON tc.task_id=t.id
           JOIN claim_evidence e ON e.claim_id=tc.claim_id
           WHERE e.session_id=? ORDER BY t.id""", (sid,)).fetchall()
    for i, r in enumerate(rows):
        conn.execute("UPDATE tasks SET status=? WHERE id=?",
                     (TASK_STATUS_CYCLE[i % len(TASK_STATUS_CYCLE)], r["id"]))

    # 固定两条为红线，演示 pinned 不吃预算
    conn.execute(
        "UPDATE claims SET pinned=1 WHERE repo=? AND state='active' "
        "AND subject IN ('构建','nginx 配置生效')", (repo,))

    n = conn.execute("SELECT COUNT(*) FROM claims WHERE repo=? AND state='active'", (repo,)).fetchone()[0]
    return {"session_id": sid, "claims_in_demo": len(claims), "active_total": n,
            "tasks": len(rows)}


def main() -> int:
    init_db()
    with connect() as conn:
        if "--purge" in sys.argv or "--reset" in sys.argv:
            print(f"purged demo claims: {purge(conn)}")
            if "--purge" in sys.argv:
                return 0
        info = seed(conn)
    print(f"seeded: {info}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
