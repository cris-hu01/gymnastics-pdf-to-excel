# Example: 美国混合团体（American Cup Mixed Team）

覆盖格式家族 `usa_mixed_team`。每队 1 队伍汇总行 + 4 个个人行（MAG 2 人 + WAG 2 人）。输出类型：团体（**混合性别**）。

## 识别线索

```
2026 American Cup - Round 1 Page: 1
Mixed Team Results
Rank NOC Score MAG Gymnast WAG Gymnast
```

- 标题 `"American Cup - Round {1|2|3}"` + `"Mixed Team Results"`
- 列头：`Rank NOC Score MAG Gymnast WAG Gymnast`（MAG / WAG 并列两列）
- 每个 PDF 含 3 个 Round（3 轮），每轮一页

## PDF 数据示例

```
Q 1 CHN 54.500 603 Yangyu ZHANG 14.000 605 Qinqin KE 12.950
              602 Hongyan LI 13.700 604 Qingying ZHANG 13.850
Q 2 JPN 52.050 701 Daiki HASHIMOTO 14.200 703 Haruka NAKAMURA 11.600
              702 Tomoharu TSUNOGAI 12.950 704 Rina KISHI 13.300
```

结构分解（每队 2 个物理行）：
- 物理行 1：`[Q] rank NOC team_score  MAG_bib MAG_name_1 MAG_score_1  WAG_bib WAG_name_1 WAG_score_1`
- 物理行 2：`MAG_bib_2 MAG_name_2 MAG_score_2  WAG_bib_2 WAG_name_2 WAG_score_2`

每队 = 2 个 MAG 运动员 + 2 个 WAG 运动员（合计 4 人），团队得分 = 4 个分数之和。

## 期望 JSON 输出（1 轮 = 1 个 Excel 文件，或合并为多 sheet）

输出类型：**团体**，性别字段：`混合`。因为混合团体没有男女分开的"全能"概念，只有各运动员的单次成绩，所以**器械列不填**，只填每个运动员的"总分"（即那场比赛该人贡献的分数）。

**简化 schema**（Mixed Team 不适用标准的"器械宽表"），推荐输出格式：

```json
{
  "meta": {
    "event_name": "2026年美国杯",
    "output_type": "team",
    "gender": "混合",
    "round": "Round 1"
  },
  "records": [
    // --- 队伍汇总行（名次有值，运动员空） ---
    {"赛事": "2026年美国杯", "场次": "混合团体决赛 Round 1",
     "国家": "中国", "运动员": null, "英文名": null,
     "名次": 1, "总分": 54.500, "总D分": null, "总E分": null},

    // --- 个人行 1（MAG 1）---
    {"赛事": "2026年美国杯", "场次": "混合团体决赛 Round 1",
     "国家": "中国", "运动员": null, "英文名": "Zhang Yangyu",
     "名次": null, "总分": 14.000},

    // --- 个人行 2（MAG 2）---
    {"国家": "中国", "英文名": "Li Hongyan", "总分": 13.700, "名次": null},

    // --- 个人行 3（WAG 1）---
    {"国家": "中国", "英文名": "Ke Qinqin", "总分": 12.950, "名次": null},

    // --- 个人行 4（WAG 2）---
    {"国家": "中国", "英文名": "Zhang Qingying", "总分": 13.850, "名次": null},

    // --- 下一队 ---
    {"国家": "日本", "名次": 2, "总分": 52.050, "运动员": null}
    // ... 4 个日本运动员 ...
  ]
}
```

## 关键抽取规则

1. **`Q` 前缀**：表示晋级下一轮，剥离（不进 Excel）
2. **国家**：NOC → 中文（查 noc_mapping.json）
3. **英文名**：`Yangyu ZHANG` → `Zhang Yangyu`（姓放前）
4. **同轮多队**：按 rank 升序排列
5. **3 轮如何处理**：
   - **选项 A（推荐）**：输出 3 个独立 xlsx，或 1 个 xlsx 内 3 个 sheet（Sheet 名 `Round 1/2/3`）
   - **选项 B**：同一 sheet 里场次写 `"混合团体决赛 Round 1"` 等
6. **器械列（D/E/P/B/得分/排名）**：在 Mixed Team 里**全部留空**，因为每人只贡献 1 个项目的 1 次成绩，不是完整的全能
7. **总 D 分 / 总 E 分**：留空（PDF 无此信息）

## 易错点

- 物理行 2 的运动员属于同一队 —— 不要把它当成下一队
- MAG Gymnast 和 WAG Gymnast 列并列，每个人的分数紧跟在名字后
- "Score" 列是队伍总分（4 个人分数之和），不是名次
- 资格阶段（Round 1）只有前 6 队带 `Q` 标记，其余是淘汰队
