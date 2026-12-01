"""Deterministic QA gates for a bilingual translation.

Every gate is mechanical and reproducible: same input -> same verdict. Gates return
violations with the paragraph id, so the agent can jump straight to the offending
paragraph instead of re-reading the whole paper.
"""
from __future__ import annotations

import re
from collections import Counter

from .util import CJK_RE, CITE_RES, cjk_chars, citations, latin_words, negation_hits, numbers

# Blank citations out before comparing numbers, so years inside (Smith, 2020) are not
# counted as stray numeric differences.
CITE_STRIP = CITE_RES
PLACEHOLDER_RE = re.compile(r"@@[A-Z]+[0-9]+@@")


def _nums(text: str) -> Counter:
    t = (text.replace("（", "(").replace("）", ")")
             .replace("，", ",").replace("；", ";"))
    for rx in CITE_STRIP:
        t = rx.sub(" ", t)
    return Counter(numbers(t))


CAP_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]+")


def _is_identifier_line(src: str) -> bool:
    """Author lists, affiliations and emails are not prose: length/language gates skip them."""
    low = src.lower()
    if "@" in src or "http" in low or "doi:" in low:
        return True
    toks = CAP_WORD_RE.findall(src)
    if len(toks) >= 6:
        caps = sum(1 for w in toks if w[0].isupper())
        return caps / len(toks) > 0.6
    return False


def gate_coverage(paragraphs, tmap) -> dict:
    want = [p["pid"] for p in paragraphs if p.get("translate")]
    have = [pid for pid in tmap if tmap[pid].get("tgt", "").strip()]
    missing = [p for p in want if p not in have]
    extra = [p for p in have if p not in want]
    return {
        "gate": "coverage",
        "passed": not missing and not extra,
        "detail": f"{len(have)}/{len(want)} translatable paragraphs translated",
        "violations": [{"pid": p, "type": "missing_translation"} for p in missing]
                      + [{"pid": p, "type": "unexpected_translation"} for p in extra],
    }


def gate_numbers(paragraphs, tmap) -> dict:
    viol = []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        if not tr:
            continue
        a, b = _nums(p["src"]), _nums(tr)
        if a != b:
            missing = list((a - b).elements())[:8]
            added = list((b - a).elements())[:8]
            viol.append({"pid": p["pid"], "type": "number_mismatch",
                         "missing_in_target": missing, "added_in_target": added})
    return {"gate": "numbers", "passed": not viol,
            "detail": f"{len(viol)} paragraph(s) with numeric mismatch", "violations": viol}


def gate_citations(paragraphs, tmap) -> dict:
    viol = []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        if not tr:
            continue
        a = Counter(citations(p["src"]))
        b = Counter(citations(tr))
        if sum((a - b).values()):
            viol.append({"pid": p["pid"], "type": "citation_missing",
                         "missing": list((a - b).elements())[:8]})
    return {"gate": "citations", "passed": not viol,
            "detail": f"{len(viol)} paragraph(s) lost a citation/float reference",
            "violations": viol}


def gate_placeholders(paragraphs, tmap) -> dict:
    viol = []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        a = Counter(PLACEHOLDER_RE.findall(p["src"]))
        b = Counter(PLACEHOLDER_RE.findall(tr))
        if a != b:
            viol.append({"pid": p["pid"], "type": "placeholder_mismatch",
                         "missing": list((a - b).elements()), "added": list((b - a).elements())})
    return {"gate": "placeholders", "passed": not viol,
            "detail": f"{len(viol)} paragraph(s) with equation placeholder damage",
            "violations": viol}


def gate_negation(paragraphs, tmap) -> dict:
    viol, warnings = [], []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        if not tr:
            continue
        src_neg = negation_hits(p["src"])
        tgt_neg = negation_hits(tr)
        if src_neg and not tgt_neg:
            viol.append({"pid": p["pid"], "type": "negation_dropped",
                         "source_cues": src_neg[:5]})
        elif tgt_neg and not src_neg:
            # Adding an explicit negation can be a legitimate disambiguation, so this
            # is reported for review but does not fail the gate.
            warnings.append({"pid": p["pid"], "type": "negation_added",
                             "target_cues": tgt_neg[:5]})
    return {"gate": "negation", "passed": not viol,
            "detail": f"{len(viol)} dropped negation(s), {len(warnings)} added (review)",
            "violations": viol, "warnings": warnings}


def gate_length(paragraphs, tmap, lo=0.55, hi=3.6) -> dict:
    viol = []
    for p in paragraphs:
        if not p.get("translate") or p["kind"] == "heading":
            continue
        if _is_identifier_line(p["src"]):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        if not tr:
            continue
        sw = max(1, latin_words(p["src"]))
        tc = cjk_chars(tr)
        ratio = tc / sw
        if ratio < lo or ratio > hi:
            viol.append({"pid": p["pid"], "type": "length_outlier",
                         "ratio": round(ratio, 2), "src_words": sw, "tgt_cjk": tc})
    return {"gate": "length", "passed": not viol,
            "detail": f"{len(viol)} paragraph(s) outside {lo}-{hi} CJK/word band",
            "violations": viol}


def gate_residual(paragraphs, tmap, run_words=9) -> dict:
    viol = []
    word_run = re.compile(r"(?:[A-Za-z][A-Za-z'’-]*\s+){%d,}" % run_words)
    for p in paragraphs:
        if not p.get("translate"):
            continue
        if _is_identifier_line(p["src"]):
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt", "")
        if not tr:
            continue
        if tr.strip() == p["src"].strip():
            viol.append({"pid": p["pid"], "type": "untranslated"})
            continue
        if cjk_chars(tr) == 0 and latin_words(p["src"]) > 6:
            viol.append({"pid": p["pid"], "type": "no_target_language"})
            continue
        m = word_run.search(tr)
        if m and cjk_chars(tr) > 20:
            viol.append({"pid": p["pid"], "type": "long_english_run",
                         "sample": m.group(0).strip()[:80]})
    return {"gate": "residual_source", "passed": not viol,
            "detail": f"{len(viol)} paragraph(s) with untranslated source text",
            "violations": viol}


def gate_duplicates(paragraphs, tmap) -> dict:
    seen = {}
    viol = []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = ((tmap.get(p["pid"]) or {}).get("tgt") or "").strip()
        if len(tr) < 40:
            continue
        key = tr
        if key in seen:
            viol.append({"pid": p["pid"], "type": "duplicate_translation",
                         "same_as": seen[key]})
        else:
            seen[key] = p["pid"]
    return {"gate": "duplicates", "passed": not viol,
            "detail": f"{len(viol)} duplicated paragraph translation(s)", "violations": viol}


def gate_sections(paragraphs) -> dict:
    order = []
    for p in paragraphs:
        if p["kind"] == "heading" and p.get("section"):
            if not order or order[-1] != p["section"]:
                order.append(p["section"])
    return {"gate": "section_map", "passed": True,
            "detail": f"{len(order)} section heading(s) detected",
            "violations": [], "sections": order}


def run_all(paragraphs, tmap, term_result) -> dict:
    gates = [
        gate_coverage(paragraphs, tmap),
        gate_numbers(paragraphs, tmap),
        gate_citations(paragraphs, tmap),
        gate_placeholders(paragraphs, tmap),
        gate_negation(paragraphs, tmap),
        gate_length(paragraphs, tmap),
        gate_residual(paragraphs, tmap),
        gate_duplicates(paragraphs, tmap),
        gate_sections(paragraphs),
    ]
    term_gate = {
        "gate": "terms",
        "passed": not term_result["violations"],
        "detail": term_result["stats"],
        "violations": term_result["violations"][:200],
    }
    gates.insert(1, term_gate)

    hard = [g for g in gates if not g["passed"]]
    total_viol = sum(len(g["violations"]) for g in hard)
    return {
        "passed": not hard,
        "failed_gates": [g["gate"] for g in hard],
        "violation_count": total_viol,
        "gates": gates,
        "term_stats": term_result["stats"],
        "term_drift": term_result.get("drift", [])[:50],
    }
