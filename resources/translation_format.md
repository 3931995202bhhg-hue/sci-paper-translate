# 译文写回格式（TRANSLATION_FORMAT）

`pt.py pack` 会为每个批次生成 `batches/batch_NNN.json`，其中 `output_path` 指向
你必须写出的文件（通常是 `translations/batch_NNN.json`）。

## 输入批次

```json
{
  "batch": 0,
  "output_path": "/app/work/translations/batch_000.json",
  "style_brief": "…翻译规则…",
  "glossary": [{"src": "phase transition", "tgt": "相变"}, …],
  "items": [
    {
      "pid": "p0001",
      "kind": "body",
      "section": "Introduction",
      "page": 1,
      "col": 0,
      "src": "Phase transitions … [12].",
      "context_prev": "…上一段末尾 300 字…",
      "context_next": "…下一段开头 300 字…"
    }
  ]
}
```

## 输出（写到 `output_path`）

```json
{
  "batch": 0,
  "items": [
    {
      "pid": "p0001",
      "tgt": "该段中文译文。",
      "terms": {"phase transition": "相变"},
      "rationale": "一句话说明译法依据（术语来源、句式调整、存疑点）。",
      "uncertain": false
    }
  ]
}
```

## 硬性要求

| 项 | 规则 |
|---|---|
| 覆盖 | `items[].pid` 必须与该批次输入**完全一致**（不增、不减、不重排） |
| 术语 | `glossary` 中每个条目都必须逐字出现在对应段译文中；`terms` 只填本段实际用到的 |
| 数字 | 阿拉伯数字、单位、百分号原样保留 |
| 引用 | `[12]`、`(Smith et al., 2020)`、`Fig. 3`、`Eq. (4)` 原样保留 |
| 公式占位符 | `@@EQn@@` 必须原样出现 |
| 否定 | 原文否定必须在译文中显式出现 |
| 存疑 | `uncertain=true` + `rationale` 写原因，不要臆测 |

## 允许的简化

`items` 也可省略 `rationale`（渲染时留空），但不推荐——「可核验」评分看的就是这一列。
