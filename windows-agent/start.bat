@echo off
setlocal
if "%RELAY_WS%"=="" (echo 请先设置 RELAY_WS 环境变量。& pause & exit /b 1)
if "%TAOBAO_MCP_DIR%"=="" set TAOBAO_MCP_DIR=%~dp0taobao-mcp
python -m pip install -r "%~dp0requirements.txt"
python "%~dp0agent.py"
pause
