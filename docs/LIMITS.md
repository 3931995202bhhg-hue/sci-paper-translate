# 限制与失败处理（LIMITS）

## 不做什么

1. **不做 OCR**。PDF 无文本层时，`ingest` 会报告 `pages_without_text`，`status=partial`，
   页码写进 `unresolved`。不猜测扫描件内容，也不假装翻译成功。
2. **不翻译参考文献条目**。默认原样保留并标注「文献条目未译，保持原样」，
   理由是书目信息按原文检索更有用；如需翻译，把 `kind=reference` 改为可译即可。
3. **不改写原文**。译文不对原文做「大意概括」；`length` 门禁会拦下过度压缩。

## 已知薄弱点

| 薄弱点 | 表现 | 兜底 |
|---|---|---|
| 句末启发式 | 少见的缩写（如 `viz.`）可能造成误切 | `coverage` 仍保证不漏段；`segments.md` 可人工核对 |
| 数字比对是字符级 | `10^3` 与 `1000`、`0.5` 与 `1/2` 判不一致；百分号不参与比较 | 有意保守：宁可报警也不放过改写；`%` 不单独校验，因为「7.7% point」正译为「7.7 个百分点」会丢掉 `%` |
| 引用比对以年份为锚 | 作者-年份引用按括号内年份集合比较：`（Cloze task; Taylor, 1953）` 仍算命中 Taylor 1953；但同一年份的另一篇文献被替换时无法发现 | `[12]` 这类编号引用仍是精确字符串；整组引用被删除必被抓到 |
| 标识行豁免 | 作者列表、机构、邮箱、DOI 行不参与 `length` 与 `residual_source` 门禁 | 依据「≥60% 词首大写」或含 `@`/`http`/`doi:` 判定；误判只会放松检查，不会导致失败 |
| 中文否定词表 | 只覆盖常见否定词与已排除的对比句式 | 新增否定只告警；丢弃否定必失败 |
| 术语候选依赖频次 | 只出现 1–2 次的专业术语可能不进候选 | Agent 可自行补行（`source=agent`）并锁定 |
| 双栏判定 | 极窄栏、三栏、图文混排页可能判错 | 每页独立判栏；异常页体现在 `segments.md` 与 `columns` |
| 公式为图片 | 无法抽取，公式区域丢失 | `unresolved` 明确标注，需人工补 |
| 预览渲染 | 无 LibreOffice 时用 PyMuPDF 把 `bilingual.html` 排版成 PDF 再转 PNG；两者都不可用时才缺预览 | `result.preview.engine` 与 `notes` 写明实际引擎与原因，不伪造预览 |
| 任务问题 | `task.md` 里的问题由启发式抽取（问号/编号/Q:），问答应写 `work/answers.json` | 未回答的问题进入 `result.unresolved` 并把状态降为 `partial`；不做自由发挥式作答 |

## 异常处置约定

| 情况 | 行为 | 状态 |
|---|---|---|
| `case.json` 找不到论文 | `prepare` 非 0 退出并列出已发现的输入 | failed |
| 论文全是图片 | 0 段，`prepare` 报错提示可能为扫描件 | failed |
| 部分页无文本层 | 其余页正常翻译 | partial |
| 依赖缺失（无 PyMuPDF） | 回落 `pdftotext`；仍缺则 partial | partial |
| `check` 不通过且无法修正 | 保留问题段落原样 + `unresolved` 记录 | partial |
| 译文含存疑译法 | `uncertain=true`，渲染时保留依据说明 | success/partial |

## 维护

- 术语 seed 在 `resources/glossary_seed_*.json`，直接追加行即可（格式见文件头注释）。
- 新增门禁：在 `ptlib/qa.py` 写 `gate_xxx(paragraphs, tmap)`，并加入 `run_all` 的 gates 列表。
- 判定规则变更请同步 `docs/METHOD.md` 的门禁表，否则文档与实现会脱节。
- 版本记录见 `docs/CHANGELOG.md`。
