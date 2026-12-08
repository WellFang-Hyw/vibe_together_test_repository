import sqlite3, io
c = sqlite3.connect('var/memory.db'); c.row_factory = sqlite3.Row
print('active   :', c.execute("SELECT COUNT(*) c FROM claims WHERE state='active'").fetchone()['c'])
print('superseded:', c.execute("SELECT COUNT(*) c FROM claims WHERE state='superseded'").fetchone()['c'])
print('total    :', c.execute("SELECT COUNT(*) c FROM claims").fetchone()['c'])
r = c.execute("SELECT * FROM claims WHERE id=31").fetchone()
io.open('var/merged_sample.md','w',encoding='utf-8').write(
    f"# {r['subject']} / {r['predicate']}\n\nkind={r['kind']}  scope={r['scope']}  rev={r['current_rev']}  strength={r['verify_strength']}\n\n{r['value']}\n")
print('sample written')
