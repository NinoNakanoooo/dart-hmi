@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 以【模拟下位机】模式启动，无需硬件，可完整演示全部功能。
python -m dart_hmi --sim
if errorlevel 1 pause
