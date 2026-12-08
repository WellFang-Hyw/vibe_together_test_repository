# memory-hub

团队共享记忆平台。session → 蒸馏成 claim → 检索/注入/导出，让 10 人团队的 Agent 共用一份可信的项目认知。

设计依据：`../docs/共享记忆平台-需求与决策记录.md`（D1–D17）、`../docs/共享记忆平台-实施方案.md`、`../docs/研究-DSH会话格式.md`。
M0 实测结论：`docs/M0-验证报告.md`（**链路通过，质量未达标**：单会话 76 条 vs 注入预算 20）。

> **当前阶段：M0**。目标是验证「蒸馏出来的 claim 有没有人要看」，不是功能完整。
> 抽取器默认走 `stub`（认会话里的 `[claim]` 标记），只用于打通链路与回归测试，**不代表真实蒸馏质量**。

![看板](docs/dashboard.png)

看板内容：KPI → 项目分类（按仓库路径归集）→ 提交人员 → 内容类型分布 → claim 明细（可按项目/类型/状态/影响面筛选）→ 最近接收记录。默认只显示 `active`。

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

## 跑测试

```bash
python -m pytest -q
```
