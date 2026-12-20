# pdf2md

Convert PDFs and Office documents to clean Markdown on your own machine.

Built for working with LLM agents such as Claude Code: instead of spending
tokens (and context window) having a model read a PDF, convert it locally on
the CPU, then let the agent grep or read only the parts it needs.

```
> pdf2md report.pdf
ok      37 pp  ~ 28,221 tok    10.5s  C:\docs\report.md
      saves up to ~58,016 tok of page images vs sending the PDF to Claude
      restored 8 line-break hyphens
```

The Markdown goes to disk. Only that summary reaches the model.

## Example

[examples/first-research-paper](examples/first-research-paper) is a real,
unedited conversion of a 10-page two-column journal article, in both fast and
deep mode, with the flaws left in.

| | |
|---|---|
| Conversion time | 2.7 s fast, 20 s deep, CPU only |
| Markdown size | about 9,000 tokens |
| Sending the same PDF to Claude | up to about 24,700 tokens (text plus page images) |
| Saved per full read | up to about 15,700 tokens, roughly 64% |

Token figures are estimates. The example page shows how they are derived.

## What it does

- **Fast mode (default).** [PyMuPDF4LLM](https://github.com/pymupdf/pymupdf4llm)
  with its layout model. Headings, lists, tables and code blocks, at several
  pages per second.
- **Scanned pages.** Pages with no text layer are rasterized at 300 dpi and
  read with [RapidOCR](https://github.com/RapidAI/RapidOCR). This covers scans
  and "Print to PDF" output. Detection is per page, so mixed documents work.
- **Deep mode (`--deep`).** [Docling](https://github.com/docling-project/docling)
  ML layout and table models, for multi-column papers and dense tables.
- **Office files.** `.pptx`, `.docx` and `.xlsx` are accepted and routed to
  Docling automatically.
- **Cleanup passes** for artifacts the converters leave behind:
  - hyphens dropped where a compound breaks across lines (`wellknown` back
    to `well-known`), while leaving genuinely wrapped words joined
  - words split by narrow table columns (`Ver-<br>sion` to `Version`)
  - table-of-contents rows full of dot leaders, turned into a compact list
  - check and cross icons misread as struck-through letters
  - small-caps headings with scrambled case (`COnTInue WITH DRaFTS`)
- **Token estimate.** Each PDF's summary shows how many page-image tokens you
  avoid by not sending the PDF to the model.
- **Batch friendly.** Files, folders and globs in one call. Large PDFs are
  split across worker processes. Up-to-date outputs are skipped.
- **Agent integration.** A Claude Code skill and an MCP server, both of which
  return a summary and a path, never the document body.

## Install

Requires Windows and [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`).
uv downloads Python 3.12 itself.

```powershell
git clone https://github.com/JScottCarter/pdf2md.git
cd pdf2md
.\setup.ps1                   # fast mode, about 300 MB
.\setup.ps1 -Deep             # adds Docling and PyTorch, a few GB
.\setup.ps1 -Deep -Skill -Mcp # also wire it into Claude Code
```

The virtual environments and uv's Python are created in `%USERPROFILE%\.pdf2md`,
outside the repo. Set `PDF2MD_HOME` to put them somewhere else, but not under
AppData: Windows gives Store-packaged apps (the Claude desktop app is one) a
private copy of AppData, so an environment created there from inside such an
app does not exist for any other program, and the MCP server fails to start
with "The system cannot find the path specified."

## Use

```powershell
.\pdf2md.cmd file.pdf                    # writes file.md beside the PDF
.\pdf2md.cmd C:\docs -r -o C:\out        # a whole folder tree
.\pdf2md.cmd paper.pdf --deep            # complex layout
.\pdf2md.cmd big.pdf -p 1-20,45          # selected pages
.\pdf2md.cmd deck.pptx notes.docx        # Office files
```

| Flag | Purpose |
|---|---|
| `-o DIR` | write the .md files to DIR instead of beside each source |
| `-p 1-5,8,20-` | page selection, 1-based |
| `--deep` | use Docling |
| `--ocr auto\|off\|force` | default `auto` runs OCR only on pages with no text layer |
| `--images` | also save embedded images to `<name>_images/` (fast mode) |
| `--no-hyphen-fix` | skip the line-break hyphen repair |
| `-r` | recurse into folders |
| `-f` | reconvert even when the .md is newer than the source |
| `-w N` | worker processes (default 4) |
| `--json` | print the summary as JSON |

## Claude Code

`setup.ps1 -Skill` installs a skill that tells Claude to convert first, check
the token estimate, and then read or grep the Markdown.

`setup.ps1 -Mcp` registers an MCP server with one tool, `convert_pdf`. To do it
by hand:

```powershell
claude mcp add --scope user pdf2md -- "$env:USERPROFILE\.pdf2md\venv\Scripts\python.exe" "C:\path\to\pdf2md\mcp_server.py"
```

## Performance

Measured on a 24-thread laptop CPU:

| Input | Speed |
|---|---|
| Text PDF, fast mode | 3 to 6 pages per second |
| Scanned pages, OCR | about 5 seconds per page |
| Deep mode | 3 to 4 seconds per page, plus about 10 seconds of model load |

A 2,794-page technical manual converted in about 8 minutes in fast mode.

ONNX Runtime starts one spinning thread per core in every session. Several
worker processes doing that at once is far slower than one, so pdf2md caps the
threads per worker. `PDF2MD_ORT_THREADS` overrides the cap.

## Known limits

- OCR can confuse look-alike characters (`I`/`l`, `O`/`0`). Check exact
  figures that come from scanned pages.
- Icons in tables (check marks, crosses) are sometimes dropped by the
  converter. Do not treat such a column as complete.
- Words split inside table cells *without* a hyphen are left alone, because
  there is no safe way to tell they are one word.
- Very irregular tables can come out with cells scrambled. Try `--deep`.
- Deep mode keeps less heading structure than fast mode on plain prose.
- No progress bar. A long run prints nothing until it finishes.
- Windows only for now. The Python code is mostly portable, but the launcher
  and setup script are not.

## Windows Smart App Control

Smart App Control blocks unsigned binaries that Microsoft's reputation service
does not know yet. Two things follow from that:

- The CUDA builds of PyTorch may be blocked, while the CPU build loads fine.
  If Docling fails to import after `setup.ps1 -Deep`, reinstall PyTorch in the
  deep venv with `uv pip install --torch-backend cpu torch torchvision`.
- A package released in the last day or so can be blocked until it gains
  reputation. Pin the previous version in the venv.

The error to look for is `An Application Control policy has blocked this file`.

## Licenses

The code in this repository is MIT licensed. It depends on packages with their
own terms, which you should review before any commercial use:

- PyMuPDF and PyMuPDF4LLM: AGPL-3.0 or a commercial license from Artifex
- PyMuPDF Layout: its own license terms, see the package
- Docling: MIT
- RapidOCR: Apache-2.0

The converted article under `examples/` is CC BY-NC, not MIT. See the notice
in that folder.
