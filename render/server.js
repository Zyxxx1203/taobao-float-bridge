import express from "express";
import { WebSocketServer, WebSocket } from "ws";
import { randomUUID, timingSafeEqual } from "node:crypto";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { CallToolRequestSchema, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";

const app=express(); app.use(express.json({limit:"2mb"}));
const PORT=process.env.PORT||10000, TOKEN=process.env.MCP_TOKEN, AGENT_TOKEN=process.env.AGENT_TOKEN;
let agent=null; const pending=new Map();
function safeEqual(a,b){if(!a||!b)return false;const x=Buffer.from(a),y=Buffer.from(b);return x.length===y.length&&timingSafeEqual(x,y);}
function bearer(req){const h=req.headers.authorization||"";return h.startsWith("Bearer ")?h.slice(7):"";}
function sendTask(method,params={}){return new Promise((resolve,reject)=>{if(!agent||agent.readyState!==WebSocket.OPEN)return reject(new Error("Windows 淘宝客户端未连接；请启动电脑端 Agent"));const id=randomUUID(),timer=setTimeout(()=>{pending.delete(id);reject(new Error("本地浏览器执行超时"));},120000);pending.set(id,{resolve,reject,timer});agent.send(JSON.stringify({type:"rpc",id,method,params}));});}
const schemas={
taobao_session:{type:"object",properties:{action:{type:"string",enum:["status","login"]}},required:["action"]},
taobao_search:{type:"object",properties:{keyword:{type:"string"},min_price:{type:"number"},max_price:{type:"number"},sort:{type:"string"},max_results:{type:"integer"},format:{type:"string",enum:["json","md"]}},required:["keyword"]},
taobao_product:{type:"object",properties:{product_id:{type:"string"},mode:{type:"string",enum:["coarse","fine"]},format:{type:"string",enum:["json","md"]}},required:["product_id"]},
taobao_compare:{type:"object",properties:{product_ids:{type:"array",items:{type:"string"}},sort_by:{type:"string",enum:["","price","unit"]},format:{type:"string",enum:["json","md"]}},required:["product_ids"]},
taobao_cart:{type:"object",properties:{action:{type:"string",enum:["list","add","add_batch"]},product_id:{type:"string"},items:{type:"array"},options:{type:"array",items:{type:"string"}},confirm:{type:"boolean"},format:{type:"string",enum:["json","md"]}},required:["action"]},
taobao_tracking:{type:"object",properties:{action:{type:"string",enum:["list"]},format:{type:"string",enum:["json","md"]}}}
};
const defs=[
["taobao_session","检查淘宝登录状态或打开扫码登录。",schemas.taobao_session],
["taobao_search","搜索淘宝商品，支持预算、排序和结果数量限制。",schemas.taobao_search],
["taobao_product","查看商品详情、SKU、价格、库存和可选评价。",schemas.taobao_product],
["taobao_compare","对候选商品做横向比较，支持价格或单价排序。",schemas.taobao_compare],
["taobao_cart","读取购物车或加购。加购必须先 confirm=false 预览，再经用户明确同意后 confirm=true；绝不结算。",schemas.taobao_cart],
["taobao_tracking","读取订单物流摘要；不执行购买或付款。",schemas.taobao_tracking]
];
function translate(name,a){
 if(name==="taobao_product")return ["taobao_product",{id:a.product_id,mode:a.mode||"coarse",format:a.format||"json"}];
 if(name==="taobao_compare")return ["taobao_compare",{ids:a.product_ids,sort_by:a.sort_by||"",format:a.format||"md"}];
 if(name==="taobao_cart")return ["taobao_cart",a.action==="add"?{action:"add",product_url_or_id:a.product_id,options:a.options||[],confirm:!!a.confirm,format:a.format||"md"}:a.action==="add_batch"?{action:"add_batch",items:a.items||[],confirm:!!a.confirm,format:a.format||"md"}:{action:"list",format:a.format||"md"}];
 if(name==="taobao_tracking")return ["taobao_tracking",{action:"list",format:a.format||"md"}];
 return [name,a];
}
function mcpServer(){
 const s=new Server({name:"taobao-float-bridge",version:"1.0.1"},{capabilities:{tools:{}}});
 s.setRequestHandler(ListToolsRequestSchema,async()=>({tools:defs.map(([name,description,inputSchema])=>({name,description,inputSchema}))}));
 s.setRequestHandler(CallToolRequestSchema,async(req)=>{const name=req.params.name;if(!schemas[name])throw new Error("Unknown tool");const [method,params]=translate(name,req.params.arguments||{});try{const result=await sendTask(method,params);return {content:[{type:"text",text:typeof result==="string"?result:JSON.stringify(result)}]};}catch(e){return {isError:true,content:[{type:"text",text:e.message}]};}});
 return s;
}
app.get("/healthz",(req,res)=>res.json({ok:true,agentConnected:!!agent&&agent.readyState===WebSocket.OPEN}));
app.all("/mcp",async(req,res)=>{if(!safeEqual(bearer(req),TOKEN))return res.status(401).json({error:"Unauthorized"});const s=mcpServer(),t=new StreamableHTTPServerTransport({sessionIdGenerator:undefined});res.on("close",()=>{t.close();s.close();});try{await s.connect(t);await t.handleRequest(req,res,req.body);}catch(e){if(!res.headersSent)res.status(500).json({error:e.message});}});
const http=app.listen(PORT,()=>console.log("MCP relay listening on "+PORT));
const wss=new WebSocketServer({noServer:true});
http.on("upgrade",(req,socket,head)=>{const u=new URL(req.url,"http://localhost");if(u.pathname!=="/agent"||!safeEqual(u.searchParams.get("token"),AGENT_TOKEN)){socket.destroy();return;}wss.handleUpgrade(req,socket,head,ws=>wss.emit("connection",ws,req));});
wss.on("connection",ws=>{if(agent&&agent.readyState===WebSocket.OPEN)agent.close();agent=ws;ws.on("message",raw=>{let m;try{m=JSON.parse(raw.toString())}catch{return;}if(m.type==="result"&&pending.has(m.id)){const p=pending.get(m.id);pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(new Error(m.error)):p.resolve(m.result);}});ws.on("close",()=>{if(agent===ws)agent=null;});});
