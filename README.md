# sci-paper-translate

一个可被 Agent 安装调用的**文献翻译 Skill**：把论文翻成段落级双语对照，
并让「术语漂移 / 段落漏译 / 数字与引用被改写」由代码判定，而不是靠提示词自律。

## 它做什么

- 抽取：PDF → 带页/栏/坐标锚点的文本块（PyMuPDF，缺失时回退 pypdf / pdftotext）
- 分段：跨栏、跨页续写的段落合并成同一 `pid`，段数可与原文一一核对
- 术语：领域 seed + 本文候选，`glossary.json` 锁定，逐段强制
- 门禁：覆盖、术语、数字、引用、公式占位、否定、长度、残留原文、重复（确定性，无模型参与）
- 产出：`result.json`、`bilingual.md`、`glossary.json`、`qa_report.json`、`bench.json`、`quality.md`

## 用法

```bash
S=scripts/pt.py
python3 $S prepare --case /input/case.json --work /app/work
python3 $S pack    --work /app/work
python3 $S next    --work /app/work      # 反复调用，直到 {"done": true}
python3 $S check   --work /app/work
python3 $S render  --work /app/work --out /app/output
```

离线自检：`python3 scripts/pt.py selftest`（用 examples/ 的最小示例，不需要网络）。

## 目录

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 触发条件、输入输出契约、调用流程、异常处理、限制 |
| `scripts/pt.py` + `scripts/ptlib/` | 抽取 / 分段 / 术语 / 门禁 / 渲染 / 契约适配 |
| `resources/` | 物理·CS·生物三份术语 seed（JSON）、译文风格规则、批次写回格式 |
| `docs/` | USAGE / METHOD / LIMITS / CHANGELOG / DOCKER |
| `examples/` | 离线最小示例（输出标注为示例） |
| `environment/resources.yaml` | 依赖与入口声明 |

## 设计取舍

术语一致性、段落完整性、数字/引用保真这三件事，写在提示词里不可靠，所以做成了
`check` 会失败的门禁。代价是：数字比对是字符级的（`10^3` 与 `1000` 判不一致），
引用按年份集合比较，宁可报警也不放过改写。详见 `docs/LIMITS.md`。
