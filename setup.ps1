<#
.SYNOPSIS
  Sets up pdf2md: creates the Python environments and, optionally, installs
  the Claude Code skill and MCP server.

.EXAMPLE
  .\setup.ps1                 # fast mode only (about 300 MB)
  .\setup.ps1 -Deep           # also Docling: deep mode and Office files (a few GB)
  .\setup.ps1 -Deep -Skill -Mcp
#>
param(
    [switch]$Deep,   # install Docling (deep mode, .pptx/.docx/.xlsx)
    [switch]$Skill,  # copy the Claude Code skill into ~/.claude/skills/pdf2md
    [switch]$Mcp     # register the MCP server with Claude Code (user scope)
)
$ErrorActionPreference = 'Stop'

$repo = $PSScriptRoot
$home2 = $env:PDF2MD_HOME
if (-not $home2) { $home2 = Join-Path $env:USERPROFILE '.pdf2md' }

# --- find uv -----------------------------------------------------------------
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $uv = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter uv.exe -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
}
if (-not $uv) {
    Write-Host 'uv was not found. Install it first:  winget install astral-sh.uv' -ForegroundColor Yellow
    exit 1
}

# --- Python ------------------------------------------------------------------
# Keep uv's Python beside the environments, not in AppData. Windows gives
# Store-packaged apps (the Claude desktop app, for one) a private copy of
# AppData, so anything created there is invisible to every other program.
$pyDir = Join-Path $home2 'python'
function Find-BasePython {
    Get-ChildItem $pyDir -Directory -Filter 'cpython-3.12*' -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName 'python.exe' } |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
$basePy = Find-BasePython
if (-not $basePy) {
    & $uv python install 3.12 --install-dir $pyDir --no-bin
    $basePy = Find-BasePython
}
if (-not $basePy) { throw "Python 3.12 could not be installed to $pyDir" }

function New-Env([string]$name, [string]$requirements) {
    $venv = Join-Path $home2 $name
    $py = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $py)) { & $uv venv $venv --python $basePy }
    & $uv pip install --python $py -r (Join-Path $repo $requirements)
    if ($LASTEXITCODE -ne 0) { throw "package install failed for $name" }
    return $py
}

Write-Host "Environments go in $home2"
$py = New-Env 'venv' 'requirements.txt'
& $py -c "import pymupdf4llm, rapidocr, onnxruntime; print('fast mode ready')"

if ($Deep) {
    $deepPy = New-Env 'venv-deep' 'requirements-deep.txt'
    & $deepPy -c "import docling, torch; print('deep mode ready, torch', torch.__version__)"
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Docling did not load. See "Windows Smart App Control" in the README.' -ForegroundColor Yellow
    }
}

if ($Skill) {
    $dest = Join-Path $env:USERPROFILE '.claude\skills\pdf2md'
    New-Item -ItemType Directory -Force $dest | Out-Null
    (Get-Content (Join-Path $repo 'skill\SKILL.md') -Raw).Replace('{{PDF2MD_DIR}}', $repo) |
        Set-Content (Join-Path $dest 'SKILL.md') -Encoding utf8
    Write-Host "Skill installed to $dest"
}

if ($Mcp) {
    $claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
    if (-not $claude) {
        Write-Host 'Claude Code CLI not found; skipping MCP registration.' -ForegroundColor Yellow
    } else {
        & $claude mcp remove --scope user pdf2md 2>$null | Out-Null
        & $claude mcp add --scope user pdf2md -- $py (Join-Path $repo 'mcp_server.py')
    }
}

Write-Host ''
Write-Host "Done. Try:  $repo\pdf2md.cmd <file.pdf>"
