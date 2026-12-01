"""Glossary: candidate extraction, locked term table, and executable consistency check.

The point of this module is that term consistency is *checked by code*, not requested
in a prompt: once a row is locked, any paragraph whose source contains that term must
contain the locked rendering, otherwise `check` fails and the agent must fix it.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .util import read_json, read_text, write_json

STOP = {
    "the", "of", "and", "in", "to", "for", "on", "with", "as", "by", "at", "from",
    "that", "this", "these", "those", "we", "our", "it", "its", "is", "are", "was",
    "were", "be", "been", "has", "have", "had", "can", "may", "which", "such", "than",
    "using", "used", "use", "based", "shown", "figure", "table", "fig", "eq", "also",
}
ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,6}(?:-[A-Z0-9]{1,6})?\b")
MULTI_CAP_RE = re.compile(
    r"\b(?:[A-Z][a-z]{2,}|[A-Z]{2,})(?:\s+(?:of|the|and|for|in|on|with|a|an|to))?"
    r"(?:\s+(?:[A-Z][a-z]{2,}|[A-Z]{2,})){1,3}\b"
)
NOUNISH_RE = re.compile(
    r"(?:tion|sion|ment|ity|ness|ance|ence|ics|ology|ography|ase|ase|in|ine|ide|"
    r"on|ic|al|ary|ator|esis|osis|ium|ene|ane|yne)$"
)
WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
TEAM_RE = re.compile(r"\b(?:Figure|Fig|Table|Eq|Section|Ref|Appendix)\b")


def _sentences(text: str):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def extract_candidates(paragraphs, limit: int = 120) -> list:
    """Heuristic term candidates with occurrences, first evidence and example."""
    text_by_pid = {p["pid"]: p["src"] for p in paragraphs if p.get("translate")}
    joined = "\n".join(text_by_pid.values())
    cands = {}

    def add(term, pid, sentence, kind):
        key = term.strip()
        if len(key) < 2 or key.lower() in STOP:
            return
        rec = cands.setdefault(key, {
            "src": key, "count": 0, "kind": kind,
            "first_pid": pid, "evidence": sentence[:220],
        })
        rec["count"] += 1
        if rec["kind"] != "seed" and kind == "acronym":
            rec["kind"] = "acronym"

    for pid, text in text_by_pid.items():
        for sent in _sentences(text):
            for m in ACRONYM_RE.findall(sent):
                if len(m) > 1 and m.lower() not in STOP:
                    add(m, pid, sent, "acronym")
            for m in MULTI_CAP_RE.findall(sent):
                add(m, pid, sent, "phrase")

    # noun-ish n-grams by frequency
    grams = Counter()
    gram_first = {}
    for pid, text in text_by_pid.items():
        words = WORD_RE.findall(text)
        low = [w.lower() for w in words]
        for n in (2, 3):
            for i in range(len(low) - n + 1):
                span = low[i:i + n]
                if span[0] in STOP or span[-1] in STOP:
                    continue
                if not NOUNISH_RE.search(span[-1]):
                    continue
                key = " ".join(span)
                grams[key] += 1
                gram_first.setdefault(key, (pid, text, " ".join(words[i:i + n])))
    for key, count in grams.items():
        if count < 3:
            continue
        pid, text, surface = gram_first[key]
        sent = next((s for s in _sentences(text) if key in s.lower()), text[:200])
        cands.setdefault(surface, {
            "src": surface, "count": count, "kind": "noun_phrase",
            "first_pid": pid, "evidence": sent[:220],
        })

    rows = sorted(cands.values(), key=lambda r: (-r["count"], -len(r["src"])))
    out, seen = [], set()
    for r in rows:
        k = r["src"].lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
        if len(out) >= limit:
            break
    return out


def load_seed(paths) -> dict:
    """Seed file: .json ({"terms":[{src,tgt,pos,note}]}) or legacy TSV src<TAB>tgt<TAB>pos<TAB>note."""
    seed = {}
    for path in paths:
        p = Path(path)
        if not p.exists():
            continue
        if p.suffix.lower() == ".json":
            data = read_json(p, default={}) or {}
            items = data.get("terms", data) if isinstance(data, dict) else data
            for it in items or []:
                if isinstance(it, dict):
                    src, tgt = it.get("src"), it.get("tgt")
                    pos = it.get("pos", "")
                elif isinstance(it, (list, tuple)) and len(it) >= 2:
                    src, tgt = it[0], it[1]
                    pos = it[2] if len(it) > 2 else ""
                else:
                    continue
                if not src or not tgt:
                    continue
                seed[str(src).lower()] = {
                    "src": str(src), "tgt": str(tgt), "pos": str(pos or ""),
                    "source": f"seed:{p.stem}", "locked": 1,
                }
            continue
        for line in read_text(p).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [x.strip() for x in line.split("\t")]
            if len(parts) < 2 or not parts[0] or not parts[1]:
                continue
            seed[parts[0].lower()] = {
                "src": parts[0], "tgt": parts[1],
                "pos": parts[2] if len(parts) > 2 else "",
                "source": f"seed:{p.stem}",
                "locked": 1,
            }
    return seed


def build_glossary(paragraphs, seed: dict, limit: int = 120) -> list:
    cands = extract_candidates(paragraphs, limit=limit)
    rows, used_seed = [], set()
    for c in cands:
        key = c["src"].lower()
        if key in seed:
            row = dict(seed[key])
            row.update({"count": c["count"], "first_pid": c["first_pid"],
                        "evidence": c["evidence"], "kind": c["kind"]})
            used_seed.add(key)
        else:
            row = {"src": c["src"], "tgt": "", "pos": "", "source": "candidate",
                   "locked": 0, "count": c["count"], "first_pid": c["first_pid"],
                   "evidence": c["evidence"], "kind": c["kind"]}
        rows.append(row)
    for key, row in seed.items():
        if key in used_seed or key in {r["src"].lower() for r in rows}:
            continue
        if not any(key in p["src"].lower() for p in paragraphs):
            continue
        r = dict(row)
        r.update({"count": 0, "first_pid": None, "evidence": "", "kind": "seed_only"})
        rows.append(r)

    # Real occurrence counts for every row (seed rows otherwise keep a misleading 0).
    for row in rows:
        hits = 0
        first = row.get("first_pid")
        for p in paragraphs:
            if not p.get("translate"):
                continue
            if _hit(p["src"], row["src"]):
                hits += 1
                if not first:
                    first = p["pid"]
                    row["evidence"] = row.get("evidence") or p["src"][:200]
        row["count"] = hits if hits else row.get("count", 0)
        row["first_pid"] = first
    rows.sort(key=lambda r: (0 if r.get("locked") else 1, -(r.get("count") or 0)))
    return rows


def write_glossary(path, rows) -> None:
    """Ship and persist the glossary as JSON: the platform rejects .tsv as a resource type."""
    write_json(path, {"schema": "sci-paper-translate/glossary-v1",
                      "count": len(rows), "terms": rows})


def read_glossary(path) -> list:
    data = read_json(path, default=None)
    if isinstance(data, dict):
        return data.get("terms", [])
    if isinstance(data, list):
        return data
    return []


def write_tsv(path, rows) -> None:
    cols = ["src", "tgt", "pos", "locked", "kind", "count", "first_pid", "source", "evidence"]
    lines = ["\t".join(cols)]
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c, "")
            v = str(v).replace("\t", " ").replace("\n", " ")
            vals.append(v)
        lines.append("\t".join(vals))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_tsv(path) -> list:
    rows = []
    text = read_text(path)
    if not text.strip():
        return rows
    header = text.splitlines()[0].split("\t")
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        row = {h: (parts[i] if i < len(parts) else "") for i, h in enumerate(header)}
        try:
            row["locked"] = int(row.get("locked") or 0)
        except ValueError:
            row["locked"] = 0
        try:
            row["count"] = int(row.get("count") or 0)
        except ValueError:
            row["count"] = 0
        rows.append(row)
    return rows


def _hit(text: str, term: str) -> bool:
    """Term occurrence with plural tolerance and case-insensitivity (except acronyms).

    "Phase transitions" must count as "phase transition", otherwise the glossary gate
    silently skips a whole paragraph and the check looks stricter than it is.
    """
    if not term:
        return False
    if re.search(r"[\u4e00-\u9fff]", term):
        return term in text
    flags = 0 if (term.isupper() and len(term) <= 6) else re.IGNORECASE
    pat = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?:s|es)?(?![A-Za-z0-9])"
    return re.search(pat, text, flags) is not None


def check_terms(paragraphs, translation_map, glossary) -> dict:
    """Return {violations, stats}. A violation is a locked row whose rendering is absent."""
    locked = [g for g in glossary if g.get("locked") and g.get("tgt")]
    violations, drift = [], []
    checked = 0
    applicable = 0
    for p in paragraphs:
        if not p.get("translate"):
            continue
        src = p["src"]
        tr = translation_map.get(p["pid"])
        if not tr:
            continue
        tgt = tr.get("tgt", "")
        declared = {k.lower(): v for k, v in (tr.get("terms") or {}).items()}
        hits = [g for g in locked if _hit(src, g["src"])]
        if hits:
            applicable += 1
        for g in hits:
            checked += 1
            variants = [v.strip() for v in re.split(r"[/；;]", g["tgt"]) if v.strip()]
            ok = any(v in tgt for v in variants)
            if not ok:
                violations.append({
                    "pid": p["pid"], "term": g["src"], "expected": g["tgt"],
                    "type": "missing_locked_term",
                    "section": p.get("section", ""),
                })
            for key, val in declared.items():
                if key == g["src"].lower() and val.strip() not in variants and val.strip():
                    drift.append({
                        "pid": p["pid"], "term": g["src"],
                        "declared": val, "locked": g["tgt"],
                        "type": "declared_differs_from_locked",
                    })
    return {
        "violations": violations,
        "drift": drift,
        "stats": {
            "locked_terms": len(locked),
            "applicable_paragraphs": applicable,
            "term_checks": checked,
            "missing": len(violations),
            "drift": len(drift),
        },
    }


def coverage_hint(paragraphs, translation_map) -> list:
    """Paragraphs that contain a candidate term but declare no term at all."""
    out = []
    for p in paragraphs:
        if not p.get("translate"):
            continue
        tr = translation_map.get(p["pid"]) or {}
        if not tr.get("terms") and len(p["src"]) > 200:
            out.append(p["pid"])
    return out
