$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Upstream = Join-Path $Here "taobao-mcp"
$Relay = "wss://taobao-float-bridge.onrender.com/agent?token="
$AgentToken = Read-Host "粘贴 Render 的 AGENT_TOKEN"
if ([string]::IsNullOrWhiteSpace($AgentToken)) { throw "AGENT_TOKEN 不能为空" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "请先安装 Git for Windows" }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "请先安装 uv：https://docs.astral.sh/uv/getting-started/installation/" }
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw "请先安装 Python 3.12" }

if (-not (Test-Path $Upstream)) {
  git clone https://github.com/sailoflight/taobao-mcp.git $Upstream
}
Push-Location $Upstream
try {
  uv venv --python 3.12
  uv pip install -e ".[dev]"
} finally { Pop-Location }

$VenvPython = Join-Path $Upstream ".venv\Scripts\python.exe"
& $VenvPython -m pip install websockets==12.0
[Environment]::SetEnvironmentVariable("RELAY_WS", ($Relay + $AgentToken), "User")
[Environment]::SetEnvironmentVariable("TAOBAO_MCP_DIR", $Upstream, "User")
[Environment]::SetEnvironmentVariable("TAOBAO_PYTHON", $VenvPython, "User")
$env:RELAY_WS = $Relay + $AgentToken
$env:TAOBAO_MCP_DIR = $Upstream
$env:TAOBAO_PYTHON = $VenvPython
Write-Host "安装完成。正在启动淘宝 MCP Agent；请在首次打开的 Chrome 中扫码登录。"
& $VenvPython (Join-Path $Here "agent.py")
