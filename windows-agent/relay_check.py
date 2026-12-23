"""端到端联调：直接请求 Render 的 /mcp（Streamable HTTP），验证整条链路。

用法：
  set MCP_TOKEN=xxxx
  python relay_check.py session
  python relay_check.py list
  python relay_check.py search 保温杯
  python relay_check.py product 123456789
  python relay_check.py cart
  python relay_check.py tracking
"""

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("RELAY_MCP_URL", "https://taobao-float-bridge.onrender.com/mcp")
TOKEN = os.environ.get("MCP_TOKEN", "")


def post(payload, timeout=150):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE, data=body, method="POST",
        headers={
            "Authorization": "Bearer " + TOKEN,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        ctype = r.headers.get("Content-Type", "")
    if "text/event-stream" in ctype:
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk and chunk != "[DONE]":
                    return json.loads(chunk)
        raise RuntimeError("SSE 里没有 data 行：%s" % raw[:300])
    return json.loads(raw) if raw.strip() else {}


def main():
    if not TOKEN:
        raise SystemExit("缺少 MCP_TOKEN 环境变量")

    init = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {},
        "clientInfo": {"name": "relay_check", "version": "1.0"}}})
    print("initialize ->", json.dumps(init.get("result", {}).get("serverInfo"), ensure_ascii=False))

    arg = sys.argv[1] if len(sys.argv) > 1 else "list"
    if arg == "list":
        res = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t["name"] for t in res.get("result", {}).get("tools", [])]
        print("tools ->", ", ".join(names))
        return

    arg2 = sys.argv[2] if len(sys.argv) > 2 else ""
    if arg == "session":
        name, args = "taobao_session", {"action": "status"}
    elif arg == "login":
        name, args = "taobao_session", {"action": "login"}
    elif arg == "search":
        name, args = "taobao_search", {"keyword": arg2 or "保温杯", "max_results": 5}
    elif arg == "product":
        if not arg2:
            raise SystemExit("用法：relay_check.py product <商品ID>")
        # 注意：Render 这一层对外用的是 Float schema（product_id），
        # translate() 才会把它转成上游的 id。
        name, args = "taobao_product", {"product_id": arg2, "mode": "fine"}
    elif arg == "cart":
        name, args = "taobao_cart", {"action": "list"}
    elif arg == "compare":
        ids = sys.argv[2:]
        if len(ids) < 2:
            raise SystemExit("用法：relay_check.py compare <商品ID1> <商品ID2> ...")
        name, args = "taobao_compare", {"product_ids": ids, "sort_by": "price"}
    elif arg == "tracking":
        name, args = "taobao_tracking", {"action": "list"}
    else:
        raise SystemExit("未知子命令：%s" % arg)
    res = post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": name, "arguments": args}})
    if "error" in res:
        print("ERROR:", json.dumps(res["error"], ensure_ascii=False))
        return
    result = res.get("result", {})
    print("isError:", result.get("isError"))
    for c in result.get("content", []):
        if c.get("type") == "text":
            print(c.get("text"))


if __name__ == "__main__":
    main()
