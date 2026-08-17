# Example: 英锦赛变体（British Championships）

`fig_english_aa` 和 `fig_english_single` 的特殊变体。

## 识别线索

标题含 `"British Championships"` 或 `"British Artistic Gymnastics Championships"`。

## AA 变体（简化表头，无 D/E 拆分）

```
Rank  Bib   Name          Club      VT     UB     BB     FX    Pen    Total
```

只给每器械**最终得分**，无 D/E 明细。

**输出**：`{器械}D分` / `{器械}E分` / `{器械}P分` 全部留空，只填 `{器械}得分` 和 `{器械}排名`。

## 单项变体（跳马双列）

```
Rk  Bib  Name  D Score 1  Vault 1  ND 1  Bonus 1  D Score 2  Vault 2  ND 2  Bonus 2  Total
```

跳马两跳同一行展开为 8 列（而不是 FIG 标准的第 2 跳另起一行）。

**抽取规则**：
- 拆成 2 行（按 schema.md 的跳马双行约定）
- 第 1 行：D=D Score 1, E=Vault 1 - D Score 1, P=ND 1, B=Bonus 1, 跳马单次得分=Vault 1, 得分=Total（两跳平均）
- 第 2 行：D=D Score 2, E=Vault 2 - D Score 2, ..., 跳马单次得分=Vault 2, 得分=null

注意：英锦赛的 "Vault 1/2" 是**本跳的总得分**（=D+E-ND+B），不是 E 分本身。如果无法直接获取 E 分，就只填 D/得分。

## 国家

英锦赛全是英国选手 → `备注：国家: 英国` 或 `国家: 英国`。

## 关键陷阱

- Club 是俱乐部名（一长串文本），不是数据
- Pen 列（Penalty）在表头位置不固定，可能在倒数第 2 列
- 名字可能是 "John SMITH" 或 "John Smith"（英锦赛可能不全大写姓），转标题格式时注意识别
