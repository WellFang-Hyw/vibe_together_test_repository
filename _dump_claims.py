import json, urllib.request, io
out = json.load(urllib.request.urlopen('http://127.0.0.1:8715/api/claims'))
rows = [{"id": i["id"], "kind": i["kind"], "subject": i["subject"], "predicate": i["predicate"],
         "value": i["value"], "scope": i["scope"], "verify_strength": i["verify_strength"]} for i in out["items"]]
io.open('var/claims_dump.json','w',encoding='utf-8').write(json.dumps(rows, ensure_ascii=False, indent=2))
print("claims:", len(rows))
