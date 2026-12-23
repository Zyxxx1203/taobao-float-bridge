# Float 淘宝购物助手桥接

Render 托管远程 Streamable HTTP MCP；Windows 电脑运行官方上游 Taobao Sourcing MCP 与本地 Agent。淘宝 Chrome profile、Cookie 和扫码登录状态只留在 Windows 本机。

## Render
Root Directory: render
Build: npm install
Start: npm start
Health check: /healthz
Environment: MCP_TOKEN（Float Bearer Token）, AGENT_TOKEN（Windows Agent WSS Token）

## Windows
安装 Python 3.12、uv、Google Chrome。克隆 https://github.com/sailoflight/taobao-mcp 到本机（目录设为 TAOBAO_MCP_DIR），按上游 README 执行 uv venv --python 3.12 && uv pip install -e ".[dev]"。首次扫码由本人在可见 Chrome 完成。
设置 RELAY_WS=wss://<render-host>/agent?token=<AGENT_TOKEN>，TAOBAO_MCP_DIR=<上游仓库路径>，运行 windows-agent/start.bat。

## Float
名称：淘宝购物助手
URL：https://<render-host>/mcp
直连模式：关闭
访问 Token：MCP_TOKEN
工具描述：淘宝商品搜索、详情、SKU、评价、商品横向比较、购物车读取和加购、订单物流查询。加购先预览并取得用户明确同意后执行；禁止提交订单和付款。

## 边界
上游工具能力以实时工具列表为准。订单接口主要提供物流摘要，不承诺完整历史订单导出。此桥接不会绕过淘宝验证码/风控；Cookie、密码和浏览器 profile 不上传云端。当前仓库先以公开代码部署，建议将 GitHub 仓库切换为 Private。
