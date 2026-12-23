# Float 淘宝购物助手 · Windows 端一键初始化
# 用法：
#   powershell -ExecutionPolicy Bypass -File setup.ps1
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -AgentToken "xxxxx" -Start
#
# 说明：本机 taobao-mcp/ 目录内已包含自实现的 stdio MCP（run_mcp_stdio.py），
# 不再从 GitHub 克隆上游（上游仓库已私有）。淘宝登录态只保存在本机 Chrome profile。

param(
  [string]$AgentToken = "",
  [string]$RelayBase = "wss://taobao-float-bridge.onrender.com",
  [switch]$Start
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Here ".venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$Upstream = Join-Path $Here "taobao-mcp"

Write-Host "=== 1/5 检查依赖 ===" -ForegroundColor Cyan
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  throw "缺少 uv，请先安装：https://docs.astral.sh/uv/getting-started/installation/"
}
$Py312 = "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python312\python.exe"
if (-not (Test-Path $Py312)) {
  $Py312 = (py -3.12 -c "import sys;print(sys.executable)" 2>$null)
  if (-not $Py312) { throw "缺少 Python 3.12，请先安装" }
}
$Chrome = @(
  "C:\Program Files\Google\Chrome\Application\chrome.exe",
  "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
  "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Chrome) { throw "缺少 Google Chrome，请先安装" }
Write-Host "Python 3.12: $Py312"
Write-Host "Chrome: $Chrome"

Write-Host "=== 2/5 创建虚拟环境并安装依赖 ===" -ForegroundColor Cyan
if (-not (Test-Path $VenvPython)) {
  uv venv --python $Py312 $Venv
}
uv pip install --python $VenvPython websockets==12.0 playwright

Write-Host "=== 3/5 检查 MCP 入口 ===" -ForegroundColor Cyan
$Entry = Join-Path $Upstream "run_mcp_stdio.py"
if (-not (Test-Path $Entry)) { throw "缺少 MCP 入口：$Entry（请完整解压仓库）" }
Write-Host "入口就绪：$Entry"

Write-Host "=== 4/5 写入环境变量 ===" -ForegroundColor Cyan
if ([string]::IsNullOrWhiteSpace($AgentToken)) {
  $AgentToken = Read-Host "粘贴 Render 的 AGENT_TOKEN"
}
if ([string]::IsNullOrWhiteSpace($AgentToken)) { throw "AGENT_TOKEN 不能为空" }
$Relay = "$RelayBase/agent?token=$AgentToken"
[Environment]::SetEnvironmentVariable("RELAY_WS", $Relay, "User")
[Environment]::SetEnvironmentVariable("TAOBAO_MCP_DIR", $Upstream, "User")
[Environment]::SetEnvironmentVariable("TAOBAO_PYTHON", $VenvPython, "User")
$env:RELAY_WS = $Relay
$env:TAOBAO_MCP_DIR = $Upstream
$env:TAOBAO_PYTHON = $VenvPython
Write-Host "RELAY_WS 已写入（token 长度 $($AgentToken.Length)）"

Write-Host "=== 5/5 启动 ===" -ForegroundColor Cyan
Write-Host "首次使用请在弹出的 Chrome 窗口用手机淘宝扫码登录。"
if ($Start) {
  & $VenvPython (Join-Path $Here "agent.py")
} else {
  Write-Host "初始化完成。运行 start.bat（或 setup.ps1 -Start）启动客户端。" -ForegroundColor Green
}
