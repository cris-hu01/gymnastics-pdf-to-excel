# Source Routing（多来源路由）

不管来源是什么，终点都一样：**标准 JSON（schema.md 字段）→ assemble_excel.py → validate_all.py → review loop**。本文件只定义"来源 → 标准 JSON"这一段怎么走。

## 1. 来源分支

| 来源 | 路径 |
|---|---|
| **PDF（文本层可解析）** | `pdf-workflow.md` 全流程（parser-first → fallback） |
| **网页 / 已打开浏览器页面** | 本 skill **不自行联网**（全局路由：联网统一走 web-access skill）。流程：调 web-access 抓取成绩页 → 优先要结构化产物（页面表格、XHR/JSON 接口、嵌入脚本数据），保存到 `<EVENT_DIR>/_web/` → 按 schema 映射成标准 JSON。不要让 web-access 下载 PDF 代替网页抓取，除非用户允许 |
| **图片 / 截图 / 扫描件 PDF**（`extract_text()` 为空） | 走 mineru 精准解析（`~/.claude/skills/learn/fetchers/mineru_extract.py`，读 `MINERU_TOKEN`；>200 页用 `~/.codex/skills/mineru/scripts/mineru_precise_pdf_to_markdown.py` split+merge）→ 输出存 `<EVENT_DIR>/_mineru/` → 从 markdown 表格结构化成标准 JSON → 整批标 `low_confidence: ocr_source`。mineru 失败先重试，**不静默降级**到视觉直读；需换方案先征得用户确认 |
| **已有 Excel / CSV / JSON** | pandas 读源表 → 建列映射表（源列 → schema 列，写进报告）→ 标准 JSON。不跑 PDF parser |
| **混合来源**（如 PDF 决赛 + 网页资格赛） | 先建来源清单（每个字段从哪来）；同字段多来源时**字段更完整、可核验性更强者优先**；冲突必须在报告说明，不许静默取舍 |

## 2. 校验适配（非 PDF 来源）

L2/L5 依赖源 PDF，非 PDF 来源跑不了：

- 网页/Excel/OCR 来源：`validate_all.py` 不传 `--pdf`，L2/L5 自动跳过，**报告必须写明跳过原因**，靠 L1（+L3/L4）兜底
- OCR 来源额外要求：保留 `_mineru/` 原始输出作为人工抽检依据；报告建议用户抽 3-5 行对照原图
- 网页来源额外要求：保留 `_web/` 缓存（JSON/HTML/截图）作为可追溯证据

## 3. 数据来源摘要（报告必填）

每个最终 xlsx 对应写清：

- 来源类型 + 具体位置：PDF 页码 / 网页 URL 与接口名 / `_mineru/` 目录 / 源表 sheet 名
- 哪些字段是回填的（小分、器械排名、资格赛排名），口径是什么
- 缺失字段及原因（来源本来就没有 → 留空标"待核实"，不猜数）
- 过程文件位置（JSON、缓存、OCR 输出、review logs）
