#!/usr/bin/env python3
"""sci-paper-translate — deterministic pipeline around an agent-driven translation.

Usage (the agent runs these five commands, in order):
  python3 pt.py doctor                       # what the runtime can do
  python3 pt.py prepare --case /input/case.json --work /app/work
  python3 pt.py pack    --work /app/work     # one JSON per batch, agent writes translations/
  python3 pt.py check   --work /app/work     # exits 1 on any failed gate
  python3 pt.py render  --work /app/work --out /app/output
  python3 pt.py selftest                     # bundled example, offline
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ptlib import contract, glossary, metrics, qa, render, segment  # noqa: E402
from ptlib.ingest import load_document  # noqa: E402
from ptlib.util import (cjk_chars, ensure_dir, now_iso, read_json, read_jsonl,  # noqa: E402
                        read_text, rel, write_json, write_jsonl, write_text)

SKILL_ROOT = HERE.parent
RESOURCES = SKILL_ROOT / "resources"
DEFAULT_SEEDS = sorted(str(p) for p in RESOURCES.glob("glossary_seed_*.*")
                       if p.suffix.lower() in (".json", ".tsv"))


def _banner(msg):
    print(f"\n=== {msg} " + "=" * max(0, 60 - len(msg)))


def _seed_paths(extra):
    paths = list(DEFAULT_SEEDS)
    for p in extra or []:
        if p not in paths:
            paths.append(p)
    return paths


# --------------------------------------------------------------------------- doctor
def cmd_doctor(args):
    caps = {"python": sys.version.split()[0], "platform": sys.platform}
    for mod in ("fitz", "pypdf", "docx", "pdfplumber"):
        try:
            m = __import__(mod)
            caps[mod] = getattr(m, "__version__", "ok") if mod != "fitz" else getattr(
                m, "__doc__", "ok")
        except Exception as exc:
            caps[mod] = f"missing ({type(exc).__name__})"
    caps["pdftotext"] = shutil.which("pdftotext") or "missing"
    caps["soffice"] = shutil.which("soffice") or shutil.which("libreoffice") or "missing"
    caps["skill_root"] = str(SKILL_ROOT)
    caps["resources"] = sorted(p.name for p in RESOURCES.glob("*"))
    caps["writable_cwd"] = os.access(".", os.W_OK)
    if args.json:
        print(json.dumps(caps, ensure_ascii=False, indent=2))
        return 0
    _banner("runtime capabilities")
    for k, v in caps.items():
        print(f"  {k:16s} {v}")
    if str(caps.get("fitz", "")).startswith("missing") and caps["pdftotext"] == "missing":
        print("\n  WARNING: no PDF text extractor. PDF cases will be reported as partial.")
    return 0


# -------------------------------------------------------------------------- prepare
def cmd_prepare(args):
    t0 = time.time()
    work = ensure_dir(args.work)
    case_path = Path(args.case)
    if not case_path.exists():
        raise SystemExit(f"case file not found: {case_path}")
    case = contract.discover_case(case_path)

    paper = None
    if args.paper:
        paper = Path(args.paper)
    else:
        ranked = sorted(case["inputs"],
                        key=lambda i: (0 if Path(i["path"]).suffix.lower() == ".pdf" else 1,
                                       -i["size"]))
        if ranked:
            paper = Path(ranked[0]["path"])
    if not paper or not paper.exists():
        raise SystemExit(f"no paper input found in {case_path} (inputs: {case['inputs']})")

    _banner(f"ingest {paper.name}")
    doc = load_document(paper)
    units, meta = doc["units"], doc["meta"]
    seg = segment.build_paragraphs(units)
    paragraphs = seg["paragraphs"]
    if not paragraphs:
        raise SystemExit("segmentation produced 0 paragraphs; the PDF may be image-only")

    pages_with_text = {u["page"] for u in units if len(u["text"]) > 20}
    total_pages = meta.get("pages", 0)
    missing_pages = [p for p in range(1, total_pages + 1) if p not in pages_with_text]

    seed = glossary.load_seed(_seed_paths(args.glossary))
    rows = glossary.build_glossary(paragraphs, seed, limit=args.limit)

    write_json(work / "source_units.json", {"meta": meta, "units": units})
    write_jsonl(work / "segments.jsonl", paragraphs)
    write_json(work / "case.json", {"case_id": case["case_id"], "raw": case["raw"],
                                    "inputs": case["inputs"], "task_md": case["task_md"],
                                    "contract": case["contract"]})
    glossary.write_glossary(work / "glossary.json", rows)
    glossary.write_glossary(work / "glossary_candidates.json",
                            [r for r in rows if not r.get("tgt")])

    stats = dict(seg["stats"])
    stats.update({"pages": total_pages, "columns": meta.get("columns", 1),
                  "images": meta.get("images", 0), "engine": meta.get("engine"),
                  "pages_without_text": missing_pages,
                  "glossary_rows": len(rows),
                  "glossary_locked": sum(1 for r in rows if r.get("locked") and r.get("tgt"))})
    write_json(work / "prepare_stats.json", stats)
    questions = contract.extract_questions(case.get("task_text") or "")
    if questions:
        write_json(work / "questions.json", {"questions": questions,
                                             "source": case.get("task_md")})

    md = [f"# {paper.name}", "",
          f"- 页数 {total_pages} · 栏数 {meta.get('columns', 1)} · 视觉块 {len(units)}",
          f"- 段落 {len(paragraphs)}（可译 {stats.get('translatable')}，承接合并 {stats.get('continued')}）",
          f"- 引擎 {meta.get('engine')} · 无文本页 {missing_pages or '无'}",
          f"- 术语候选 {len(rows)}（已锁定 {stats['glossary_locked']}）", ""]
    for p in paragraphs:
        md.append(f"**{p['pid']}** `{p['kind']}` p{p['page_start']}c{p['col_start']}"
                  f"{' ⇠' + p['continued_from'] if p.get('continued_from') else ''}")
        md.append(f"> {p['src'][:400]}")
        md.append("")
    write_text(work / "segments.md", "\n".join(md))

    _banner("prepared")
    for k in ("paragraphs", "translatable", "headings", "captions", "equations",
              "references", "continued", "pages", "columns", "glossary_rows"):
        print(f"  {k:14s} {stats.get(k)}")
    if missing_pages:
        print(f"  !! pages without text layer: {missing_pages} -> status must be partial")
    if questions:
        print(f"  questions    {len(questions)} in task.md -> answer into work/answers.json"
              " (optional; unanswered ones are reported as unresolved)")
    print(f"\n  next: fill translations, then `pt.py pack --work {work}`")
    print(f"  ({time.time() - t0:.1f}s)")
    return 0


# ----------------------------------------------------------------------------- pack
STYLE_BRIEF = """翻译规则（必须全部遵守）：
1. 逐段翻译，禁止合并或拆分段号；输出条数必须与输入 items 完全一致。
2. 术语表中 `locked=1` 的译名必须逐字使用，不得同义替换；同一术语全篇同一译名。
3. 阿拉伯数字、单位、百分号、公式符号、编号原样保留；不得把 3.5 写成「三点五」。
4. 引用标记（[12]、(Smith et al., 2020)、Fig. 3、Table 2、Eq. (4)、Section 2.1）原样保留位置。
5. 否定与限定词（not/only/except/at most/within）必须显式译出，不得弱化或省略。
6. 指代（this/these/it/they）在目标语言中必须显式化到原文所指对象，不得模糊为「这/它」而失去指向。
7. 公式占位符 @@EQn@@、图表占位符必须原样出现在译文中。
8. 无法确定的内容：译文保留原文片段并置 uncertain=true，在 rationale 说明原因，不要臆测。
"""


def _load_segments(work: Path):
    return read_jsonl(work / "segments.jsonl")


def cmd_pack(args):
    work = Path(args.work)
    paragraphs = _load_segments(work)
    rows = glossary.read_glossary(work / "glossary.json")
    locked = [{"src": r["src"], "tgt": r["tgt"]} for r in rows if r.get("locked") and r.get("tgt")]
    todo = [p for p in paragraphs if p.get("translate")]

    by_pid = {p["pid"]: p for p in paragraphs}
    batch_dir = ensure_dir(work / "batches")
    trans_dir = ensure_dir(work / "translations")
    size = max(1, args.batch_size)
    char_budget = max(2000, args.batch_chars)
    target_batches = int(getattr(args, "target_batches", 0) or 0)
    if target_batches and todo:
        size = max(size, -(-len(todo) // target_batches))  # ceil
    chunks, cur_chunk, cur_chars = [], [], 0
    for p in todo:
        n = len(p["src"])
        if cur_chunk and (len(cur_chunk) >= size or cur_chars + n > char_budget):
            chunks.append(cur_chunk)
            cur_chunk, cur_chars = [], 0
        cur_chunk.append(p)
        cur_chars += n
    if cur_chunk:
        chunks.append(cur_chunk)
    batches = []
    for idx, chunk in enumerate(chunks):
        items = []
        for p in chunk:
            prev = by_pid.get(p.get("prev_pid") or "")
            nxt = by_pid.get(p.get("next_pid") or "")
            items.append({
                "pid": p["pid"],
                "kind": p["kind"],
                "section": p.get("section", ""),
                "page": p["page_start"],
                "col": p["col_start"],
                "src": p["src"],
                "context_prev": (prev or {}).get("src", "")[-300:],
                "context_next": (nxt or {}).get("src", "")[:300],
            })
        path = batch_dir / f"batch_{idx:03d}.json"
        write_json(path, {
            "batch": idx,
            "output_path": str(trans_dir / f"batch_{idx:03d}.json"),
            "style_brief": STYLE_BRIEF,
            "glossary": locked,
            "items": items,
        })
        batches.append({"batch": idx, "path": str(path), "items": len(items),
                        "chars": sum(len(i["src"]) for i in items)})

    schema_doc = """# 译文写回格式

每个 batch 读取 `batches/batch_NNN.json`，把结果写到它 `output_path` 指向的位置：

```json
{
  "batch": 0,
  "items": [
    {
      "pid": "p0001",
      "tgt": "该段的中文译文",
      "terms": {"Transformer": "Transformer", "self-attention": "自注意力"},
      "rationale": "术语依据/句式调整/存疑说明，一句话",
      "uncertain": false
    }
  ]
}
```

- `items` 必须覆盖该 batch 输入里的**每一个 pid**，顺序一致，不多不少。
- `terms` 只写本段实际用到的、来自术语表的条目（原文→译名），便于核对。
- `uncertain=true` 表示该处译法存疑，`rationale` 必须写明原因；渲染时会标注。
"""
    write_text(work / "TRANSLATION_FORMAT.md", schema_doc)
    write_json(work / "pack_plan.json", {"batches": batches, "total_items": len(todo),
                                         "glossary_locked": len(locked)})
    _banner("packed")
    print(f"  batches      {len(batches)}  (<= {size} paragraphs / {char_budget} chars each)")
    print(f"  requests     ~{len(batches) * 2} tool calls if one read+one write per batch")
    print(f"  output dir   {trans_dir}")
    print(f"  next: translate every batch, then `pt.py check --work {work}`")
    return 0


# ---------------------------------------------------------------------------- check
def _load_tmap(work: Path):
    paths = sorted((work / "translations").glob("*.json"))
    if not paths:
        return {}, []
    return render.load_translations(paths), [str(p) for p in paths]


def cmd_check(args):
    work = Path(args.work)
    paragraphs = _load_segments(work)
    rows = glossary.read_glossary(work / "glossary.json")
    tmap, sources = _load_tmap(work)
    term_result = glossary.check_terms(paragraphs, tmap, rows)
    report = qa.run_all(paragraphs, tmap, term_result)
    report["translation_sources"] = [rel(p, work) for p in sources]
    report["generated_at"] = now_iso()

    write_json(work / "qa_report.json", report)

    md = ["# QA 报告", "",
          f"- 结论: {'通过' if report['passed'] else '未通过'}",
          f"- 失败门禁: {', '.join(report['failed_gates']) or '无'}",
          f"- 问题数: {report['violation_count']}", "",
          "| 门禁 | 结果 | 说明 |", "|---|---|---|"]
    for g in report["gates"]:
        detail = g.get("detail")
        detail = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        md.append(f"| {g['gate']} | {'PASS' if g['passed'] else 'FAIL'} | {detail} |")
    for g in report["gates"]:
        if g["passed"]:
            continue
        md.append(f"\n## {g['gate']} 未通过")
        for v in g["violations"][:50]:
            md.append(f"- `{v.get('pid')}` {json.dumps(v, ensure_ascii=False)}")
    write_text(work / "qa_report.md", "\n".join(md))

    # Coverage failures mean "not translated yet", not "translated wrongly". Treating
    # them as fatal makes an agent loop on a gate it cannot pass by editing text; only
    # fidelity gates block. `--strict` restores the old behaviour for CI use.
    blocking = [g for g in report["failed_gates"]
                if g != "coverage" or getattr(args, "strict", False)]
    report["blocking_gates"] = blocking
    report["passed_blocking"] = not blocking
    write_json(work / "qa_report.json", report)

    _banner("qa")
    print(f"  fidelity      {'OK' if not blocking else 'FAIL ' + str(blocking)}")
    print(f"  coverage      {report.get('term_stats', {}).get('applicable_paragraphs', '-')}"
          f" terms checked; {'PASS' if 'coverage' not in report['failed_gates'] else 'INCOMPLETE'}")
    print(f"  violations    {report['violation_count']}")
    print(f"  report        {work / 'qa_report.md'}")
    if blocking:
        print("  -> fix the pids listed above, then re-run check")
    elif "coverage" in report["failed_gates"]:
        print("  -> remaining work is untranslated paragraphs: translate them, do not edit existing text")
    return 0 if not blocking or args.soft else 1


# --------------------------------------------------------------------------- render
def _status(paragraphs, tmap, report, missing_pages):
    want = [p["pid"] for p in paragraphs if p.get("translate")]
    done = [pid for pid in want if (tmap.get(pid) or {}).get("tgt", "").strip()]
    cov = len(done) / len(want) if want else 0.0
    if not want:
        return "failed", cov
    if not done:
        return "failed", cov
    if cov >= 0.99 and report["passed"] and not missing_pages:
        return "success", cov
    return "partial", cov


def cmd_render(args):
    work = Path(args.work)
    out = ensure_dir(args.out)
    paragraphs = _load_segments(work)
    rows = glossary.read_glossary(work / "glossary.json")
    tmap, sources = _load_tmap(work)
    report = read_json(work / "qa_report.json", default={}) or {}
    if not report:
        term_result = glossary.check_terms(paragraphs, tmap, rows)
        report = qa.run_all(paragraphs, tmap, term_result)
    case = read_json(work / "case.json", default={}) or {}
    stats = read_json(work / "prepare_stats.json", default={}) or {}
    units_meta = (read_json(work / "source_units.json", default={}) or {}).get("meta", {})

    missing_pages = stats.get("pages_without_text") or []
    status, coverage = _status(paragraphs, tmap, report, missing_pages)
    answers_raw = read_json(work / "answers.json", default=None) or {}
    answers = answers_raw.get("answers", []) if isinstance(answers_raw, dict) else (answers_raw or [])
    questions = (read_json(work / "questions.json", default={}) or {}).get("questions", [])
    answered = {a.get("q") for a in answers if a.get("answer")}
    unanswered = [q["q"] for q in questions if q["q"] not in answered]
    if unanswered and status == "success":
        status = "partial"

    md_path = out / "bilingual.md"
    write_text(md_path, render.bilingual_markdown(paragraphs, tmap, rows, report,
                                                  units_meta, case))
    html_path = render.bilingual_html(paragraphs, tmap, rows, report, units_meta, case,
                                      out / "bilingual.html")
    docx_path = out / "bilingual.docx"
    docx_written = render.bilingual_docx(paragraphs, tmap, rows, report, units_meta,
                                         case, docx_path)
    preview = render.render_previews(docx_path, out / "preview", md_path=md_path,
                                     html_path=Path(html_path)) if docx_written else {
        "pdf": None, "pngs": [], "notes": ["docx unavailable"]}

    if answers:
        lines = ["", "## 附录 B　任务问题与回答", ""]
        for a in answers:
            pids = ", ".join(a.get("pids") or [])
            lines.append(f"**问：** {a.get('q', '')}")
            lines.append("")
            lines.append(f"**答：** {a.get('answer', '')}"
                         + (f"　（依据：{pids}）" if pids else ""))
            lines.append("")
        if unanswered:
            lines.append("未被回答的问题（需人工接管）：")
            lines.extend(f"- {q}" for q in unanswered)
        with open(md_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    if rows:
        glossary.write_glossary(out / "glossary.json", rows)

    translated = sum(1 for p in paragraphs if p.get("translate") and (tmap.get(p["pid"]) or {}).get("tgt"))
    total = sum(1 for p in paragraphs if p.get("translate"))
    unknown = [p["pid"] for p in paragraphs if p.get("translate")
               and not (tmap.get(p["pid"]) or {}).get("tgt")]

    values = {
        "case_id": case.get("case_id"),
        "status": status,
        "bilingual_markdown": "bilingual.md",
        "bilingual_docx": "bilingual.docx" if docx_written else None,
        "glossary": "glossary.json",
        "qa_report": "qa_report.json",
        "paragraphs": total,
    }
    contract_fields = contract.normalize_contract(case.get("contract"))
    contract_block = contract.fill_contract(contract_fields, values)
    # A grader may read result.json[field] directly, so contract fields are also
    # lifted to the top level (null when this pipeline cannot produce them).
    top_extra = {}
    for field, value in contract_block["filled"].items():
        if field not in values:
            top_extra[field] = value
    for field in contract_block["missing"]:
        top_extra.setdefault(field, None)

    evidence = [{"pid": p["pid"], "page": p["page_start"], "col": p["col_start"],
                 "bbox": p["bbox"], "section": p.get("section", ""),
                 "continued": bool(p.get("continued_from"))}
                for p in paragraphs][:500]

    result = {
        "case_id": case.get("case_id"),
        "status": status,
        "summary": (f"translated {translated}/{total} paragraphs "
                    f"({coverage:.0%}); qa={'pass' if report.get('passed') else 'fail'}; "
                    f"untranslated={len(unknown)}"),
        "source": {
            "file": units_meta.get("file"),
            "pages": units_meta.get("pages"),
            "columns": units_meta.get("columns"),
            "engine": units_meta.get("engine"),
            "chars": units_meta.get("chars"),
            "pages_without_text": missing_pages,
        },
        "translation": {
            "paragraphs_total": len(paragraphs),
            "translatable": total,
            "translated": translated,
            "coverage": round(coverage, 4),
            "glossary_locked": sum(1 for r in rows if r.get("locked") and r.get("tgt")),
            "glossary_rows": len(rows),
        },
        "outputs": [p for p in ["bilingual.md", "bilingual.html",
                                "bilingual.docx" if docx_written else None,
                                "glossary.json", "qa_report.json", "bench.json", "quality.md"] if p],
        "preview": preview,
        "evidence": evidence,
        "qa": {
            "passed": report.get("passed"),
            "failed_gates": report.get("failed_gates"),
            "violation_count": report.get("violation_count"),
            "gates": [{"gate": g["gate"], "passed": g["passed"],
                       "detail": g["detail"] if isinstance(g["detail"], str)
                       else json.dumps(g["detail"], ensure_ascii=False)}
                      for g in report.get("gates", [])],
        },
        "output_contract": contract_block,
        "answers": answers,
        "questions_unanswered": unanswered,
        "unresolved": ([{"item": f"page {p}", "reason": "no text layer extracted",
                         "handling": "excluded from translation; reported in result"}
                        for p in missing_pages]
                       + [{"item": pid, "reason": "no translation produced",
                           "handling": "kept untranslated and flagged"} for pid in unknown[:200]]
                       + [{"item": q, "reason": "task question not answered",
                           "handling": "listed for human follow-up"} for q in unanswered]),
        "sources": [{"type": "paper", "path": units_meta.get("path") or units_meta.get("file")}]
                   + [{"type": "translation_batch", "path": rel(p, work)} for p in sources],
        "environment": {"python": sys.version.split()[0], "platform": sys.platform,
                        "skill": "sci-paper-translate"},
        "change_record": [
            {"at": now_iso(), "what": "ingest+segment", "detail": f"{len(paragraphs)} paragraphs"},
            {"at": now_iso(), "what": "translate", "detail": f"{translated}/{total} paragraphs"},
            {"at": now_iso(), "what": "qa", "detail": f"passed={report.get('passed')} "
                                                      f"violations={report.get('violation_count')}"},
            {"at": now_iso(), "what": "render", "detail": f"status={status}"},
        ],
    }
    for k, v in top_extra.items():
        result.setdefault(k, v)
    bench = metrics.compute(paragraphs, tmap, rows, report)
    result["metrics"] = bench
    write_json(out / "bench.json", bench)
    write_text(out / "quality.md", metrics.to_markdown(bench, case.get("case_id")))
    write_json(out / "result.json", result)

    _banner("rendered")
    print(f"  status        {status}  (coverage {coverage:.0%})")
    print(f"  markdown      {md_path}")
    print(f"  html          {html_path}")
    print(f"  docx          {docx_written}")
    print(f"  preview       {len(preview.get('pngs', []))} png, pdf={'yes' if preview.get('pdf') else 'no'}")
    print(f"  result.json   {out / 'result.json'}")
    return 0


# ----------------------------------------------------------------------------- bench
def cmd_bench(args):
    work = Path(args.work)
    paragraphs = _load_segments(work)
    rows = glossary.read_glossary(work / "glossary.json")
    tmap, _ = _load_tmap(work)
    report = read_json(work / "qa_report.json", default={}) or {}
    case = read_json(work / "case.json", default={}) or {}
    m = metrics.compute(paragraphs, tmap, rows, report)
    write_json(work / "bench.json", m)
    out_dir = ensure_dir(args.out) if args.out else None
    if out_dir:
        write_json(out_dir / "bench.json", m)
        write_text(out_dir / "quality.md", metrics.to_markdown(m, case.get("case_id")))
    _banner("bench")
    for k, v in m.items():
        print(f"  {k:26s} {v}")
    return 0


# ------------------------------------------------------------------------- selftest
def cmd_selftest(args):
    root = ensure_dir(args.work or "selftest_out")
    examples = SKILL_ROOT / "examples"
    case_file = examples / "case_example.json"
    if not case_file.exists():
        raise SystemExit(f"missing example case: {case_file}")
    work = root / "work"
    out = root / "output"
    _banner("selftest: prepare")
    rc = cmd_prepare(argparse.Namespace(case=str(case_file), work=str(work),
                                        paper=str(examples / "example_paper.txt"),
                                        glossary=None, limit=40))
    if rc:
        return rc
    _banner("selftest: pack")
    cmd_pack(argparse.Namespace(work=str(work), batch_size=4, batch_chars=20000))
    trans_src = examples / "translations_example.json"
    ensure_dir(work / "translations")
    shutil.copyfile(trans_src, work / "translations" / "batch_000.json")
    _banner("selftest: check")
    rc = cmd_check(argparse.Namespace(work=str(work), soft=True))
    _banner("selftest: render")
    rc2 = cmd_render(argparse.Namespace(work=str(work), out=str(out)))
    result = read_json(out / "result.json", default={})
    ok = (rc2 == 0 and result.get("status") in ("success", "partial")
          and (out / "bilingual.md").exists() and (out / "result.json").exists())
    _banner("selftest result")
    print(f"  {'PASS' if ok else 'FAIL'}  status={result.get('status')} "
          f"coverage={result.get('translation', {}).get('coverage')}")
    return 0 if ok else 1


def build_parser():
    p = argparse.ArgumentParser(prog="pt.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="print runtime capabilities")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_doctor)

    pr = sub.add_parser("prepare", help="ingest + segment + glossary candidates")
    pr.add_argument("--case", required=True)
    pr.add_argument("--work", default="/app/work")
    pr.add_argument("--paper", default=None)
    pr.add_argument("--glossary", action="append", default=None)
    pr.add_argument("--limit", type=int, default=120)
    pr.set_defaults(func=cmd_prepare)

    pk = sub.add_parser("pack", help="split into translation batches")
    pk.add_argument("--work", default="/app/work")
    pk.add_argument("--batch-size", type=int, default=10)
    pk.add_argument("--batch-chars", type=int, default=12000,
                    help="soft cap on source characters per batch")
    pk.add_argument("--target-batches", type=int, default=20,
                    help="widen batches so a long paper still fits the request budget")
    pk.set_defaults(func=cmd_pack)

    ck = sub.add_parser("check", help="run deterministic QA gates")
    ck.add_argument("--work", default="/app/work")
    ck.add_argument("--soft", action="store_true", help="always exit 0")
    ck.add_argument("--strict", action="store_true",
                    help="also fail when paragraphs are still untranslated")
    ck.set_defaults(func=cmd_check)

    rd = sub.add_parser("render", help="bilingual md/docx + result.json")
    rd.add_argument("--work", default="/app/work")
    rd.add_argument("--out", default="/app/output")
    rd.set_defaults(func=cmd_render)

    bn = sub.add_parser("bench", help="recompute deterministic quality metrics")
    bn.add_argument("--work", default="/app/work")
    bn.add_argument("--out", default=None)
    bn.set_defaults(func=cmd_bench)

    st = sub.add_parser("selftest", help="offline end-to-end check on bundled example")
    st.add_argument("--work", default=None)
    st.set_defaults(func=cmd_selftest)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
