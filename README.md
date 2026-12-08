# memory-hub

团队共享记忆平台。session → 蒸馏成 claim → 检索/注入/导出，让 10 人团队的 Agent 共用一份可信的项目认知。

设计依据：`../docs/共享记忆平台-需求与决策记录.md`（D1–D17）、`../docs/共享记忆平台-实施方案.md`、`../docs/研究-DSH会话格式.md`。
M0 实测结论：`docs/M0-验证报告.md`（**链路通过，质量未达标**：单会话 76 条 vs 注入预算 20）。

> **当前阶段：M0**。目标是验证「蒸馏出来的 claim 有没有人要看」，不是功能完整。
> 抽取器默认走 `stub`（认会话里的 `[claim]` 标记），只用于打通链路与回归测试，**不代表真实蒸馏质量**。

![看板](docs/board-claim.png)

三层结构：**① 选项目 → ② 选 claim / task → ③ 网格看板**。

- 网格颜色编码内容类型：<span>事实=蓝、决策=紫、分歧=黄</span>；task 按状态着色（待办红 / 在做蓝 / 待验黄 / 完成绿）
- 卡片内标注：影响面（高=红）、验证强度、绑定方式（commit / 主干默认）、状态、贡献者

![Task 视图](docs/board-task.png)

### 会话控制台 `/console`

![控制台](docs/console.png)

默认**不激活**：先给会话设置一个 git 路径（服务端读它的 `origin` 作为项目身份），才允许总结与上传。

- **总结** → 蒸馏成 `preview`，**只读不写**，不动已有 claim
- **上传** → 才真正归并并写入该项目；若设置路径与会话实际所在仓库不一致，直接拒绝
- 未设置路径时，两个按钮都点不动，服务端也会 409

---

## 快速开始

```bash
# 1. 依赖
python -m pip install -e ".[dev]"

# 2. 起服务（M0 用 SQLite；正式库 Postgres 在 M1 切）
MEMORY_LLM_PROVIDER=stub python -m uvicorn app.main:app --port 8000

# 3. 生成模拟会话（DSH 原生格式：多帧 zstd + JSONL）
node tools/gen_fixtures.mjs

# 4. 导入（客户端负责解压/裁剪，服务端只收 JSON）
node tools/ingest.mjs --dir tests/fixtures/sessions --author alice

# 5. 看结果
#   浏览器 http://127.0.0.1:8000/
#   curl http://127.0.0.1:8000/api/claims
#   curl "http://127.0.0.1:8000/api/context?files=src/routes/payment.ts"
```

## 接入真实会话

```bash
node tools/ingest.mjs --file "%USERPROFILE%\.dsh\sessions\<workspace>\<session>\session.v4.jsonl.zstd" --author alice
```

## 合入主干才能入库（D21）

有代码改动的会话，HEAD commit 必须已在主干历史里才允许入库；未合并分支上的结论只在该分支成立，**HTTP 409 拒收**（不落 draft、不落库）。

```bash
node tools/ingest.mjs --file <session> --author alice            # 自动判定
node tools/ingest.mjs --file <session> --author alice --base origin/main   # 显式指定主干
```

零改动的排查类会话不受此限（不涉及未合并分支），但会显式标成 **`main_default`**——零改动、默认归主干、没有 commit 背书。被某个已合并的 commit 再次确认后自动升级为 `commit`。

## MCP server（agent 读侧）

```bash
python -m app.mcp_server          # stdio，newline-delimited JSON-RPC
```

客户端配置（Claude Code / Cursor 等，指向这条命令即可）：

```json
{
  "mcpServers": {
    "project-memory": {
      "command": "python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "D:\\path\\to\\memory-hub",
      "env": { "MEMORY_DB": "var/memory.db" }
    }
  }
}
```

工具：

| tool | 用途 |
|---|---|
| `memory_load_context` | 开工加载：pinned 红线 + 高相关正文 + 其余目录 |
| `memory_search` | 关键词检索 |
| `memory_get` | 按 id 展开全文（含 scope / 验证强度 / 影响面） |
| `memory_report` | 上报一条：**必须带 repo**，无归属直接拒绝；`as_issue=true` 同时建待修缺陷 |
| `memory_task_list` | 进度视图 |
| `memory_handoff` | 交接包 |

## 其余接口

| 接口 | 用途 |
|---|---|
| `GET /api/context?files=&repo=` | 注入预算预览（与 MCP 同一套逻辑） |
| `GET /api/export?repo=` | 导出 agent 中立 `AGENTS.md` 片段（D4） |
| `POST /api/hooks/commit` | 提交触发：记录 commit 绑定 + 触发 code_ref 重校验 |
| `POST /api/projects/verify` | 回源码校验，不存在的 code_ref 标 stale（D3） |
| `POST /api/admin/scan` | 生命周期巡检：归档僵尸 stale、关闭超时 disputes（D14） |
| `GET /api/metrics` | 撤回率 / 门禁拦截率 / 空输出率 / 表述极性 / 覆盖率 |
| `GET /api/issues` · `POST /api/issues/{id}/resolve` | 未修复缺陷列表 / 关闭 |
| `GET /console` | 会话控制台：设置 git 路径 + 两个实体按钮 |

## 里程碑完成情况

| 阶段 | 内容 | 状态 |
|---|---|---|
| M0 | 蒸馏链路 + 质量验证 | ✅ 链路通，质量见报告 |
| M0.5 | 归并（入库对条 + 库内收敛） | ✅ 76 → 46 |
| M0.6 | 爆炸半径参数化过滤 | ✅ |
| — | 项目身份改远端仓（D18） | ✅ |
| — | 隐私红线：无归属会话不收集（D19） | ✅ |
| — | 会话控制台：总结 / 上传 + git 路径 | ✅ |
| M1 | MCP 检索与注入 + 导出包 | ✅ |
| M2 | 客户端自动触发（watcher / 软关闭 / heartbeat） | ✅ 本地守护进程版（DSH 插件装不了） |
| M3 | CI 触发 + code_ref 校验 + stale | 🟡 接口与校验已做；CI 侧脚本未接 |
| M4 | 生命周期 + 度量 | 🟡 扫描与指标已做；task 推导未做 |

## 尚未完成

- **task 状态自动推导**：`task_derive` 未写
- **注入命中率**：需要读取侧埋点
- **上线前必须**：首次显式授权页、原文留存期、会话内隐私内容边界（D19 遗留）
- **DSH 插件形态**：本会话缺 `plugin_manager` / `cordis_inspect_*` 工具，装不了；watcher 是替代方案

## 切换到真实 DeepSeek

```bash
set MEMORY_LLM_PROVIDER=deepseek
set DEEPSEEK_API_KEY=sk-...
set DEEPSEEK_MODEL=deepseek-chat
set DEEPSEEK_BASE_URL=https://api.deepseek.com
```

`app/pipeline/extract.py` 里是 OpenAI 兼容的 `/chat/completions` 调用，prompt 用 D6 的反向提问法。

## 目录

```
app/pipeline/redact.py   脱敏（接收侧、落盘前）
app/pipeline/anchor.py   锚点提取（纯程序，零 LLM）
app/pipeline/gate.py     入库门禁（锚点规则，不用 LLM）
app/pipeline/extract.py  蒸馏（stub / deepseek）
app/pipeline/publish.py  合并、版本、verify_strength（确定性规则）
app/main.py              FastAPI：ingest / claims / context / withdraw
tools/gen_fixtures.mjs   生成模拟会话（DSH 原生格式）
tools/ingest.mjs         读文件 → 裁剪 → POST
tools/session_probe.mjs  会话格式探针（统计 + 锚点预览）
migrations/              SQLite（M0）/ Postgres（M1）
tests/fixtures/sessions/ 5 个模拟会话 + manifest
```

## 已实现 / 未实现

| 已实现（M0） | 未实现 |
|---|---|
| 多帧 zstd 解析、裁剪、锚点提取 | 向量检索（不做，D4） |
| 门禁（锚点规则） | 生命周期（archived / 超时） |
| stub 蒸馏 + DeepSeek 调用骨架 | 代码校验（code_ref 回仓库） |
| 合并 / revision / evidence | 归并去重（同义 subject 合并） |
| verify_strength 确定性计算 | MCP server、DSH 插件、CI 触发 |
| 注入预算预览 `/api/context` | 覆盖率对账、度量看板 |
| 撤回接口 | 并发冲突的版本号乐观锁 |

## 客户端自动触发（M2）

```bash
node tools/watcher.mjs --once                    # 扫一遍就退出（适合挂计划任务）
node tools/watcher.mjs --interval 300            # 每 5 分钟扫一次
node tools/watcher.mjs --once --dry-run          # 只看会做什么
node tools/watcher.mjs --root D:\some\sessions   # 指定扫描目录
```

触发逻辑：

| 环节 | 规则 |
|---|---|
| **主触发** | **空闲软关闭**——文件 N 分钟（默认 30）没变化且 ≥3 轮对话，才认为会话"结束"。不存在可靠的关闭事件，只能用时间替代 |
| 去重 | 记录每个文件的大小，没变就跳过，不会重复蒸馏 |
| 心跳 | 每轮给每个会话打一次心跳（只报"在哪个目录"，不报内容） |
| 项目/主干校验 | 复用 `ingest.mjs`：无 remote 跳过、未合入主干跳过，**都不解压正文** |

覆盖率对账：

```bash
curl "http://127.0.0.1:8772/api/heartbeats?missing=true"   # 有心跳但从没上报的
curl http://127.0.0.1:8772/api/metrics | jq .rates.覆盖率
```

## 灌演示数据（不调模型、不花钱）

```bash
python tools/seed_demo.py            # 灌 15 条演示 claim + 2 个缺陷 task
python tools/seed_demo.py --reset    # 先清掉旧的 demo 数据再灌
python tools/seed_demo.py --purge    # 只清
```

演示数据作者记为 `demo`，全部标 `main_default`（无 commit 证据），**锚点也是构造的**——只为了让看板有颜色层次，不代表真实验证过。

## 跑测试

```bash
python -m pytest -q          # 57 passed
```

| 文件 | 覆盖 |
|---|---|
| `tests/test_pipeline.py` | 脱敏、锚点、门禁、verify_strength、蒸馏分段与上限、归并（含跨项目隔离）、发布 / 预览 / 缺陷、注入预算、导出、code_ref 校验、生命周期、git 主干判定、MCP 协议 |
| `tests/test_api.py` | 真实路由：入参拒收（无项目 / 无事件 / 未合并）、入库、门禁拦截、预览不写库、context / export / metrics、缺陷创建与关闭、commit hook、控制台与三层看板 |

`tests/conftest.py` 把 provider 钉死为 `stub`，**测试期间不会访问真实模型**。
