import asyncio,json,os,subprocess,sys
import websockets

RELAY_WS=os.environ["RELAY_WS"]
UPSTREAM_DIR=os.environ.get("TAOBAO_MCP_DIR",os.path.join(os.path.dirname(__file__),"taobao-mcp"))
PYTHON=os.environ.get("TAOBAO_PYTHON",sys.executable)

class StdioMCP:
 def __init__(self):
  self.p=subprocess.Popen([PYTHON,"-B","run_mcp_stdio.py"],cwd=UPSTREAM_DIR,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=sys.stderr,text=True,encoding="utf-8",bufsize=1)
  self.i=0
  self.request_raw("initialize",{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"float-taobao-agent","version":"1.0.0"}})
  self.notify("notifications/initialized",{})
 def request_raw(self,method,params):
  self.i+=1;rid=self.i
  self.p.stdin.write(json.dumps({"jsonrpc":"2.0","id":rid,"method":method,"params":params},ensure_ascii=False)+"\n");self.p.stdin.flush()
  while True:
   line=self.p.stdout.readline()
   if not line:raise RuntimeError("淘宝 MCP 子进程已退出")
   try:o=json.loads(line)
   except:continue
   if o.get("id")==rid:
    if "error" in o:raise RuntimeError(o["error"].get("message","MCP error"))
    return o.get("result")
 def notify(self,method,params):
  self.p.stdin.write(json.dumps({"jsonrpc":"2.0","method":method,"params":params},ensure_ascii=False)+"\n");self.p.stdin.flush()
 def call_tool(self,name,args):
  return self.request_raw("tools/call",{"name":name,"arguments":args})

async def main():
 while True:
  try:
   mcp=StdioMCP()
   async with websockets.connect(RELAY_WS,ping_interval=25,ping_timeout=25,max_size=4*1024*1024) as ws:
    print("已连接 Render 淘宝 MCP 中继。保持此窗口运行。")
    async for raw in ws:
     task=json.loads(raw)
     if task.get("type")!="rpc":continue
     try:
      result=await asyncio.to_thread(mcp.call_tool,task["method"],task.get("params",{}))
      reply={"type":"result","id":task["id"],"result":result}
     except Exception as e:reply={"type":"result","id":task["id"],"error":str(e)}
     await ws.send(json.dumps(reply,ensure_ascii=False))
  except KeyboardInterrupt:break
  except Exception as e:print("连接中断：",e,"；8秒后重试");await asyncio.sleep(8)

if __name__=="__main__":asyncio.run(main())
