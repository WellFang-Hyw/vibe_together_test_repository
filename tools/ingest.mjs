// 读取 DSH 会话文件 -> 裁剪 -> 标准事件格式 -> POST 到平台。
// 这是「客户端」侧：解压和裁剪都在这里做，服务端只收 JSON（§4.7）。
// 用法:
//   node tools/ingest.mjs --file <session.v4.jsonl.zstd> --author alice --url http://127.0.0.1:8000
//   node tools/ingest.mjs --dir <dir> --author alice
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { execFileSync } from 'node:child_process';

const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);

const argv = process.argv.slice(2);
const arg = (k, d) => { const i = argv.indexOf(`--${k}`); return i >= 0 ? argv[i + 1] : d; };
const URL_BASE = arg('url', 'http://127.0.0.1:8000').replace(/\/$/, '');
const AUTHOR = arg('author', 'anonymous');
const REMOTE_OVERRIDE = arg('remote');
const BASE_OVERRIDE = arg('base');
const PREVIEW = argv.includes('--preview');

// 主干判定（D21）：只有已合入主干的改动才允许进知识库。
// 未合并分支上的结论只在该分支成立，让全组 agent 依赖它 = 把半成品当事实。
function gitInfo(cwd) {
  if (!cwd) return { head: null, base: null, merged: null };
  const run = (args) => {
    try {
      return execFileSync('git', ['-C', cwd, ...args],
        { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    } catch { return null; }
  };
  const head = run(['rev-parse', 'HEAD']);
  if (!head) return { head: null, base: null, merged: null };

  let base = BASE_OVERRIDE || run(['symbolic-ref', '--short', 'refs/remotes/origin/HEAD']);
  if (!base) {
    for (const cand of ['origin/main', 'origin/master', 'main', 'master']) {
      if (run(['rev-parse', '--verify', cand])) { base = cand; break; }
    }
  }
  if (!base) return { head, base: null, merged: null };

  let merged = null;
  try {
    execFileSync('git', ['-C', cwd, 'merge-base', '--is-ancestor', head, base], { stdio: 'ignore' });
    merged = true;
  } catch (e) {
    merged = e.status === 1 ? false : null;
  }
  return { head, base, merged };
}

// 项目身份来自远端仓，不是本地路径。取 origin，失败返回 null（服务端会记为未归属）。
function gitRemote(cwd) {
  if (!cwd) return null;
  try {
    const out = execFileSync('git', ['-C', cwd, 'remote', 'get-url', 'origin'],
      { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    return out.trim() || null;
  } catch {
    return null;
  }
}

// 只解第一帧拿 header（cwd），用于在任何上传发生前判定项目归属。
// 隐私要求：判定不通过就不要碰后面的内容，更不要上传。
function readHeader(file) {
  const buf = fs.readFileSync(file);
  const at = buf.indexOf(MAGIC);
  if (at < 0) return null;
  const next = buf.indexOf(MAGIC, at + 4);
  const seg = buf.subarray(at, next < 0 ? buf.length : next);
  let text;
  try { text = zlib.zstdDecompressSync(seg).toString('utf8'); } catch { return null; }
  for (const line of text.split('\n')) {
    if (!line.trim()) continue;
    try {
      const r = JSON.parse(line);
      if (r.type === 'session') return r;
    } catch {}
  }
  return null;
}

function readRecords(file) {
  const buf = fs.readFileSync(file);
  const offs = [];
  let i = 0;
  while (true) { const at = buf.indexOf(MAGIC, i); if (at < 0) break; offs.push(at); i = at + 4; }
  const recs = [];
  for (let k = 0; k < offs.length; k++) {
    const seg = buf.subarray(offs[k], k + 1 < offs.length ? offs[k + 1] : buf.length);
    let text;
    try { text = zlib.zstdDecompressSync(seg).toString('utf8'); } catch { continue; }
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      try { recs.push(JSON.parse(line)); } catch {}
    }
  }
  return recs;
}

// 裁剪 + 转标准事件（§5.3 裁剪规则）
function toEvents(recs) {
  const DROP = new Set([
    'system/message', 'request/header', 'request/context', 'step/start', 'step/end',
    'session-log-deepseek/delivery-accepted', 'job/registered', 'job/settled',
    'session/title', 'session/title-llm-request', 'deliverables/presented',
    'permission/preset', 'sandbox/mode', 'approval/policy', 'approval/asked',
    'approval/decided', 'command/run', 'command/done', 'agent/inbox/spliced',
    'workspace/changes',
  ]);
  const calls = new Map();
  const events = [];
  let header = null;

  for (const r of recs) {
    if (r.type === 'session') { header = r; continue; }
    if (DROP.has(r.type)) continue;

    if (r.type === 'user/message') {
      const c = r.data?.content || r.data?.message?.content || [];
      const text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
      if (text.trim()) events.push({ type: 'message', role: 'user', text });
    } else if (r.type === 'assistant/message') {
      const c = r.data?.message?.content || [];
      const text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
      if (text.trim()) events.push({ type: 'message', role: 'assistant', text });
      // reasoning 与 stream 一律丢弃
    } else if (r.type === 'tool/call') {
      const d = r.data || {};
      let args = {};
      try { args = JSON.parse(d.arguments || '{}'); } catch {}
      const ev = { type: 'tool_call', name: d.name, args, callId: d.callId };
      calls.set(d.callId, ev);
      events.push(ev);
    } else if (r.type === 'tool/result') {
      const d = r.data?.message || {};
      const ev = calls.get(d.toolCallId);
      if (ev) {
        ev.is_error = !!d.isError;
        ev.result = (d.content || []).filter(b => b.type === 'text').map(b => b.text).join('\n').slice(0, 800);
      }
    }
  }
  return { header, events };
}

async function post(file, dumpPath) {
  // ① 先只解 header，判定项目归属——不通过就到此为止，不读正文、不上传
  const header = readHeader(file);
  const remote = REMOTE_OVERRIDE || header?.remote || gitRemote(header?.cwd);
  if (!remote) {
    console.log(`${path.basename(file).padEnd(34)} SKIP       无项目归属（不是 git 仓 / 取不到 remote）；` +
                `不上传、不总结。在仓库目录下运行，或加 --remote <url>`);
    return null;
  }

  // ② 通过归属校验后才解全量
  const recs = readRecords(file);
  const { events } = toEvents(recs);
  if (!events.length) { console.log(`skip (no events): ${path.basename(file)}`); return null; }

  // ③ 有 commit 的会话必须已合入主干；零改动的排查会话不受限
  const info = gitInfo(header?.cwd);
  if (info.head && info.merged !== true) {
    const why = info.merged === false ? '当前 HEAD 不在主干历史里（未合并）' : '无法判定是否已合入主干';
    console.log(`${path.basename(file).padEnd(34)} SKIP       ${why}；` +
                `未合并分支的结论只在该分支成立，不进团队知识库。合并后再总结（或加 --base <main>）`);
    return null;
  }

  const body = {
    author: AUTHOR,
    agent_app: 'dsh',
    capture_mode: 'plugin',
    cwd: header?.cwd,
    remote,
    preview: PREVIEW,
    head_sha: info.head,
    base_branch: info.base,
    merged: info.merged,
    trigger: 'manual',
    events,
  };
  if (dumpPath) {
    fs.writeFileSync(dumpPath, JSON.stringify(body, null, 2));
    console.log(`dumped -> ${dumpPath} (${events.length} events)`);
  }
  const res = await fetch(`${URL_BASE}/api/sessions`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  const out = await res.json();
  const n = (out.claims || []).length;
  const tag = out.gated_out ? 'GATED_OUT'
    : out.orphan ? 'ORPHAN'
    : (out.errors && out.errors.length) ? 'ERROR'
    : n > 0 ? 'published' : 'EMPTY';
  console.log(`${path.basename(file).padEnd(34)} ${tag.padEnd(10)} claims=${n} ` +
              `read=${out.anchors?.files_read ?? 0} write=${out.anchors?.files_written ?? 0} ` +
              `cmds=${out.anchors?.commands ?? 0}` + (out.reason ? ` (${out.reason})` : ''));
  for (const e of out.errors || []) console.log(`    ! ${e}`);
  for (const c of out.claims || []) console.log(`    - [${c.action}] ${c.subject} / ${c.predicate} -> ${c.verify_strength}`);
  return out;
}

const file = arg('file');
const dir = arg('dir');
const dump = arg('dump');
const targets = file ? [file]
  : dir ? fs.readdirSync(dir).filter(f => f.endsWith('.zstd')).map(f => path.join(dir, f))
  : [];
if (!targets.length) { console.error('需要 --file 或 --dir'); process.exit(1); }

for (const f of targets) await post(f, dump && targets.length === 1 ? dump : null);
