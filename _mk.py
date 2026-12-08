import json
from app.pipeline.extract import PROMPT, _render, _segments
b = json.load(open("var/dbg01.json", encoding="utf-8"))
open("var/prompt01.txt","w",encoding="utf-8").write(PROMPT % _render(_segments(b["events"])[0]))
print("ok")
