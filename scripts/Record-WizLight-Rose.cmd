@echo off
cd /d "%~dp0.."
py -3.10 "%~dp0record_rose_comparison.py" --record
pause
