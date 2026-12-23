# Float 淘宝购物助手桥接

Render 托管远程 Streamable HTTP MCP；Windows 电脑运行本地淘宝 MCP 与 Agent。淘宝 Chrome profile、Cookie 和扫码登录状态只留在 Windows 本机。

```
Float ──HTTP(MCP_TOKEN)──> Render /mcp ──WSS(AGENT_TOKEN)──> Windows agent.py
                                                                  │ stdio JSON-RPC
                                                                  ▼
                                                        taobao-mcp/run_mcp_stdio.py
                                                                  │ Playwright
                                                                  ▼
                                                        本机 Google Chrome（持久 profile）
```

## Render
Root Directory: render
Build: npm install
Start: npm start
Health check: /healthz（`agentConnected` 为 true 才说明电脑端已连上）
Environment: MCP_TOKEN（Float Bearer Token）, AGENT_TOKEN（Windows Agent WSS Token）

## Windows

依赖：Python 3.12、uv、Google Chrome。无需克隆任何上游仓库——`windows-agent/taobao-mcp/run_mcp_stdio.py` 就是本机的 MCP 实现（原先文档里的 `sailoflight/taobao-mcp` 已转私有，无法克隆）。

一键初始化：

```powershell
cd windows-agent
powershell -ExecutionPolicy Bypass -File setup.ps1
```

脚本会：创建 `.venv`（Python 3.12）→ 安装 `websockets==12.0`、`playwright` → 校验 MCP 入口 → 写入 `RELAY_WS` / `TAOBAO_MCP_DIR` / `TAOBAO_PYTHON` 三个用户环境变量。

启动：

```bat
start.bat
```

首次启动会自动打开一个独立 profile 的 Chrome（`%LOCALAPPDATA%\taobao-float-agent\chrome-profile`），用手机淘宝扫码登录；登录态只写在这个本机目录里。

本机自检（不经过 Render）：

```powershell
.venv\Scripts\python.exe tools_check.py           # 协议：initialize + tools/list
.venv\Scripts\python.exe tools_check.py status     # 淘宝登录态
.venv\Scripts\python.exe tools_check.py search 保温杯
.venv\Scripts\python.exe tools_check.py product 123456789
.venv\Scripts\python.exe tools_check.py cart
.venv\Scripts\python.exe tools_check.py tracking
```

日志：`windows-agent/agent.log`（连接与转发）、`windows-agent/taobao-mcp/taobao_mcp.log`（页面操作）。

## 工具
| 工具 | 参数 | 说明 |
| --- | --- | --- |
| taobao_session | action: status / login | 登录态检查，或打开扫码页 |
| taobao_search | keyword, min_price, max_price, sort, max_results | 搜索结果列表 |
| taobao_product | id, mode: coarse/fine | 标题、价格、店铺、SKU、评价摘录 |
| taobao_compare | ids[], sort_by: price/unit | 多商品横向对比 |
| taobao_cart | action: list / add / add_batch, confirm | 加购必须先预览再 `confirm=true` |
| taobao_tracking | action: list | 订单/物流摘要 |

## Float
名称：淘宝购物助手
URL：`https://<render-host>/mcp`
直连模式：关闭
访问 Token：MCP_TOKEN
工具描述：淘宝商品搜索、详情、SKU、评价、商品横向比较、购物车读取和加购、订单物流查询。加购先预览并取得用户明确同意后执行；禁止提交订单和付款。

## 边界
- 选择器基于 2026-12 的淘宝 PC 页面结构，页面改版会导致解析不全；此时工具会返回 `warnings` 而不是编造数据。
- 不承诺完整历史订单导出，物流只给摘要。
- 不绕过淘宝验证码/风控；遇上验证码需在可见 Chrome 里人工处理。
- Cookie、密码、浏览器 profile 不上传云端。
- 建议把本 GitHub 仓库设为 Private。

## 已知解析差异（实测）
- `taobao_search`：淘宝已改成「双列卡片 + 信息流」，商品链接大多是 `click.simba.taobao.com` 广告跳转，**商品 ID 取的是跳转 URL 里的 `id=`**，不是 `item.htm?id=`；部分卡片没有商品 ID（纯推荐位），会被跳过。
- `taobao_product`：`price_text` 常为空（页面只渲染数字价，无整段价格文案），以 `price` 为准；`reviews` 为空属正常——评价在独立模块，需要单独滚动加载，工具会在 `warnings` 里说明而不是编造。
- `taobao_cart`：已过滤「消费券官方立减…」这类促销横条（它们内部也有商品链接）；数量列在部分卡片取不到，留空。
- `taobao_tracking`：同一订单会被嵌套容器重复捕获，已按订单号去重并保留信息最全的一条；订单里的金额、状态是页面原文。

## 排障
- 看 `windows-agent/agent.log`（中转/重连/每次任务耗时）与 `windows-agent/taobao-mcp/taobao_mcp.log`（浏览器动作/解析）。
- `windows-agent/diag_proc.ps1` → 输出 `%TEMP%\proc_diag.txt`，含 healthz、agent 进程链、chrome 进程数、相关计划任务。
- **进程看起来有「两层」是正常的**：`uv venv` 生成的 `python.exe` 是 trampoline，会再拉起基础解释器，所以会看到 `venv\Scripts\python.exe agent.py`（父）→ `Python312\python.exe agent.py`（真进程）→ 同样两层跑 `run_mcp_stdio.py`。判断是否起了多个 Agent，要数 **cmdline 含 `agent.py` 的根进程**，不是数 python.exe 总数。
- 打 Render 报 `SSLEOFError` 属本地代理（7897）干扰，跑脚本前清空 `HTTP_PROXY`/`HTTPS_PROXY`。
- 想不经过 Render 直接联调本机 MCP：先停掉 Agent（Chrome profile 被独占），再跑 `python tools_check.py search 保温杯`。

