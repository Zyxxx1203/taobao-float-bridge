"""本机联调脚本：不经过 Render，直接驱动 run_mcp_stdio.py。

用法：
  .venv\\Scripts\\python.exe tools_check.py            # 只测协议：initialize + tools/list
  .venv\\Scripts\\python.exe tools_check.py status      # 再查淘宝登录状态（会打开 Chrome）
  .venv\\Scripts\\python.exe tools_check.py search 保温杯
  .venv\\Scripts\\python.exe tools_check.py product 123456789
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENTRY = os.path.join(HERE, "taobao-mcp", "run_mcp_stdio.py")


class Client:
    def __init__(self):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        self.p = subprocess.Popen(
            [sys.executable, "-B", "-u", ENTRY],
            cwd=os.path.dirname(ENTRY),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self.i = 0

    def req(self, method, params=None):
        self.i += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.i, "method": method,
                                       "params": params or {}}, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("MCP 进程退出")
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            if o.get("id") == self.i:
                if "error" in o:
                    raise RuntimeError(o["error"])
                return o["result"]

    def tool(self, name, args):
        r = self.req("tools/call", {"name": name, "arguments": args})
        return r

    def close(self):
        try:
            self.p.terminate()
        except Exception:
            pass


def main():
    c = Client()
    try:
        init = c.req("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                    "clientInfo": {"name": "tools_check", "version": "1.0"}})
        print("serverInfo:", json.dumps(init.get("serverInfo"), ensure_ascii=False))
        tools = c.req("tools/list")["tools"]
        print("tools:", ", ".join(t["name"] for t in tools))

        arg = sys.argv[1] if len(sys.argv) > 1 else ""
        if arg == "status":
            print(c.tool("taobao_session", {"action": "status"})["content"][0]["text"])
        elif arg == "login":
            print(c.tool("taobao_session", {"action": "login"})["content"][0]["text"])
        elif arg == "search":
            kw = sys.argv[2] if len(sys.argv) > 2 else "保温杯"
            print(c.tool("taobao_search", {"keyword": kw, "max_results": 5})["content"][0]["text"])
        elif arg == "product":
            print(c.tool("taobao_product", {"id": sys.argv[2], "mode": "fine"})["content"][0]["text"])
        elif arg == "cart":
            print(c.tool("taobao_cart", {"action": "list"})["content"][0]["text"])
        elif arg == "tracking":
            print(c.tool("taobao_tracking", {"action": "list"})["content"][0]["text"])
    finally:
        c.close()


if __name__ == "__main__":
    main()
