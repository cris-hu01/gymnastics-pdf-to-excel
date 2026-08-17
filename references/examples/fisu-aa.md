# Example: FISU 大运会（fisu_aa）

覆盖 `fisu_aa`。基于空间坐标提取（常规 extract_tables 抽不准）。

## 识别线索

```
FISU World University Games
All-Around Results - Men's / Women's
GARM / GARW
D Total Rk.
```

- 标题：`FISU` / `Universiade` / `World University Games`
- 表头特征：`D Total Rk.`（D 分 / 总分 / 排名 多列密集）
- 页眉：`GARM`（Gymnastics Artistic Rhythmic Men）或 `GARW`（Women）

## 数据结构（多行密集）

每个运动员占 3 个物理行：
- **D 行**：各器械 D 分、总分、排名
- **Info 行**：rank / bib / 姓名 / NOC / 总分 / 资格标识
- **E 行**：各器械 E 分、罚分、B 分

## 期望输出

```json
{
  "meta": {"output_type": "all_around", "gender": "男子",
           "apparatus_order": ["自由体操", "鞍马", "吊环", "跳马", "双杠", "单杠"]},
  "records": [
    {"赛事": "2025 FISU 大运会", "场次": "男子全能决赛",
     "国家": "中国", "英文名": "Zhang Boheng",
     "名次": 1, "总分": 86.999,
     "自由体操D分": 6.0, "自由体操E分": 8.6, "自由体操得分": 14.6,
     // ...
    }
  ]
}
```

## 关键规则

1. 用 pdfplumber 的 `extract_words()` 获得每个 word 的 (x0, top) 坐标
2. 按 D 表头的 x 坐标**确定各器械列边界**
3. 按 y 坐标分组每人的 3 行
4. 每行按列边界切割字段
5. 资格标记 `Q / R1 / R2 / R3 / R4 / NR / DNF / DNS` 剥离

## 页码定位

FISU 报告 PDF 通常很厚（200+ 页），数据在中后部。Skill 先扫描识别 `"All-Around Results"` 所在页面，只处理这些页。

## 易错点

- `Info 行`的"姓名"可能含空格和 `.`（`Li, Xiaopeng` 或 `A. Smirnov`），需要识别 NOC（3 字母大写）作为边界
- 某些运动员没分数（DNS），整行空白只有资格标识
- 同一页可能跨 2 个项目的 AA 结果（少见）

## 对应 ground truth

`<WORKSPACE_ROOT>/对比验证/全能男子.xlsx` 大运会 sheet，或用户提供的同赛事标准 Excel
