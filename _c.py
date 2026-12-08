import json, io
rows = json.load(open('var/rows.json', encoding='utf-8'))
with io.open('var/claims_compact.md','w',encoding='utf-8') as f:
    for r in rows:
        v = r['value'].replace('\n',' ')
        f.write(f"{r['id']:>3} | {r['kind']:<8} | {r['subject']} / {r['predicate']} | {v[:110]}\n")
print('ok', len(rows))
