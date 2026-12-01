# CHANGELOG

## 1.0.0

- 初版：`ingest`（PDF/DOCX/TXT，PyMuPDF 优先，`pdftotext` 回退）、`segment`（页码/栏号/bbox 锚点，
  跨栏跨页接续合并）、`glossary`（seed + 候选 + 锁定 + 一致性检查）、`qa`（9 道确定性门禁）、
  `render`（Markdown / HTML / DOCX / 预览 / result.json）、`contract`（case.json 发现与
  output_contract 适配）。
- 术语 seed：物理/材料 40 条、CS/ML 31 条、生物/化学 34 条。
- 自检：`pt.py selftest` 离线跑通 prepare→pack→check→render，示例 QA 全通过。
- 已知取舍：数字比对为字符级（`10^3` ≠ `1000`）；新增否定只告警不判失败；无 OCR。
