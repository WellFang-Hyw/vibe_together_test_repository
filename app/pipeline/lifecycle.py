"""生命周期（D14）：归档僵尸条目、处理超时未裁定的冲突。"""
from __future__ import annotations

from ..config import ARCHIVE_STALE_THRESHOLD, DISPUTE_TIMEOUT_DAYS


def archive_scan(conn) -> dict:
    """stale 累计到阈值仍无人复核 → archived（默认不检索、不注入）。"""
    cur = conn.execute(
        """UPDATE claims SET state='archived', archived_at=datetime('now'), updated_at=datetime('now')
           WHERE state='stale' AND stale_count >= ?""", (ARCHIVE_STALE_THRESHOLD,))
    return {"archived": cur.rowcount}


def dispute_timeout(conn) -> dict:
    """超时未裁定的 disputed → archived，避免永久卡住。"""
    cur = conn.execute(
        f"""UPDATE claims SET state='archived', archived_at=datetime('now'), updated_at=datetime('now')
            WHERE state='disputed' AND COALESCE(dispute_deadline, datetime('now')) <= datetime('now')""")
    return {"closed_disputes": cur.rowcount}


def run(conn) -> dict:
    return {**archive_scan(conn), **dispute_timeout(conn)}
