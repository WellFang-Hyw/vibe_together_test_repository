import json, urllib.request
body = json.load(open("var/dbg_03_nginx_no_commit.json", encoding="utf-8"))
req = urllib.request.Request("http://127.0.0.1:8715/api/sessions",
    data=json.dumps(body).encode("utf-8"), headers={"content-type": "application/json"})
try:
    out = json.load(urllib.request.urlopen(req))
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read().decode()); raise SystemExit
print("gated_out:", out.get("gated_out"))
print("errors:", out.get("errors"))
print("claims:", [(c["subject"], c["predicate"], c["verify_strength"]) for c in out.get("claims", [])])
