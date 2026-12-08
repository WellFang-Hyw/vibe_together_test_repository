// 读取 DSH 会话文件 -> 裁剪 -> 标准事件格式 -> POST 到平台。
// 这是「客户端」侧：解压和裁剪都在这里做，服务端只收 JSON（§4.7）。
//
// CLI:
//   node tools/ingest.mjs --file <session.v4.jsonl.zstd> --author alice
//   node tools/ingest.mjs --dir <dir> --author alice
// 也可被 watcher.mjs 作为模块导入（postFile）。
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);

// ── 读取 ───────────────────────────────────────────────────

/** 只解第一帧拿 header。判定不通过就不该碰后面内容，更不该上传。 */
export function readHeader(file) {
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

export function readRecords(file) {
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

const DROP = new Set([
  'system/message', 'request/header', 'request/context', 'step/start', 'step/end',
  'session-log-deepseek/delivery-accepted', 'job/registered', 'job/settled',
  'session/title', 'session/title-llm-request', 'deliverables/presented',
  'permission/preset', 'sandbox/mode', 'approval/policy', 'approval/asked',
  'approval/decided', 'command/run', 'command/done', 'agent/inbox/spliced',
  'workspace/changes',
]);

export function toEvents(recs) {
  const calls = new Map();
  const events = [];
  let turns = 0;
  for (const r of recs) {
    if (r.type === 'session') continue;
    if (r.type === 'turn/start') { turns += 1; continue; }
    if (DROP.has(r.type)) continue;

    if (r.type === 'user/message') {
      const c = r.data?.content || r.data?.message?.content || [];
      const text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
      if (text.trim()) events.push({ type: 'message', role: 'user', text });
    } else if (r.type === 'assistant/message') {
      const c = r.data?.message?.content || [];
      const text = c.filter(b => b.type === 'text').map(b => b.text).join('\n');
      if (text.trim()) events.push({ type: 'message', role: 'assistant', text });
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
  return { events, turns };
}

// ── git 判定 ───────────────────────────────────────────────

export function gitRemote(cwd) {
  if (!cwd) return null;
  try {
    const out = execFileSync('git', ['-C', cwd, 'remote', 'get-url', 'origin'],
      { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    return out.trim() || null;
  } catch { return null; }
}

/** 主干判定（D21）：只有已合入主干的改动才允许进知识库。 */
export function gitInfo(cwd, baseOverride) {
  if (!cwd) return { head: null, base: null, merged: null };
  const run = (args) => {
    try {
      return execFileSync('git', ['-C', cwd, ...args],
        { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    } catch { return null; }
  };
  const head = run(['rev-parse', 'HEAD']);
  if (!head) return { head: null, base: null, merged: null };

  let base = baseOverride || run(['symbolic-ref', '--short', 'refs/remotes/origin/HEAD']);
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
  } catch (e) { merged = e.status === 1 ? false : null; }
  return { head, base, merged };
}

// ── 上报 ───────────────────────────────────────────────────

export async function postFile(file, opts = {}) {
  const author = opts.author || 'anonymous';
  const urlBase = (opts.url || 'http://127.0.0.1:8000').replace(/\/$/, '');

  // ① 只解 header，判定项目归属
  const header = readHeader(file);
  const remote = opts.remote || header?.remote || gitRemote(header?.cwd);
  if (!remote) {
    return { skipped: 'no_project', reason: '无项目归属（不是 git 仓 / 取不到 remote）' };
  }

  // ② 有 commit 的会话必须已合入主干
  const info = gitInfo(header?.cwd, opts.base);
  if (info.head && info.merged !== true) {
    return { skipped: 'unmerged',
             reason: info.merged === false ? 'HEAD 不在主干历史里（未合并）' : '无法判定是否已合入主干' };
  }

  // ③ 通过校验后才解全量
  const recs = readRecords(file);
  const { events } = toEvents(recs);
  if (!events.length) return { skipped: 'no_events', reason: '没有可上报的事件' };

  const body = {
    author,
    agent_app: opts.agent_app || 'dsh',
    capture_mode: opts.capture_mode || 'plugin',
    cwd: header?.cwd,
    remote,
    preview: !!opts.preview,
    head_sha: info.head,
    base_branch: info.base,
    merged: info.merged,
    client_id: opts.client_id,
    session_key: path.basename(path.dirname(file)),
    trigger: opts.trigger || 'manual',
    events,
  };

  const res = await fetch(`${urlBase}/api/sessions`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  const out = await res.json();
  return { status: res.status, ...out };
}

// ── CLI ────────────────────────────────────────────────────

function cliMain() {
  const argv = process.argv.slice(2);
  const arg = (k, d) => { const i = argv.indexOf(`--${k}`); return i >= 0 ? argv[i + 1] : d; };
  const AUTHOR = arg('author', 'anonymous');
  const URL_BASE = arg('url', 'http://127.0.0.1:8000');
  const PREVIEW = argv.includes('--preview');

  const label = (out, file) => {
    const name = path.basename(file).padEnd(34);
    if (out.skipped) { console.log(`${name} SKIP       ${out.reason}`); return; }
    const n = (out.claims || []).length;
    const tag = out.gated_out ? 'GATED_OUT'
      : out.orphan ? 'ORPHAN'
      : (out.errors && out.errors.length) ? 'ERROR'
      : n > 0 ? 'published' : 'EMPTY';
    console.log(`${name} ${tag.padEnd(10)} claims=${n} ` +
                `read=${out.anchors?.files_read ?? 0} write=${out.anchors?.files_written ?? 0} ` +
                `cmds=${out.anchors?.commands ?? 0}` + (out.reason ? ` (${out.reason})` : ''));
    for (const e of out.errors || []) console.log(`    ! ${e}`);
    for (const c of out.claims || []) {
      console.log(`    - [${c.action}] ${c.subject} / ${c.predicate} -> ${c.verify_strength}`);
    }
  };

  const file = arg('file');
  const dir = arg('dir');
  const targets = file ? [file]
    : dir ? fs.readdirSync(dir).filter(f => f.endsWith('.zstd')).map(f => path.join(dir, f))
    : [];
  if (!targets.length) { console.error('需要 --file 或 --dir'); process.exit(1); }

  (async () => {
    for (const f of targets) {
      const out = await postFile(f, { author: AUTHOR, url: URL_BASE,
                                      remote: arg('remote'), base: arg('base'),
                                      preview: PREVIEW, trigger: 'manual' });
      label(out, f);
    }
  })();
}

const invokedDirectly = process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) cliMain();
