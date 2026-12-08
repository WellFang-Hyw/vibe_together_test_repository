from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取（不引入额外依赖）。已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

DB_PATH = Path(os.environ.get("MEMORY_DB", ROOT / "var" / "memory.db"))

# stub    = 离线确定性抽取，供 M0 跑通链路 / 单测
# deepseek = 真调 DeepSeek（OpenAI 兼容）
LLM_PROVIDER = os.environ.get("MEMORY_LLM_PROVIDER", "stub")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

# 注入预算（D15）
PINNED_ONLY = False
CTX_TOKEN_BUDGET = int(os.environ.get("MEMORY_CTX_TOKENS", "1500"))
CTX_MAX_CLAIMS = int(os.environ.get("MEMORY_CTX_CLAIMS", "40"))
CATALOG_MAX = 40

# 蒸馏产出上限（每段）。实测放开到 15 条/段时，单个真实会话能吐 179 条，噪音比不可接受
MAX_CLAIMS_PER_SEGMENT = int(os.environ.get("MEMORY_MAX_CLAIMS_PER_SEG", "6"))

# ── 爆炸半径过滤（D6）────────────────────────────────────────────
# 两个独立开关，各自接受逗号分隔：high,low（也认 高/低）
#   MEMORY_BLAST_PUBLISH：允许入库并作为 active 的档位
#   MEMORY_BLAST_INJECT ：允许进入 agent 上下文 / 页面展示的档位
# 不在 PUBLISH 里的条目仍然会落库，只是 state='filtered'——不丢数据，改参数可再启用。
_ALIAS = {"高": "high", "high": "high", "低": "low", "low": "low", "*": "*", "all": "*"}


def _blast_set(env_key: str, default: str) -> set[str]:
    raw = os.environ.get(env_key, default)
    out = {_ALIAS.get(x.strip().lower(), _ALIAS.get(x.strip(), "low")) for x in raw.split(",") if x.strip()}
    if "*" in out:
        return {"high", "low"}
    return out or {"high", "low"}


BLAST_PUBLISH_ALLOW = _blast_set("MEMORY_BLAST_PUBLISH", "high,low")
BLAST_INJECT_ALLOW = _blast_set("MEMORY_BLAST_INJECT", "high,low")

# 生命周期参数（D14）
ARCHIVE_STALE_THRESHOLD = int(os.environ.get("MEMORY_ARCHIVE_STALE", "2"))
DISPUTE_TIMEOUT_DAYS = int(os.environ.get("MEMORY_DISPUTE_DAYS", "7"))


def blast_key(value: str | None) -> str:
    """把模型给的 高/低 归一成 high/low。缺省按 low 处理（保守：先不占预算）。"""
    if not value:
        return "low"
    return _ALIAS.get(str(value).strip().lower(), _ALIAS.get(str(value).strip(), "low"))

TEST_CMD_PATTERNS = ("pytest", "npm test", "pnpm test", "go test", "cargo test", "curl", "npm run build", "pnpm")
