@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
echo.
echo  Literature Tracker - TOC 图片补录
echo  1. 检查缺图论文，仅生成报告
echo  2. 核验并补录到本地 papers.json
echo  3. 复查全部已有图片，仅生成报告
echo  4. 从干净的 main 重新核验并推送到新的 GitHub 分支
echo  5. 退出
choice /C 12345 /N /M "请选择 1-5 "
if errorlevel 5 exit /b 0
set "MODE="
if errorlevel 4 (set "MODE=--publish") else if errorlevel 3 (set "MODE=--verify") else if errorlevel 2 (set "MODE=--apply")
"%PY%" scripts\local_toc.py %MODE%
if errorlevel 1 echo 检查未完成，请查看上方提示。
pause
