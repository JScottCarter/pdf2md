"""pdf2md: convert PDFs to Markdown locally, on CPU (or GPU in deep mode).

Fast mode  : PyMuPDF4LLM + layout model, automatic OCR on scanned pages.
Deep mode  : Docling (ML layout and table models), for hard documents.

Prints a short summary only. The Markdown goes to disk, so a caller (human
or LLM) never has to pay for the PDF content unless it chooses to read it.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

# Where the virtual environments live. Override with PDF2MD_HOME.
# Not under AppData: Windows gives Store-packaged apps a private copy of
# AppData, so environments created there are invisible to every other app.
def _home() -> Path:
    if os.environ.get("PDF2MD_HOME"):
        return Path(os.environ["PDF2MD_HOME"])
    new = Path.home() / ".pdf2md"
    old = Path(os.environ.get("LOCALAPPDATA", "")) / "pdf2md"
    if not new.exists() and os.environ.get("LOCALAPPDATA") and old.exists():
        return old  # installs made before the move
    return new


HOME = _home()
DEEP_PY = HOME / "venv-deep" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
CHUNK_MIN_PAGES = 40  # split a single PDF across workers at or above this size
CHUNK_SIZE = 20
OCR_DPI = 300
# Anthropic's PDF docs: each page image uses at most 1,568 visual tokens.
PDF_IMAGE_TOKENS_PER_PAGE = 1568
OFFICE_EXT = {".pptx", ".docx", ".xlsx"}  # always converted by Docling
ALL_EXT = OFFICE_EXT | {".pdf"}


# ---------------------------------------------------------------- helpers
def parse_pages(spec: str | None, total: int) -> list[int] | None:
    """'1-5,8,20-' (1-based, inclusive) -> sorted 0-based page list."""
    if not spec:
        return None
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo = int(a) if a else 1
            hi = int(b) if b else total
        else:
            lo = hi = int(part)
        out.update(range(max(lo, 1) - 1, min(hi, total)))
    if not out:
        raise ValueError(f"page spec '{spec}' selects nothing (document has {total} pages)")
    return sorted(out)


def collect(inputs: list[str], recursive: bool) -> list[Path]:
    found: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            it = p.rglob("*") if recursive else p.glob("*")
            found.extend(sorted(f for f in it if f.is_file() and f.suffix.lower() in ALL_EXT and not f.name.startswith("~$")))
        elif p.is_file():
            found.append(p)
        else:
            hits = [Path(h) for h in glob.glob(item, recursive=True)]
            if not hits:
                raise FileNotFoundError(f"no such file, folder or pattern: {item}")
            found.extend(sorted(h for h in hits if h.suffix.lower() in ALL_EXT))
    seen, uniq = set(), []
    for f in found:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def out_path(pdf: Path, out_dir: str | None) -> Path:
    base = Path(out_dir).resolve() if out_dir else pdf.parent
    return base / (pdf.stem + ".md")


# ---------------------------------------------------------------- engines
def _limit_model_threads() -> None:
    """Cap ONNX Runtime threads in this process (PDF2MD_ORT_THREADS).

    By default every ONNX session starts one spinning thread per core. Several
    worker processes doing that at once thrash the CPU: measured 25 s/page
    with 4 workers against under 1 s/page alone.
    """
    n = int(os.environ.get("PDF2MD_ORT_THREADS", "0") or 0)
    if n <= 0:
        return
    import onnxruntime as ort

    if getattr(ort.InferenceSession, "_pdf2md_capped", False):
        return
    original = ort.InferenceSession.__init__

    def capped(self, path_or_bytes, sess_options=None, *a, **kw):
        so = sess_options or ort.SessionOptions()
        so.intra_op_num_threads = n
        so.inter_op_num_threads = 1
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        original(self, path_or_bytes, so, *a, **kw)

    ort.InferenceSession.__init__ = capped
    ort.InferenceSession._pdf2md_capped = True



def _fast_chunk(pdf: str, pages: list[int] | None, ocr: str, image_dir: str | None) -> str:
    """Runs in a worker process."""
    import contextlib
    import io

    _limit_model_threads()
    import pymupdf
    import pymupdf4llm

    pymupdf.set_messages(path=os.devnull)
    base: dict = dict(show_progress=False, header=False, footer=False)
    doc = pymupdf.open(pdf)
    plist = pages if pages is not None else list(range(doc.page_count))

    def needs_ocr(n: int) -> bool:
        if ocr == "off":
            return False
        return ocr == "force" or len(doc[n].get_text().strip()) < 20

    # group consecutive pages by whether they have a usable text layer
    runs: list[tuple[bool, list[int]]] = []
    for n in plist:
        flag = needs_ocr(n)
        if runs and runs[-1][0] == flag:
            runs[-1][1].append(n)
        else:
            runs.append((flag, [n]))

    out: list[str] = []
    sink = io.StringIO()  # the library is chatty
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for scanned, run in runs:
            if not scanned:
                kw = dict(base, pages=run, use_ocr=ocr != "off")
                if image_dir:
                    kw.update(write_images=True, image_path=image_dir)
                out.append(pymupdf4llm.to_markdown(doc, **kw))
                continue
            # No text layer (scans, "Print to PDF" output). Rasterize at 300 dpi
            # first: OCR straight off vector pages produces strikethrough noise.
            for i in range(0, len(run), 5):
                tmp = pymupdf.open()
                for n in run[i : i + 5]:
                    pg = doc[n]
                    pix = pg.get_pixmap(dpi=OCR_DPI)
                    np_ = tmp.new_page(width=pg.rect.width, height=pg.rect.height)
                    np_.insert_image(np_.rect, pixmap=pix)
                out.append(pymupdf4llm.to_markdown(tmp, force_ocr=True, ocr_dpi=OCR_DPI, **base))
                tmp.close()
    doc.close()
    return "\n\n".join(s.strip() for s in out if s.strip())


_DEEP_CONV = None


def _deep(pdf: str, pages: list[int] | None, ocr: str) -> str:
    global _DEEP_CONV
    if _DEEP_CONV is None:  # load the models once per run, not once per file
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        os.environ.setdefault("TQDM_DISABLE", "1")
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        opts = PdfPipelineOptions()
        opts.do_ocr = ocr != "off"
        opts.do_table_structure = True
        _DEEP_CONV = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
        )
    conv = _DEEP_CONV
    kw = {}
    if pages:
        kw["page_range"] = (pages[0] + 1, pages[-1] + 1)
    return _compact_tables(conv.convert(pdf, **kw).document.export_to_markdown())


def _compact_tables(md: str) -> str:
    """Docling pads table cells for alignment; that is pure token waste."""
    import re

    lines = []
    for line in md.splitlines():
        if line.startswith("|"):
            line = re.sub(r"-{4,}", "---", re.sub(r" {2,}", " ", line))
        lines.append(line)
    return "\n".join(lines)


_OFFICE_CONV = None


def convert_office(args, files: list[Path]) -> list[dict]:
    """PowerPoint, Word and Excel files. Needs Docling (the deep venv)."""
    global _OFFICE_CONV
    import html

    out = []
    for src in files:
        md = out_path(src, args.out_dir)
        rec = {"pdf": str(src), "markdown": str(md), "engine": "docling"}
        out.append(rec)
        try:
            if not args.force and md.exists() and md.stat().st_mtime >= src.stat().st_mtime:
                rec.update(status="skipped", note="markdown is newer than the source; use --force to redo")
                continue
            job = {"md": md, "t0": time.time()}
            if _OFFICE_CONV is None:
                from docling.document_converter import DocumentConverter

                _OFFICE_CONV = DocumentConverter()
            doc = _OFFICE_CONV.convert(str(src)).document
            if src.suffix.lower() == ".pptx":
                rec["pages"] = len(doc.pages)
            _finish(rec, job, lambda d=doc: html.unescape(_compact_tables(d.export_to_markdown())))
        except Exception as e:  # noqa: BLE001
            rec.update(status="error", note=f"{type(e).__name__}: {e}")
    return out


def _office_via_deep_venv(args, files: list[Path]) -> list[dict]:
    """Fast venv has no Docling: hand the Office files to the deep venv."""
    if not DEEP_PY.exists():
        return [
            {"pdf": str(f), "markdown": "", "engine": "docling", "status": "error",
             "note": "Office files need the deep venv, which is not installed"}
            for f in files
        ]
    cmd = [str(DEEP_PY), os.path.abspath(__file__), *map(str, files), "--json"]
    if args.out_dir:
        cmd += ["--out-dir", args.out_dir]
    if args.force:
        cmd.append("--force")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return json.loads(proc.stdout[proc.stdout.index("[") :])
    except ValueError:
        tail = (proc.stderr or proc.stdout).strip()[-400:]
        return [
            {"pdf": str(f), "markdown": "", "engine": "docling", "status": "error", "note": tail}
            for f in files
        ]


def repair_hyphens(pdf: Path, pages: list[int] | None, md: str) -> tuple[str, int]:
    """Restore hyphens the converter dropped where a compound broke across lines.

    The converter joins "well-" + "known" into "wellknown". For every
    line-end hyphen in the PDF we decide whether it was a real hyphen or just
    word wrap ("some-" + "thing"), using a dictionary and the document itself.
    """
    import re

    import pymupdf

    try:
        from spellchecker import SpellChecker

        vocab = SpellChecker(language=["en", "es"])
    except Exception:  # noqa: BLE001  (no dictionary: do nothing rather than guess)
        return md, 0

    def known(w: str) -> bool:
        return bool(vocab.known([w.lower()]))

    letters = r"A-Za-zÀ-ɏ"
    pairs: dict[tuple[str, str], int] = {}
    with pymupdf.open(pdf) as doc:
        for n in pages if pages is not None else range(doc.page_count):
            lines = [
                "".join(s["text"] for s in ln["spans"]).strip()
                for b in doc[n].get_text("dict")["blocks"]
                if b["type"] == 0
                for ln in b["lines"]
            ]
            for a, b in zip(lines, lines[1:]):
                left = re.search(rf"([{letters}]+)[-­‐]$", a)
                right = re.match(rf"([{letters}]+)", b)
                if left and right and right.group(1)[0].islower():
                    key = (left.group(1), right.group(1))
                    pairs[key] = pairs.get(key, 0) + 1
    if not pairs:
        return md, 0

    # Does this document wrap words with hyphens at all? Evidence: a break
    # whose halves are not both words but whose join is ("inves-" + "tigation").
    wraps = any(known(l + r) and not (known(l) and known(r)) for l, r in pairs)

    fixed = 0
    for (l, r), breaks in pairs.items():
        joined, hyph = l + r, f"{l}-{r}"
        hits = len(re.findall(rf"(?<![{letters}]){re.escape(joined)}(?![{letters}])", md))
        if hits == 0 or hits > breaks:
            continue  # already fine, or the joined form is used elsewhere on purpose
        if hyph in md:
            real = True  # the author writes it hyphenated elsewhere
        elif not wraps:
            real = True  # no word wrap in this document: every line-end hyphen is real
        elif known(joined):
            real = False
        else:
            real = known(l) and known(r)
        if real:
            md = re.sub(rf"(?<![{letters}]){re.escape(joined)}(?![{letters}])", hyph, md)
            fixed += hits
    return md, fixed


def fix_smallcaps_headings(md: str) -> tuple[str, int]:
    """Headings set in small caps come out with scrambled case
    ("3. COnTInue WITH DRaFTS"). Detect that pattern and uppercase the line.
    Ordinary camelCase ("JavaScript", "XMLView") is left alone: the tell is a
    word that ends in capitals after a lowercase letter ("DRaFTS", "anD")."""
    import re

    fixed = 0
    out = []
    for line in md.splitlines():
        m = re.match(r"^(#{1,6} +)(.*)$", line)
        if m and "`" not in line:
            words = [w for w in re.findall(r"[A-Za-z]+", m.group(2)) if len(w) > 1]
            weird = [w for w in words if not (w.isupper() or w.islower() or w[1:].islower())]
            tail_caps = [w for w in weird if re.search(r"[a-z][A-Z]+$", w)]
            flips = max((len(re.findall(r"[a-z][A-Z]", w)) for w in weird), default=0)
            # a normally capitalized long word ("Landmark") never appears in a
            # small-caps heading, so its presence means ordinary mixed case
            normal = any(len(w) >= 4 and w[0].isupper() and w[1:].islower() for w in words)
            if tail_caps and words and not normal and (
                (len(weird) >= 2 and len(weird) / len(words) >= 0.4) or flips >= 3
            ):
                line = m.group(1) + m.group(2).upper()
                fixed += 1
        out.append(line)
    return "\n".join(out), fixed


def cleanup(md: str) -> tuple[str, dict]:
    """Fix two converter artifacts in fast-mode output.

    1. Table-of-contents rows padded with dot leaders ("Title. . . . . 12")
       become compact list items ("- Title (p. 12)").
    2. A single struck-through character is never real strikethrough. In a
       table cell it is a check or cross icon misread as "L" / "x".
    """
    import re

    stats = {"toc_rows": 0, "icons": 0}
    toc = re.compile(r"^\|?\s*(\**)(.+?)(?:\s*\.){4,}\s*(\d+)\s*\**\s*\|?\s*$")
    out: list[str] = []
    after_toc = False
    for line in md.splitlines():
        m = toc.match(line)
        if m:
            bold, title, page = m.group(1), m.group(2).strip(), m.group(3)
            out.append(f"- {bold}{title}{bold} (p. {page})")
            stats["toc_rows"] += 1
            after_toc = True
            continue
        if after_toc and re.fullmatch(r"\|(-+\|)+", line.strip()):
            continue  # separator row of a table that is now a list
        after_toc = False
        out.append(line)
    md = "\n".join(out)

    def icon(m: re.Match) -> str:
        stats["icons"] += 1
        ch = m.group(2)
        mark = {"L": "✓", "V": "✓", "v": "✓", "x": "✗", "X": "✗", "×": "✗"}.get(ch, ch)
        return f"{m.group(1)}{mark}{m.group(3)}"

    md = re.sub(r"(\|)~~(?:<u>)?([^~\s|])(?:</u>)?~~(\|)", icon, md)
    md = re.sub(r"(\|)~~(?:<u>)?([^~\s|])(?:</u>)?~~(\|)", icon, md)  # adjacent cells share a pipe

    def unstrike(m: re.Match) -> str:
        stats["icons"] += 1
        return m.group(1)

    md = re.sub(r"(?<!~)~~(?:<u>)?([^~\s])(?:</u>)?~~(?!~)", unstrike, md)
    md, stats["cell_hyphens"] = _fix_cell_hyphens(md)
    md, stats["smallcaps_headings"] = fix_smallcaps_headings(md)
    return md, stats


def _fix_cell_hyphens(md: str, log: list | None = None) -> tuple[str, int]:
    """Table cells keep their line wraps as "<br>", so a word split by the
    narrow column shows up as "Ver-<br>sion". Rejoin it ("Version"), or keep
    the hyphen when it is a real compound ("one-<br>time" -> "one-time")."""
    import re
    from collections import Counter

    L = r"A-Za-zÀ-ɏ"
    pat = re.compile(rf"([{L}]+)-<br>([a-zà-ɏ]+)")
    if not pat.search(md):
        return md, 0
    try:
        from spellchecker import SpellChecker

        # English only: short Spanish words ("con", "cal") make random
        # syllables look like real words and produce false compounds.
        vocab = SpellChecker(language="en")

        def known(w: str) -> bool:
            return bool(vocab.known([w.lower()]))
    except Exception:  # noqa: BLE001
        def known(w: str) -> bool:
            return False

    # how the document itself writes things outside of wrapped cells
    words = Counter(w.lower() for w in re.findall(rf"[{L}]+", md))
    pairs = Counter(
        (a.lower(), b.lower()) for a, b in re.findall(rf"([{L}]+)-(?=([{L}]+))", md)
    )
    count = 0

    def fix(m: re.Match) -> str:
        nonlocal count
        l, r = m.group(1), m.group(2)
        joined, as_word, as_pair = (l + r).lower(), 0, 0
        as_word, as_pair = words[joined], pairs[(l.lower(), r.lower())]
        if as_word or as_pair:
            real = as_pair > as_word
        elif known(joined):
            real = False
        else:
            real = known(l) and known(r) and len(l) > 2 and len(r) > 2
        count += 1
        if log is not None:
            log.append((l, r, "hyphen" if real else "join"))
        return f"{l}-{r}" if real else f"{l}{r}"

    for _ in range(4):  # a word can be split over three or more lines
        md, n = pat.subn(fix, md)
        if not n:
            break
    return md, count


def page_count(pdf: Path) -> int:
    import pymupdf

    with pymupdf.open(pdf) as doc:
        if doc.needs_pass:
            raise ValueError("PDF is password protected")
        return doc.page_count


# ---------------------------------------------------------------- driver
def convert_all(args, pdfs: list[Path]) -> list[dict]:
    if args.out_dir:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)

    results: dict[Path, dict] = {}
    jobs: dict[Path, dict] = {}
    for pdf in pdfs:
        md = out_path(pdf, args.out_dir)
        rec = {"pdf": str(pdf), "markdown": str(md), "engine": "deep" if args.deep else "fast"}
        results[pdf] = rec
        try:
            if (
                not args.force
                and not args.pages
                and md.exists()
                and md.stat().st_mtime >= pdf.stat().st_mtime
            ):
                rec.update(status="skipped", note="markdown is newer than the PDF; use --force to redo")
                continue
            total = page_count(pdf)
            pages = parse_pages(args.pages, total)
            rec["pages"] = len(pages) if pages else total
            # Sent to Claude as a PDF, every page also costs a page image
            # (at most 1,568 tokens each) on top of its text.
            rec["pdf_image_tokens_max"] = rec["pages"] * PDF_IMAGE_TOKENS_PER_PAGE
            jobs[pdf] = {"md": md, "pages": pages, "total": total, "t0": time.time()}
        except Exception as e:  # noqa: BLE001
            rec.update(status="error", note=f"{type(e).__name__}: {e}")

    if args.deep:
        for pdf, job in jobs.items():
            job["t0"] = time.time()

            def produce(pdf=pdf, job=job) -> str:
                text = _deep(str(pdf), job["pages"], args.ocr)
                text, n = fix_smallcaps_headings(text)
                if n:
                    results[pdf]["smallcaps_headings"] = n
                if not args.no_hyphen_fix:
                    try:
                        text, n = repair_hyphens(pdf, job["pages"], text)
                        if n:
                            results[pdf]["hyphens_restored"] = n
                    except Exception:  # noqa: BLE001
                        pass
                return text

            _finish(results[pdf], job, produce)
        return list(results.values())

    # fast mode: fan files (and page chunks of big files) across processes
    tasks = []  # (pdf, order, page list or None)
    for pdf, job in jobs.items():
        plist = job["pages"] if job["pages"] is not None else list(range(job["total"]))
        if len(plist) >= CHUNK_MIN_PAGES and args.workers > 1:
            size = max(2, min(CHUNK_SIZE, -(-len(plist) // args.workers)))
            for i in range(0, len(plist), size):
                tasks.append((pdf, i, plist[i : i + size]))
        else:
            tasks.append((pdf, 0, job["pages"]))

    def image_dir(pdf: Path) -> str | None:
        if not args.images:
            return None
        d = jobs[pdf]["md"].with_name(jobs[pdf]["md"].stem + "_images")
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    parts: dict[Path, dict[int, str]] = {p: {} for p in jobs}
    errors: dict[Path, str] = {}
    workers = max(1, min(args.workers, len(tasks)))
    # share the cores between workers instead of letting each grab all of them
    os.environ.setdefault(
        "PDF2MD_ORT_THREADS", str(max(1, min(6, (os.cpu_count() or 4) // workers)))
    )
    if workers == 1:
        for pdf, order, pl in tasks:
            try:
                parts[pdf][order] = _fast_chunk(str(pdf), pl, args.ocr, image_dir(pdf))
            except Exception as e:  # noqa: BLE001
                errors[pdf] = f"{type(e).__name__}: {e}"
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(_fast_chunk, str(pdf), pl, args.ocr, image_dir(pdf)): (pdf, order)
                for pdf, order, pl in tasks
            }
            for fut in as_completed(futs):
                pdf, order = futs[fut]
                try:
                    parts[pdf][order] = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors[pdf] = f"{type(e).__name__}: {e}"

    for pdf, job in jobs.items():
        if pdf in errors:
            results[pdf].update(status="error", note=errors[pdf])
            continue
        text = "\n\n".join(parts[pdf][k].strip() for k in sorted(parts[pdf]))
        text, stats = cleanup(text)
        results[pdf].update({k: v for k, v in stats.items() if v})
        if not args.no_hyphen_fix:
            try:
                text, n = repair_hyphens(pdf, job["pages"], text)
                if n:
                    results[pdf]["hyphens_restored"] = n
            except Exception:  # noqa: BLE001  (a cosmetic pass must never fail the conversion)
                pass
        _finish(results[pdf], job, lambda t=text: t)
    wall = round(time.time() - min((j["t0"] for j in jobs.values()), default=time.time()), 1)
    for pdf in jobs:  # per-file timing is meaningless when files run in parallel
        results[pdf]["seconds"] = wall if len(jobs) == 1 else None
    if len(jobs) > 1:
        results[next(iter(jobs))]["batch_seconds"] = wall
    return list(results.values())


def _finish(rec: dict, job: dict, produce) -> None:
    try:
        text = produce().strip() + "\n"
        job["md"].write_text(text, encoding="utf-8")
        rec.update(
            status="ok",
            chars=len(text),
            approx_tokens=len(text) // 4,
            seconds=round(time.time() - job["t0"], 1),
        )
        if len(text) < 200 * max(rec.get("pages", 1), 1) / 10:
            rec["note"] = "very little text extracted; try --ocr force or --deep"
    except Exception as e:  # noqa: BLE001
        rec.update(status="error", note=f"{type(e).__name__}: {e}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pdf2md", description="Convert PDFs to Markdown locally. Output is written next to each PDF."
    )
    ap.add_argument("inputs", nargs="+", help="PDF (or .pptx/.docx/.xlsx) files, folders, or glob patterns")
    ap.add_argument("-o", "--out-dir", help="write all .md files here instead of beside each PDF")
    ap.add_argument("-p", "--pages", help="1-based page selection, e.g. 1-5,8,20-")
    ap.add_argument("--deep", action="store_true", help="use Docling (slower, best on complex layouts and tables)")
    ap.add_argument("--ocr", choices=["auto", "off", "force"], default="auto", help="OCR policy (default auto: only scanned pages)")
    ap.add_argument("--images", action="store_true", help="also save embedded images to <name>_images/ (fast mode)")
    ap.add_argument("--no-hyphen-fix", action="store_true", help="skip restoring hyphens lost at line breaks (fast mode)")
    ap.add_argument("-r", "--recursive", action="store_true", help="recurse into folders")
    ap.add_argument("-f", "--force", action="store_true", help="reconvert even if the .md is up to date")
    ap.add_argument("-w", "--workers", type=int, default=4, help="parallel processes in fast mode (the models are already multi-threaded, so more rarely helps)")
    ap.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = ap.parse_args(argv)

    # deep mode lives in its own venv so the fast path stays light
    if args.deep:
        try:
            import docling  # noqa: F401
        except ImportError:
            if not DEEP_PY.exists():
                print("deep mode is not installed (expected " + str(DEEP_PY) + ")", file=sys.stderr)
                return 2
            if Path(sys.executable).resolve() == DEEP_PY.resolve():
                print("docling failed to import inside the deep venv", file=sys.stderr)
                return 2
            cmd = [str(DEEP_PY), os.path.abspath(__file__), *(argv if argv is not None else sys.argv[1:])]
            return subprocess.call(cmd)

    try:
        files = collect(args.inputs, args.recursive)
        if not files:
            raise FileNotFoundError("no PDF, PowerPoint, Word or Excel files found")
        office = [f for f in files if f.suffix.lower() in OFFICE_EXT]
        pdfs = [f for f in files if f.suffix.lower() not in OFFICE_EXT]
        if args.out_dir:
            Path(args.out_dir).mkdir(parents=True, exist_ok=True)
        results = convert_all(args, pdfs) if pdfs else []
        if office:
            try:
                import docling  # noqa: F401

                results += convert_office(args, office)
            except ImportError:
                results += _office_via_deep_venv(args, office)
    except (FileNotFoundError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(results, indent=1))
    else:
        for r in results:
            if r["status"] == "ok":
                secs = f"{r['seconds']:>6}s" if r.get("seconds") is not None else " " * 7
                print(f"ok    {r.get('pages', '-'):>4} pp  ~{r['approx_tokens']:>7,} tok  {secs}  {r['markdown']}")
            else:
                print(f"{r['status']:<5} {r['pdf']}")
            if r["status"] == "ok" and r.get("pdf_image_tokens_max"):
                print(f"      saves up to ~{r['pdf_image_tokens_max']:,} tok of page images vs sending the PDF to Claude")
            if r.get("smallcaps_headings"):
                print(f"      normalized {r['smallcaps_headings']} small-caps headings")
            if r.get("toc_rows"):
                print(f"      compacted {r['toc_rows']} table-of-contents rows")
            if r.get("icons"):
                print(f"      fixed {r['icons']} icons misread as struck-through letters")
            if r.get("cell_hyphens"):
                print(f"      repaired {r['cell_hyphens']} words split across lines in table cells")
            if r.get("hyphens_restored"):
                print(f"      restored {r['hyphens_restored']} line-break hyphens")
            if r.get("note"):
                print(f"      note: {r['note']}")
        total = next((r["batch_seconds"] for r in results if "batch_seconds" in r), None)
        if total is not None:
            print(f"batch finished in {total}s")
    return 0 if all(r["status"] != "error" for r in results) else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
