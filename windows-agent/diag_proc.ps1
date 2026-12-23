$out = "$env:TEMP\proc_diag.txt"
$lines = @()
$lines += "time=$(Get-Date -Format 'HH:mm:ss')"
try { $h = (Invoke-WebRequest -UseBasicParsing -Uri "https://taobao-float-bridge.onrender.com/healthz" -TimeoutSec 40).Content } catch { $h = "ERR $($_.Exception.Message)" }
$lines += "healthz=$h"
$procs = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*agent.py*' -or $_.CommandLine -like '*run_mcp_stdio.py*' })
$lines += "count=$($procs.Count)"
foreach ($p in $procs) {
  $lines += ("pid={0} parent={1} started={2} cmd={3}" -f $p.ProcessId, $p.ParentProcessId, $p.CreationDate, $p.CommandLine)
}
$lines += "--- chrome ---"
$chrome = @(Get-Process chrome -ErrorAction SilentlyContinue)
$lines += "chrome_procs=$($chrome.Count)"
$lines += "--- scheduled tasks ---"
$tasks = @(Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -match 'taobao|float|淘宝' })
if ($tasks.Count -eq 0) { $lines += "none" } else { foreach ($t in $tasks) { $lines += ("task={0} state={1}" -f $t.TaskName, $t.State) } }
$lines | Set-Content -Path $out -Encoding UTF8
