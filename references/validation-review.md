# 校验与 Review（详细操作手册）

SKILL.md §7-8 的展开。每个产出 xlsx 都要走这里的流程。

## 1. validate_all（L1-L5 orchestrator）

```bash
<PY> <SKILL_ROOT>/scripts/validate_all.py \
  --input <XLSX_PATH> \
  [--pdf <PDF_PATH>] \
  [--truth <GT_XLSX> --sheet <GT_SHEET>] \
  [--type single|all_around|team] \
  [--json <REPORT_JSON>] \
  [--strict]
```

| 层 | 脚本 | 含义 | 出错行为 |
|---|---|---|---|
| L1 | `validate_internal.py` | **严格相等**算术自洽（`round(x,3)==round(y,3)` 无容差）：单项 `D+E+P+B=得分`；AA/团体每人每器械六元组 + `Σ器械=总分`、`总E=总分-总D-加点`；名次单调（FIG 跳号）；NOC 映射；跳马 2 行 NOC 一致；(运动员,项目) 同场次唯一 | 🔴 阻塞 |
| L2 | `validate_pdf_sample.py` | **全量** PDF 交叉验证 + 列位对齐（skeleton 重解比对）+ 反向覆盖（PDF 有但 xlsx 没抓的浮点报 🟡，抓漏字段） | 🔴 对齐失败/找不到行阻塞；🟡 覆盖缺失警告 |
| L3 | `validate_team_formula.py`（仅 team） | 团体公式 `eq3(队伍汇总, Σ成员)` | 🔴 阻塞 |
| L4 | `validate_groundtruth.py`（仅有 GT） | 精确 diff | 🔴 阻塞 |
| L5 | `validate_parser_diff.py` | pdfplumber vs pymupdf 双 parser 比对，抓粘连字符/cid 静默错读 | 🟡 默认不阻塞 |

**判定**：exit 0 通过；exit 1 有 🔴 阻塞；exit 2 仅 🟡 警告。

**关键规则**：
- `--truth` **必须**和 `--sheet` 一起传，否则 L4 **静默跳过**——报告里必须写明 L4 是 passed 还是 skipped，不得把 skipped 当 passed
- 无 `--pdf` 时 L2/L5 跳过（网页/Excel 来源场景），报告写明，靠 L1/L3/L4 兜底
- L1 是精确相等；老 xlsx 若靠 0.02 容差才过，暴露的是 parser 错误——**修 parser 而非放宽 validator**
- L2 默认 `--sample 1.0` 全量（500 行约 15-30 秒）；超大 PDF 可手动降 `--sample 0.3` 兜底
- `--strict`：让 🟡 也阻塞（正式发布用）
- L4 仅历史赛事有 GT；新 PDF 无 GT 时 L1/L2/L3/L5 必须独立兜底
- 旧 `validate.py`/`compare.py` 仅向后兼容，一律用 `validate_all.py`

## 2. Baseline 冻结（棘轮的底线）

第一次跑完 `validate_all.py --json`（exit 0/1/2 都行）**立即冻结**：

```bash
<PY> <SKILL_ROOT>/scripts/issue_ratchet.py \
  --freeze-baseline <EVENT_DIR>/.baseline.json --new <REPORT_JSON>
```

- 该 PDF 处理期间 `.baseline.json` **immutable**；下次重新处理同 PDF 时才重新冻结
- **接手已有 xlsx**（跳过抽取直接进 review）时，跑完 validate 后**必须重新冻结**，即使 `.baseline.json` 已存在——基线锚定"接手时状态"，用过期基线会误判 keep/revert

## 3. Review Loop（默认开启，≤3 轮）

关闭方式：用户显式说"跳过 review"/"不要 review loop"或 `--no-review`。

每轮流程：
1. **Spawn fresh reviewer**（Agent 工具，`general-purpose`，每轮新实例不复用——独立上下文避免立场偏见）。prompt = `scripts/review_prompt.md` 正文 + 输入变量（PREDICTED_XLSX/SHEET_NAME/PDF_PATH/GT_XLSX/GT_SHEET/ROUND/PREVIOUS_ISSUES/FIX_LOG/OUT_PATH）；reviewer 只读 `validate_all.py --json` 的 L1-L5 全量结构化结果（不抽前 3 名，已废弃），把结构化 `issues.json` 写到 OUT_PATH，**不改任何文件**
2. `approve=true` → 结束，报告轮次
3. 有 issue → 主 agent **逐条复核 evidence**（reviewer 可能幻觉：说"PDF 第 8 页有 X"就去 `extract_text(p.pages[7])` 验证）；evidence 不实的 issue 拒绝，fix_log 记 `rejected: evidence 与 PDF 不符`
4. 按 §4 分流修复 → 重组 xlsx → 重跑 validate → 跑棘轮（§5）
5. 写 `round-N-fix-log.md`（Round 2+ 的 reviewer 会读它核验"声称修的是否真修了"）
6. review log 目录（`$TMPDIR/gymnastics-review-{timestamp}/`）保留供事后审查

**3 轮未 approve** → 🔴 **CHECKPOINT · 🛑 STOP**，AskUserQuestion 三选：
1. 接受当前输出 → 报告头部标 `low_confidence: N issues unresolved`，附 issue 列表
2. 再给 1 轮
3. 放弃 → 不写最终 xlsx，给出完整 review log 路径

## 4. 修复分流（local vs global）

| 判断 | 路径 | 改哪里 | 回归 |
|---|---|---|---|
| 其他家 PDF 也会犯（共性 ≥3 次） | global | `<SKILL_ROOT>/parsers` 或 `references/*.md` | ✅ 相关回归全过 |
| 只在当前 PDF 出现（格式变种/个别异常值） | **local（默认）** | 直接 Edit `<EVENT_DIR>/*.json` 对应字段，重跑 assemble | ❌ 不过回归，不污染共用代码 |
| 规则表述不清但代码无 bug | consolidation | 走 `rule-consolidation.md` | ✅ |

自问"这个 fix 对其他家 PDF 也适用吗？"——不确定就走 local，同时记 `logs/parser-gap.jsonl` 留证据，累积 ≥3 次同类再转 global。

**local fix 纪律**：
- 只改数据字段（D/E/P/B/得分/排名/姓名），不改 schema 列名
- 每处修改在 fix_log 标 `scope: local, reason: <为什么这 PDF 独有>`
- 必须走棘轮（§5）；只对比 baseline，不对比上一轮（防慢性漂移）
- approve 后 JSON 允许保留，便于追溯

## 5. Issue-tag 棘轮 + git sandbox

只看 tag 集合不看分数（tag 是可定位的 🔴/🟡 事实）。判定：引入任何新 🔴 → revert；严格模式下引入新 🟡 → revert；总 tag 数未减 → revert；否则 keep。

```bash
RS=<SKILL_ROOT>/scripts/ratchet_fixup.sh

# ① 首次进 review loop 时建 sandbox（之后各轮复用）
"$RS" --phase prepare --event-dir "$EVENT_DIR" --pdf "$PDF"
# ② Edit JSON 修数据 → ③ 重跑 assemble_excel.py → ④ 重跑 validate_all.py --json /tmp/report-after-fix.json
# ⑤ 棘轮决策（对比 §2 冻结的 baseline）
<PY> <SKILL_ROOT>/scripts/issue_ratchet.py \
  --baseline "$EVENT_DIR/.baseline.json" --new /tmp/report-after-fix.json
# ⑥ exit 0 → keep：  "$RS" --phase commit --event-dir "$EVENT_DIR" --pdf "$PDF" --round "$N"
#    exit 非0 → revert："$RS" --phase revert ...
#    revert 只恢复 JSON —— 必须重跑 assemble 让 xlsx 与回滚后的 JSON 一致
# ⑦ 归档前一次性 cleanup（导出 git log 到 logs/pdf-fix-history/ 并清 sandbox）
#    "$RS" --phase cleanup --event-dir "$EVENT_DIR" --pdf "$PDF"
```

不变量：
- sandbox 是 `/tmp/pdf-fix-{hash[:8]}/` 下独立 ephemeral git repo，**不碰 skill 本仓库**
- baseline tag 永不动；每次 revert 都 `git checkout baseline`
- `kept-r1, kept-r2, ...` 记录每个成功回合；3 轮未过时从 `git tag | grep kept` 挑 tag 集合最小的**历史最佳**
- cleanup 前 sandbox 保留全部轮次历史，便于用户随时审查

**`--lenient` 时机**：仅"引入少量新 🟡 但消除 ≥2 条 🔴"场景（如修 L2 失配引入 L5 警告）；对新 🔴 无效。

## 6. GT 瑕疵决策树

症状：L4 反复报某行与 GT 不符，但任何改动都让 L1 新增 🔴，棘轮连续 revert（典型：GT 改了单器械分忘了更新总分）。第 2 轮 revert 后执行：

1. 核算 GT 目标行 `Σ(各器械得分) vs 总分` 是否自洽
2. 查 PDF 原文该行是否印刷错

| 核查结果 | 处理 |
|---|---|
| GT 自洽 + PDF 自洽 → 输出真有错 | 正常 local fix + 棘轮，换字段改 |
| **GT 不自洽**（瑕疵确认） | 🔴 **STOP** AskUserQuestion 三选：**(A) 推荐**——保 L1、接受 L4 失配，xlsx 标 `gt_blemish:<row>` 可入库 / (B) 硬改匹配 GT 接受 L1 红，标 `low_confidence: gt_blemish_override`，**不许**入正式库 / (C) 跳过该 issue |
| PDF 印刷错 + GT 对 | 按 GT 改 JSON，正常走棘轮 |

默认推荐 (A)：L1 自洽是 Excel 可独立使用的底线；GT 只是历史一致性参考，GT 错不迁就。
