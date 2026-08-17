# Regression Set

Rule Consolidation 层回补主规则前，用这里的 case 做 100% pass 闸门。任一 case 回归失败 → 改动整批丢弃。

## 目录约定

每个 case 一个子目录，名字格式 `NN-{赛事}-{format_family}`，例如：

```
01-cairo-2026-mag-single/
├─ source.pdf       (原始 PDF；可以是 symlink 到 /赛事成绩/原始成绩/ 下的文件)
├─ expected.xlsx    (已知正确的 GT Excel，只含目标 sheet)
└─ meta.json        ({"sheet": "开罗站", "format_family": "fig_english_single", "gender": "男子", "expected_sha256": "..."})
```

## meta.json 字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `sheet` | 是 | GT Excel 里的 sheet 名（compare.py 用） |
| `format_family` | 是 | `fig_english_single` / `fig_english_aa` / `usa_winter_cup` / ... |
| `gender` | 是 | `男子` / `女子` / `混合` |
| `expected_sha256` | 否但强烈推荐 | `expected.xlsx` 的 sha256；回归时校验防手动改动 |
| `notes` | 否 | 人工备注（例如"M6 验证 100%"） |

## 当前 case 清单（2026-06-10 盘点）

| case | format_family | 备注 |
|---|---|---|
| `01-cairo-mag-single` | `fig_english_single` | |
| `02-cairo-wag-single` | `fig_english_single` | |
| `03-usa-winter-cup-women` | `usa_winter_cup` | |
| `04-yesolo-wag-aa` | `fig_english_aa` | |
| `05-british-mag-aa` | `bg_british` | |
| `06-fisu-mag-aa` | `fisu_aa` | GT 为 8 人子集；2026-06-10 实测 100% |

**⚠️ source.pdf symlink 维护**：case 的 PDF 统一指向 `参考pdf整理/`（长期保存区）。**不要**指向 `赛事成绩/原始成绩/` 或 `待处理PDF/`——Step 9 归档会移走文件导致 symlink 悬空（2026-06-10 曾发生全部 5 个 case 悬空）。

**缺口（regression_thin，有 parser 无 case）**：
- `japan` — 候选 PDF 在 `归档/已处理PDF/2026年全日本体操个人全能锦标赛.pdf` 等，但正式库无对应 GT sheet，需人工验收一份输出后入 case
- `usa_mixed_team` — `单项男子—.xlsx` 有「美国混团」GT sheet，缺对应源 PDF 定位
- `fig_english_team` — 正式库仅 24 奥运（巴黎 PDF 不可解析），需新团体赛事
- `chinese_table` — parser 未实现（registry 中注释态），暂不需要

**注意**：`expected.xlsx` 应从 `/赛事成绩/` 下对应 sheet 单独导出（只含 warning 行 + 表头 + 数据，1 个 sheet），以免 compare.py 被其他 sheet 干扰；GT 也可以是人工核对过的子集（compare.py 只对配对行计准确率）。

## 新增 case

每引入一个新 example 到 `references/examples/` 时，**建议同步**在此追加一个 case：

```bash
# 1. 复制 PDF
cp /path/to/新.pdf logs/regression-set/06-name/source.pdf
# 2. 导出 sheet 为独立 xlsx
python -c "
import pandas as pd
df = pd.read_excel('/赛事成绩/全能男子—.xlsx', sheet_name='xxx', header=1)
df.to_excel('logs/regression-set/06-name/expected.xlsx', index=False)
"
# 3. 写 meta.json，记 sha256
python -c "import hashlib; print(hashlib.sha256(open('logs/regression-set/06-name/expected.xlsx','rb').read()).hexdigest())"
```

## 跑回归

```bash
# 主 agent 先跑 skill 对每个 case 产出 actual xlsx 到某目录
#   e.g. /tmp/regression-run-20260415/{case_name}.xlsx
python ~/.claude/skills/gymnastics-pdf-to-excel/scripts/run_regression.py \
    --actual-dir /tmp/regression-run-20260415/
```

exit 0 = 全 pass；exit 1 = 有 fail（改动丢弃）。
