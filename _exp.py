import json, glob, httpx
from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
from app.pipeline.extract import PROMPT, _render, _segments

BASE = PROMPT

VARIANTS = {
 "A_current": BASE,
 "B_explicit": BASE.replace(
   "6. 如果没有关于本项目的、可复用的结论，返回空数组 []。",
   """6. 下列内容虽然「理论上能从代码/配置读到」，但下一个 Agent 每次都要重新摸一遍，必须抽：
   构建/运行/发布命令、环境与部署约定、接口行为与契约、踩过的坑及其成因。
7. 结论可以来自助手叙述，也可以来自工具调用与结果（例如实际跑通的命令、接口返回、报错信息）。
8. 判断标准是「下一个接手的 Agent 不知道这条会不会吃亏」，而不是「这句话有没有被明确说出来」。
9. 如果没有关于本项目的、可复用的结论，返回空数组 []。"""),
}

files = sorted(glob.glob("var/dbg_*.json")) + ["var/dbg01.json"]
def call(prompt):
    r = httpx.post(f"{DEEPSEEK_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json={"model": DEEPSEEK_MODEL, "messages":[{"role":"user","content":prompt}],
              "temperature":0.1, "response_format":{"type":"json_object"}}, timeout=120)
    txt = r.json()["choices"][0]["message"]["content"]
    d = json.loads(txt)
    if isinstance(d, dict):
        d = d.get("claims") or d.get("items") or []
    return d

print(f"{'file':38} {'A':>4} {'B':>4}")
tot = {k:0 for k in VARIANTS}
for f in files:
    b = json.load(open(f, encoding="utf-8"))
    seg = _segments(b["events"])[0]
    row = {}
    for name, p in VARIANTS.items():
        try: row[name] = len(call(p % _render(seg)))
        except Exception as e: row[name] = f"ERR"
        if isinstance(row[name], int): tot[name] += row[name]
    print(f"{f.split(chr(47))[-1]:38} {row['A_current']:>4} {row['B_explicit']:>4}")
print("total", tot)
