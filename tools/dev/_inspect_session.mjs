import fs from 'node:fs';
import zlib from 'node:zlib';

const file = process.argv[2];
const buf = fs.readFileSync(file);
const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);

// locate all magic offsets
const offs = [];
let i = 0;
while (true) {
  const at = buf.indexOf(MAGIC, i);
  if (at < 0) break;
  offs.push(at);
  i = at + 4;
}
console.log('compressed', buf.length, '| magic occurrences', offs.length);
console.log('first offsets', offs.slice(0, 12));

// try decompressing each segment; keep only segments that decompress cleanly
let ok = 0, out = [];
for (let k = 0; k < offs.length; k++) {
  const start = offs[k];
  const end = k + 1 < offs.length ? offs[k + 1] : buf.length;
  const seg = buf.subarray(start, end);
  try {
    const t = zlib.zstdDecompressSync(seg).toString('utf8');
    ok++; out.push(t);
  } catch (e) { /* partial trailing frame */ }
}
const text = out.join('');
const lines = text.split('\n').filter(Boolean);
const recs = []; let bad = 0;
for (const l of lines) { try { recs.push(JSON.parse(l)); } catch { bad++; } }
console.log('frames ok', ok, '| text chars', text.length, '| records', recs.length, '| unparsable', bad);

const shapes = new Map();
for (const r of recs) { const k = Object.keys(r).sort().join(','); shapes.set(k, (shapes.get(k) || 0) + 1); }
console.log('\n--- shapes ---');
for (const [k, n] of [...shapes].sort((a, b) => b[1] - a[1]).slice(0, 15)) console.log(String(n).padStart(6), k.slice(0, 340));

const hist = new Map();
for (const r of recs) hist.set(String(r.type), (hist.get(String(r.type)) || 0) + 1);
console.log('\n--- by type ---');
for (const [k, n] of [...hist].sort((a, b) => b[1] - a[1])) console.log(String(n).padStart(6), k);

console.log('\n--- samples: one per type ---');
const seen = new Set();
for (const r of recs) {
  if (seen.has(r.type)) continue;
  seen.add(r.type);
  console.log('###', r.type, '::', JSON.stringify(r).slice(0, 900));
  if (seen.size >= 8) break;
}
