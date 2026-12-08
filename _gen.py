import json, io
rows = {r['id']: r for r in json.load(open('var/rows.json', encoding='utf-8'))}
A = list(range(1,18)) + list(range(19,31)) + [33,34,35]
B = [18] + list(range(31,47)) + list(range(48,56))
C = [47] + list(range(56,77))
def title(i):
    r = rows[i]
    return f"**{i}. {r['subject']} / {r['predicate']}**  <sub>{r['kind']} · {r['verify_strength']}</sub>"
def block(ids):
    out = []
    for i in ids:
        r = rows[i]
        out.append(title(i) + "\n" + f"> {r['value']}\n>\n> scope: {r['scope']}")
    return "\n\n".join(out)
doc = f"""# 本次真实会话蒸馏出的 76 条 claim（逐条）

> 来源：`session-4cf3d5da`（本项目的需求讨论全程，269K 字符裁剪后 / 9 段）
> 模型：deepseek-chat，prompt v3（每段上限 6）
> 下面按「是否该进团队知识库」分了三档，是我的判断，不是模型的。

## 一眼看结论

| 档 | 条数 | 判断 |
|---|---|---|
| A 项目决策 | {len(A)} | 该进库，是真货 |
| B 工程事实 / 环境坑 | {len(B)} | 有价值，但属于"这个仓库怎么用" |
| C 过程 / 调试记录 | {len(C)} | 应被 blast_radius=低 过滤掉 |

**核心问题不是"抽错了"，是"抽多了且重复"**：比如触发机制一件事拆成了 10/13/19/20/24/28 六条，
门禁拆成 21/47/54 三条，启动命令 56/69/76 三条。

---

## A 档：项目决策（{len(A)} 条）

{block(A)}

---

## B 档：工程事实 / 环境坑（{len(B)} 条）

{block(B)}

---

## C 档：过程 / 调试记录（{len(C)} 条）

{block(C)}
"""
io.open('var/claims_76_full.md','w',encoding='utf-8').write(doc)
print('written', len(doc))
