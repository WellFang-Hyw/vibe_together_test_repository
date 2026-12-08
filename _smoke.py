import os, json, httpx
from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
r = httpx.post(f"{DEEPSEEK_BASE_URL}/chat/completions",
    headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
    json={"model": DEEPSEEK_MODEL, "messages":[{"role":"user","content":"只回复两个字：可用"}], "max_tokens": 10},
    timeout=60)
print("status", r.status_code)
print(json.dumps(r.json().get("choices",[{}])[0].get("message",{}), ensure_ascii=True)[:300])
