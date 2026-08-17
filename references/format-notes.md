# 格式家族识别线索

本文档列出本 Skill 已知的 **8 个格式家族**（另有英锦赛作为 `fig_english_aa` 的变体并入 §2），每个家族给出：
- 识别线索（首页 / 数据页的关键词）
- 典型赛事
- 行/列结构的关键特征
- 对应的 example 文件路径

识别流程：读 PDF 首页 + 1-2 个数据页文本，匹配下列线索 → 确定家族 → 打开对应 example 参考。

**命名对照**（本文档格式家族名 ↔ `parsers/registry` parser 名）：`fig_english_single`↔`fig_single`；`fig_english_aa`↔`fig_aa`（英锦赛变体有独立 parser `bg_british`）；`fig_english_team`↔`fig_team`；`japan_aa`↔`japan`；`fisu_aa`↔`fisu_university`；`usa_winter_cup`/`usa_mixed_team` 同名；`chinese_table` 无 parser，走 example fallback。

---

## 1. `fig_english_single` — FIG 英文单项

**识别线索**：
- 首页：`"FIG Apparatus World Cup"` / `"World Championships"` / `"Olympic Games"`
- 数据页：含 `"Rank"` `"Name"` `"NOC"` `"D-Score"`/`"D Score"`/`"D"` 等英文表头
- 赛别：`"Qualifications"` 或 `"Finals"`
- 性别：`"WAG"` / `"Women's"` 或 `"MAG"` / `"Men's"`

**典型赛事**：
- 2026 世界杯 Cairo/Antalya/Baku/Cottbus
- Jakarta 2025 世锦赛
- 2025 世界杯单项 PDF

**结构特征**：
- 每页一个器械 × 一个性别 × 一个赛别
- 每人 1 行（跳马 2 行，第 2 行紧跟第 1 行）
- 表头变体：
  - **老版**：`Rank Bib Name NOC D E Pen Total`
  - **2026 新版**：`Rank BIB Name NOC D-Score E-Score PEN Score Bonus Total`（跳马有 Bonus 列；非跳马可能没有）
  - **英锦赛变体**：`Rk Bib Name D Score 1 Vault 1 ND 1 Bonus 1 D Score 2 Vault 2 ND 2 Bonus 2 Total`

**陷阱**：
- 大 PDF（50+ 页）首页是日程/封面，数据从第 10+ 页才开始——必须扫描多页识别
- Cairo 2026 的跳马第 2 跳**没有前缀"2"**，看 NOC 列是否缺失来判断
- 跳马资格赛可能每人只跳 1 次

**Example**: `references/examples/fig-english-single.md` + `fig-english-single-vault.md`

---

## 2. `fig_english_aa` — FIG 英文全能

**识别线索**：
- 数据页：`"All-Around"` 或 `"AA"` + 多个器械列表头
- 表头：`"Rank Bib Name NOC"` + 各器械列（D/E 合并在器械名下）

**典型赛事**：
- Jakarta 2025 世锦赛全能
- 2026 英锦赛 AA
- 加拿大邀请赛（Gymnix）
- 意大利耶索洛杯
- 巴黎奥运会（不处理）

**结构特征**：
- 宽表：每人 1 行
- 列数：男 47（6 器械 × 6 字段 + 11 基础），女 35（4 器械 × 6 字段 + 11 基础，基础列含 `加点`）
- 英锦赛变体：简化表头，每器械只给总分（无 D/E 拆分）

**陷阱**：
- 某些 PDF 每个运动员占 2 物理行（D 行 + E 行），需要合并
- 总 D/总 E 列可能在行末 Total 之前

**Example**: `references/examples/fig-english-aa.md` + `fig-english-aa-british.md`

---

## 3. `fig_english_team` — FIG 英文团体

**识别线索**：
- `"Team Final"` 在标题或页眉（如 "Women's Team Final" / "Men's Team Final"）
- 队伍行：`rank NOC - country_name score1(rank1) ... total`
- 每运动员占 2 物理行：`bib SURNAME Given D <pairs>` + `E <E分> [-P分] ...`

**典型赛事**：
- FIG 世锦赛 / 奥运会团体决赛（如 2015 Glasgow、2018 Doha、2019 Stuttgart）

**结构特征**：宽表 + 队伍汇总行 + 每队 5-6 个运动员行（含替补）
- 男子 6 器械 (FX/PH/SR/VT/PB/HB)，女子 4 器械 (VT/UB/BB/FX)
- 队伍汇总行：运动员=null, 名次有值, 总分=团队总分
- 个人行：英文名有值, 名次=null, 各器械分数按运动员实际参赛情况填写
- **替补运动员**（无分数）：仍产出 1 行，各分数字段全 null

**Example**: `references/examples/fig-english-team.md`

---

## 4. `chinese_table` — 中文预编译表格（Sportlicht 或手工）

**识别线索**：
- 表头含中文：`"名次"` `"运动员"` `"国家"`/`"国家或地区"` `"D分"` `"E 分"` `"得分"`
- 偶尔表头拆成 2 行（如 `"名\n次"`）
- 跳马可能有 `"最后得分"` 列和 `"(+0.2)"` 加分标记

**典型赛事**：
- 2025 世界杯 Cottbus/Antalya/Osijek（已停用，但仍可能遇到历史）
- 团队手工编译版本

**结构特征**：
- 每人 2 行（中文名 + 英文名），跳马特别有最后得分列
- 小数用点（.），无逗号
- 每个 PDF 通常含多个项目（多页）

**Example**: `references/examples/chinese-table.md`

---

## 5. `japan_aa` — 日本全国锦标赛

**识别线索**：
- 首页标题含 `"全日本体操"` / `"体操選手権"`
- 表头：`"順位"` `"Bib"` `"名前"` `"所属"` `"D"` `"E"` `"減点"` `"得点"`
- 日期：`"２０２５年"` 这种全角数字

**典型赛事**：
- 日本全国锦标赛（79 届等）
- NHK 杯
- 日本全能

**结构特征**：
- 超宽表（9+ 列）
- 每人 1 行，含 `"所属"`（俱乐部/学校）
- 全能可能含 `"CⅠ"` `"CⅡ"` 两天成绩

**Example**: `references/examples/japan-aa.md`

---

## 6. `usa_winter_cup` — 美国冬季杯

**识别线索**：
- 首页：`"Winter Cup"` / `"ProScore"`
- 数据页：`"Rank Num Name AA"` + `"Gym"` 列
- 每人有 `"D/E:"` 行（内联 `"4.6 / 9.000"` 格式）、`"ND:"` 行、`"Final:"` 行、`"Place:"` 行

**典型赛事**：
- 2025/2026 美国冬季杯

**结构特征**：
- 每人占 **4-5 物理行**（以 example 实测为准）
- 输出类型：全能（`usa_winter_cup` 现在全能格式）
- 4 个器械 D/E 在同一行用 `/` 分隔

**Example**: `references/examples/usa-winter-cup.md`

---

## 7. `usa_mixed_team` — 美国混合团体 **[新]**

**识别线索**：
- 首页：`"American Cup"` / `"Mixed Team"`
- 数据页有 `"MAG Gymnast"` 和 `"WAG Gymnast"` 并列列
- 轮次：`"Round 1/2/3"`

**典型赛事**：
- 2026 American Cup - Round 1/2/3

**结构特征**：
- 每队 1 队伍行 + 4 个队员行（MAG 2 人 + WAG 2 人）
- 输出类型：**团体**，场次 `"混合团体决赛"`

**Example**: `references/examples/usa-mixed-team.md`

---

## 8. `fisu_aa` — FISU 大运会 / Atos 格式

**识别线索**：
- 首页：`"FISU"` / `"World University Games"` / `"Universiade"`
- 数据页：`"All-Around Results"` + `"D Total Rk."` 表头（空间坐标密集）
- 可能含 `"GARM"` / `"GARW"` 字样

**典型赛事**：
- 2025 大运会
- 其他 FISU 赛事

**结构特征**：
- 基于 PDF 空间坐标（extract_tables 识别不准）
- 需要指定页码范围（PDF 很大，数据页只占一部分）

**Example**: `references/examples/fisu-aa.md`

---

## 识别优先级

遇到新 PDF 时**按以下顺序**匹配（先试特殊格式，最后 fig_english_single 兜底）：

1. `usa_mixed_team`（看到 MAG+WAG 并列）
2. `usa_winter_cup`（看到 `D/E:` 内联格式）
3. `japan_aa`（看到 `順位` / `名前`）
4. `fisu_aa`（看到 `FISU` / `GARM`）
5. `chinese_table`（看到 `运动员` + `D分`）
6. `fig_english_team`（看到 `Team Rank`）
7. `fig_english_aa`（看到 `All-Around` 或多器械宽表）
8. `fig_english_single`（默认，看到 `Rank Name NOC` + 单器械）

**兜底策略**：如果以上都不匹配，取最接近的一个试抽取，同时把 PDF 首页原文返给用户，请求确认。

---

## 输出类型决策（单项 / 全能 / 团体）

| 线索 | 输出类型 |
|------|---------|
| 页面明确说 `"Team"` / `"团体"` / `"Mixed Team"` | 团体 |
| 页面明确说 `"All-Around"` / `"全能"` / `"個人総合"` / `"AA"` | 全能 |
| 页面只有一个器械名 + Results/Finals | 单项 |
| 大 PDF 里混合多种：**按页分类，各自输出到不同 sheet** | 混合 |

混合 PDF（如 56 页的世界杯 result book 含单项+全能）的处理：**Skill 应产出多个 Excel 文件**或多个 sheet，每种类型一个，不要混在一起。
