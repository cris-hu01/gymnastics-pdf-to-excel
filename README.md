# gymnastics-pdf-to-excel

把体操比赛成绩源（PDF / 网页 / 扫描件 / 已有 Excel）转成结构化标准成绩表的 **Claude Code Agent Skill**。

面向的痛点很具体：FIG 世界杯、世锦赛、日本全日锦、美国冬季杯、中国全锦赛……每家的成绩单排版都不一样，D/E/P/B 分的列位、跳马两跳的记法、团体计分口径全都不同。手工抄表既慢又容易错一位小数；而纯正则脚本每遇到一个新变体就得改代码。

这个 skill 的做法是：**固化 parser 优先，LLM 只在没有 parser 命中时兜底**，并且所有产出都要过五层校验才算数。

---

## 目录

- [它能做什么](#它能做什么)
- [安装](#安装)
- [快速开始](#快速开始)
- [输出格式](#输出格式)
- [支持的格式家族](#支持的格式家族)
- [工作原理](#工作原理)
- [核心业务规则（红线）](#核心业务规则红线)
- [目录结构](#目录结构)
- [已知限制](#已知限制)
- [扩展：加一个新格式家族](#扩展加一个新格式家族)

---

## 它能做什么

| 输入 | 处理路径 |
|---|---|
| PDF（有文本层） | pdfplumber 扫页 → parser 识别抽取 → 组装 xlsx |
| 网页成绩页 | 经外部 web-access skill 抓取 → 映射 schema（本 skill 不自行联网） |
| 扫描件 / 图片 PDF | mineru OCR 解析 → 结构化，整批标 `low_confidence: ocr_source` |
| 已有 Excel / CSV / JSON | pandas 读源表 → 列映射 → 标准 JSON |
| 已产出的成绩 xlsx | 跳过抽取，直接跑五层校验 + review |

所有来源终点一致：**标准 JSON → assemble → validate → review**。

---

## 安装

需要 [Claude Code](https://claude.ai/code)。把仓库 clone 进 skills 目录即可，**目录名必须保持 `gymnastics-pdf-to-excel`**（Claude Code 用目录名识别 skill）：

```bash
git clone https://github.com/cris-hu01/gymnastics-pdf-to-excel.git ~/.claude/skills/gymnastics-pdf-to-excel
```

安装 Python 依赖（推荐建在 skill 目录下的 `.venv`，脚本会优先使用它）：

```bash
cd ~/.claude/skills/gymnastics-pdf-to-excel && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

| 依赖 | 用途 | 缺失后果 |
|---|---|---|
| `pdfplumber` | PDF 文本/表格抽取 | 核心，不可缺 |
| `pandas` | 数据组装 | 核心，不可缺 |
| `openpyxl` | xlsx 读写 | 核心，不可缺 |
| `PyMuPDF` | L5 双 parser 交叉诊断 | 缺失时 L5 自动 skip，不影响主流程 |

完整锁定版本见 `requirements.lock.txt`。

### 工作区

skill 需要一个工作区目录存放待处理文件与产出，解析顺序为：

1. 你在对话里显式指定的路径
2. 本机既有的 `~/Desktop/垂直体操ocr/`（原作者环境，存在才用）
3. 兜底 `./gymnastics-ocr-workspace/`

首次使用先初始化（幂等，可重复跑）：

```bash
.venv/bin/python scripts/init_workspace.py --workspace /你的/工作区路径
```

会建出 `待处理PDF/ skill输出/ 对比验证/ 归档/已处理PDF/ _logs/` 五个目录。

---

## 快速开始

在 Claude Code 里直接说人话就行：

```
把这份 PDF 转成 Excel：/path/to/2026世界杯开罗站.pdf
```

或者把 PDF 丢进 `待处理PDF/` 然后说「处理待处理PDF」，多份会逐个独立走完整流程，最后汇总成功/失败清单。

也支持斜杠触发词：`/pdf-extract`、`/rule-consolidate`、`/skip-review`、`/skip-consolidate`。

产出落在 `工作区/skill输出/{赛事名}/` 下，一个赛事一个目录。

### 手工调用脚本

不想走 agent，也可以直接用脚本：

```bash
# JSON → xlsx
.venv/bin/python scripts/assemble_excel.py \
  --input 数据.json --type single --gender 男子 \
  --output 自由体操-男子.xlsx --no-split
```

```bash
# 五层校验
.venv/bin/python scripts/validate_all.py --input 自由体操-男子.xlsx \
  --pdf 源文件.pdf --truth 对照表.xlsx --sheet 开罗站 --json 报告.json
```

退出码：`0` 通过 / `1` 有 🔴 阻塞项 / `2` 仅 🟡 警告。

> ⚠️ `--truth` 必须配 `--sheet`，否则 L4 会**静默跳过**——报告里会明确区分 L4 passed 与 skipped，别把 skipped 当通过。

---

## 输出格式

三种输出类型，精确列定义见 [`references/schema.md`](references/schema.md)。

### 单项（14 列）

`赛事 / 场次 / 运动员 / 英文名 / 生日 / 项目 / D分 / E分 / P分 / B分 / 得分 / 跳马单次得分 / 名次 / 备注：国家`

每人一项一行；**跳马单项每人 2 行**（两跳各一行，排名按两跳平均）。

### 全能（男 47 列 / 女 35 列）

宽表，每人 1 行 = 基础 11 列（赛事/场次/国家/运动员/英文名/生日/名次/总分/总D分/总E分/加点）+ 每个器械 6 字段（D分/E分/P分/B分/得分/排名）。男子 6 器械，女子 4 器械。

### 团体

列结构同全能，行结构 = 队伍汇总行 + 个人行。**个人行只写被计入团队分的项目**。

### 文件拆分规则

- 单项按器械拆文件：`自由体操-男子.xlsx`、`跳马-女子.xlsx`……（男 6 女 4）
- 全能 / 团体按性别拆：`全能-男子.xlsx`、`团体-混合.xlsx`
- **资格赛与决赛分开成文件**：决赛用基础名，资格赛加 `-资格赛` 后缀
  （`单杠-男子.xlsx` + `单杠-男子-资格赛.xlsx`）
- 绝不跨赛事合并，绝不把多器械塞进一个单项 xlsx

---

## 支持的格式家族

| 家族 ID | 代表赛事 | 输出类型 |
|---|---|---|
| `fig_english_single` | FIG 世界杯（开罗/安塔利亚/巴库/科特布斯）、世锦赛单项 | 单项 |
| `fig_english_aa` | 世锦赛全能、加拿大邀请赛、意大利耶索洛 | 全能 |
| `fig_english_team` | FIG 团体赛 | 团体 |
| `bg_british` | 英国锦标赛 | 全能 |
| `chinese_table` | 中国全国锦标赛 / 冠军赛中文成绩表 | 单项 / 全能 |
| `japan_aa` | 日本全国锦标赛、NHK 杯 | 全能 / 单项 |
| `usa_winter_cup` | 美国冬季杯 | 全能 |
| `usa_mixed_team` | American Cup Mixed Team | 团体 |
| `fisu_university` | FISU 世界大学生运动会 | 全能 |

每个家族在 [`references/examples/`](references/examples/) 下有一份样例文档（识别线索 + PDF 原文片段 + 期望 JSON + 易错点）。

---

## 工作原理

### 1. Parser-first，不许跳过

先调 `parsers.registry.detect_and_parse`，把所有数据页号**一次性**传进去（parser 内部聚合，不要每页调一次）。返回非空就直接进组装。

固化 parser 采用 **skeleton + config** 架构：`parsers/skeleton/` 提供通用 token 解析骨架，`parsers/configs/` 用配置描述「哪列是什么、有没有 Pen/Bonus 列」，各家族只写差异部分。

### 2. Fallback 只在 parser 未命中时启用

走 `references/examples/` 的关键词打分匹配。**没有 example 命中 ≥50% 就硬停**，报告证据交给用户判断——绝不自行发明字段映射。

### 3. 五层校验

| 层 | 检查什么 | 何时跳过 |
|---|---|---|
| **L1** | 内部算术自洽（严格相等，非近似） | 从不跳过 |
| **L2** | 与源 PDF 全量交叉 + 反向覆盖 | 无 `--pdf` 时（网页/Excel/OCR 来源） |
| **L3** | 团体计分公式 | 非团体类型 |
| **L4** | 与 ground truth 精确 diff | 无 `--truth`/`--sheet` 时 |
| **L5** | 双 parser 交叉诊断（pdfplumber vs PyMuPDF） | 无 `--pdf` 或缺 PyMuPDF |

首次校验后冻结 `.baseline.json`，该 PDF 处理期间不可变。

### 4. Review Loop（默认开启）

每轮起一个**全新的独立 reviewer agent** 做裁判（避免「裁判护自己上轮的建议」）。reviewer 只读 validate 的 JSON 报告、只报问题、不动文件；主 agent 必须复核 evidence 才动手改。上限 3 轮，超限停下问用户。

关闭：说「跳过 review」或加 `--no-review`。

### 5. Issue-tag 棘轮

修完重跑校验，对比冻结的 baseline：**新增 🔴 或总 tag 数不减 → 自动 revert**。防止「修一个坏三个」。

### 6. 规则回补（Rule Consolidation）

同一 `(category, column)` 的 issue 累积 ≥ 3 次，说明不是个案而是规则缺陷，触发回补主规则流程：起草改动 → 跑 6 份回归 case → **100% pass 且用户 approve** 才落盘。被拒一次阈值翻倍（3→6→12…）防死循环。

关闭：说「跳过 consolidation」或加 `--no-consolidate`。

---

## 核心业务规则（红线）

这部分是 skill 的真正价值所在——体操成绩的坑几乎全在这里。完整版见 [`SKILL.md`](SKILL.md) §4。

1. **不猜数**。来源没有的 D/E/P/B、跳马单次分、排名、生日一律**留空**并在报告标缺失。不用总分反推小分。写进 Excel 的每个数字必须可追溯到源文件或脚本输出。
2. **小数位保留原样**。PDF 写 `13.800` 就不能写成 `13.8`。
3. **P 分一律负数**；**B 分**只在来源显式给出（Bonus / Stick Bonus / 括号加分）时才填。
4. **跳马口径**：单项排名 = 两跳平均、每人 2 行；全能/团体用**实际计入**的那一跳成绩，不默认两跳平均。
5. **运动员中文名**：先查 `assets/athlete_names.json`，未命中生成音译并**追加进映射表**，报告列出新增条目。join / 去重一律以英文名为键。
6. **器械排名单一语义**：资格赛的 Apparatus Results 排名不与「全能内排名」混用，口径必须在报告里声明。
7. **团体计入成绩**：计入人数 N 必须由赛制、团队分组合或官方标记**验证**，不凭「常见取最高 3 个」猜。无法唯一确认就停下问用户。
8. **资格状态**：`Q / R1-R4 / NR / DNF / DNS` 从名次或总分字段里剥离出来，不强转整数。
9. **赛事名中文化**：年份数字与「年」之间**不加空格**（`2026年世界杯` 而非 `2026 年世界杯`）。
10. **国家中文化**：NOC 三字码查 `assets/noc_mapping.json`，未映射的保留原码并在报告列出。

### 硬停止条件

命中任一条即停下、报告证据、保留过程文件、让用户决定：

- 格式全新且无 example 命中 ≥50%
- 校验红灯无法定位，继续就要猜数
- 团体计入人数 N 或排名口径无法唯一确认
- ground truth 自身不自洽
- 3 轮 review 未 approve

---

## 目录结构

```
gymnastics-pdf-to-excel/
├── SKILL.md                     # skill 入口：输出契约 / 红线 / 路由 / 流程门
├── references/
│   ├── schema.md                # 三种输出的精确列定义
│   ├── extraction-rules.md      # D/E/P/B 语义、跳马、姓名、赛事名、国家名
│   ├── format-notes.md          # 格式家族识别线索
│   ├── pdf-workflow.md          # 扫页 / parser-first / fallback / 拆分组装
│   ├── validation-review.md     # L1-L5 详解、baseline、review loop、棘轮
│   ├── source-routing.md        # 网页 / OCR / Excel / 混合来源路由
│   ├── rule-consolidation.md    # 规则回补维护流程
│   ├── operations.md            # 工作区 / 归档 / 清理 / 回归资产
│   └── examples/                # 10 份格式样例（期望 JSON 即 ground truth，不许改）
├── parsers/
│   ├── registry.py              # 格式自动路由
│   ├── common.py                # 姓名归一化、D/得分配对拆分等公共件
│   ├── skeleton/ + configs/     # 通用解析骨架 + 各家族列配置
│   ├── fig_single.py / fig_aa.py / fig_team.py
│   └── families/                # bg_british / fisu_university / japan / usa_*
├── scripts/
│   ├── init_workspace.py        # 工作区初始化（幂等）
│   ├── assemble_excel.py        # JSON → xlsx
│   ├── validate_all.py          # L1-L5 orchestrator
│   ├── validate_*.py            # 各层实现
│   ├── issue_ratchet.py         # issue-tag 棘轮
│   ├── ratchet_fixup.sh         # git sandbox
│   ├── run_regression.py        # 回归集批跑
│   ├── consolidate_rules.py     # 规则回补
│   └── review_prompt.md         # 独立 reviewer 的 prompt
├── assets/
│   ├── noc_mapping.json         # NOC 码 → 中文国名
│   └── athlete_names.json       # 英文名 → 中文音译固化映射
└── logs/
    ├── regression-set/          # 6 份回归 case（source.pdf + expected.xlsx + meta.json）
    ├── parser-gap.jsonl         # parser 缺口累积
    ├── learned-issues.jsonl     # issue 累积（喂给规则回补）
    └── consumed/ · rejected/    # 已消化 / 被拒的 issue 批次
```

---

## 已知限制

- **扫描件 / 图片型 PDF**：pdfplumber 无能为力，需走 mineru OCR 分支，且整批标 `low_confidence`。
- **超大 PDF（50+ 页 / 多学科合订本）**：token 消耗大，建议指定页码范围或只抽决赛页。巴黎奥运会那种 266 页多学科合订本目前不处理。
- **未固化格式**：没有 parser 也没有 example 命中的新排版会硬停，需要先按下节流程补一个 example。
- **回归集里的 `meta.json`** 记录的 `pdf_source` 是原作者机器上的绝对路径，仅作溯源说明；回归实际读的是同目录的 `source.pdf`。
- **音译映射**是机器生成后人工校对的，新赛事第一次跑会产生新条目，建议人工过一遍再入库。

---

## 扩展：加一个新格式家族

1. **识别**：打开 PDF 首页 + 数据页，列出表头关键词，对照 `references/format-notes.md` 判断是现有家族的**变体**还是**新家族**。
2. **建 example**（推荐先走这条，不改代码）：新建 `references/examples/{family_id}.md`，写四块内容——识别线索、PDF 原文样本（3-5 行 raw text）、按 `schema.md` 手写的期望 JSON（2-3 条记录）、关键抽取规则与易错点。
3. **更新** `references/format-notes.md` 的家族列表与识别优先级（更特异的排前面）。
4. **测试**：用真实 PDF 跑一遍，与 ground truth 对比。
5. **同一变体反复出现**（≥3 次）再考虑固化成 `parsers/` 下的 config 或 family 模块，并同步往 `logs/regression-set/` 加一份 case。

> 日常抽取任务**不应该**去写 `references/`、`parsers/`、examples——那是维护流程的事。

---

## 回归集

`logs/regression-set/` 下 6 份 case，覆盖主要格式家族：

| case | 赛事 | 类型 |
|---|---|---|
| 01-cairo-mag-single | FIG 世界杯开罗站 男子 | 单项（含跳马双行） |
| 02-cairo-wag-single | FIG 世界杯开罗站 女子 | 单项 |
| 03-usa-winter-cup-women | 美国冬季杯 女子 | 全能 |
| 04-yesolo-wag-aa | 意大利耶索洛 女子 | 全能 |
| 05-british-mag-aa | 英国锦标赛 男子 | 全能 |
| 06-fisu-mag-aa | FISU 大运会 男子 | 全能 |

批跑：

```bash
.venv/bin/python scripts/run_regression.py
```

case 里的 `source.pdf` 是各赛事官方公开发布的成绩单节选，`expected.xlsx` 是人工核对过的 ground truth——**改 expected 等于毁掉基准，不要改**。

---

## 致谢与说明

这个 skill 是围绕真实的体操成绩整理工作长出来的，规则表述大多来自实际踩坑记录（见 `logs/learned-issues.jsonl`）。如果你的成绩单格式没被覆盖，欢迎提 issue 附上 PDF 样例片段与表头关键词。
