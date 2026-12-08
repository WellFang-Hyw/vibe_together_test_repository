import sqlite3, io, json
c = sqlite3.connect('var/memory.db'); c.row_factory = sqlite3.Row
rows = [dict(r) for r in c.execute("SELECT id,kind,subject,predicate,value,scope,verify_strength,state FROM claims ORDER BY id")]
print("total", len(rows))
open('var/rows.json','w',encoding='utf-8').write(json.dumps(rows, ensure_ascii=False, indent=2))
