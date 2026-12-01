"""Document ingestion: PDF / DOCX / TXT -> ordered text units with page+bbox anchors.

PDF path prefers PyMuPDF (fitz); falls back to pdftotext (poppler) with no layout
anchors, then to a "no text layer" verdict that the caller must surface as partial.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .util import clean_sentence, norm_ws

CAPTION_RE = re.compile(
    r"^\s*(?:Figure|Fig\.?|FIGURE|Table|TABLE|Scheme|Algorithm|Box|图|表)\s*"
    r"(?:\d+|[IVX]+|[A-Z])\b[.:：]?",
)
HEADING_NUM_RE = re.compile(r"^\s*(?:\d+(?:\.\d+){0,3}|[IVX]+\.)\s+\S")
REFERENCES_RE = re.compile(r"^\s*(?:References|REFERENCES|Bibliography|参考文献)\s*$")
EQ_LINE_RE = re.compile(r"^\s*\(\s*\d+(?:\.\d+)?[a-z]?\s*\)\s*$")
PAGE_NO_RE = re.compile(r"^\s*(?:[-–—]\s*)?\d{1,4}(?:\s*[-–—])?\s*$")
DOI_RE = re.compile(r"(?i)\b(?:doi|https?://|arxiv)\b")


@dataclass
class Unit:
    """One visual block of the page (fitz block, docx paragraph, text block)."""
    uid: str
    page: int
    col: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    kind: str = "body"        # body|heading|caption|equation|reference|header|footer|footnote|abstract
    size: float = 0.0
    bold: bool = False
    order: int = 0
    span: bool = False        # block spans the full text width (title, wide abstract)

    def as_dict(self):
        d = asdict(self)
        d["text"] = self.text
        return d


def _median(values):
    vals = sorted(v for v in values if v)
    if not vals:
        return 0.0
    n = len(vals)
    return vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])


def _load_pdf(path: Path):
    import fitz  # PyMuPDF

    doc = fitz.open(str(path))
    pages = []
    for pno, page in enumerate(doc):
        d = page.get_text("dict")
        width, height = page.rect.width, page.rect.height
        blocks = []
        for bi, block in enumerate(d.get("blocks", [])):
            if block.get("type") != 0:
                continue  # images handled separately
            lines = []
            sizes, bolds = [], []
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                txt = "".join(s.get("text", "") for s in spans)
                if not txt.strip():
                    continue
                lines.append(txt)
                for s in spans:
                    weight = len(s.get("text", "").strip())
                    sizes.extend([s.get("size", 0.0)] * max(1, weight // 8))
                    bolds.extend([bool(s.get("flags", 0) & 16)] * max(1, weight // 8))
            if not lines:
                continue
            text = ""
            for line in lines:
                if text.endswith("-") and re.match(r"^[a-z]", line.strip()):
                    text = text[:-1] + line.strip()
                elif text:
                    text = text + " " + line.strip()
                else:
                    text = line.strip()
            bb = block.get("bbox", (0, 0, 0, 0))
            blocks.append({
                "text": norm_ws(text),
                "bbox": bb,
                "size": _median(sizes),
                "bold": (sum(bolds) / len(bolds)) > 0.6 if bolds else False,
            })
        pages.append({
            "page": pno + 1,
            "width": width,
            "height": height,
            "blocks": blocks,
            "n_images": len(page.get_images(full=True)),
        })
    meta = {"pages": len(pages), "producer": doc.metadata.get("producer") or "",
            "title": doc.metadata.get("title") or "", "engine": "pymupdf"}
    doc.close()
    return pages, meta


def _load_pdftotext(path: Path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None, None
    try:
        out = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True,
                             timeout=120, check=True)
    except (OSError, subprocess.SubprocessError):
        return None, None
    raw = out.stdout.decode("utf-8", "replace")
    pages = []
    for i, chunk in enumerate(raw.split("\f")):
        blocks = [{"text": norm_ws(line), "bbox": (0, 0, 0, 0), "size": 0.0, "bold": False}
                  for line in chunk.splitlines() if line.strip()]
        pages.append({"page": i + 1, "width": 612, "height": 792, "blocks": blocks,
                      "n_images": 0})
    return pages, {"pages": len(pages), "engine": "pdftotext", "producer": "", "title": ""}


def _load_docx(path: Path):
    from docx import Document

    doc = Document(str(path))
    blocks = []
    for p in doc.paragraphs:
        txt = norm_ws(p.text)
        if not txt:
            continue
        size = 0.0
        bold = False
        if p.runs:
            size = max((r.font.size.pt if r.font.size else 0.0) for r in p.runs)
            bold = any(r.bold for r in p.runs)
        blocks.append({"text": txt, "bbox": (0, 0, 0, 0), "size": size, "bold": bold})
    return [{"page": 1, "width": 612, "height": 792, "blocks": blocks, "n_images": 0}], {
        "pages": 1, "engine": "python-docx", "producer": "", "title": ""}


def _ocr_pages(doc, pages, min_chars=20, lang="eng", max_pages=40) -> dict:
    """OCR pages whose text layer is empty; returns {page_no: text}.

    Uses the tesseract CLI when present (the eval image exposes an ocr tool); never
    invents content: a page that still yields nothing stays empty and is reported.
    """
    out = {}
    if not shutil.which("tesseract"):
        return out
    try:
        import fitz  # noqa: F401
    except Exception:
        return out
    for i, page in enumerate(doc):
        if i >= max_pages:
            break
        if len((pages[i]["blocks"] and "".join(b["text"] for b in pages[i]["blocks"])) or "") >= min_chars:
            continue
        try:
            pix = page.get_pixmap(dpi=200)
            tmp = Path(f"/tmp/_ocr_{i}.png") if sys.platform != "win32" else Path(f"{Path(tempfile.gettempdir())}/_ocr_{i}.png")
            pix.save(str(tmp))
            proc = subprocess.run([shutil.which("tesseract"), str(tmp), "stdout", "-l", lang],
                                  capture_output=True, timeout=120)
            text = proc.stdout.decode("utf-8", "replace")
            tmp.unlink(missing_ok=True)
            text = norm_ws(text)
            if len(text) >= min_chars:
                out[i + 1] = text
        except (OSError, subprocess.SubprocessError):
            continue
    return out
    """Layout-free fallback: pypdf text extraction (no bbox, no column awareness)."""
    try:
        from pypdf import PdfReader
    except Exception:
        return None, None
    try:
        reader = PdfReader(str(path))
    except Exception:
        return None, None
    pages = []
    for i, pg in enumerate(reader.pages):
        try:
            txt = pg.extract_text() or ""
        except Exception:
            txt = ""
        blocks = [{"text": norm_ws(line), "bbox": (0, 0, 0, 0), "size": 0.0, "bold": False}
                  for line in txt.splitlines() if line.strip()]
        pages.append({"page": i + 1, "width": 612, "height": 792, "blocks": blocks,
                      "n_images": 0})
    return pages, {"pages": len(pages), "engine": "pypdf", "producer": "", "title": ""}


def _load_text(path: Path):
    raw = path.read_text(encoding="utf-8", errors="replace")
    blocks = [{"text": norm_ws(chunk), "bbox": (0, 0, 0, 0), "size": 0.0, "bold": False}
              for chunk in re.split(r"\n\s*\n", raw) if chunk.strip()]
    return [{"page": 1, "width": 612, "height": 792, "blocks": blocks, "n_images": 0}], {
        "pages": 1, "engine": "text", "producer": "", "title": ""}


def _detect_columns(page) -> int:
    blocks = [b for b in page["blocks"] if len(b["text"]) > 40]
    if len(blocks) < 4 or page["width"] < 300:
        return 1
    w = page["width"]
    left = sum(1 for b in blocks if b["bbox"][2] <= 0.56 * w)
    right = sum(1 for b in blocks if b["bbox"][0] >= 0.44 * w)
    naive = sum(1 for b in blocks if b["bbox"][2] - b["bbox"][0] > 0.7 * w)
    if left >= 0.25 * len(blocks) and right >= 0.25 * len(blocks) and naive <= 0.2 * len(blocks):
        return 2
    return 1


def _classify(units_raw, page, median_size, repeated_texts):
    h = page["height"]
    out = []
    for b in units_raw:
        text = b["text"]
        if not text:
            continue
        x0, y0, x1, y1 = b["bbox"]
        # Text/DOCX inputs carry no geometry (bbox 0,0,0,0): geometric rules must not
        # fire there, or every paragraph looks like a page header.
        has_geom = (x1 - x0) > 1 and (y1 - y0) > 1
        kind = "body"
        if PAGE_NO_RE.match(text) and len(text) <= 6:
            kind = "footer"
        elif has_geom and (y1 - y0) > 3 * max(1.0, x1 - x0):
            # Rotated margin text (arXiv stamps, sidebars): tall and narrow.
            kind = "header"
        elif has_geom and y1 < 0.07 * h:
            kind = "header"
        elif has_geom and y0 > 0.93 * h:
            kind = "footer"
        elif text in repeated_texts and len(text) < 120:
            kind = "header"
        elif REFERENCES_RE.match(text):
            kind = "heading"
        elif CAPTION_RE.match(text) and len(text) < 400:
            kind = "caption"
        elif EQ_LINE_RE.match(text):
            kind = "equation"
        elif b["size"] and median_size and b["size"] >= 1.18 * median_size and len(text) < 160:
            kind = "heading"
        elif HEADING_NUM_RE.match(text) and len(text) < 160 and (b["bold"] or b["size"] > median_size):
            kind = "heading"
        elif has_geom and b["size"] and median_size and b["size"] <= 0.82 * median_size and y0 > 0.72 * h:
            kind = "footnote"
        elif re.match(r"(?i)^(abstract|摘要)\b", text):
            kind = "abstract"
        out.append((kind, b))
    return out


def load_document(path) -> dict:
    """Return {units, meta} where units already carry page/col/bbox/kind/order."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pages, meta = None, None
        try:
            pages, meta = _load_pdf(path)
        except Exception:
            pages, meta = None, None
        if not pages or sum(len(p["blocks"]) for p in pages) < 3:
            alt = _load_pypdf(path)
            if alt[0] and sum(len(p["blocks"]) for p in alt[0]) >= 3:
                pages, meta = alt
            else:
                alt = _load_pdftotext(path)
                if alt[0]:
                    pages, meta = alt
        if not pages:
            pages, meta = [], {"pages": 0, "engine": "none", "producer": "", "title": ""}
        # Pages with no text layer: try OCR rather than silently dropping content.
        if pages and shutil.which("tesseract"):
            empty = [p for p in pages
                     if sum(len(b["text"]) for b in p["blocks"]) < 20]
            if empty:
                try:
                    import fitz as _fitz
                    doc = _fitz.open(str(path))
                    ocr = _ocr_pages(doc, pages)
                    doc.close()
                except Exception:
                    ocr = {}
                for p in pages:
                    if p["page"] in ocr:
                        p["blocks"].append({
                            "text": ocr[p["page"]],
                            "bbox": (72, 72, p["width"] - 72, p["height"] - 72),
                            "size": 0.0, "bold": False, "ocr": True})
                meta["ocr_pages"] = sorted(ocr)
    elif suffix in (".docx", ".doc"):
        try:
            pages, meta = _load_docx(path)
        except Exception:
            pages, meta = _load_text(path)
    else:
        pages, meta = _load_text(path)

    all_sizes = []
    for p in pages:
        for b in p["blocks"]:
            all_sizes.extend([b["size"]] * max(1, len(b["text"]) // 40))
    median_size = _median(all_sizes)

    counts = {}
    for p in pages:
        for b in p["blocks"]:
            if len(b["text"]) < 120:
                counts[b["text"]] = counts.get(b["text"], 0) + 1
    repeated = {t for t, c in counts.items() if c >= 3}

    units = []
    order = 0
    for page in pages:
        ncol = _detect_columns(page)
        page["ncol"] = ncol
        w = page["width"]
        classified = _classify(page["blocks"], page, median_size, repeated)
        # Everything above where the columns begin is a header band (title, authors,
        # abstract label). Those blocks read top-to-bottom before either column, even
        # when a wrapped title line is narrow and would otherwise sort into a column.
        col_starts = [b["bbox"][1] for kind, b in classified
                      if kind in ("body", "abstract") and (b["bbox"][2] - b["bbox"][0]) < 0.4 * w]
        band_top = min(col_starts) if col_starts else None
        for kind, b in classified:
            x0, y0, x1, y1 = b["bbox"]
            if ncol == 2 and w > 0:
                center = (x0 + x1) / 2
                # A run-in block is "spanning" only if it actually crosses the gutter;
                # a wide-but-centred title (BERT-style) is not a right-column block.
                crosses_gutter = x0 < 0.48 * w and x1 > 0.52 * w
                span = (x1 - x0) > 0.40 * w and crosses_gutter
                if band_top is not None and y1 <= band_top + 1:
                    span = True
                if span:
                    col = 0
                elif center < w / 2:
                    col = 0
                else:
                    col = 1
            else:
                col = 0
                span = False
            units.append(Unit(
                uid=f"u{order:05d}", page=page["page"], col=col,
                x0=round(x0, 1), y0=round(y0, 1), x1=round(x1, 1), y1=round(y1, 1),
                text=clean_sentence(b["text"]), kind=kind,
                size=round(b["size"], 1), bold=bool(b["bold"]), order=order, span=span,
            ))
            order += 1

    # Full-width blocks (title, spanning abstract) read before the columns they sit above.
    units.sort(key=lambda u: (u.page, 0 if u.span else 1, u.col, u.y0, u.x0))
    meta.update({
        "file": path.name,
        "path": str(path),
        "pages": len(pages),
        "columns": max((p.get("ncol", 1) for p in pages), default=1),
        "images": sum(p.get("n_images", 0) for p in pages),
        "chars": sum(len(u.text) for u in units),
        "units": len(units),
        "median_font": median_size,
    })
    return {"units": [u.as_dict() for u in units], "meta": meta}
