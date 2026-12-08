// 生成「模拟的真实会话」：DSH 原生格式（多帧 zstd + JSONL），用于 M0 全链路测试。
// 用法: node tools/gen_fixtures.mjs [outDir]
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

const OUT = process.argv[2] || path.join(process.cwd(), 'tests', 'fixtures', 'sessions');
const REPO = 'D:\\Resources\\vibe_together_test';
const REPO_URL = 'https://github.com/WellFang-Hyw/vibe_together_test_repository';
let seq = 0, turn = 0;

const rec = (type, data) => ({ type, seq: seq++, time: Date.now() + seq, data });

function header(id) {
  return {
    type: 'session', version: 4, id: `session-${id}`,
    createdAt: Date.now(), cwd: REPO, remote: REPO_URL, isSeeded: false,
    delegationDepth: 0, agentPreset: 'standard',
  };
}

function turnOf(userText, assistantBlocks, tools = []) {
  turn += 1;
  const out = [rec('turn/start', { turn })];
  out.push({ type: 'user/message', seq: seq++, time: Date.now() + seq, data: {
    role: 'user', content: [{ type: 'text', text: userText }], source: { kind: 'user' }, id: `u-${turn}` },
  });
  out.push(rec('step/start', { turn, step: 1 }));
  out.push(rec('assistant/message', {
    turn, step: 1,
    message: { role: 'assistant', content: assistantBlocks, source: { kind: 'model', provider: 'deepseek-official', model: 'deepseek-chat' } },
    usage: { inputTokens: 9000, outputTokens: 400 },
    stream: [{ type: 'chunk', chunk: { type: 'block-start', index: 0 } }], // 噪音：入库必须剥掉
  }));
  for (const t of tools) {
    const callId = `call_${turn}_${t.name}_${seq}`;
    out.push(rec('tool/call', { turn, step: 1, callId, name: t.name, arguments: JSON.stringify(t.args) }));
    out.push(rec('tool/result', {
      turn, step: 1,
      message: { role: 'tool', toolCallId: callId, isError: !!t.isError,
                 content: [{ type: 'text', text: t.result ?? '(ok)' }] },
    }));
  }
  out.push(rec('step/end', { turn, step: 1 }));
  out.push(rec('turn/end', { turn, reason: { kind: 'completed' } }));
  return out;
}

const S = [];

// ---- s01：搭环境，产出构建约定 ----
{
  const id = 'a1'; seq = 3; turn = 0;
  const recs = [header(id),
    rec('permission/preset', { preset: 'workspace-write' }),
    rec('sandbox/mode', { mode: 'workspace-write' }),
    rec('approval/policy', { policy: 'ask' }),
    rec('system/message', { message: { role: 'system', content: [{ type: 'text', text: 'X'.repeat(8000) }] } }),
    ...turnOf(
      `我们要在 ${REPO} 里拉这个仓跑起来：${REPO_URL}`,
      [{ type: 'text', text:
        '先看仓库结构和包管理器。\n[claim] fact | 构建 | 命令 | pnpm -w build | 全环境 | verified\n' +
        '[claim] fact | 依赖管理 | 包管理器 | 必须用 pnpm workspace，用 npm 会破坏 lockfile | 全环境 | verified' }],
      [
        { name: 'read', args: { file_path: `${REPO}\\package.json` }, result: '{"name":"vibe-together","packageManager":"pnpm@9"}' },
        { name: 'pwsh', args: { command: 'pnpm install' }, result: 'Done in 21s' },
        { name: 'pwsh', args: { command: 'pnpm -w build' }, result: 'build ok' },
      ],
    ),
  ];
  S.push({ id, name: '01_setup', recs, expect: { gated_out: false, claims_min: 2 } });
}

// ---- s02：支付回调幂等（弱验证）+ 异步队列决策 ----
{
  const id = 'b2'; seq = 3; turn = 0;
  const recs = [header(id),
    rec('system/message', { message: { role: 'system', content: [{ type: 'text', text: 'X'.repeat(8000) }] } }),
    ...turnOf(
      '支付回调重试逻辑帮我确认一下有没有幂等',
      [{ type: 'text', text:
        '看过 handleRetry，用 orderId 去重。只跑了单实例测试，多实例没验证。\n' +
        '[claim] fact | payment/webhook.ts:handleRetry | 幂等性 | 已实现幂等，按 orderId 去重 | 单进程/单实例 | \n' +
        '[claim] decision | 支付回调 | 重试策略 | 同步处理在 2 万 QPS 下超时，改为异步队列 | 高并发场景 | verified' }],
      [
        { name: 'read', args: { file_path: `${REPO}\\src\\routes\\payment.ts` }, result: 'const processedOrders = new Map()' },
        { name: 'pwsh', args: { command: 'pnpm test src/routes/payment.spec.ts' }, result: '1 passed (single instance setup)' },
      ],
    ),
  ];
  S.push({ id, name: '02_webhook_idempotency', recs, expect: { gated_out: false, claims_min: 2 } });
}

// ---- s03：排查三小时、零 commit（D13 的关键用例）----
{
  const id = 'c3'; seq = 3; turn = 0;
  const recs = [header(id),
    rec('system/message', { message: { role: 'system', content: [{ type: 'text', text: 'X'.repeat(8000) }] } }),
    ...turnOf(
      '线上配置改了但没生效，帮我排查',
      [{ type: 'text', text:
        '查了三小时，最后发现是 nginx 没 reload，配置改了但进程还在跑老配置。一行代码都没改。\n' +
        '[claim] decision | 部署 | nginx 配置生效 | 改完配置必须 reload 或 restart，否则继续走老配置 | 全环境 | verified' }],
      [
        { name: 'pwsh', args: { command: 'nginx -t' }, result: 'syntax is ok' },
        { name: 'read', args: { file_path: `${REPO}\\deploy\\nginx.conf` }, result: 'location /api { ... }' },
        { name: 'pwsh', args: { command: 'curl -s http://localhost/api/health' }, result: '{}' },
      ],
    ),
  ];
  S.push({ id, name: '03_nginx_no_commit', recs, expect: { gated_out: false, claims_min: 1 } });
}

// ---- s04：纯闲聊 -> 门禁应拦下 ----
{
  const id = 'd4'; seq = 3; turn = 0;
  const recs = [header(id),
    ...turnOf('three.js 是什么？', [{ type: 'text', text: 'Three.js 是一个 WebGL 封装库，用于在浏览器里做 3D。' }], []),
  ];
  S.push({ id, name: '04_vague_chat', recs, expect: { gated_out: true } });
}

// ---- s05：与 s01 同 subject+predicate 但不同值 -> 应触发 update + revision ----
{
  const id = 'e5'; seq = 3; turn = 0;
  const recs = [header(id),
    rec('system/message', { message: { role: 'system', content: [{ type: 'text', text: 'X'.repeat(8000) }] } }),
    ...turnOf(
      'monorepo 里只想构建 api 子包',
      [{ type: 'text', text:
        'workspace 有了 filter 参数，构建 api 只需要 --filter。\n' +
        '[claim] fact | 构建 | 命令 | pnpm -w build --filter=api | monorepo 子包构建 | verified\n' +
        '[claim] open | order 模块 | 是否拆分 | 团队有两种主张：拆成服务 vs 保持单体内模块，暂未决 | 未决' }],
      [{ name: 'pwsh', args: { command: 'pnpm -w build --filter=api' }, result: 'ok' }],
    ),
  ];
  S.push({ id, name: '05_filter_and_open', recs, expect: { gated_out: false, claims_min: 2 } });
}

fs.mkdirSync(OUT, { recursive: true });
const manifest = [];

for (const s of S) {
  // 按帧写：每 3 条记录压一个 zstd 帧，模拟真实追加写
  const frames = [];
  for (let i = 0; i < s.recs.length; i += 3) {
    const chunk = s.recs.slice(i, i + 3).map(r => JSON.stringify(r)).join('\n') + '\n';
    frames.push(zlib.zstdCompressSync(Buffer.from(chunk, 'utf8')));
  }
  const file = path.join(OUT, `${s.name}.jsonl.zstd`);
  fs.writeFileSync(file, Buffer.concat(frames));
  manifest.push({ file: path.basename(file), name: s.name, cwd: REPO, repo: REPO, ...s.expect });
  console.log(`${s.name}: ${s.recs.length} records, ${frames.length} frames, ${(fs.statSync(file).size / 1024).toFixed(1)} KB`);
}

fs.writeFileSync(path.join(OUT, 'manifest.json'), JSON.stringify({
  repo: REPO, repo_url: REPO_URL, sessions: manifest,
}, null, 2));
console.log(`\nmanifest -> ${path.join(OUT, 'manifest.json')}`);
