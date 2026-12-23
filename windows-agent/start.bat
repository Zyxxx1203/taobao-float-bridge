@echo off
chcp 65001 >nul
setlocal
set HERE=%~dp0
set PY=%HERE%.venv\Scripts\python.exe

if not exist "%PY%" (
  echo [错误] 找不到虚拟环境：%PY%
  echo 请先运行 setup.ps1 完成初始化。
  pause & exit /b 1
)
if "%RELAY_WS%"=="" (
  echo [错误] 未设置 RELAY_WS，请先运行 setup.ps1 或手动设置：
  echo   setx RELAY_WS "wss://taobao-float-bridge.onrender.com/agent?token=你的AGENT_TOKEN"
  pause & exit /b 1
)
if "%TAOBAO_MCP_DIR%"=="" set TAOBAO_MCP_DIR=%HERE%taobao-mcp
if "%TAOBAO_PYTHON%"=="" set TAOBAO_PYTHON=%PY%

echo 启动淘宝 MCP Agent，保持此窗口运行；关闭窗口即断开。
"%PY%" "%HERE%agent.py"
echo.
echo Agent 已退出，按任意键关闭。
pause >nul
