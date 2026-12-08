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
CTX_MAX_CLAIMS = int(os.environ.get("MEMORY_CTX_CLAIMS", "20"))
CATALOG_MAX = 40

# 蒸馏产出上限（每段）。实测放开到 15 条/段时，单个真实会话能吐 179 条，噪音比不可接受
MAX_CLAIMS_PER_SEGMENT = int(os.environ.get("MEMORY_MAX_CLAIMS_PER_SEG", "6"))

TEST_CMD_PATTERNS = ("pytest", "npm test", "pnpm test", "go test", "cargo test", "curl", "npm run build", "pnpm")
