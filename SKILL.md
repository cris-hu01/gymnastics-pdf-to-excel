---
name: gymnastics-pdf-to-excel
description: 把体操比赛成绩来源（PDF、网页成绩、扫描件/图片、已有 Excel/CSV/JSON、混合来源）转成标准成绩 Excel 时使用；也用于对已产出的体操成绩 xlsx 跑校验与 review、回补抽取规则。覆盖 FIG 英文单项/全能/团体、中国全锦赛中文表、日本全日锦/NHK 杯、美国冬季杯/混合团体、FISU 大运会、英锦赛等格式家族。触发词：/pdf-extract、/rule-consolidate、/skip-review、/skip-consolidate、体操 PDF 转 Excel、提取体操成绩、gymnastics pdf extract、转换成绩表、回补规则、跳过 review、跳过 consolidation。
---

# 体操成绩源 → 标准 Excel

## 1. 输出契约

三种输出类型（精确列定义见 [references/schema.md](references/schema.md)）：

- **单项**：14 列，每人一项一行；跳马单项每人 2 行（两跳）
- **全能**：男 47 列 / 女 35 列宽表，每人 1 行，基础 11 列（含 `加点`）+ 各器械 6 字段
- **团体**：列结构同全能；队伍汇总行 + 个人行，个人行只写计入团队分的项目

输出硬约束：

- 每个赛事一个目录：`<WORKSPACE_ROOT>/skill输出/{赛事名}/`（下文记 `<EVENT_DIR>`）
- 单项按器械拆文件（男 6 / 女 4：`自由体操-男子.xlsx`、`跳马-女子.xlsx`…）；全能/团体按性别拆（`全能-男子.xlsx`、`团体-混合.xlsx`）
- **资格赛与决赛分开成文件**（2026-07-23 用户规则）：决赛用基础名，资格赛加 `-资格赛` 后缀（`单杠-男子.xlsx` + `单杠-男子-资格赛.xlsx`）
- **绝不**跨赛事合并到同一 xlsx，**绝不**把多器械塞进一个单项 xlsx
- 输出先落 `skill输出/`，用户抽检 OK 后才谈合入正式库；过程文件（JSON/缓存/OCR/review log）默认保留

## 2. 路径约定

| 占位符 | 含义 |
|---|---|
| `<SKILL_ROOT>` | 本 skill 目录（本机 `~/.claude/skills/gymnastics-pdf-to-excel`） |
| `<WORKSPACE_ROOT>` | ① 用户指定 → ② 本机既有 `/Users/hu/Desktop/垂直体操ocr/`（存在即用）→ ③ `./gymnastics-ocr-workspace/` |
| `<PY>` | `<SKILL_ROOT>/.venv/bin/python`（存在优先）；否则 `python3` |
| 临时文件 | `$TMPDIR`，无则 `/tmp` |

工作区需含 `待处理PDF/ skill输出/ 对比验证/ 归档/已处理PDF/ _logs/`，缺目录先跑
`<PY> <SKILL_ROOT>/scripts/init_workspace.py --workspace <WORKSPACE_ROOT>`（幂等）。各目录用途、正式库位置见 [references/operations.md](references/operations.md)。

## 3. 入口判断

- 来源、赛事范围（赛事名/性别/组别/赛别）、输出类型能从文件名、页面、表头或上下文推断时**直接执行**；只有关键字段缺失且推断不了才问，问最少的问题
- 用户只说"处理待处理PDF" → 读 `<WORKSPACE_ROOT>/待处理PDF/`；目录为空则提示投放位置，不报错
- **批处理多 PDF**：每份独立走全流程（各自识别赛事、各自建 `<EVENT_DIR>`、各自校验），单份失败记录原因继续下一份，最后一次性汇总成功/失败/parser 缺口/归档清单
- **接手已有 xlsx**（用户要求校验/review 现成文件）：跳过抽取，直接进 §7，且必须重新冻结 baseline

## 4. 核心业务规则（红线）

1. **不猜数**：来源没有的 D/E/P/B、跳马单次分、排名、生日一律留空并在报告标缺失；不要用总分反推小分。写进 Excel 的每个数字必须可追溯到源文件或脚本输出
2. **小数位保留原样**：PDF `13.800` 不得写成 `13.8`
3. **P 分一律负数**；**B 分**只在来源显式给出（Bonus/Stick Bonus/括号加分）时填
4. **跳马口径**：单项排名 = 两跳平均、每人 2 行；全能/团体用**实际计入** AA/team 的跳马成绩，不默认两跳平均
5. **运动员中文名**：英文/拉丁来源按音译固化流程回填——先查 `assets/athlete_names.json`，未命中生成音译并**追加进映射表**，报告列出新增条目；join/去重一律以英文名为键（详见 extraction-rules §9a）
6. **器械排名单一语义**：资格赛 Apparatus Results 排名只能在列语义定义为"资格赛单项排名"时回填，不与"全能内排名"混用；口径必须在报告声明
7. **团体计入成绩**：个人行只写被纳入团队项目分的成绩；计入人数 N 必须由赛制、团队分组合或官方标记**验证**，不凭"常见取最高 3 个"猜；无法唯一确认 → 停下问用户
8. **资格状态**：`Q/R1-R4/NR/DNF/DNS` 从名次/总分字段剥离，不强转整数；状态写报告或备注
9. **赛事名中文化**：GT 给出的写法优先 > extraction-rules §12 映射表 > `{年份}年{中文赛事名}{站点}` 模式；**年份数字与"年"之间不得有空格**
10. **国家中文化**：NOC 码查 `assets/noc_mapping.json`；未映射保留 3 字母原码并在报告列出

字段与公式细节：[schema.md](references/schema.md) · [extraction-rules.md](references/extraction-rules.md) · [format-notes.md](references/format-notes.md)

## 5. 按来源路由

细节见 [references/source-routing.md](references/source-routing.md)。所有来源终点一致：标准 JSON → assemble → validate → review。

| 来源 | 路径 |
|---|---|
| PDF（有文本层） | §6 主流程 |
| 网页/浏览器页面 | 经 **web-access skill** 抓取（本 skill 不自行联网）→ 结构化数据存 `<EVENT_DIR>/_web/` → 映射 schema |
| 图片/扫描件（`extract_text()` 为空） | **mineru** 解析 → `<EVENT_DIR>/_mineru/` → 结构化，整批标 `low_confidence: ocr_source` |
| 已有 Excel/CSV/JSON | pandas 读源表 → 列映射表写进报告 → 标准 JSON（不跑 PDF parser） |
| 混合来源 | 先建来源清单与字段优先级（完整且可核验者优先），冲突必报 |

## 6. PDF 主流程

细节与命令见 [references/pdf-workflow.md](references/pdf-workflow.md)。顺序执行：

1. 读 `schema.md`、`extraction-rules.md`、`format-notes.md`
2. 识别格式家族、输出类型、性别、赛别、赛事名（中文化）
3. pdfplumber 扫全部页，只把成绩数据页送入抽取；空文本页转 OCR 分支（§5）
4. **Parser-first（不许跳过）**：`parsers.registry.detect_and_parse`，全部数据页号一次性传 list；非空 → 第 6 步
5. Parser 未命中/异常才走 fallback（example 打分）；无 example 命中 ≥50% → 🛑 停下问用户，绝不自行发明字段映射
6. 音译回填 → 按赛事×类型×性别×器械拆 JSON 到 `<EVENT_DIR>` → 组装：

```bash
<PY> <SKILL_ROOT>/scripts/assemble_excel.py \
  --input <EVENT_DIR>/<子集>.json --type <single|all_around|team> \
  --gender <男子|女子|混合> --output <EVENT_DIR>/<命名>.xlsx --no-split
```

7. 每个 xlsx 跑 L1-L5 校验并**立即冻结 baseline**（§7）
8. Review loop（§7），默认开启
9. 交付报告 + 归档（§9）

## 7. 校验与 Review Gate

细节见 [references/validation-review.md](references/validation-review.md)。

```bash
<PY> <SKILL_ROOT>/scripts/validate_all.py --input <XLSX> \
  [--pdf <PDF>] [--truth <GT_XLSX> --sheet <GT_SHEET>] \
  [--type single|all_around|team] [--json <REPORT_JSON>] [--strict]
```

- L1 内部算术（严格相等）｜L2 PDF 全量交叉+反向覆盖｜L3 团体公式｜L4 GT 精确 diff｜L5 双 parser 诊断
- exit 0 通过 / 1 有 🔴 阻塞 / 2 仅 🟡 警告
- **`--truth` 必须配 `--sheet`**，否则 L4 静默跳过；报告必须区分 L4 passed 与 skipped
- 无 `--pdf`（网页/Excel/OCR 来源）时 L2/L5 跳过，报告写明，L1/L3/L4 兜底
- 首次校验后冻结 `<EVENT_DIR>/.baseline.json`（issue_ratchet.py --freeze-baseline），该 PDF 处理期间 immutable
- **Review loop**：默认开启，fresh reviewer（每轮新 Agent 实例）≤3 轮；reviewer 只读 validate JSON 不改文件；主 agent 必须复核 evidence 才动手；3 轮未过 → 🛑 问用户

## 8. 修复分流与硬停止

| 范围 | 改哪里 | 门槛 |
|---|---|---|
| 仅当前 PDF 异常（**默认**） | `<EVENT_DIR>/*.json` 数据字段 → 重组 | issue-tag 棘轮：对比冻结 baseline，新增 🔴 或总 tag 不减 → 自动 revert |
| 其他 PDF 也会犯（≥3 次共性） | `<SKILL_ROOT>/parsers` 或 `references/` | 相关回归全过 + 用户 approve |
| 规则表述不清 | [references/rule-consolidation.md](references/rule-consolidation.md) 维护流程 | 累积阈值 + 回归 + approve |

🛑 **硬停止**（命中即停，报告证据、保留过程文件、让用户选）：

- 格式全新且无 example 命中 ≥50%
- 校验红灯无法定位，继续就要猜数
- 团体计入人数 N 或排名口径无法唯一确认
- GT 自身不自洽（决策树见 validation-review §6，默认保 L1 标 `gt_blemish`）
- 3 轮 review 未 approve

## 9. 交付与归档

交付报告必含：输出 xlsx 路径与数量；每文件 L1-L5 结果（哪些跑了/跳过/红黄摘要）；数据来源摘要（PDF 页码/URL/OCR 目录/源 sheet）；缺失字段及处理；新增音译映射条目；过程文件位置。

- **归档默认开启**：源 PDF 从 `待处理PDF/` 移入 `归档/已处理PDF/{时间戳}-{赛事名}`；关闭说"不归档"或 `--no-archive`；未产出 xlsx、review 放弃、源不在 `待处理PDF/` 下时自动跳过（详见 operations.md §3）
- Review / consolidation 开关同理：`--no-review`、`--no-consolidate`
- 普通抽取任务**不得**写 `<SKILL_ROOT>/references`、`parsers/`、examples——那是维护流程（rule-consolidation）的事

## 10. 反模式黑名单

| 不要做 | 替代 |
|---|---|
| 视觉模型直接抄数字进最终 JSON | 视觉只做布局探针；数字必须来自 pdfplumber/parser/OCR 结构化输出 |
| L4 没跑就宣称"校验失败/通过" | 明确 L4 skipped，用 L1/L2/L3/L5 兜底 |
| validate 红灯就放宽 validator 容差 | 修 parser / 修数据，不修阈值 |
| 把 L5 🟡 当确定错误直接改数 | 先复核源页，确认错读才改 |
| 为匹配有瑕疵 GT 破坏 L1 自洽 | 先核算 GT；GT 错保 L1 标 `gt_blemish` |
| parser 返回非空就宣称成功 | 核对页覆盖、记录数、关键字段缺失率 + validate 结果 |
| 工具失败就静默换方案 | 先重试；要切换先征得用户同意（如 mineru → 视觉直读） |
| 默认删过程文件/移动用户源文件 | 保留；归档只动 `待处理PDF/` 内的已处理源 |
| 每页单独调一次 detect_and_parse | 数据页号一次性传 list，parser 内部聚合 |

## 11. 关键文件索引

| 文件 | 用途 |
|---|---|
| [references/pdf-workflow.md](references/pdf-workflow.md) | PDF 识别/扫页/parser-first/fallback/拆分组装 |
| [references/validation-review.md](references/validation-review.md) | L1-L5 详解、baseline、review loop、棘轮、GT 瑕疵 |
| [references/source-routing.md](references/source-routing.md) | 网页/OCR/Excel/混合来源路由 |
| [references/rule-consolidation.md](references/rule-consolidation.md) | 规则回补（维护流程） |
| [references/operations.md](references/operations.md) | 工作区/归档/清理/回归资产现状 |
| [references/schema.md](references/schema.md) + [extraction-rules.md](references/extraction-rules.md) + [format-notes.md](references/format-notes.md) | 列定义 / 字段规则 / 格式家族线索 |
| `references/examples/*.md` | fallback 用格式样例（期望 JSON 是 ground truth，不许改） |
| `scripts/assemble_excel.py` / `validate_all.py` / `issue_ratchet.py` / `ratchet_fixup.sh` | 组装 / 五层校验 / 棘轮 / git sandbox |
| `scripts/review_prompt.md` | 独立 reviewer prompt |
| `assets/noc_mapping.json` / `assets/athlete_names.json` | 国家码映射 / 运动员音译固化映射 |
| `logs/parser-gap.jsonl` / `learned-issues.jsonl` / `regression-set/` | 缺口与 issue 累积 / 回归 case |
