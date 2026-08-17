# Operations（工作区、归档、清理、回归资产）

## 1. 路径解析

| 占位符 | 解析顺序 |
|---|---|
| `<SKILL_ROOT>` | 本 skill 安装目录（本机 `~/.claude/skills/gymnastics-pdf-to-excel`） |
| `<WORKSPACE_ROOT>` | ① 用户明确指定 → ② 本机既有工作区 `/Users/hu/Desktop/垂直体操ocr/`（存在即用）→ ③ 当前目录下 `gymnastics-ocr-workspace/` |
| `<PY>` | `<SKILL_ROOT>/.venv/bin/python`（存在优先，依赖都在里面）；否则 `python3` |
| 临时文件 | `$TMPDIR`，没有时 `/tmp` |

工作区目录缺失时初始化（幂等，不删已有文件）：

```bash
<PY> <SKILL_ROOT>/scripts/init_workspace.py --workspace <WORKSPACE_ROOT>
```

| 子目录 | 用途 |
|---|---|
| `待处理PDF/` | 用户投放新 PDF，无参数调用时默认从此读取；为空则提示投放，不报错 |
| `skill输出/{赛事名}/` | 每赛事一目录；用户抽检 OK 后再合入正式库 |
| `对比验证/` | PDF + 标准 Excel 配对，L4 校验用 |
| `归档/已处理PDF/` | 已处理源 PDF；`归档/` 其余内容（v1 废弃代码等）日常不碰 |
| `_logs/` | 任务级日志、临时 user example；skill 维护日志在 `<SKILL_ROOT>/logs/` |

本机正式库：`/Users/hu/Desktop/垂直体操ocr/赛事成绩/{单项,全能,团体}{男,女}子.xlsx`（合入 sheet 的目的地）。注意：库内英文名两种顺序混杂属已裁定现状（extraction-rules §9b），按英文名跨 sheet join/查人必须用 token 无序小写 key，精确字符串匹配会把同一运动员拆成两人。

## 2. 过程文件保留

以下默认**保留**，用户确认抽检无误后才可清理：per-output JSON（local fix 的改点）、`_web/` 网页缓存、`_mineru/` OCR 输出、validate 报告、review logs、`.baseline.json`。

## 3. 归档已处理 PDF（默认开启）

流程收尾时把本次处理的源 PDF 从 `待处理PDF/` 移到 `归档/已处理PDF/`，避免重复处理：

```bash
TS=$(date +%Y%m%d-%H%M)   # 多赛事名用 '+' 连接
mv "$SRC" "<WORKSPACE_ROOT>/归档/已处理PDF/${TS}-${EVENT_NAME}"
```

- 关闭方式：用户说"不归档"/"保留 PDF"或 `--no-archive`
- 自动跳过：未产出 xlsx / review 选了"放弃" / 源文件不在 `待处理PDF/` 下（在别处的源文件**先问再移**）
- 归档前先跑 `ratchet_fixup.sh --phase cleanup`（导出 fix 历史，清 sandbox）
- 报告追加：已归档路径 + `待处理PDF/` 剩余未处理列表

## 4. 回归资产现状

`<SKILL_ROOT>/logs/regression-set/`：6 个 case——fig_english_single×2（开罗男/女）、fig_english_aa×1（耶索洛）、usa_winter_cup×1、bg_british×1、fisu_aa×1。**暂无 case（regression_thin）**：japan / usa_mixed_team / fig_english_team / chinese_table。改到这些 family 时按 `rule-consolidation.md §4` 标注并请用户补 case。

## 5. 已知不处理

- **巴黎奥运会 PDF**（266 页多学科混合 + cid 乱码）：pdfplumber 不可解析，xlsx 走人工产出（详见 `format-notes.md`）
- IOC 码不在 `noc_mapping.json` → 保留 3 字母原样 + 报告列出
- validate 红且无法定位 → **不猜数**，如实报告
