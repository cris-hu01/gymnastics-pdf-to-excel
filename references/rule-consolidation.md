# Rule Consolidation（规则回补，维护流程）

Review loop 结束后执行（无论 approve 与否）。目的：同类问题反复出现时，把局部 patch 提炼回主规则，防止 references/* 膨胀成特例清单。普通单次抽取不需要主动发起回补——本流程只在累积阈值触发或用户要求维护时进行。

关闭方式：用户显式说"跳过 consolidation"或 `--no-consolidate`。

## 1. 持久化 issue

把各轮 `round-N-issues.json` 的所有 issue 展开，每条以 `status: "active"` 追加到 `<SKILL_ROOT>/logs/learned-issues.jsonl`（一行一条，字段与 reviewer 输出一致，含 `tag = "{category}__{column}"`）。

**即使本次最终 approve，未 approve 之前各轮的 issue 仍要记**——回补不是修"当前"，是修"将来再遇到"。

## 2. 扫描候选

```bash
<PY> <SKILL_ROOT>/scripts/consolidate_rules.py
```

- exit 0 + 空 `[]` → 无候选，结束
- exit 2 + 非空 → 至少一组 `(tag, count≥3, issues)`，进入起草

## 3. 起草（硬约束）

起草前**必须** Read：① `extraction-rules.md` 相关全节；② 所有引用该 column 的 `examples/*.md`；③ `schema.md` 对应字段。带全局视角找 3+ 条 issue 的共性——争取**一处 pattern 级改动**解决所有，而不是继续打补丁。草稿先落 `$TMPDIR/consolidation-draft-{timestamp}/`，**不直接改盘**。

## 4. 回归验证（分级 gate）

| 改动范围 | 回归要求 | 命令 |
|---|---|---|
| 单 family parser | 该 family 全部 case pass（≥1 个） | `run_regression.py --families <family>` |
| `parsers/common.py`/`registry.py`/`skeleton/`/`configs/` | 全量 pass | 不传 `--families` |
| `references/*.md` 规则回补 | 全量 pass | 不传 `--families` |
| 仅入口文档重组（不动规则语义） | 静态检查 + 可用的 validate 冒烟 | 不得宣称跑了 PDF 回归 |

先对 regression-set 相关 case 用草稿规则实际产出 xlsx 到 `$TMPDIR/regression-run-{timestamp}/`，再跑 `run_regression.py --actual-dir <该目录>`。

- 某 family 回归 case 数 = 0 → 报告标 `regression_thin: <family>` 并继续 approve 流程（不能拿"没 case"当通过），建议用户把本次 approve 的 PDF 加进 regression-set
- 任一 fail → **改动整批丢弃**；相关 issue 更新 `status="rejected"`、`rejected_reason="regression_fail"`，归档 `logs/rejected/{timestamp}-{tag}.json`

## 5. 用户 Approve

🔴 **CHECKPOINT · 🛑 STOP** —— 改动落盘前必须用户显式 approve。

AskUserQuestion 展示：diff（文件+before/after）、受影响 issue 原文（evidence）、回归摘要。三选：
1. **Approve** → 落盘 `references/*`；issue 标 `consumed` 并归档 `logs/consumed/`；追加 CHANGELOG
2. **Reject** → 丢弃；issue 标 `rejected`（`user_reject`），归档 `logs/rejected/`
3. **稍后再说** → 丢弃；issue 保持 `active`，下次 review loop 结束再评估

## 6. 日志纪律

- `learned-issues.jsonl` 只改 status 不删；超 10000 行建议挪 `learned-issues-archive-{YYYY}.jsonl`
- **不触动 examples 的"期望 JSON"部分**（那是 ground truth）
- 必须过相关回归 + 用户显式 approve 才落盘，无例外
