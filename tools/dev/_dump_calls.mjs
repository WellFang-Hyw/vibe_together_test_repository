import fs from 'node:fs'; import zlib from 'node:zlib';
const f=process.argv[2]; const b=fs.readFileSync(f);
const M=Buffer.from([0x28,0xb5,0x2f,0xfd]); const o=[]; let i=0;
while(true){const a=b.indexOf(M,i); if(a<0)break; o.push(a); i=a+4;}
let t=''; for(let k=0;k<o.length;k++){try{t+=zlib.zstdDecompressSync(b.subarray(o[k],k+1<o.length?o[k+1]:b.length)).toString('utf8');}catch{}}
const recs=t.split('\n').filter(Boolean).map(l=>{try{return JSON.parse(l)}catch{return null}}).filter(Boolean);
const calls=recs.filter(r=>r.type==='tool/call');
const names={}; for(const c of calls) names[c.data?.name]=(names[c.data?.name]||0)+1;
console.log('tool names:', JSON.stringify(names));
for(const c of calls.slice(0,6)) console.log('-', c.data?.name, '::', String(c.data?.arguments).slice(0,180));
