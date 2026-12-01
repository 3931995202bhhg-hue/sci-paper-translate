---
name: sci-paper-translate
description: "Translate a scientific paper (PDF/DOCX/TXT) into a paragraph-aligned bilingual document with a locked glossary and a machine-checked QA report. Trigger when asked to 文献翻译, translate a paper, 论文翻译, 双语对照, 术语一致性, translate a PDF into Chinese, produce 逐段对照译文, verify a translation against the source, or when a case provides /input/case.json with a paper and expects /app/output/result.json. Deterministic scripts do extraction, segmentation with page/column anchors, glossary locking and numeric/citation/negation/equation checks; the agent only writes translations, then must pass `pt.py check`."
---

# sci-paper-translate

把一篇科研文献翻成**可核验的段落级双语对照**，而不是一段“大致意思”。

核心主张：翻译质量里最容易出错的三件事——术语漂移、段落漏译、数字/引用/否定被改写——
不靠提示词保证，而是靠**可执行的检查**拦住。Agent 负责理解与写作，脚本负责
定位、锁定与判卷。

## 什么时候用它

- 输入是 `/input/case.json`（+ `task.md`），里面有 PDF/DOCX/TXT 论文，要求翻译/双语对照/术语表；
- 用户直接给一篇论文说「翻成中文」「做双语对照」「术语要统一」「译文要能回查原文」。

不适用：纯图片扫描件且无 OCR（本 skill 会明确报 partial，不会臆造内容）；
文学/广告类自由文本（本 skill 为科技文献的术语与数字保真而设计）。

## 输入与输出

**输入（平台约定）**

| 路径 | 说明 |
|---|---|
| `/input/case.json` | 案例定义。论文路径字段任意命名，脚本会递归发现 `.pdf/.docx/.txt/.md`；`output_contract` 字段被原样尊重 |
| `/input/task.md` | 任务说明（可选，脚本会把前 4000 字读进 `work/case.json`） |
| 论文文件 | PDF / DOCX / TXT |

**输出（固定）**

| 路径 | 内容 |
|---|---|
| `/app/output/result.json` | 结构化结果：`case_id`、`status`、逐段证据锚点、术语统计、QA 门禁、未解决项、变更记录；`output_contract` 中声明的字段**既在 `output_contract.filled` 里，也提升到顶层同名键**（无法产出的字段置 `null` 并在 `field_status` 说明原因） |
| `/app/output/bilingual.md` | 段落级双语对照（`pid + 页/栏锚点`），含术语表与 QA 明细 |
| `/app/output/bilingual.docx` | 同上，Word 版（便于人工批注） |
| `/app/output/glossary.json` | 锁定术语表（原文、译名、出现次数、依据） |
| `/app/output/qa_report.json` | 每道门禁的通过情况与逐条违规（`pid` 可定位） |
| `/app/output/bench.json` + `quality.md` | 质量自评：覆盖率、术语遵守率、数字/引用/否定保真率、综合指标。全部由产物复算，不含模型主观判断 |
| `/app/output/preview/*.png` | DOCX 渲染预览：优先 LibreOffice，缺省时用 PyMuPDF 把 `bilingual.html` 流式排版成 PDF 再转 PNG（`result.preview.engine` 写明实际引擎） |

## 调用流程（5 条命令）

```bash
S=/skills/weekly-skill/scripts/pt.py
python3 $S doctor                                  # 1. 探测运行时能力（缺库会明示）
python3 $S prepare --case /input/case.json --work /app/work   # 2. 抽取+分段+术语候选
python3 $S pack    --work /app/work                # 3. 生成翻译批次（默认 ≤10 段 / ≤12000 字符）
#    4. 逐批翻译：读 batches/batch_NNN.json，写 translations/batch_NNN.json
#       若 prepare 生成了 questions.json，把问答写进 work/answers.json（可选但建议）
python3 $S check   --work /app/work                # 5. 判卷；非 0 退出即必须修
python3 $S bench   --work /app/work --out /app/output   # 6. 质量自评（确定性指标）
python3 $S render  --work /app/work --out /app/output
```

第 4 步是本 skill 唯一需要模型的地方，输出格式见 `/app/work/TRANSLATION_FORMAT.md`
（或 `resources/translation_format.md`）。每个 batch 必须返回**与输入等量同序**的
`pid`，字段为 `pid / tgt / terms / rationale / uncertain`。

### 预算纪律（先记住这条）

**翻译完成度高于一切。** 先把所有 batch 译完并写出 `translations/*.json`，再做别的；
不要为了“看看效果”去重复读 PDF、重复跑 prepare，也不要在中途反复渲染。

`check` 的退出码只反映**保真度**（术语/数字/引用/否定/公式/重复）；未译段落会显示为
`coverage INCOMPLETE` 但**不会**让命令失败——那是“还没译”，不是“译错了”。
看到 `INCOMPLETE` 就去译剩下的批次；看到 `fidelity FAIL` 才回头改被点名的 `pid`。

**循环规则**：`check` 失败 → 只改被点名的 `pid` → 重跑 `check`，直到通过或确认无法修正
（无法修正的项写进 `result.unresolved`，状态降为 `partial`，不要伪造通过）。

### 预算与批次（重要）

平台给每个案例 64 次模型请求、900 秒、单次回复 16384 token。一批的翻译大致需要
「1 次读批次 + 1 次写译文」= 2 次请求，因此：

| 论文规模 | 批次（默认参数） | 请求估算 | 建议 |
|---|---|---|---|
| ≤ 2 页 | 1–2 | 4–6 | 直接全译 |
| 5–10 页 | 4–8 | 10–18 | 直接全译 |
| 15–20 页 | 12–18 | 26–38 | 直接全译，别加其他工具调用 |
| > 25 页 | 25+ | 50+ | 先译摘要/引言/方法/结果/结论，其余标 `unresolved` |

时间紧时**不要**用超大 batch 硬塞：单批超过 ~4000 汉字容易触发 16k 输出上限而被截断，
截断会在 `coverage`/`length` 门禁上暴露。超长论文用 `pack --target-batches 20` 让批次自动变宽
（保持段落顺序与术语表不变），把请求数压到预算内。参数：`pack --batch-size 12 --batch-chars 16000`。

## 关键方法

### 1. 锚点先行：段落不靠“看起来像一段”
`ingest` 用 PyMuPDF 取视觉块（含 bbox、字号、粗体），判栏（单/双栏）、剔除页眉页脚与页码；
`segment` 再按阅读顺序合并成段，并处理两类致命情况：

- **跨栏/跨页接续**：上一块位于栏尾且未结句、下一块位于下一栏/页首且小写开头 → 合并为**同一 pid**，
  并在 `continued_from` 记录来源。这样原文段数 = 译文条数，漏段会被 `coverage` 门禁当场抓住。
- **伪断句**：`et al.`、`Fig.`、`Eq.` 等缩写不当作句末，避免把一段切成两段。

每段携带 `page_start/page_end/col_start/bbox/src_offset`，译文永远能指回原文坐标。

### 2. 术语表是真约束，不是提示
`glossary.json` 中 `locked=1` 的条目由 `check` 逐段强制：

- 原文出现该术语 → 译文**必须**含锁定译名，否则报 `missing_locked_term`；
- Agent 在 `terms` 里声明的译名与锁定值不一致 → 报 `declared_differs_from_locked`。

术语表来源：三份领域 seed（物理/材料、CS/ML、生物/化学，共 100+ 条，随包提供）
+ 从本文抽取的候选（缩写、复合名词、高频名词短语，带首次出现句作为依据）。

### 3. 数字、引用、公式、否定：逐段比对
`qa.py` 的门禁全部是确定性的：

**质量自评（`bench`）** 把这些门禁结果折算成可比较的数字（coverage、term_adherence、
number_fidelity、citation_fidelity、negation_fidelity、composite），随包提交；
评审不必信任自述，直接复算即可。这是「使用增益可验证」这一项的证据来源。

| 门禁 | 判据 |
|---|---|
| coverage | 可译段集合 = 已译段集合，多一段少一段都失败 |
| terms | 锁定术语缺失 / 声明漂移 |
| numbers | 去引用后的数字多重集必须相等（`3.5` 不能变成 `三点五`） |
| citations | `[12]`、`(Smith et al., 2020)`、`Fig. 3`、`Eq. (4)` 计数不得减少 |
| placeholders | `@@EQn@@` 公式占位符必须原样往返 |
| negation | 原文有否定而译文没有（或反之）即失败 |
| length | 译文字数/原文字数落在 0.55–3.6，捕捉空译与重复译 |
| residual_source | 整段未译、或整段无目标语言、或大段英文残留 |
| duplicates | 两段译文完全相同（>40 字）即失败 |

### 4. 批量翻译，上下文受控
`pack` 按段切批（默认 8 段），每批携带：样式规则、锁定术语表、上一段尾 300 字、下一段首 300 字。
长文不会一次塞进上下文，也就不会因为“记不住前面术语”而漂移——术语一致性由表承担，不靠记忆。

## 异常处理（明确写出，不假装成功）

| 情况 | 行为 |
|---|---|
| PDF 无文本层 / 纯扫描 | 先尝试 OCR（`tesseract` 在 PATH 上时）：逐页渲染 200dpi 识别，识别页记入 `meta.ocr_pages`；OCR 也不可用或识别为空时 `result.status=partial`，`unresolved` 列出页码，不猜内容 |
| 公式为图片、表格为图片 | 记为不可译区域，保留位置说明；`unresolved` 标注需人工处理 |
| 参考文献 | 默认不译，原样保留并在表中标注「文献条目未译，保持原样」 |
| 单栏/双栏混排 | 按页判栏，`columns` 记录在 `source` 中；异常页在 `unresolved` 提示 |
| `case.json` 无 `output_contract` | 仍输出固定字段，`output_contract.declared` 为空、`field_status` 为空表 |
| 语言混杂 | 非目标语言片段保留原文并 `uncertain=true` |
| 依赖缺失 | `doctor` 明确报告缺哪个库；无 PyMuPDF 时回退 `pdftotext`，再失败则 partial |

## 自查

```bash
python3 $S selftest     # 用随包示例跑通 prepare→pack→check→render（离线，无需网络）
python3 $S doctor       # 依赖与渲染器能力
```

`selftest` 通过意味着管线本身可用；它**不是**案例结果，示例译文已在文件名与内容中标注为示例。

## 目录结构

```
SKILL.md
scripts/pt.py                 CLI：doctor / prepare / pack / check / render / selftest
scripts/ptlib/ingest.py       PDF/DOCX/TXT → 带 bbox 的视觉块
scripts/ptlib/segment.py      块 → 带锚点段落（跨栏/跨页合并）
scripts/ptlib/glossary.py     候选抽取、锁定表、一致性检查
scripts/ptlib/qa.py           9 道确定性门禁
scripts/ptlib/render.py       双语 md/docx、预览、result.json
scripts/ptlib/contract.py     case.json 发现与 output_contract 适配
resources/*.json               领域术语 seed
resources/style_zh.md         译文风格规则
resources/translation_format.md  批次写回格式
examples/                     最小示例（示例输出，非正式案例结果）
docs/USAGE.md docs/METHOD.md docs/LIMITS.md
```

## 限制

1. 不做 OCR：扫描件、图片公式只报 partial，不猜。
2. 分段的句末判断是启发式，`et al.` 之外的长缩写可能误切（`coverage` 仍能保证不漏段）。
3. 术语表覆盖依赖 seed + 本文候选；领域越偏，需要 Agent 补的记录越多（`source=agent`）。
4. 数字比对是字符级，`10^3` 与 `1000` 这类等价改写会被判为不一致（有意保守）。
5. DOCX 预览需要 LibreOffice；缺失时只产出 md/docx 并显式说明。
