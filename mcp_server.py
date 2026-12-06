"""MCP server for pdf2md. Returns a summary and the output path, never the
document body, so conversion costs almost no tokens. Read the .md afterwards
(whole or in part) only if the content is actually needed."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

SCRIPT = Path(__file__).with_name("pdf2md.py")
mcp = MCPServer("pdf2md")


@mcp.tool()
def convert_pdf(
    path: str,
    deep: bool = False,
    pages: str = "",
    out_dir: str = "",
    ocr: str = "auto",
    force: bool = False,
    recursive: bool = False,
) -> str:
    """Convert a PDF (or a folder / glob of PDFs) to Markdown on the local machine.
    Also accepts .pptx, .docx and .xlsx files (pages/ocr do not apply to those).

    Writes <name>.md beside each PDF (or into out_dir) and returns a JSON summary:
    status, page count, approximate token size and the markdown path. It does NOT
    return the text. Check approx_tokens, then Read or Grep the .md as needed.

    path: absolute path to a PDF, a folder, or a glob pattern.
    deep: use Docling ML models. Slower; use for complex multi-column layouts,
          dense tables, or when the fast result looks wrong.
    pages: optional 1-based selection such as "1-5,8,20-".
    ocr: "auto" (scanned pages only), "off", or "force".
    force: reconvert even when an up-to-date .md already exists.
    """
    cmd = [sys.executable, str(SCRIPT), path, "--json", "--ocr", ocr]
    if deep:
        cmd.append("--deep")
    if pages:
        cmd += ["--pages", pages]
    if out_dir:
        cmd += ["--out-dir", out_dir]
    if force:
        cmd.append("--force")
    if recursive:
        cmd.append("--recursive")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = proc.stdout.strip()
    try:
        start = out.index("[")
        return json.dumps(json.loads(out[start:]), indent=1)
    except ValueError:
        return f"pdf2md failed (exit {proc.returncode}): {(proc.stderr or out).strip()[-1500:]}"


if __name__ == "__main__":
    mcp.run()
