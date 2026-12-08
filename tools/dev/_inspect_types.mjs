import fs from 'node:fs';
import zlib from 'node:zlib';

const file = process.argv[2];
const want = new Set((process.argv[3] || '').split(',').filter(Boolean));
const buf = fs.readFileSync(file);
const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
const offs = [];
let i = 0;
while (true) { const at = buf.indexOf(MAGIC, i); if (at < 0) break; offs.push(at); i = at + 4; }
let text = '';
for (let k = 0; k < offs.length; k++) {
  const seg = buf.subarray(offs[k], k + 1 < offs.length ? offs[k + 1] : buf.length);
  try { text += zlib.zstdDecompressSync(seg).toString('utf8'); } catch {}
}
const recs = text.split('\n').filter(Boolean).map(l => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
const seen = new Set();
for (const r of recs) {
  if (!want.has(r.type) || seen.has(r.type)) continue;
  seen.add(r.type);
  console.log('==========', r.type);
  console.log(JSON.stringify(r, null, 1).slice(0, 2600));
  console.log('');
}
