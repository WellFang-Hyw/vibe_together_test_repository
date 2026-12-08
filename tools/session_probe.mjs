// M0 探针：验证「解压 → 裁剪 → 锚点提取」这条链路
// 用法: node session_probe.mjs <session.v4.jsonl.zstd> [...]
import fs from 'node:fs';
import zlib from 'node:zlib';

const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);

function frames(buf) {
  const offs = [];
  let i = 0;
  while (true) { const at = buf.indexOf(MAGIC, i); if (at < 0) break; offs.push(at); i = at + 4; }
  return offs;
}

function readSession(file) {
  const buf = fs.readFileSync(file);
  const offs = frames(buf);
  const recs = [];
  let failed = 0;
  for (let k = 0; k < offs.length; k++) {
    const seg = buf.subarray(offs[k], k + 1 < offs.length ? offs[k + 1] : buf.length);
    let text;
    try { text = zlib.zstdDecompressSync(seg).toString('utf8'); } catch { failed++; continue; }
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      try { recs.push(JSON.parse(line)); } catch { failed++; }
    }
  }
  return { recs, frames: offs.length, failedFrames: failed, bytes: buf.length };
}

// 蒸馏用不到的类型：直接丢
const DROP = new Set([
  'system/message', 'request/header', 'request/context',
  'step/start', 'step/end', 'session-log-deepseek/delivery-accepted',
  'job/registered', 'job/settled', 'session/title', 'session/title-llm-request',
  'deliverables/presented', 'permission/preset', 'sandbox/mode', 'approval/policy',
  'approval/asked', 'approval/decided', 'command/run', 'command/done',
  'agent/inbox/spliced', // 与 user/message 重叠，暂以 user/message 为准
]);

function prune(rec) {
  const r = { type: rec.type, seq: rec.seq, time: rec.time };
  if (rec.type === 'assistant/message') {
    const c = rec.data?.message?.content || [];
    r.text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
    r.reasoningLen = c.filter(b => b.type === 'reasoning').reduce((n, b) => n + (b.text || '').length, 0);
    r.usage = rec.data?.usage;
  } else if (rec.type === 'user/message') {
    const c = rec.data?.content || rec.data?.message?.content || [];
    r.text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
  } else if (rec.type === 'tool/call') {
    r.name = rec.data?.name;
    r.callId = rec.data?.callId;
    r.arguments = rec.data?.arguments;
  } else if (rec.type === 'tool/result') {
    const c = rec.data?.message?.content || [];
    r.callId = rec.data?.callId ?? rec.data?.message?.toolCallId;
    r.isError = rec.data?.message?.isError;
    r.text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
  } else {
    r.data = rec.data;
  }
  return r;
}

// 从 tool/call 提取锚点：文件读写 + 命令
function extractAnchors(recs) {
  const read = new Set(), written = new Set(), commands = [];
  for (const r of recs) {
    if (r.type !== 'tool/call') continue;
    const d = r.data ?? r;
    let args = {};
    try { args = JSON.parse(d.arguments || '{}'); } catch { continue; }
    const name = String(d.name || '');
    const pick = (...keys) => {
      for (const k of keys) if (typeof args[k] === 'string' && args[k]) return args[k];
      return null;
    };
    const p = pick('file_path', 'path', 'file', 'target_file', 'notebook_path');
    if (p) {
      if (/^write$|^edit$|create|apply|patch/i.test(name)) written.add(p);
      else read.add(p);
    }
    const cmd = pick('command', 'cmd', 'script');
    if (cmd) commands.push(cmd.split('\n').find(l => l.trim())?.slice(0, 160) ?? '');
  }
  return { read: [...read], written: [...written], commands };
}

for (const file of process.argv.slice(2)) {
  const { recs, frames: nf, failedFrames, bytes } = readSession(file);
  const rawChars = JSON.stringify(recs).length;
  const kept = recs.filter(r => !DROP.has(r.type)).map(prune);
  const prunedChars = JSON.stringify(kept).length;
  const anchors = extractAnchors(recs);

  const types = new Map();
  for (const r of recs) types.set(r.type, (types.get(r.type) || 0) + 1);

  console.log('='.repeat(70));
  console.log(file.replace(/.*sessions\\/, ''));
  console.log(`frames ${nf} (failed ${failedFrames}) | records ${recs.length} | compressed ${(bytes / 1024).toFixed(0)} KB`);
  console.log(`raw JSON ${(rawChars / 1000).toFixed(0)} K chars -> pruned ${(prunedChars / 1000).toFixed(0)} K chars  (压缩比 ${(prunedChars / rawChars * 100).toFixed(1)}%)`);
  console.log(`kept records ${kept.length} | dropped ${recs.length - kept.length}`);
  console.log(`assistant/user msgs: ${kept.filter(k => k.type === 'assistant/message' || k.type === 'user/message').length}`);
  console.log(`anchors: files_read ${anchors.read.length} | files_written ${anchors.written.length} | commands ${anchors.commands.length}`);
  if (anchors.read.length) console.log('  read sample:', anchors.read.slice(0, 4).join(' | '));
  if (anchors.commands.length) console.log('  cmd sample :', anchors.commands.slice(0, 3).join(' | '));
  const userSample = kept.find(k => k.type === 'user/message');
  if (userSample) console.log('  user/message sample:', JSON.stringify(userSample).slice(0, 220));
}
