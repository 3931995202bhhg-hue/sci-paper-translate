"""Deterministic quality metrics for one translated case.

These are the numbers a reviewer can re-derive from artifacts alone — no model, no
judgement: coverage, locked-term adherence, and the fidelity rates the QA gates enforce.
They exist so "it works better" is a measurement, not a claim.
"""
from __future__ import annotations

from .glossary import _hit
from .util import cjk_chars, latin_words


def _rate(num, den):
    return round(num / den, 4) if den else None


def compute(paragraphs, tmap, glossary_rows, qa_report) -> dict:
    want = [p for p in paragraphs if p.get("translate")]
    translated = [p for p in want if (tmap.get(p["pid"]) or {}).get("tgt", "").strip()]
    locked = [g for g in glossary_rows if g.get("locked") and g.get("tgt")]

    applicable = 0
    adhered = 0
    for p in translated:
        tgt = (tmap.get(p["pid"]) or {}).get("tgt", "")
        for g in locked:
            if not _hit(p["src"], g["src"]):
                continue
            applicable += 1
            variants = [v.strip() for v in str(g["tgt"]).split("/") if v.strip()]
            if any(v in tgt for v in variants):
                adhered += 1

    gates = {g["gate"]: g for g in (qa_report.get("gates") or [])}

    def fidelity(gate_name):
        g = gates.get(gate_name)
        if not g:
            return None
        viol = len(g.get("violations") or [])
        return _rate(max(0, len(translated) - viol), len(translated))

    ratios = []
    for p in translated:
        tgt = (tmap.get(p["pid"]) or {}).get("tgt", "")
        w = max(1, latin_words(p["src"]))
        ratios.append(cjk_chars(tgt) / w)
    avg_ratio = round(sum(ratios) / len(ratios), 3) if ratios else None

    coverage = _rate(len(translated), len(want))
    term_adherence = _rate(adhered, applicable) if applicable else None
    metrics = {
        "paragraphs_total": len(paragraphs),
        "translatable": len(want),
        "translated": len(translated),
        "coverage": coverage,
        "term_checks": applicable,
        "term_adherence": term_adherence,
        "number_fidelity": fidelity("numbers"),
        "citation_fidelity": fidelity("citations"),
        "negation_fidelity": fidelity("negation"),
        "untranslated_paragraphs": len(want) - len(translated),
        "avg_cjk_per_source_word": avg_ratio,
        "qa_passed": bool(qa_report.get("passed")),
        "qa_failed_gates": qa_report.get("failed_gates") or [],
    }

    parts = []
    if coverage is not None:
        parts.append((coverage, 0.40))
    for key in ("term_adherence", "number_fidelity", "citation_fidelity", "negation_fidelity"):
        if metrics[key] is not None:
            parts.append((metrics[key], 0.15))
    if parts:
        total_w = sum(w for _, w in parts)
        metrics["composite"] = round(sum(v * w for v, w in parts) / total_w, 4)
    else:
        metrics["composite"] = 0.0
    return metrics


def to_markdown(metrics, case_id) -> str:
    def fmt(v):
        return "n/a" if v is None else (f"{v:.1%}" if isinstance(v, float) and v <= 1 else str(v))

    rows = [
        ("覆盖率（可译段中已译）", fmt(metrics.get("coverage"))),
        ("术语遵守率（锁定术语）", fmt(metrics.get("term_adherence"))),
        ("数字保真率", fmt(metrics.get("number_fidelity"))),
        ("引用保真率", fmt(metrics.get("citation_fidelity"))),
        ("否定保真率", fmt(metrics.get("negation_fidelity"))),
        ("未译段落数", str(metrics.get("untranslated_paragraphs"))),
        ("平均中文字/英文词", str(metrics.get("avg_cjk_per_source_word"))),
        ("QA 全部通过", "是" if metrics.get("qa_passed") else "否"),
        ("综合指标", fmt(metrics.get("composite"))),
    ]
    body = "\n".join(f"| {k} | {v} |" for k, v in rows)
    return (f"# 质量自评 · {case_id}\n\n"
            "以下数值可由产物直接复算（脚本 `pt.py bench`），不含模型主观判断。\n\n"
            f"| 指标 | 值 |\n|---|---|\n{body}\n")
