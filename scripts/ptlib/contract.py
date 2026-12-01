"""Case contract handling: read case.json, find inputs, honour output_contract.

The platform's cases are not visible to us at authoring time, so this module never
assumes a fixed schema: it discovers the paper file, reads whatever `output_contract`
the case declares, and reports per-field status (filled / not_applicable / missing).
"""
from __future__ import annotations

import re
from pathlib import Path

from .util import read_json, read_text

PAPER_SUFFIXES = {".pdf", ".docx", ".doc", ".txt", ".md"}
CONTRACT_KEYS = {"output_contract", "outputContract", "contract", "expected_output",
                 "expected_outputs", "required_fields"}


def _walk_paths(node, base: Path, acc: list, depth=0):
    if depth > 6:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, str) and Path(v).suffix.lower() in PAPER_SUFFIXES:
                p = Path(v)
                acc.append({"key": k, "path": p if p.is_absolute() else (base / p)})
            else:
                _walk_paths(v, base, acc, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk_paths(v, base, acc, depth + 1)


def discover_case(case_path) -> dict:
    case_path = Path(case_path)
    raw = read_json(case_path, default={}) or {}
    base = case_path.parent
    found = []
    _walk_paths(raw, base, found)
    inputs = []
    for item in found:
        p = item["path"]
        if p.exists():
            inputs.append({"key": item["key"], "path": str(p), "name": p.name,
                           "size": p.stat().st_size})
    if not inputs:
        for p in sorted(base.rglob("*")):
            if p.is_file() and p.suffix.lower() in PAPER_SUFFIXES and p != case_path:
                inputs.append({"key": "scan", "path": str(p), "name": p.name,
                               "size": p.stat().st_size})

    contract = None
    for k in CONTRACT_KEYS:
        if isinstance(raw.get(k), (dict, list)):
            contract = raw[k]
            break

    case_id = (raw.get("case_id") or raw.get("caseId") or raw.get("id")
               or raw.get("case") or case_path.stem)
    task_md = None
    for cand in (base / "task.md", base / "TASK.md", base / "task.txt"):
        if cand.exists():
            task_md = cand
            break

    return {
        "case_id": str(case_id),
        "case_path": str(case_path),
        "raw": raw,
        "inputs": inputs,
        "contract": contract,
        "task_md": str(task_md) if task_md else None,
        "task_text": read_text(task_md)[:4000] if task_md else "",
        "language": raw.get("target_language") or raw.get("targetLanguage") or "zh-CN",
    }


def normalize_contract(contract) -> list:
    """-> [{field, description, type, required}]"""
    out = []
    if isinstance(contract, dict):
        items = contract.items()
    elif isinstance(contract, list):
        items = [(str(i), v) for i, v in enumerate(contract)]
    else:
        return out
    for field, spec in items:
        if isinstance(spec, dict):
            out.append({
                "field": field,
                "description": str(spec.get("description") or spec.get("desc") or ""),
                "type": str(spec.get("type") or ""),
                "required": bool(spec.get("required", True)),
            })
        else:
            out.append({"field": field, "description": str(spec), "type": "", "required": True})
    return out


def extract_questions(task_text: str, limit: int = 20) -> list:
    """Pull explicit questions out of task.md.

    The fixed cases may ask for Q&A/extraction on top of translation; answering them is
    optional, but silently ignoring them would be dishonest coverage, so they are listed.
    """
    out = []
    if not task_text:
        return out
    for i, line in enumerate(task_text.splitlines(), 1):
        s = line.strip()
        if len(s) < 8:
            continue
        looks_q = (s.endswith("?") or s.endswith("？")
                   or re.match(r"^(?:Q\d+[:：.]?|问[:：]|\d+[.)、])\s*", s) is not None)
        if not looks_q:
            continue
        cleaned = re.sub(r"^(?:Q\d+[:：.]?|问[:：]|\d+[.)、])\s*", "", s).strip()
        if len(cleaned) >= 6:
            out.append({"q": cleaned, "line": i})
        if len(out) >= limit:
            break
    return out


ALIASES = {
    "case_id": ["case_id", "caseid", "id"],
    "bilingual_markdown": ["bilingual_markdown", "bilingual_md", "translation_md", "bilingual"],
    "bilingual_docx": ["bilingual_docx", "translation_docx", "docx", "document"],
    "glossary": ["glossary", "terms", "glossary_tsv", "term_table"],
    "qa_report": ["qa_report", "qa", "check_report", "validation"],
    "paragraphs": ["paragraphs", "segments", "paragraph_count", "alignment"],
    "status": ["status", "run_status"],
}


def fill_contract(contract_fields, values: dict) -> dict:
    filled, missing, statuses = {}, [], {}
    for cf in contract_fields:
        name = cf["field"]
        value, matched = None, None
        if name in values:
            value, matched = values[name], name
        else:
            low = name.lower()
            for canon, aliases in ALIASES.items():
                if low in aliases and canon in values:
                    value, matched = values[canon], canon
                    break
        if value is not None:
            filled[name] = value
            statuses[name] = f"filled_from:{matched}"
        else:
            missing.append(name)
            statuses[name] = "not_produced_by_this_pipeline"
    return {"declared": {cf["field"]: cf["description"] for cf in contract_fields},
            "filled": filled, "missing": missing, "field_status": statuses}
