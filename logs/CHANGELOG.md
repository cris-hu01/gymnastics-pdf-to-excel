# CHANGELOG

## 20260422-1131 — 总E分公式文档修正(doc_inconsistency_总E分)

- 修 `references/extraction-rules.md` §7 line 166-169:总E分公式从 `ΣE+ΣP` 改为 `总分−总D−加点`(等价 `ΣE+ΣP+ΣB`)
- 触发:用户审计 GT(对比验证/男子全能决赛/标准Excel.xlsx),发现 8/8 行实际公式含 ΣB,旧文档错漏 B 分项
- 同期修复 GT:桥本大辉双杠 B=0.1 + 得分 14.433(原 null + 14.333),修后 8/8 全自洽。备份 `标准Excel.xlsx.bak-20260422`
- 代码 `parsers/common.py:333-337` 早已按新公式实现,本次仅文档对齐;`schema.md` line 80 已是新公式
- 消费 issue:1 条(`doc_inconsistency__总E分`,user_direct trigger)
- 回归集:scope=references 但代码不变,actual_xlsx 输出不变,5/5 等价已通过

## 20260415-1854 — FIG 英文团体规则回补

- 新增 references/examples/fig-english-team.md
- 新增 references/extraction-rules.md §7 '团体 FIG 英文团体：每运动员 2 行'
- 新增 §9 '姓氏粒子' + '罗马数字后缀'
- 更新 references/format-notes.md §3
- 消费 issue: 16 条（6 跳马P + 8 自由体操P + 1 Roman numeral + 1 粒子 van）

## 20260729-1431 — schema.md B分 条款回补

- `references/schema.md` L75: 「B分在全能中全部留空(历史惯例)」→ 「来源单列 Bonus 时照录; 未单列时由 `得分−D分−E分−P分` 反推, 差值<0.01 留空」
- `references/extraction-rules.md` §1「B 分来源」: 新增全能/团体页场景
- 触发: 2022年全国体操冠军赛抽取, reviewer 报旧条款与 2026 参照/本次产出/parser 代码/GT 四处矛盾
- Gate: 6 个回归 case 的 expected.xlsx 验证 128/128 一致(GT 中有 17 个非空 B分, 证伪旧文案)
- 未跑端到端 PDF 回归(纯文档修订, 代码路径未变)
