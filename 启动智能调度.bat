@echo off
cd /d "%~dp0"
py -3 -B visual_run.py --rider %*
pause
