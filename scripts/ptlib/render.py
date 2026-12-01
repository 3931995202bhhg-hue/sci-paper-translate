"""Rendering: bilingual Markdown/DOCX, page previews, and the machine-readable result."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .util import cjk_chars, ensure_dir, now_iso, write_json, write_text

KIND_LABEL = {
    "heading": "标题", "body": "正文", "abstract": "摘要", "caption": "图表题注",
    "equation": "公式", "reference": "参考文献", "footnote": "脚注",
}


def _md_escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


def bilingual_markdown(paragraphs, tmap, glossary, qa, meta, case) -> str:
    total = sum(1 for p in paragraphs if p.get("translate"))
    done = sum(1 for p in paragraphs if p.get("translate") and (tmap.get(p["pid"]) or {}).get("tgt"))
    lines = []
    lines.append(f"# 双语对照译文 · {meta.get('file', 'paper')}")
    lines.append("")
    lines.append(f"- 案例: `{case.get('case_id', '')}`")
    lines.append(f"- 原文: `{meta.get('file', '')}`（{meta.get('pages', 0)} 页，"
                 f"{meta.get('columns', 1)} 栏，{meta.get('chars', 0)} 字符）")
    lines.append(f"- 段落: 共 {len(paragraphs)} 段，其中可译 {total} 段，已译 {done} 段")
    lines.append(f"- 术语: {len([g for g in glossary if g.get('locked')])} 条已锁定")
    lines.append(f"- QA: {'通过' if qa.get('passed') else '未通过'} "
                 f"（{qa.get('violation_count', 0)} 处问题）")
    lines.append("")
    lines.append("> 段号 `pNNNN` 与页/栏/坐标锚点一一对应，可直接回查原文位置；"
                 "「依据」列说明该段译法依据（术语、句式或存疑标记）。")
    lines.append("")

    locked = [g for g in glossary if g.get("locked") and g.get("tgt")]
    if locked:
        lines.append("## 术语表（全篇锁定）")
        lines.append("")
        lines.append("| 原文术语 | 译名 | 出现次数 | 依据 |")
        lines.append("|---|---|---|---|")
        for g in locked:
            lines.append(f"| {_md_escape(g['src'])} | {_md_escape(g['tgt'])} | "
                         f"{g.get('count', 0)} | {_md_escape((g.get('source') or '')[:60])} |")
        lines.append("")

    section = None
    refs = []
    for p in paragraphs:
        if p["kind"] == "reference":
            refs.append(p)
            continue
        if p["kind"] == "heading":
            section = p["src"]
            tr = (tmap.get(p["pid"]) or {}).get("tgt") or p["src"]
            lines.append(f"## {tr}")
            lines.append("")
            lines.append(f"| # | 原文 | 译文 | 依据 |")
            lines.append("|---|---|---|---|")
            continue
        if section is None:
            lines.append("## （无标题区）")
            lines.append("")
            lines.append("| # | 原文 | 译文 | 依据 |")
            lines.append("|---|---|---|---|")
            section = ""
        tr = (tmap.get(p["pid"]) or {})
        tgt = tr.get("tgt") or ""
        if p["kind"] == "equation":
            tgt = f"〔公式原样保留〕{p['src']}"
        elif p["kind"] == "reference":
            tgt = f"〔文献条目未译，保持原样〕{p['src']}"
        elif not tgt:
            tgt = "〔未译〕"
        anchor = f"p{p['page_start']}c{p['col_start']}"
        why = tr.get("rationale") or ("公式/文献按原文保留" if p["kind"] in ("equation", "reference") else "")
        lines.append(f"| {p['pid']}<br><sub>{anchor}</sub> | {_md_escape(p['src'])} | "
                     f"{_md_escape(tgt)} | {_md_escape(why)} |")
    lines.append("")

    if refs:
        lines.append(f"## 附录 A　参考文献（{len(refs)} 条，按原文保留、不译）")
        lines.append("")
        lines.append("> 书目信息按原文检索更有用，因此不翻译；完整条目保留如下，便于核对引用编号。")
        lines.append("")
        for r in refs:
            lines.append(f"- `{r['pid']}` {r['src']}")
        lines.append("")

    lines.append("## QA 明细")
    lines.append("")
    lines.append("| 门禁 | 结果 | 说明 |")
    lines.append("|---|---|---|")
    for g in qa.get("gates", []):
        detail = g.get("detail")
        detail = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        lines.append(f"| {g['gate']} | {'✅' if g['passed'] else '❌'} | {_md_escape(detail)} |")
    lines.append("")
    if qa.get("failed_gates"):
        lines.append("### 未通过项")
        lines.append("")
        for g in qa["gates"]:
            if g["passed"]:
                continue
            for v in g["violations"][:30]:
                lines.append(f"- `{v.get('pid')}` {v.get('type')}: "
                             f"{json.dumps({k: x for k, x in v.items() if k not in ('pid', 'type')}, ensure_ascii=False)}")
        lines.append("")
    lines.append("---")
    lines.append(f"生成时间: {now_iso()} · sci-paper-translate")
    return "\n".join(lines)


def bilingual_docx(paragraphs, tmap, glossary, qa, meta, case, out_path) -> str | None:
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
    except Exception:
        return None

    doc = Document()
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(10)

    h = doc.add_heading("双语对照译文", level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line in [
        f"案例: {case.get('case_id', '')}",
        f"原文: {meta.get('file', '')} ({meta.get('pages', 0)} 页 / {meta.get('columns', 1)} 栏)",
        f"段落: {len(paragraphs)} 段；术语: {len([g for g in glossary if g.get('locked')])} 条；"
        f"QA: {'通过' if qa.get('passed') else '未通过'}",
    ]:
        doc.add_paragraph(line)

    locked = [g for g in glossary if g.get("locked") and g.get("tgt")]
    if locked:
        doc.add_heading("术语表", level=1)
        t = doc.add_table(rows=1, cols=3)
        t.style = "Table Grid"
        for i, name in enumerate(["原文术语", "译名", "出现次数"]):
            t.rows[0].cells[i].text = name
        for g in locked:
            row = t.add_row().cells
            row[0].text = g["src"]
            row[1].text = g["tgt"]
            row[2].text = str(g.get("count", 0))

    doc.add_heading("逐段对照", level=1)
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    head = ["段号", "原文", "译文", "依据"]
    for i, name in enumerate(head):
        table.rows[0].cells[i].text = name
    refs = []
    for p in paragraphs:
        if p["kind"] == "reference":
            refs.append(p)
            continue
        if p["kind"] == "heading":
            tr = (tmap.get(p["pid"]) or {}).get("tgt") or p["src"]
            row = table.add_row().cells
            row[0].text = p["pid"]
            row[1].text = p["src"]
            row[2].text = tr
            row[3].text = "章节标题"
            for c in row:
                for para in c.paragraphs:
                    for run in para.runs:
                        run.bold = True
            continue
        tr = (tmap.get(p["pid"]) or {})
        tgt = tr.get("tgt") or ""
        if p["kind"] == "equation":
            tgt = f"〔公式原样保留〕{p['src']}"
        elif p["kind"] == "reference":
            tgt = f"〔文献条目未译〕{p['src']}"
        elif not tgt:
            tgt = "〔未译〕"
        row = table.add_row().cells
        row[0].text = f"{p['pid']}\n(p{p['page_start']}c{p['col_start']})"
        row[1].text = p["src"]
        row[2].text = tgt
        row[3].text = tr.get("rationale") or ("原样保留" if p["kind"] in ("equation", "reference") else "")

    if refs:
        doc.add_heading(f"附录 A　参考文献（{len(refs)} 条，按原文保留、不译）", level=1)
        for r in refs:
            doc.add_paragraph(f"{r['pid']} {r['src']}", style="List Bullet")

    doc.add_heading("QA 明细", level=1)
    for g in qa.get("gates", []):
        detail = g.get("detail")
        detail = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        doc.add_paragraph(f"{'通过' if g['passed'] else '未通过'} · {g['gate']}: {detail}",
                          style="List Bullet")

    ensure_dir(Path(out_path).parent)
    doc.save(str(out_path))
    return str(out_path)


def _html_to_pdf(html_path: Path, pdf_path: Path, max_pages: int = 3) -> bool:
    """Flow the bilingual HTML into a real PDF with PyMuPDF's Story engine.

    Needs no LibreOffice, and embeds CJK through font fallback, so an Office-style
    preview stays available even on a bare image.
    """
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return False
    try:
        raw = Path(html_path).read_text(encoding="utf-8")
        story = fitz.Story(html=raw)
        writer = fitz.DocumentWriter(str(pdf_path))
        mediabox = fitz.paper_rect("a4")
        where = mediabox + (36, 36, -36, -36)
        more, pages = 1, 0
        while more and pages < max_pages:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
            pages += 1
        writer.close()
        return Path(pdf_path).exists() and pages > 0
    except Exception:
        return False


def render_previews(src_docx: Path, out_dir: Path, max_pages: int = 3,
                    md_path: Path | None = None,
                    html_path: Path | None = None) -> dict:
    """Render a real PDF/PNG preview: LibreOffice first, PyMuPDF HTML flow as fallback."""
    out_dir = ensure_dir(out_dir)
    result = {"pdf": None, "pngs": [], "engine": None, "notes": []}
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(src_docx)],
                capture_output=True, timeout=180)
            pdf = out_dir / (src_docx.stem + ".pdf")
            if pdf.exists():
                result["pdf"] = str(pdf)
                result["engine"] = "libreoffice"
            else:
                result["notes"].append(f"soffice exit {proc.returncode}, no pdf produced")
        except (OSError, subprocess.SubprocessError) as exc:
            result["notes"].append(f"soffice failed: {exc}")
    else:
        result["notes"].append("soffice/libreoffice not on PATH")

    if not result["pdf"] and html_path and Path(html_path).exists():
        pdf = out_dir / (Path(html_path).stem + ".pdf")
        if _html_to_pdf(Path(html_path), pdf, max_pages=max_pages):
            result["pdf"] = str(pdf)
            result["engine"] = "pymupdf-html"
            result["notes"].append(
                "rendered from bilingual.html via PyMuPDF (no Office engine); "
                "layout is a faithful content preview, not the DOCX layout")

    if result["pdf"]:
        try:
            import pymupdf as fitz
        except Exception:
            import fitz  # type: ignore
        try:
            doc = fitz.open(result["pdf"])
            for i in range(min(max_pages, doc.page_count)):
                pix = doc[i].get_pixmap(dpi=110)
                png = out_dir / f"preview_p{i + 1}.png"
                pix.save(str(png))
                result["pngs"].append(str(png))
            doc.close()
        except Exception as exc:
            result["notes"].append(f"png render failed: {exc}")
    return result


def bilingual_html(paragraphs, tmap, glossary, qa, meta, case, out_path) -> str:
    """Self-contained HTML (no external assets): inspectable in any browser, and the
    only render target that needs no Office/PDF toolchain."""
    import html as _html

    def esc(x):
        return _html.escape(str(x or ""))

    locked = [g for g in glossary if g.get("locked") and g.get("tgt")]
    rows = []
    refs = []
    for p in paragraphs:
        if p["kind"] == "reference":
            refs.append(p)
            continue
        tr = (tmap.get(p["pid"]) or {}).get("tgt") or ""
        cls = ""
        if p["kind"] == "equation":
            tr = f"〔公式原样保留〕{p['src']}"
            cls = "eq"
        elif p["kind"] == "reference":
            tr = f"〔文献条目未译，保持原样〕{p['src']}"
            cls = "ref"
        elif not tr:
            tr = "〔未译〕"
            cls = "miss"
        if p["kind"] == "heading":
            cls = "head"
        rows.append(
            f'<tr class="{cls}"><td class="pid">{esc(p["pid"])}<br><span class="anchor">'
            f'p{p["page_start"]}c{p["col_start"]}</span></td>'
            f'<td class="src">{esc(p["src"])}</td><td class="tgt">{esc(tr)}</td>'
            f'<td class="why">{esc((tmap.get(p["pid"]) or {}).get("rationale") or "")}</td></tr>')

    gate_rows = "".join(
        f'<tr><td>{esc(g["gate"])}</td><td>{"PASS" if g["passed"] else "FAIL"}</td>'
        f'<td>{esc(g["detail"] if isinstance(g["detail"], str) else json.dumps(g["detail"], ensure_ascii=False))}</td></tr>'
        for g in qa.get("gates", []))
    gloss_rows = "".join(
        f'<tr><td>{esc(g["src"])}</td><td>{esc(g["tgt"])}</td><td>{esc(g.get("count", 0))}</td></tr>'
        for g in locked)
    ref_block = ""
    if refs:
        items = "".join(f'<li><code>{esc(r["pid"])}</code> {esc(r["src"])}</li>' for r in refs)
        ref_block = (f'<h2>附录 A　参考文献（{len(refs)} 条，按原文保留、不译）</h2>'
                     f'<ol class="refs">{items}</ol>')

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>双语对照 · {esc(meta.get('file'))}</title>
<style>
body{{font-family:"Noto Sans CJK SC","Microsoft YaHei",system-ui,sans-serif;margin:24px;color:#1b1b1b}}
h1{{font-size:20px}} h2{{font-size:16px;margin-top:28px;border-left:4px solid #4a7bd0;padding-left:8px}}
table{{border-collapse:collapse;width:100%;font-size:12px;table-layout:fixed}}
th,td{{border:1px solid #d7d7d7;vertical-align:top;padding:6px;word-wrap:break-word}}
th{{background:#f2f5fa}} .pid{{width:9%}} .src{{width:38%}} .tgt{{width:38%}} .why{{width:15%}}
.anchor{{color:#888;font-size:10px}} tr.head td{{background:#eef3fb;font-weight:600}}
tr.eq td.tgt{{color:#555;font-family:monospace}} tr.ref td{{color:#666;font-size:11px}}
tr.miss td.tgt{{background:#fff3f3;color:#b00}}
.meta{{color:#555;font-size:12px;line-height:1.7}}
</style></head><body>
<h1>双语对照译文 · {esc(meta.get('file'))}</h1>
<p class="meta">案例 {esc(case.get('case_id'))} · {esc(meta.get('pages'))} 页 ·
{esc(meta.get('columns'))} 栏 · 段落 {len(paragraphs)} · 术语 {len(locked)} 条 ·
QA {"通过" if qa.get("passed") else "未通过"}</p>
<h2>术语表</h2><table><tr><th>原文</th><th>译名</th><th>次数</th></tr>{gloss_rows}</table>
<h2>逐段对照</h2>
<table><colgroup><col style="width:9%"><col style="width:37%"><col style="width:37%"><col style="width:17%"></colgroup>
<tr><th>段号</th><th>原文</th><th>译文</th><th>依据</th></tr>{''.join(rows)}</table>
{ref_block}
<h2>QA 明细</h2><table><tr><th>门禁</th><th>结果</th><th>说明</th></tr>{gate_rows}</table>
</body></html>"""
    ensure_dir(Path(out_path).parent)
    Path(out_path).write_text(doc, encoding="utf-8")
    return str(out_path)


def load_translations(paths) -> dict:
    tmap = {}
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        items = data.get("items", data if isinstance(data, list) else [])
        for it in items:
            pid = it.get("pid")
            if pid:
                tmap[pid] = it
    return tmap


def write_result(out_path, payload) -> str:
    write_json(out_path, payload)
    return str(out_path)
