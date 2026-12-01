"""Segmentation: visual units -> stable, anchor-bearing paragraphs.

The contract the rest of the pipeline relies on:
  * every paragraph has a stable `pid` (p0001...) that never depends on translation;
  * each pid carries page / column / bbox / source character range, so a translated
    paragraph can always be pointed back at a concrete place in the PDF;
  * continuations across a column break or a page break are merged into ONE pid and
    recorded in `continued_from`, so paragraph counts in source and target can be
    compared 1:1 (no silent loss, no duplication).
"""
from __future__ import annotations

import re

CJK_TERM = re.compile(r"[。！？；]$")
TERM_RE = re.compile(r"[.!?。！？][\"'”’)\]]?$")
NONTRANSLATE = {"header", "footer", "reference", "equation"}


def _ends_sentence(text: str) -> bool:
    t = text.rstrip()
    if not t:
        return True
    if TERM_RE.search(t) or CJK_TERM.search(t):
        # "et al." / "Fig." style abbreviations are not real sentence ends
        if re.search(r"\b(?:al|e\.g|i\.e|Fig|Figs|Eq|Eqs|Ref|Refs|Sec|vs|approx|ca|cf)\.$", t):
            return False
        return True
    return False


def _starts_lower(text: str) -> bool:
    t = text.lstrip()
    return bool(t) and (t[0].islower() or t[0] in ",;:)]}" or t[0].isdigit())


def _union_bbox(units):
    xs0 = [u["x0"] for u in units if u["x1"] > u["x0"]]
    ys0 = [u["y0"] for u in units if u["y1"] > u["y0"]]
    xs1 = [u["x1"] for u in units if u["x1"] > u["x0"]]
    ys1 = [u["y1"] for u in units if u["y1"] > u["y0"]]
    if not xs0:
        return [0, 0, 0, 0]
    return [round(min(xs0), 1), round(min(ys0), 1), round(max(xs1), 1), round(max(ys1), 1)]


def build_paragraphs(units) -> dict:
    def slot(u):
        return (u["page"], u["col"], bool(u.get("span")))

    body = [u for u in units if u["kind"] not in ("header", "footer")]
    dropped = [u for u in units if u["kind"] in ("header", "footer")]

    # last body unit per reading slot -> lets us spot a page/column tail
    last_in_slot = {}
    first_in_slot = {}
    for u in body:
        s = slot(u)
        last_in_slot[s] = u
        first_in_slot.setdefault(s, u)

    paragraphs = []
    section = ""
    cur = None
    prev_body = None
    in_references = False
    offset = 0

    def flush():
        nonlocal cur
        if cur and cur["units"]:
            units_ = cur["units"]
            text = " ".join(u["text"].strip() for u in units_)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                cur["src"] = text
                cur["char_len"] = len(text)
                cur["n_sentences"] = max(1, len([s for s in re.split(r"(?<=[.!?。！？])\s+", text) if s.strip()]))
                cur["page_start"] = units_[0]["page"]
                cur["page_end"] = units_[-1]["page"]
                cur["col_start"] = units_[0]["col"]
                cur["col_end"] = units_[-1]["col"]
                cur["bbox"] = _union_bbox(units_)
                cur["uids"] = [u["uid"] for u in units_]
                cur["pid"] = f"p{len(paragraphs) + 1:04d}"
                cur["src_offset"] = cur.pop("offset")
                cur["translate"] = cur["kind"] not in NONTRANSLATE
                paragraphs.append(cur)
            cur = None

    for u in body:
        kind = u["kind"]
        if kind == "heading":
            # A wrapped title arrives as 2-3 heading blocks on consecutive lines:
            # merge them when they are adjacent, wide, and the earlier one is long.
            if (cur and cur["kind"] == "heading" and cur["units"]
                    and cur["units"][-1]["page"] == u["page"]
                    and len(cur["units"][-1]["text"]) > 25
                    and not _ends_sentence(cur["units"][-1]["text"])
                    and 0 <= (u["y0"] - cur["units"][-1]["y1"]) < 26):
                cur["units"].append(u)
                cur["section"] = " ".join(x["text"] for x in cur["units"])
                section = cur["section"]
                prev_body = u
                continue
            flush()
            section = u["text"]
            in_references = bool(re.match(r"(?i)^(references|bibliography|参考文献)\s*$", u["text"]))
            cur = {"kind": "heading", "section": section, "units": [u],
                   "offset": offset, "continued_from": None}
            offset += len(u["text"])
            prev_body = u
            continue
        if in_references:
            kind = "reference"
        if kind != "body" and kind != "abstract":
            # captions / equations / references / footnotes stand alone
            flush()
            cur = {"kind": kind, "section": section, "units": [u],
                   "offset": offset, "continued_from": None}
            offset += len(u["text"])
            flush()
            prev_body = u
            continue

        if cur and cur["kind"] in ("body", "abstract") and prev_body is not None:
            same_slot = slot(prev_body) == slot(u)
            at_slot_end = last_in_slot.get(slot(prev_body)) is prev_body
            starts_new = first_in_slot.get(slot(u)) is u
            cross = (not same_slot) and at_slot_end and starts_new and (u["page"] - prev_body["page"]) <= 1
            mergeable_kind = kind == cur["kind"]
            if mergeable_kind and (same_slot or cross) and not _ends_sentence(prev_body["text"]) \
                    and _starts_lower(u["text"]):
                cur["units"].append(u)
                if cross:
                    cur["continued_from"] = cur.get("continued_from") or (
                        f"p{prev_body['page']}c{prev_body['col']}")
                    cur["continued_across"] = "page" if u["page"] != prev_body["page"] else "column"
                prev_body = u
                continue
        flush()
        cur = {"kind": kind, "section": section, "units": [u],
               "offset": offset, "continued_from": None}
        offset += len(u["text"])
        prev_body = u

    flush()

    for i, p in enumerate(paragraphs):
        p["prev_pid"] = paragraphs[i - 1]["pid"] if i > 0 else None
        p["next_pid"] = paragraphs[i + 1]["pid"] if i + 1 < len(paragraphs) else None
        p["section"] = p.get("section") or ""

    stats = {
        "paragraphs": len(paragraphs),
        "translatable": sum(1 for p in paragraphs if p.get("translate")),
        "headings": sum(1 for p in paragraphs if p["kind"] == "heading"),
        "captions": sum(1 for p in paragraphs if p["kind"] == "caption"),
        "equations": sum(1 for p in paragraphs if p["kind"] == "equation"),
        "references": sum(1 for p in paragraphs if p["kind"] == "reference"),
        "continued": sum(1 for p in paragraphs if p.get("continued_from")),
        "dropped_running_heads": len(dropped),
        "source_chars": sum(len(p["src"]) for p in paragraphs),
    }
    return {"paragraphs": paragraphs, "stats": stats}
