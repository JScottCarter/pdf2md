---
name: pdf2md
description: Convert PDFs (and .pptx, .docx, .xlsx) to Markdown locally on the CPU instead of reading the file with tokens. Use whenever a PDF or Office document needs to be read, searched, summarized, quoted or converted, and before using the Read tool on any PDF longer than a couple of pages. Handles single files, folders and globs, scanned PDFs (automatic OCR), and a deep mode for complex layouts.
---

# pdf2md

A local converter at `{{PDF2MD_DIR}}\pdf2md.cmd`.
It writes `<name>.md` next to each source file and prints one summary line per
file. The point is to keep document content out of the context window until it
is needed.

## Use

```powershell
& "{{PDF2MD_DIR}}\pdf2md.cmd" "C:\path\file.pdf"
```

Inputs can be files, folders, or globs, several at once.

PowerPoint, Word and Excel files (`.pptx`, `.docx`, `.xlsx`) are accepted too.
They always go through Docling, with or without `--deep`, and `--pages`,
`--ocr` and `--images` do not apply to them. Use this instead of reading an
Office file directly when only its text and tables are needed.

| Flag | Purpose |
|---|---|
| `-o DIR` | write the .md files to DIR instead of beside the source |
| `-p 1-5,8,20-` | only these pages (1-based) |
| `--deep` | Docling ML models: slower, best for multi-column papers and dense tables |
| `--ocr auto\|off\|force` | default `auto` OCRs only pages with no text layer |
| `--images` | also save embedded images to `<name>_images/` |
| `--no-hyphen-fix` | skip the pass that restores hyphens lost at line breaks |
| `-r` | recurse into folders |
| `-f` | reconvert even if the .md is newer than the source |
| `--json` | machine-readable summary |

## Workflow

1. Run the converter. Do not Read the PDF itself.
2. Look at the `~N tok` figure in the summary.
   - Small (under about 10k): Read the whole .md.
   - Large: Grep the .md for what is needed, or Read it in ranges.
3. If the summary notes "very little text extracted", or the Markdown looks
   wrong (scrambled columns, broken tables), rerun with `--deep -f`.
4. An existing up-to-date .md is reused ("skipped"), so rerunning is free.

## Notes

- Speed: roughly 3 to 6 pages/second for text PDFs, about 5 seconds/page for
  OCR, about 3 to 4 seconds/page in deep mode plus a 10 second model load.
- OCR output can confuse similar glyphs (I/l, O/0). Flag that to the user when
  exact figures from a scanned PDF matter.
- Check and cross icons in tables can be missed entirely. Do not treat a
  ✓/✗ column as complete.
- Password-protected PDFs are reported as errors, not converted.
- If a run fails with "An Application Control policy has blocked this file"
  (Windows Smart App Control), pin that package to an older version in the
  venv. Do not disable the control.
