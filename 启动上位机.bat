@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动飞镖机器人上位机...
python -m dart_hmi %*
if errorlevel 1 pause
