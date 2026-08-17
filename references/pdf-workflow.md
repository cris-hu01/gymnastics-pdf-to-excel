# PDF 工作流（详细操作手册）

SKILL.md §6 的展开。路径占位符（`<SKILL_ROOT>`、`<WORKSPACE_ROOT>`、`<PY>`）定义见 SKILL.md §2。

## 1. 识别 PDF

打开首页和前 3 个数据页，判断：

- **格式家族**：见下方快查表；全部线索见 `format-notes.md`
- **输出类型**（单项 / 全能 / 团体 / 混排）、**性别**、**组别/Session**、**赛别**（决赛 / 资格赛）
- **赛事名**：从首页标题提取并中文化，映射表与命名规范见 `extraction-rules.md §12`（含 GT 优先规则、年份与"年"之间不得有空格）

布局不清时可把 1-3 页渲染成图片做**布局探针**；视觉输出只用于理解版式，**数字绝不允许从视觉输出直接进最终 JSON**。

## 2. 定位数据页

用 pdfplumber 扫描全部页：

```bash
<PY> -c "
import pdfplumber
with pdfplumber.open('<PDF_PATH>') as p:
    for i, page in enumerate(p.pages):
        t = (page.extract_text() or '')[:200].replace('\n', ' | ')
        print(f'[p{i+1}] {t[:180]}')"
```

- **数据页**：含 `Rank`/`名次`/`順位` + 运动员列 + D/E/Score
- **封面/日程/奖牌/规则/赞助页**：跳过（50+ 页大 PDF 常见）
- **空文本页**：按扫描件处理，走 `source-routing.md` 的 OCR 分支（不要报"不支持"）

## 3. Parser-first（默认路径，不许跳过）

```bash
cd <SKILL_ROOT> && <PY> -c "
from parsers.registry import detect_and_parse
records = detect_and_parse('<PDF_PATH>', <PAGE_NUM_OR_LIST>, '<EVENT_NAME>', gender=None)
import json; print(json.dumps(records, ensure_ascii=False))
"
```

- **Canonical 用法**：把 Step 2 扫出的全部数据页号一次性以 list 传入（如 `[3,4,5,7,8]`），parser 内部自行聚合；只有多 family 混排时才按 family 分组分别调用
- `gender` 可选：PDF 含 `Men's`/`Women's`/`WAG`/`MAG` 时自动识别；完全无性别线索才显式传 `"男子"`/`"女子"`/`"混合"`
- 返回 `list[dict]`，schema 与 `parsers/common.make_single_record` / `parsers/fig_aa._make_aa_record` 一致

**已支持 family**（registry 检测顺序，先命中先用）：

| family | 模块 | 覆盖 |
|---|---|---|
| `usa_winter_cup` | `parsers/families/usa_winter_cup.py` | USAG 冬季杯 ProScore（4-5 行/人） |
| `usa_mixed_team` | `parsers/families/usa_mixed_team.py` | USAG 混合团体 American Cup |
| `fisu_university` | `parsers/families/fisu_university.py` | FISU 大运会（Messe Essen 格式） |
| `japan` | `parsers/families/japan.py` | 全日本锦标赛/NHK 杯（跳马 3 行、中日文混合表头） |
| `bg_british` | `parsers/families/bg_british.py` | 英国锦标赛 BG |
| `fig_team` | `parsers/fig_team.py` | FIG 团体决赛 |
| `fig_aa` | `parsers/fig_aa.py` | FIG 全能决赛（含 Bonus 推算） |
| `fig_single` | `parsers/fig_single.py` | FIG 单项决赛/资格赛（列头自动推断 col_order，兜底默认） |

**PDF 标题 → family 快查**：`Winter Cup`/`ProScore`→usa_winter_cup；`American Cup`/`Mixed Team`→usa_mixed_team；`FISU`/`Universiade`→fisu_university；`全日本`/`体操選手権`/`NHK杯`/`順位`→japan；`British`/`BG`→bg_british；`Team Final`+FIG→fig_team；`All-Around`+FIG→fig_aa；其余 FIG 世界杯站→fig_single。

**结果分流**：
- 非空 list → 进 §5 拆分组装
- `ValueError`（无匹配 parser）→ 进 §4 fallback
- 其他异常 → 完整 traceback 报告给用户，再进 §4 fallback

**出错重试**：抽出数据明显不对（L1/L4 大量红）时，可用 `parsers.registry.get_parser("<name>")` 手动指定 parser 绕过 detect；或给 `fig_single.parse(..., config=SinglePDFConfig(col_order=[...]))` 传自定义 config（极少需要，列头推断已覆盖 99% 场景）。

## 4. Fallback（仅 parser 未命中或失败时）

### 4a. 选 example

对 `references/examples/*.md` 做确定性打分：

- `hit_ratio = |当前页表头 tokens ∩ example 识别线索 tokens| / |example tokens|`
- 取 top-3：主参照 1 个 + 备用 2 个；主参照 `< 0.50` → 按 §4d 格式不匹配处理
- 分数接近时次级筛选：性别、赛别与标题一致优先；每人物理行数一致优先（VT 单项=2 行，非 VT 单项=1 行，usa_winter_cup=4-5 行，usa_mixed_team=2 行，中文表格=跳马 2 行/其他 1 行）

### 4b. 读页

必须用 pdfplumber（Read 工具对 PDF 表格结构不敏感）：`extract_text()` 看行结构；需空间坐标时 `extract_words(x_tolerance=1, y_tolerance=2)`（FISU、USA Winter Cup）；标准表格用 `extract_tables()`（chinese_table）。

### 4c. 产出 JSON

严格按 `schema.md` 列名，字段规则全部以 `extraction-rules.md` 为准（P 分归一、B 分条件、跳马双跳两行、第 2 跳识别、总 E 公式、Session 白名单过滤、姓名归一、资格标记剥离等）。**绝不自行发明字段映射。**备用 example 在主参照解析失败时依次尝试；3 个都失败 → §4d。

### 4d. 格式不匹配降级

🔴 **CHECKPOINT · 🛑 STOP** —— 用户决策门，不许擅自继续。

1. 停下该页自动抽取
2. 向用户展示：PDF 路径+页码、`extract_text()` 前 20 行、`extract_words()[:30]` 坐标、top-3 example 名字+命中率、当前表头 vs example 表头 diff
3. AskUserQuestion 三选：(a) 用户补 3-5 条期望 JSON → 本页直接采用，并把 `PDF 原文+用户 JSON` 存为临时 example 到 `<WORKSPACE_ROOT>/_logs/user-examples/`（**普通任务不写 `<SKILL_ROOT>/references/examples/`**，用户明确做 skill 维护时才提升进去）；(b) 最接近 example 强行抽一遍 → 结果标 `low_confidence`，报告逐条列出；(c) 跳过该页 → 报告醒目标"第 N 页未处理"

### 4e. parser 缺口沉淀

走到 fallback 说明 parser 库缺这个家族。每次失败向 `<SKILL_ROOT>/logs/parser-gap.jsonl` 追加一行：

```json
{"timestamp": "...", "pdf_path": "...", "page_num": 17, "first_text_200": "...",
 "closest_family": "...", "reason": "ValueError|parser_exception|user_fallback"}
```

最终报告标注"触发 parser 缺口 N 次"；同一 `closest_family` 累积 ≥ 3 次时提示用户可走 `rule-consolidation.md` 补 parser。

## 5. 拆分与组装

### 5a. 回填与拆分

1. **回填运动员中文名**：对 `运动员=null 且 英文名非空` 的记录执行 `extraction-rules.md §9a` 的音译固化流程（查 `assets/athlete_names.json` → 未命中生成音译并追加映射 → 报告新增条目）。跳马第 2 跳行保持 `运动员=null` 不回填
2. 按 `赛事 × 输出类型 × 性别 × 器械 × 赛别` 拆 JSON 到 `<WORKSPACE_ROOT>/skill输出/{赛事名}/`：
   - 单项按器械拆：男 6（自由体操/鞍马/吊环/跳马/双杠/单杠）、女 4（跳马/高低杠/平衡木/自由体操）
   - 全能/团体按性别拆（团体含混合）
   - `gender_of(record)` = `场次` 字段开头的 "男子"/"女子"/"混合"

### 5b. 组装

```bash
<PY> <SKILL_ROOT>/scripts/assemble_excel.py \
  --input <WORKSPACE_ROOT>/skill输出/<赛事>/<子集>.json \
  --type <single|all_around|team> \
  --gender <男子|女子|混合> \
  --output <WORKSPACE_ROOT>/skill输出/<赛事>/<文件名>.xlsx \
  --no-split
```

文件命名：单项 `{器械}-{性别}.xlsx`；全能 `全能-{性别}.xlsx`；团体 `团体-{性别}.xlsx`。某赛事缺某类型就不产出对应文件。`--type team` 时脚本自动按 `总分=Σ项目、总E=总分-总D` 计算并写纯数值。

**中间 JSON 默认保留**（它是 per-PDF local fix 的改点，见 `validation-review.md`），用户确认抽检无误后才可清理。
