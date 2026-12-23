"""Windows 端 Agent：把 Render 中继的 WebSocket 任务转发给本机淘宝 MCP (stdio)。

链路：Float → Render /mcp → /agent (WSS) → 本进程 → taobao-mcp/run_mcp_stdio.py → 本机 Chrome

必须的环境变量：
  RELAY_WS        wss://<host>/agent?token=<AGENT_TOKEN>
  TAOBAO_MCP_DIR  本机 taobao-mcp 目录（含 run_mcp_stdio.py）
  TAOBAO_PYTHON   运行 MCP 的 python（默认当前解释器）
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import traceback

import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, "agent.log")


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        print(line, flush=True)
    except Exception:
        pass


def require_env(name):
    v = os.environ.get(name, "").strip()
    if not v:
        log("缺少环境变量 %s，无法启动" % name)
        raise SystemExit(2)
    return v


RELAY_WS = require_env("RELAY_WS")
UPSTREAM_DIR = os.environ.get("TAOBAO_MCP_DIR") or os.path.join(HERE, "taobao-mcp")
PYTHON = os.environ.get("TAOBAO_PYTHON") or sys.executable
ENTRY = os.path.join(UPSTREAM_DIR, "run_mcp_stdio.py")


class StdioMCP:
    """最小 MCP stdio 客户端：按行收发 JSON-RPC，同步阻塞（在线程里跑）。"""

    def __init__(self):
        if not os.path.exists(ENTRY):
            raise RuntimeError("找不到 MCP 入口：%s" % ENTRY)
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        self.p = subprocess.Popen(
            [PYTHON, "-B", "-u", ENTRY],
            cwd=UPSTREAM_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self.i = 0
        self.dead = False
        init = self.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "float-taobao-agent", "version": "1.1.0"},
        }, timeout=60)
        self.notify("notifications/initialized", {})
        log("MCP 子进程就绪：%s" % (init or {}).get("serverInfo"))

    def _write(self, obj):
        if self.p.poll() is not None:
            self.dead = True
            raise RuntimeError("淘宝 MCP 子进程已退出（code=%s）" % self.p.returncode)
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.p.stdin.flush()

    def request(self, method, params, timeout=150):
        self.i += 1
        rid = self.i
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + timeout
        while True:
            if time.time() > deadline:
                raise RuntimeError("MCP 调用超时：%s" % method)
            line = self.p.stdout.readline()
            if not line:
                self.dead = True
                raise RuntimeError("淘宝 MCP 子进程已退出")
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                log("MCP 非 JSON 输出：%s" % line[:200])
                continue
            if o.get("id") != rid:
                continue  # 服务端通知或其它响应，忽略
            if "error" in o:
                raise RuntimeError((o["error"] or {}).get("message", "MCP error"))
            return o.get("result")

    def notify(self, method, params):
        try:
            self._write({"jsonrpc": "2.0", "method": method, "params": params})
        except Exception:
            pass

    def call_tool(self, name, args):
        res = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout=150)
        return flatten(res)

    def close(self):
        try:
            if self.p and self.p.poll() is None:
                self.p.terminate()
                try:
                    self.p.wait(timeout=5)
                except Exception:
                    self.p.kill()
        except Exception:
            pass


def flatten(res):
    """把 MCP CallToolResult 拍平成纯文本，让 Render 端直接当字符串透出。"""
    if isinstance(res, str):
        return res
    if not isinstance(res, dict):
        return json.dumps(res, ensure_ascii=False)
    content = res.get("content")
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text") or "")
            else:
                parts.append(json.dumps(c, ensure_ascii=False))
        text = "\n".join(parts)
        return text
    return json.dumps(res, ensure_ascii=False)


async def serve(mcp):
    async with websockets.connect(
        RELAY_WS, ping_interval=25, ping_timeout=25, max_size=16 * 1024 * 1024
    ) as ws:
        log("已连接 Render 中继，保持此窗口运行。")
        async for raw in ws:
            try:
                task = json.loads(raw)
            except Exception:
                log("中继消息非 JSON：%s" % str(raw)[:200])
                continue
            if task.get("type") != "rpc":
                continue
            tid = task.get("id")
            method = task.get("method")
            params = task.get("params") or {}
            log("收到任务 %s / %s" % (method, tid))
            started = time.time()
            try:
                if method == "tools/list":
                    result = await asyncio.to_thread(mcp.request, "tools/list", {})
                else:
                    result = await asyncio.to_thread(mcp.call_tool, method, params)
                reply = {"type": "result", "id": tid, "result": result}
            except Exception as e:
                log("任务失败 %s：%s\n%s" % (method, e, traceback.format_exc()))
                reply = {"type": "result", "id": tid, "error": str(e)}
            log("任务完成 %s，耗时 %.1fs" % (tid, time.time() - started))
            await ws.send(json.dumps(reply, ensure_ascii=False))


def ensure_login(mcp):
    """启动时检查登录态；未登录则自动打开扫码页（窗口留在这个进程里，方便扫码）。"""
    if os.environ.get("SKIP_AUTO_LOGIN") == "1":
        return
    try:
        text = mcp.call_tool("taobao_session", {"action": "status", "format": "json"})
        data = json.loads(text)
    except Exception as e:
        log("登录态检查失败：%s" % e)
        return
    if data.get("logged_in"):
        log("淘宝已登录：%s" % (data.get("nickname") or "未知用户"))
        return
    log("淘宝未登录，打开扫码页")
    try:
        mcp.call_tool("taobao_session", {"action": "login"})
        log("扫码页已打开，请用手机淘宝扫码")
    except Exception as e:
        log("打开扫码页失败：%s" % e)


async def main():
    log("Agent 启动，入口 %s" % ENTRY)
    backoff = 3
    first = True
    while True:
        mcp = None
        try:
            mcp = StdioMCP()
            backoff = 3
            if first:
                first = False
                await asyncio.to_thread(ensure_login, mcp)
            await serve(mcp)
            log("连接已关闭，准备重连")
        except KeyboardInterrupt:
            log("用户中断")
            break
        except Exception as e:
            log("异常：%s\n%s" % (e, traceback.format_exc()))
            log("%ss 后重试" % backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
        finally:
            if mcp:
                mcp.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
