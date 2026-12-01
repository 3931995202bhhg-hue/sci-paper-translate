# 使用说明（USAGE）

## 1. 安装

Skill 目录可直接放到 Agent 的 skills 路径下（平台约定 `/skills/weekly-skill`）：

```bash
git clone <repo> sci-paper-translate     # 或直接解压发布包
cp -r sci-paper-translate/ /skills/weekly-skill/
python3 -m pip install -r /skills/weekly-skill/requirements.txt   # pymupdf / python-docx / pypdf
python3 /skills/weekly-skill/scripts/pt.py doctor                 # 确认依赖
```

可选：`libreoffice`（把 DOCX 渲染成 PDF/PNG 预览）、`poppler-utils`（无 PyMuPDF 时的回退抽取器）。

## 2. 输入要求

- `case.json`：任意结构，关键是能指向论文文件。脚本会递归查找所有 `.pdf/.docx/.txt/.md`
  字段值；没有 `output_contract` 也能跑（结果里 `output_contract.declared` 为空）。
- `task.md`：任务说明，可选；会被读进 `work/case.json` 供 Agent 参考。
- 论文本身：优先 PDF；扫描件（无文本层）会被判 `partial` 而不是编造内容。

## 3. 一次完整调用

```bash
S=/skills/weekly-skill/scripts/pt.py
python3 $S prepare --case /input/case.json --work /app/work
python3 $S pack    --work /app/work --batch-size 8
#  Agent 逐批翻译：读 /app/work/batches/batch_NNN.json
#                   写 /app/work/translations/batch_NNN.json
python3 $S check   --work /app/work        # 非 0 退出 = 必须修
python3 $S render  --work /app/work --out /app/output
```

产物：

```
/app/output/result.json        结构化结果（含 output_contract 逐字段状态）
/app/output/bilingual.md       段落级双语对照
/app/output/bilingual.html     自包含 HTML（无依赖，可浏览器查看）
/app/output/bilingual.docx     Word 版（可批注）
/app/output/glossary.json       锁定术语表
/app/output/qa_report.json     门禁明细
/app/output/preview/*.png      预览（有 LibreOffice 时）
```

## 4. 最小调用示例（示例，非正式案例结果）

`examples/` 是离线最小示例，用 `pt.py selftest` 可一键复现：

```bash
python3 /skills/weekly-skill/scripts/pt.py selftest
```

输入：`examples/case_example.json` + `examples/example_paper.txt`（4 段英文）

输出（节选自 `output/bilingual.md`，**示例数据**）：

| # | 原文 | 译文 | 依据 |
|---|---|---|---|
| p0001 | Phase transitions in two-dimensional systems are governed by … [12]. | 二维体系中的相变由热涨落与序参量拓扑之间的相互作用所决定…… [12]。 | 术语按 glossary 锁定；数字与引用原样保留 |
| p0003 | The transition is not accompanied by a latent heat … | 该相变不伴随潜热，这表明它是连续相变，而非一阶相变。 | 原文 not 用「不伴随」显式保留 |

对应 `result.json` 的关键字段（示例）：

```json
{
  "case_id": "example-001",
  "status": "success",
  "translation": {"translatable": 4, "translated": 4, "coverage": 1.0, "glossary_locked": 5},
  "qa": {"passed": true, "failed_gates": [], "violation_count": 0},
  "output_contract": {"declared": {"bilingual_markdown": "…"}, "missing": [], "field_status": {"bilingual_markdown": "filled_from:bilingual_markdown"}}
}
```

## 5. 阅读产物

- 先看 `result.json` 的 `status` 与 `qa.passed`；`status=partial` 时看 `unresolved`。
- `bilingual.md`/`.html` 中每段左上角有 `pNNNN` 与 `p<页>c<栏>`，据此可回原文定位。
- `qa_report.json` 的每条违规都带 `pid`，可直接跳段修改。
- `glossary.json` 的 `locked=1` 表示强制译名；改术语要改这里再重跑 `check`。

## 6. 常见操作

| 目的 | 命令 |
|---|---|
| 换一批术语（自备表） | `prepare --glossary my_terms.tsv`（格式：`原文<TAB>译名<TAB>词性<TAB>备注`） |
| 批次更小（长文/上下文紧张） | `pack --batch-size 4` |
| 只看不判卷 | `check --soft` |
| 重新渲染 | 改 `translations/*.json` 后重跑 `check` + `render` |
| 指定论文（case 里有多个文件） | `prepare --paper path/to/paper.pdf` |
