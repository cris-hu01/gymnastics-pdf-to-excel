# Example: FIG 英文单项（非跳马）

覆盖格式家族 `fig_english_single` 的**非跳马**项目。以 2026 Cairo World Cup WAG Floor Exercise Final 为样本。

## 识别线索

页面文字：
```
Artistic Gymnastics
Apparatus World Cup
3-6 APRIL 2026
Cairo, EGYPT
WAG Finals
Floor Exercise
Rank BIB Name NOC D-Score E-Score PEN Total
```

- **性别**：`WAG` → 女子
- **赛别**：`Finals` → 决赛
- **项目**：`Floor Exercise` → 自由体操
- **表头**：`D-Score E-Score PEN Total`（无 Bonus 列；跳马才有 Bonus）

## PDF 数据示例

```
1 192 Qinqin KE CHN 4.900 8.066 12.966
2 218 Hillary HERON PAN 5.400 7.633 0.100 12.933
3 205 Laia FONT ESP 5.300 7.600 12.900
4 224 Elizaveta US AIN 5.200 7.400 12.600
5 214 Salina BOUSMAYO MAR 5.200 7.266 0.100 12.366
```

## 期望 JSON 输出

```json
{
  "meta": {
    "event_name": "2026年世界杯开罗站",
    "output_type": "single",
    "gender": "女子"
  },
  "records": [
    {"赛事": "2026年世界杯开罗站", "场次": "女子自由体操决赛",
     "运动员": null, "英文名": "Ke Qinqin", "项目": "自由体操",
     "D分": 4.9, "E分": 8.066, "P分": null, "B分": null,
     "得分": 12.966, "跳马单次得分": null,
     "名次": 1, "备注：国家": "中国"},
    {"赛事": "2026年世界杯开罗站", "场次": "女子自由体操决赛",
     "运动员": null, "英文名": "Hillary Heron", "项目": "自由体操",
     "D分": 5.4, "E分": 7.633, "P分": -0.1, "B分": null,
     "得分": 12.933, "跳马单次得分": null,
     "名次": 2, "备注：国家": "巴拿马"},
    {"赛事": "2026年世界杯开罗站", "场次": "女子自由体操决赛",
     "运动员": null, "英文名": "Laia Font", "项目": "自由体操",
     "D分": 5.3, "E分": 7.6, "P分": null, "B分": null,
     "得分": 12.9, "跳马单次得分": null,
     "名次": 3, "备注：国家": "西班牙"}
  ]
}
```

## 关键映射规则

1. **英文名转标题格式**：PDF `"Qinqin KE"` → Excel `"Ke Qinqin"`（姓 `KE` 放到最前，首字母大写；名 `Qinqin` 放到后面）
2. **NOC → 中文**：`CHN → 中国`、`PAN → 巴拿马`、`ESP → 西班牙`、`AIN → 俄罗斯`、`MAR → 摩洛哥`
3. **PEN 列值是正数（例如 0.100）→ P 分一律负数 `-0.1`**
4. **PEN 为空 → P 分 null**
5. **B 分**：非跳马单项通常 null（单杠 Stick Bonus 除外）
6. **得分**：直接取 Total 列。对非跳马，得分 ≈ D + E - |P|（用于 validate）
7. **场次**：`{性别}{项目}{赛别}` → `"女子自由体操决赛"`

## 易错点

- PEN 列**省略时**是直接跳过一个位置，不是 0（例如行 1 和行 3 少一列）
- 解析时要数列数，看 Total 是不是最后一列；若中间缺 PEN，解析 parts 按列对齐会错位
- 小数保留 PDF 原样（`5.200` 在 float 里存 `5.2`，pandas 读出来就是 `5.2`，OK）
