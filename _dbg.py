import json, httpx
from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
from app.pipeline.extract import PROMPT, _render, _segments
body = json.load(open("var/dbg01.json", encoding="utf-8"))
segs = _segments(body["events"])
print("segments:", len(segs))
prompt = PROMPT % _render(segs[0])
print("prompt chars:", len(prompt))
r = httpx.post(f"{DEEPSEEK_BASE_URL}/chat/completions",
    headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
    json={"model": DEEPSEEK_MODEL, "messages":[{"role":"user","content":prompt}],
          "temperature":0.1, "response_format":{"type":"json_object"}}, timeout=120)
print("status", r.status_code)
raw = r.json()["choices"][0]["message"]["content"]
open("var/dbg01_raw.txt","w",encoding="utf-8").write(raw)
print("raw len", len(raw))
print("finish:", r.json()["choices"][0].get("finish_reason"))
