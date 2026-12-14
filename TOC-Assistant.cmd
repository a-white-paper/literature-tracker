@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
if not "%~1"=="" goto pdf
echo.
echo  Literature Tracker - TOC 图片补录
echo  1. 检查缺图论文，仅生成报告
echo  2. 核验并补录到本地 papers.json
echo  3. 复查全部已有图片，仅生成报告
echo  4. 从干净的 main 重新核验并推送到新的 GitHub 分支
echo  5. 退出
echo  6. 检查开放 PDF 并打开本地核对报告
echo  也可以把本地 PDF 拖到这个程序上进行离线检查。
choice /C 123456 /N /M "请选择 1-6 "
if errorlevel 7 exit /b 1
if errorlevel 6 goto online
if errorlevel 5 exit /b 0
if not errorlevel 1 exit /b 1
set "MODE="
if errorlevel 4 (set "MODE=--publish") else if errorlevel 3 (set "MODE=--verify") else if errorlevel 2 (set "MODE=--apply")
"%PY%" scripts\local_toc.py %MODE%
goto done
:online
"%PY%" scripts\toc_pdf.py --open-access --resume --show
goto done
:pdf
"%PY%" scripts\toc_pdf.py --show %*
:done
if errorlevel 1 echo 检查未完成，请查看上方提示。
pause
