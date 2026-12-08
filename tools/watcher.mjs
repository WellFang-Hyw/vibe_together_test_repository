// M2 客户端自动触发：扫描本地会话文件，空闲即自动总结入库。
//
// 主触发是「空闲软关闭」——不存在可靠的「会话关闭」事件（D13），
// 所以用「文件 N 分钟没变化」替代。外加心跳，用于覆盖率对账。
//
// 用法：
//   node tools/watcher.mjs --once                     # 扫一遍就退出（可挂计划任务）
//   node tools/watcher.mjs --interval 300             # 每 5 分钟扫一次
//   node tools/watcher.mjs --once --dry-run           # 只看会做什么
//   node tools/watcher.mjs --root D:\some\sessions    # 指定扫描目录
//
// 判定顺序（与服务端一致）：
//   有 remote → 有 commit 则必须已合入主干 → 才解全量
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { postFile, readHeader, readRecords, toEvents } from './ingest.mjs';

const argv = process.argv.slice(2);
const arg = (k, d) => { const i = argv.indexOf(`--${k}`); return i >= 0 ? argv[i + 1] : d; };
const flag = (k) => argv.includes(`--${k}`);

const ROOT = arg('root', path.join(os.homedir(), '.dsh', 'sessions'));
const URL = arg('url', 'http://127.0.0.1:8000').replace(/\/$/, '');
const AUTHOR = arg('author', os.userInfo().username);
const IDLE_MIN = Number(arg('idle', 30));
const MIN_TURNS = Number(arg('min-turns', 3));
const INTERVAL = Number(arg('interval', 0));
const ONCE = flag('once') || INTERVAL <= 0;
const DRY = flag('dry-run');
const STATE_FILE = arg('state', path.join('var', 'watcher-state.json'));
const CLIENT_ID = `${os.hostname()}:${AUTHOR}`;

function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')); } catch { return {}; }
}
function saveState(s) {
  fs.mkdirSync(path.dirname(STATE_FILE), { recursive: true });
  fs.writeFileSync(STATE_FILE, JSON.stringify(s, null, 2));
}

function findSessionFiles(dir) {
  const out = [];
  const stack = [dir];
  while (stack.length) {
    const cur = stack.pop();
    let entries;
    try { entries = fs.readdirSync(cur, { withFileTypes: true }); } catch { continue; }
    for (const e of entries) {
      const p = path.join(cur, e.name);
      if (e.isDirectory()) stack.push(p);
      else if (e.isFile() && e.name.endsWith('.jsonl.zstd')) out.push(p);
    }
  }
  return out;
}

async function beat(cwd, sessionKey) {
  if (DRY) return null;
  try {
    const r = await fetch(`${URL}/api/heartbeats`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ client_id: CLIENT_ID, author: AUTHOR, agent_app: 'dsh',
                             session_key: sessionKey, cwd }),
    });
    if (!r.ok) console.error(`beat failed: HTTP ${r.status}`);
    return await r.json();
  } catch (e) {
    console.error(`beat failed: ${e.message}`);
    return null;
  }
}

async function scanOnce(state) {
  const files = findSessionFiles(ROOT);
  const stat = { scanned: files.length, active: 0, changed: 0,
                 skipped: 0, published: 0, gated: 0, empty: 0, errors: 0 };
  const rows = [];

  for (const file of files) {
    const st = fs.statSync(file);
    const sessionKey = path.basename(path.dirname(file));
    const header = readHeader(file);
    const cwd = header?.cwd;
    if (!cwd) { stat.skipped++; continue; }

    const hb = await beat(cwd, sessionKey);
    if (flag('debug')) console.error(`  beat ${sessionKey} -> ${JSON.stringify(hb)}`);

    const prev = state[file];
    if (prev && prev.size === st.size) { stat.skipped++; continue; }   // 没变化
    const idleMs = Date.now() - st.mtimeMs;
    if (idleMs < IDLE_MIN * 60_000) { stat.active++; continue; }        // 还在写，等它安静

    // 太短的会话不值得蒸
    const { turns } = toEvents(readRecords(file));
    if (turns < MIN_TURNS) {
      stat.skipped++;
      rows.push({ file, action: 'skip', reason: `too_short(turns=${turns}<${MIN_TURNS})` });
      continue;
    }

    stat.changed++;
    if (DRY) { rows.push({ file, action: 'would_ingest' }); continue; }

    const out = await postFile(file, {
      author: AUTHOR, url: URL, trigger: 'watcher', client_id: CLIENT_ID,
    });
    if (out.skipped) {
      stat.skipped++;
      rows.push({ file, action: 'skip', reason: out.reason });
    } else if (out.gated_out) {
      stat.gated++;
      rows.push({ file, action: 'gated_out', reason: out.reason });
    } else if ((out.claims || []).length) {
      stat.published++;
      rows.push({ file, action: 'published', claims: out.claims.length });
    } else {
      stat.empty++;
      rows.push({ file, action: 'empty' });
    }
    if (out.errors && out.errors.length) stat.errors += out.errors.length;
    state[file] = { size: st.size, at: new Date().toISOString(), action: rows.at(-1)?.action };
  }

  if (!DRY) saveState(state);

  const stamp = new Date().toLocaleTimeString('zh-CN');
  console.log(`[${stamp}] scanned=${stat.scanned} active=${stat.active} changed=${stat.changed} `
            + `published=${stat.published} gated=${stat.gated} empty=${stat.empty} skipped=${stat.skipped}`);
  for (const r of rows) {
    const rel = r.file.replace(ROOT, '…');
    console.log(`  ${r.action.padEnd(12)} ${rel}` + (r.reason ? `  (${r.reason})` : '')
                + (r.claims ? `  claims=${r.claims}` : ''));
  }
  return stat;
}

async function main() {
  console.log(`watcher: root=${ROOT}`);
  console.log(`         url=${URL} author=${AUTHOR} idle=${IDLE_MIN}min min-turns=${MIN_TURNS}`
              + (DRY ? ' [dry-run]' : ''));
  const state = loadState();
  if (ONCE) { await scanOnce(state); return; }
  for (;;) {
    await scanOnce(state);
    await new Promise(r => setTimeout(r, INTERVAL * 1000));
  }
}

main();
