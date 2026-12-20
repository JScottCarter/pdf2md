@echo off
setlocal
if not defined PDF2MD_HOME set "PDF2MD_HOME=%USERPROFILE%\.pdf2md"
if not exist "%PDF2MD_HOME%\venv\Scripts\python.exe" if exist "%LOCALAPPDATA%\pdf2md\venv\Scripts\python.exe" set "PDF2MD_HOME=%LOCALAPPDATA%\pdf2md"
if not exist "%PDF2MD_HOME%\venv\Scripts\python.exe" (
  echo pdf2md is not set up yet. Run setup.ps1 first. 1>&2
  exit /b 2
)
"%PDF2MD_HOME%\venv\Scripts\python.exe" "%~dp0pdf2md.py" %*
