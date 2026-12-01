"""Shared helpers for the sci-translate skill.

Everything here is stdlib-only so the skill still imports on a bare image.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
# Percent signs are deliberately not part of the token: "% point improvement" is
# correctly rendered as "个百分点", so requiring a literal % would reject good work.
NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?")
CITE_RES = [
    re.compile(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]"),                 # [12] [3,5] [7–9]
    # Whole author-year parenthetical, including multi-cite groups:
    #   (Smith et al., 2020)  (Dai and Le, 2015; Peters et al., 2018a)
    re.compile(r"\(\s*[A-Z][^()]{0,200}?(?:19|20)\d{2}[a-z]?"
               r"(?:\s*;[^()]{0,200}?(?:19|20)\d{2}[a-z]?)*\s*\)"),
    re.compile(r"\b(?:Eqs?|Equations?)\.?\s*\(?\d+(?:\.\d+)?[a-z]?\)?"),
    re.compile(r"\b(?:Figs?|Figures?)\.?\s*\d+[a-z]?"),
    re.compile(r"\b(?:Tables?|Tabs?)\.?\s*\d+[a-z]?"),
    re.compile(r"\b(?:Sections?|Secs?)\.?\s*\d+(?:\.\d+)*"),
    re.compile(r"\bRefs?\.?\s*\d+"),
]
NEG_EN = {"not", "no", "never", "none", "neither", "nor", "without", "cannot",
          "can't", "don't", "doesn't", "isn't", "aren't", "unable", "fail",
          "fails", "failed", "absent", "exclude", "excluded", "excluding", "lack"}
NEG_ZH = ["不", "无", "未", "没有", "非", "否", "禁止", "排除", "缺", "勿", "莫"]
# Contrastive idioms contain a negation glyph but do not negate the clause; counting
# them would flag "A 而非 B" as an added negation.
ZH_CONTRAST = ["而非", "而不是", "不仅", "不但", "不论", "不管", "不断", "不过",
               "无论", "无疑", "不得不", "否则", "非但",
               # lexical 不-words that do not negate the clause
               "不同", "不少", "不久", "差不多", "不平衡", "不确定"]
EN_CONTRAST = ["rather than", "instead of", "not only", "no longer"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dir(path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_text(path, default: str = "") -> str:
    # utf-8-sig: case.json written by Windows tools often carries a BOM, and a BOM
    # makes json.loads fail, which silently degrades the whole case discovery.
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return default


def write_text(path, text: str) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(text, encoding="utf-8")
    return p


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def write_json(path, obj) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def read_jsonl(path) -> list:
    out = []
    for line in read_text(path).splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def write_jsonl(path, rows) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return p


def norm_ws(text: str) -> str:
    """Collapse whitespace but keep paragraph break semantics out of scope."""
    return re.sub(r"[ \t\u00a0]+", " ", text.replace("\r", "")).strip()


def cjk_chars(text: str) -> int:
    return len(CJK_RE.findall(text))


def cjk_ratio(text: str) -> float:
    letters = [c for c in text if not c.isspace()]
    if not letters:
        return 0.0
    return cjk_chars(text) / len(letters)


def latin_words(text: str) -> int:
    return len(LATIN_WORD_RE.findall(text))


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def numbers(text: str) -> list:
    return NUM_RE.findall(text)


def citations(text: str) -> list:
    # Chinese typography uses full-width punctuation for the same citations;
    # normalise before matching so （Smith et al., 2020） is not counted as missing.
    t = (text.replace("（", "(").replace("）", ")")
             .replace("，", ",").replace("；", ";").replace("：", ":"))
    out = []
    for idx, rx in enumerate(CITE_RES):
        for m in rx.findall(t):
            if idx == 1:
                # Author-year parenthetical: compare the years it carries, not the exact
                # wording, so "（Cloze task; Taylor, 1953）" still counts as Taylor 1953.
                years = sorted(set(re.findall(r"(?:19|20)\d{2}", m)))
                out.extend(f"AY:{y}" for y in years)
            else:
                out.append(m)
    return out


def negation_hits(text: str) -> list:
    low = text.lower()
    for phrase in EN_CONTRAST:
        low = low.replace(phrase, " ")
    for phrase in ZH_CONTRAST:
        low = low.replace(phrase, " ")
    low = f" {low} "
    hits = [w for w in NEG_EN if re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", low)]
    raw = low.replace(" ", "")
    hits += [w for w in NEG_ZH if w in raw]
    return hits


def sentence_count(text: str) -> int:
    parts = re.split(r"(?<=[.!?。！？])\s+", text.strip())
    return max(1, len([p for p in parts if p.strip()]))


def dehyphenate(text: str) -> str:
    return re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)


def clean_sentence(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    t = re.sub(r"\s+", " ", t).strip()
    return t


def rel(path, base) -> str:
    try:
        return os.path.relpath(str(path), str(base)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")
