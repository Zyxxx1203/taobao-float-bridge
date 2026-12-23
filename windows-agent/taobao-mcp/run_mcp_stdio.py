"""本机淘宝 MCP stdio 服务（Float 淘宝购物助手 · Windows 端）

被 windows-agent/agent.py 以子进程方式拉起，按行收发 JSON-RPC 2.0。
工具名与 render/server.js 的 translate() 完全对齐：
  taobao_session  {action: status|login}
  taobao_search   {keyword, min_price, max_price, sort, max_results, format}
  taobao_product  {id, mode, format}
  taobao_compare  {ids, sort_by, format}
  taobao_cart     {action: list|add|add_batch, product_url_or_id, options, confirm, items, format}
  taobao_tracking {action: list, format}

浏览器使用本机已安装的 Google Chrome，独立持久化 profile，
Cookie / 登录态只留在本机，不上传云端。所有浏览器操作在单一工作线程串行执行。
"""

import json
import os
import queue
import re
import sys
import threading
import time
import traceback
from urllib.parse import quote, unquote

# ---------------------------------------------------------------- 输出通道
# stdout 只允许出现 JSON-RPC 行；任何误打印重定向到 stderr，避免污染协议流。
_OUT = sys.stdout
sys.stdout = sys.stderr
try:
    _OUT.reconfigure(encoding="utf-8", newline="\n")
    sys.stdin.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, "taobao_mcp.log")
PROFILE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "taobao-float-agent",
    "chrome-profile",
)


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        print(line, file=sys.stderr, flush=True)
    except Exception:
        pass


def send(obj):
    _OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _OUT.flush()


# ---------------------------------------------------------------- 浏览器线程
class Browser:
    """单线程持有 sync Playwright，所有页面操作用 call() 投递执行。"""

    def __init__(self):
        self._q = queue.Queue()
        self._ready = threading.Event()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="taobao-browser", daemon=True)
        self._thread.start()
        if not self._ready.wait(180):
            raise RuntimeError("Chrome 启动超时（180s）")
        if self._error:
            raise RuntimeError(self._error)

    def _run(self):
        pw = None
        ctx = None
        try:
            from playwright.sync_api import sync_playwright

            os.makedirs(PROFILE_DIR, exist_ok=True)
            pw = sync_playwright().start()
            launch = dict(
                user_data_dir=PROFILE_DIR,
                headless=False,
                no_viewport=True,
                accept_downloads=False,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--start-maximized",
                    "--proxy-server=direct://",
                    "--proxy-bypass-list=*",
                    "--restore-last-session",
                    "--disable-features=Translate,OptimizationHints",
                ],
            )
            try:
                ctx = pw.chromium.launch_persistent_context(channel="chrome", **launch)
            except Exception as e:
                log("channel=chrome 启动失败，回退内置 chromium：%s" % e)
                ctx = pw.chromium.launch_persistent_context(**launch)
            self.ctx = ctx
            self.page = ctx.pages[0] if ctx.pages else ctx.new_page()
            self.page.set_default_timeout(20000)
            try:
                ctx.add_init_script(
                    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                )
            except Exception:
                pass
            log("浏览器已就绪，profile=%s" % PROFILE_DIR)
        except Exception as e:
            self._error = "浏览器启动失败：%s" % e
            log(self._error + "\n" + traceback.format_exc())
        finally:
            self._ready.set()

        if self._error:
            return

        while True:
            fn, box = self._q.get()
            if fn is None:
                break
            try:
                box["r"] = fn(self)
            except Exception as e:
                box["e"] = e
                box["tb"] = traceback.format_exc()
            finally:
                box["done"].set()

        for closer in (ctx, pw):
            try:
                if closer is ctx and closer:
                    closer.close()
                elif closer:
                    closer.stop()
            except Exception:
                pass

    def call(self, fn, timeout=100):
        box = {"done": threading.Event()}
        self._q.put((fn, box))
        if not box["done"].wait(timeout):
            raise TimeoutError("浏览器操作超过 %ss 未返回" % timeout)
        if "e" in box:
            log("页面操作异常：%s\n%s" % (box["e"], box.get("tb", "")))
            raise box["e"]
        return box["r"]

    def close(self):
        self._q.put((None, {}))


_BROWSER = None
_BROWSER_LOCK = threading.Lock()


def browser():
    global _BROWSER
    with _BROWSER_LOCK:
        if _BROWSER is None:
            _BROWSER = Browser()
        return _BROWSER


# ---------------------------------------------------------------- 通用工具
def extract_id(value):
    if not value:
        raise ValueError("缺少商品 id 或链接")
    m = re.search(r"[?&]id=(\d{5,})", str(value))
    if m:
        return m.group(1)
    m = re.search(r"(\d{6,})", str(value))
    if m:
        return m.group(1)
    raise ValueError("无法从 %r 解析商品 id" % value)


def item_url(pid):
    return "https://item.taobao.com/item.htm?id=%s" % pid


def num(v):
    try:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        return float(str(v).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except Exception:
        return None


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join([" --- "] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join("" if c is None else str(c).replace("|", "/") for c in r) + " |")
    return "\n".join(out)


def body_text(page, limit=8000):
    try:
        return (page.inner_text("body") or "")[:limit]
    except Exception:
        return ""


WS = re.compile(r"\s+")


def clean(s, maxlen=200):
    """压平换行和多余空白，淘宝页面的 innerText 经常带一堆零碎行。"""
    if not s:
        return ""
    return WS.sub(" ", str(s)).strip()[:maxlen]


def deep_scroll(page, times=6, wait=800):
    """淘宝搜索结果在滚动容器里懒加载，只滚 window 抓不到几条。"""
    for _ in range(times):
        try:
            page.evaluate(
                """() => {
                  window.scrollBy(0, 2400);
                  const seen = new Set();
                  document.querySelectorAll('div,section,ul').forEach(d => {
                    if (seen.has(d)) return; seen.add(d);
                    if (d.scrollHeight > d.clientHeight + 300) d.scrollTop += 1800;
                  });
                }"""
            )
        except Exception:
            pass
        page.wait_for_timeout(wait)


def looks_like_login(page):
    """只按 URL 判定，避免商品页导航里的“请登录”文本造成误报。"""
    u = (page.url or "").lower()
    return "login.taobao.com" in u or "login.tmall.com" in u


# ---------------------------------------------------------------- 登录态
_LOGIN_WATCH = {"running": False, "until": 0.0}


def _taobao_cookies(br):
    out = []
    for c in br.ctx.cookies():
        d = (c.get("domain") or "").lstrip(".")
        if d.endswith("taobao.com") or d.endswith("tmall.com"):
            out.append(c)
    return out


def _persist_cookies(br, days=30):
    """把淘宝系 cookie 固化为 30 天持久 cookie。

    淘宝的登录凭证 cookie2 / _tb_token_ 是 session cookie，Chrome 一退出就丢，
    会导致 Agent 每次重启都要重新扫码。登录成功后统一改写为持久 cookie。
    """
    cs = _taobao_cookies(br)
    if not cs:
        return 0
    exp = int(time.time()) + days * 86400
    batch = []
    for c in cs:
        item = {"name": c["name"], "value": c["value"],
                "domain": c["domain"], "path": c.get("path") or "/", "expires": exp}
        if c.get("httpOnly"):
            item["httpOnly"] = True
        if c.get("secure"):
            item["secure"] = True
        ss = c.get("sameSite")
        if ss in ("Strict", "Lax", "None"):
            item["sameSite"] = ss
        batch.append(item)
    try:
        br.ctx.add_cookies(batch)
    except Exception as e:
        log("固化 cookie 失败：%s" % e)
        return 0
    return len(batch)


def safe_goto(page, url, timeout=60000):
    """淘宝会用 JS 二次跳转打断 goto，这类中断不算失败。"""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    except Exception as e:
        msg = str(e)
        if "interrupted by another navigation" in msg or "Timeout" in msg:
            log("goto 被打断/超时，继续读取当前页：%s -> %s" % (url, (page.url or "")[:120]))
        else:
            raise
    return page.url or ""


def _probe_login(br):
    """页面级登录判定。

    返回 (state, nickname, url)，state ∈ ok / login / verify
    verify 表示淘宝弹了安全验证（滑块/短信），需人工在 Chrome 里过掉。
    """
    page = br.page
    safe_goto(page, "https://i.taobao.com/my_taobao.htm", 45000)
    page.wait_for_timeout(2500)
    url = (page.url or "").lower()
    if "passport.taobao.com/iv/" in url or "/verify" in url:
        return "verify", "", url
    if looks_like_login(page):
        return "login", "", url
    txt = body_text(page, 1200)
    if "扫码登录" in txt and "我的淘宝" not in txt:
        return "login", "", url
    nick = ""
    try:
        nick = clean((page.evaluate(SESSION_JS) or {}).get("nick") or "", 40)
    except Exception:
        pass
    return "ok", nick, url


def _start_login_watch(br, minutes=20):
    """扫码页打开后在后台监听，登录成功即刻固化 cookie。"""
    if _LOGIN_WATCH["running"]:
        _LOGIN_WATCH["until"] = time.time() + minutes * 60
        return

    _LOGIN_WATCH["running"] = True
    _LOGIN_WATCH["until"] = time.time() + minutes * 60

    def _watch():
        log("登录监听已启动（%s 分钟）" % minutes)
        while time.time() < _LOGIN_WATCH["until"]:
            time.sleep(4)
            try:
                url = br.call(lambda b: (b.page.url or ""), timeout=15)
            except Exception:
                continue
            if "login" in url.lower():
                continue
            try:
                state, nick, _ = br.call(_probe_login, timeout=90)
            except Exception as e:
                log("登录监听探测失败：%s" % e)
                continue
            if state == "ok":
                n = br.call(lambda b: _persist_cookies(b), timeout=30)
                log("检测到登录成功（%s），已固化 %s 个 cookie" % (nick or "未知", n))
                _LOGIN_WATCH["running"] = False
                return
            if state == "verify":
                log("淘宝要求安全验证，等待人工在 Chrome 里完成")
                continue
        log("登录监听结束（超时）")
        _LOGIN_WATCH["running"] = False

    threading.Thread(target=_watch, name="login-watch", daemon=True).start()


# ---------------------------------------------------------------- 页面动作
SESSION_JS = """() => {
  const nick = document.querySelector('[class*="site-nav-user"],[class*="UserName"],[class*="nick"]');
  return {url: location.href, title: document.title, nick: nick ? (nick.innerText||'').trim().slice(0,40) : ''};
}"""

SEARCH_JS = r"""() => {
  const seen = new Set(); const items = [];

  // 商品 id 可能出现在三种 URL 里：item.htm?id=、detail.tmall.com/item.htm?id=、
  // 广告位 click.simba.taobao.com/cc_im?...&id=、以及 a=topIds%3D<id> 编码参数
  const idFrom = (h) => {
    if (!h) return null;
    let m = h.match(/[?&]id=(\d{8,})/); if (m) return m[1];
    m = h.match(/topIds%3D(\d{8,})/); if (m) return m[1];
    m = h.match(/item\.htm\?id=(\d{8,})/); if (m) return m[1];
    m = h.match(/[?&]itemId=(\d{8,})/); if (m) return m[1];
    return null;
  };

  const cards = [];
  document.querySelectorAll('a[class*="doubleCardWrapper"],a[class*="CardWrapper"]').forEach(el => cards.push(el));
  if (!cards.length) {
    document.querySelectorAll('div[class*="doubleCard"],div[class*="Card--"]').forEach(el => cards.push(el));
  }

  const push = (card, href) => {
    const id = idFrom(href) || idFrom((card.querySelector('a[href*="id="]') || {}).href || '');
    if (!id || seen.has(id)) return;
    seen.add(id);

    const raw = (card.innerText || '').replace(/\u00a0/g, ' ');
    const lines = raw.split('\n').map(s => s.trim()).filter(Boolean);
    const txt = lines.join(' ');

    let priceVal = null;
    const pi = card.querySelector('[class*="Price--priceInt"],[class*="priceInt"]');
    const pf = card.querySelector('[class*="Price--priceFloat"],[class*="priceFloat"]');
    if (pi) {
      const a = (pi.innerText || '').replace(/[^0-9]/g, '');
      const b = pf ? (pf.innerText || '').replace(/[^0-9]/g, '') : '';
      if (a) priceVal = parseFloat(a + (b ? '.' + b : ''));
    }
    if (priceVal === null || isNaN(priceVal)) {
      const pm = txt.match(/[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/) || txt.match(/([0-9]+\.[0-9]{2})/);
      priceVal = pm ? parseFloat(pm[1].replace(/,/g, '')) : null;
    }

    const sm = txt.match(/([0-9][0-9.,]*\+?\s*万?)\s*人(?:付款|收货|已买|购买|想要|收藏)/) ||
               txt.match(/已售\s*([0-9][0-9.,]*\+?\s*万?)/);

    let title = '';
    const te = card.querySelector('[class*="title--"],[class*="Title--title"],[class*="Title"]');
    if (te) title = (te.getAttribute('title') || te.innerText || '').trim();
    if (!title) {
      const img = card.querySelector('img[alt]');
      if (img) title = (img.alt || '').trim();
    }
    if (!title) title = lines.slice().sort((x, y) => y.length - x.length)[0] || '';

    const se = card.querySelector('[class*="ShopName"],[class*="shopName"],[class*="Shop--"]');
    items.push({
      id: id,
      title: title.slice(0, 120),
      price: priceVal,
      sales: sm ? sm[1].replace(/\s+/g, '') : '',
      shop: se ? (se.innerText || '').trim().slice(0, 40) : '',
      url: 'https://item.taobao.com/item.htm?id=' + id,
      snippet: txt.slice(0, 160)
    });
  };

  cards.forEach(card => push(card, card.getAttribute('href') || card.href || ''));

  // 兜底：普通 item 链接（非卡片容器包裹的情况）
  document.querySelectorAll('a[href*="item.taobao.com/item.htm"],a[href*="detail.tmall.com/item.htm"]').forEach(a => {
    let card = a;
    for (let i = 0; i < 8 && card; i++) {
      card = card.parentElement;
      if (!card) break;
      const t = card.innerText || '';
      if (/[¥￥]\s*\d/.test(t) && t.length > 12) break;
    }
    push(card || a, a.getAttribute('href') || a.href || '');
  });

  return items;
}"""

PRODUCT_JS = r"""() => {
  const q = s => document.querySelector(s);
  const meta = document.querySelector('meta[property="og:title"]');
  const h1 = q('h1');
  const out = {};
  out.title = (h1 && (h1.innerText || '').trim()) || (meta && meta.content) ||
              (document.title || '').replace(/-淘宝网.*$/,'').replace(/-tmall.com天猫.*$/,'').trim();
  const txt = document.body.innerText || '';
  const pm = txt.match(/[¥￥]\s*([0-9]+(?:\.[0-9]{1,2})?)/);
  out.price = pm ? parseFloat(pm[1]) : null;
  const pe = q('[class*="Price--priceText"],[class*="priceText"],[class*="Price--"]');
  out.price_text = pe ? (pe.innerText || '').trim().slice(0, 40) : '';
  const skus = [];
  document.querySelectorAll('[class*="SkuContent--valueItem"],[class*="SkuContent--skuItem"],[class*="skuItem"],[class*="valueItem"]').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t && t.length < 40 && skus.indexOf(t) < 0) skus.push(t);
  });
  out.skus = skus.slice(0, 40);
  const st = q('[class*="Stock"],[class*="stock"]');
  out.stock_text = st ? (st.innerText || '').trim().slice(0, 60) : '';
  const sh = q('[class*="ShopHeader--shopName"],[class*="shopName"]');
  out.shop = sh ? (sh.innerText || '').trim().slice(0, 60) : '';
  const reviews = [];
  document.querySelectorAll('[class*="Comment--content"],[class*="CommentItem"],[class*="rate-content"],[class*="Comment--"]').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t && t.length > 4) reviews.push(t.slice(0, 160));
  });
  out.reviews = reviews.slice(0, 5);
  return out;
}"""

CART_JS = r"""() => {
  const seen = new Set(); const rows = [];
  document.querySelectorAll('a[href*="item.taobao.com/item.htm"],a[href*="detail.tmall.com/item.htm"]').forEach(a => {
    const m = (a.href || '').match(/[?&]id=(\d{5,})/);
    if (!m) return;
    const id = m[1];
    if (seen.has(id)) return;
    seen.add(id);
    let card = a;
    for (let i = 0; i < 8 && card; i++) {
      card = card.parentElement;
      if (!card) break;
      const t = card.innerText || '';
      if (/[¥￥]\s*\d/.test(t) && t.length > 8) break;
    }
    const txt = ((card || a).innerText || '').replace(/\u00a0/g, ' ');
    const lines = txt.split('\n').map(s => s.trim()).filter(Boolean);
    const pm = txt.match(/[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/);
    const qm = txt.match(/(?:数量|×|x)\s*([0-9]+)/);
    rows.push({
      id: id,
      title: (lines.slice().sort((x, y) => y.length - x.length)[0] || '').slice(0, 120),
      price: pm ? parseFloat(pm[1]) : null,
      qty: qm ? parseInt(qm[1], 10) : null,
      lines: lines.slice(0, 6)
    });
  });
  return rows;
}"""

TRACK_JS = r"""() => {
  const txt = (document.body.innerText || '').replace(/\u00a0/g, ' ');
  const cards = [];
  const nodes = document.querySelectorAll('[class*="order-item"],[class*="item-mod"],[class*="OrderCard"],[class*="order-card"],[class*="trade-order"]');
  let list = Array.from(nodes);
  if (!list.length) {
    list = Array.from(document.querySelectorAll('div')).filter(d => {
      const t = d.innerText || '';
      return /订单号/.test(t) && t.length < 800;
    }).slice(0, 20);
  }
  list.forEach(n => {
    const lines = (n.innerText || '').replace(/\u00a0/g, ' ').split('\n').map(s => s.trim()).filter(Boolean);
    if (lines.join('').length > 5) cards.push(lines.slice(0, 16));
  });
  return {url: location.href, head: txt.slice(0, 400), cards: cards.slice(0, 20)};
}"""


# ---------------------------------------------------------------- 工具实现
def op_session(action="status"):
    b = browser()

    def _do(br):
        page = br.page
        if action == "login":
            page.bring_to_front()
            page.goto("https://login.taobao.com/member/login.jhtml",
                      wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1200)
            _start_login_watch(br)
            return {
                "logged_in": False,
                "login_page_opened": True,
                "watching": True,
                "profile_dir": PROFILE_DIR,
                "note": "已打开扫码页，请用手机淘宝扫码；登录成功会自动固化 Cookie（后台监听 20 分钟），再用 status 确认即可。",
            }

        state, nick, url = _probe_login(br)
        persisted = _persist_cookies(br) if state == "ok" else 0
        if state == "ok":
            log("登录态正常（%s），已固化 %s 个 cookie" % (nick or "未知", persisted))
        note = {
            "ok": "已登录，可直接使用搜索/详情/购物车/物流。",
            "verify": "淘宝要求安全验证（滑块/短信），请在 Chrome 窗口里完成，然后再次调用 status。",
            "login": "未登录，请调用 taobao_session login 打开扫码页。",
        }[state]
        return {
            "logged_in": state == "ok",
            "state": state,
            "nickname": nick,
            "url": url,
            "profile_dir": PROFILE_DIR,
            "cookies_persisted": persisted,
            "note": note,
        }

    return b.call(_do, timeout=110)


def op_search(keyword, min_price=None, max_price=None, sort="", max_results=10):
    b = browser()
    limit = max(1, min(int(max_results or 10), 30))

    def _do(br):
        page = br.page
        url = "https://s.taobao.com/search?q=%s" % quote(keyword)
        sort_map = {
            "sale": "sale-desc",
            "sales": "sale-desc",
            "credit": "credit-desc",
            "price": "price-asc",
            "price-asc": "price-asc",
            "price-desc": "price-desc",
            "default": "",
            "": "",
        }
        s = sort_map.get((sort or "").strip().lower(), "")
        if s:
            url += "&sort=" + s
        safe_goto(page, url, 60000)
        try:
            page.wait_for_selector('a[href*="item.htm?id="]', timeout=25000)
        except Exception:
            log("搜索页未出现商品卡片，可能触发风控或需要登录")
        deep_scroll(page, times=6, wait=800)
        items = page.evaluate(SEARCH_JS) or []
        lo, hi = num(min_price), num(max_price)
        kept = []
        for it in items:
            it["title"] = clean(it.get("title"), 120)
            it["shop"] = clean(it.get("shop"), 40)
            it["sales"] = clean(it.get("sales"), 20)
            it.pop("snippet", None)
            p = it.get("price")
            if lo is not None and (p is None or p < lo):
                continue
            if hi is not None and (p is None or p > hi):
                continue
            kept.append(it)
        kept = [i for i in kept if i.get("title")]
        if s == "price-asc":
            kept.sort(key=lambda x: (x.get("price") is None, x.get("price") or 0))
        elif s == "price-desc":
            kept.sort(key=lambda x: -(x.get("price") or 0))
        warnings = []
        if not items:
            warnings.append("搜索页没有解析到商品卡片，可能被要求登录或验证码，请在 Chrome 窗口确认。")
        elif len(items) < 10:
            warnings.append("只解析到 %s 条候选，淘宝懒加载可能未完全触发。" % len(items))
        return {
            "keyword": keyword,
            "url": page.url,
            "total_found": len(items),
            "returned": min(len(kept), limit),
            "items": kept[:limit],
            "warnings": warnings,
        }

    return b.call(_do, timeout=110)


def op_product(pid, mode="coarse"):
    b = browser()

    def _do(br):
        page = br.page
        safe_goto(page, item_url(pid), 60000)
        page.wait_for_timeout(2500)
        for _ in range(2):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(700)
        info = page.evaluate(PRODUCT_JS) or {}
        warnings = []
        if looks_like_login(page):
            warnings.append("详情页跳到了登录页，登录态可能失效。")
        if not info.get("price"):
            warnings.append("未解析到价格，页面结构可能已变化。")

        skus = []
        for raw in info.get("skus") or []:
            first = clean(str(raw).split("\n")[0], 40)
            if not first or "加购" in first or "人付款" in first or "优惠" in first:
                continue
            if first not in skus:
                skus.append(first)

        shop = clean(str(info.get("shop") or "").split("\n")[0], 40)
        reviews = [clean(r, 140) for r in (info.get("reviews") or []) if clean(r, 140)]
        reviews = [r for r in reviews if len(r) > 6][:5]
        if mode == "fine" and not reviews:
            warnings.append("评价区未解析到内容（淘宝评价在独立模块，需滚动到底部加载）。")

        data = {
            "product_id": pid,
            "url": item_url(pid),
            "title": clean(info.get("title"), 120),
            "price": info.get("price"),
            "price_text": clean(info.get("price_text"), 40),
            "shop": shop,
            "stock_text": clean(info.get("stock_text"), 60),
            "skus": skus[:20],
            "reviews": reviews if mode == "fine" else [],
            "mode": mode,
            "warnings": warnings,
        }
        return data

    return b.call(_do, timeout=110)


def op_compare(ids, sort_by=""):
    results = []
    for raw in list(ids)[:8]:
        try:
            results.append(op_product(extract_id(raw), "coarse"))
        except Exception as e:
            results.append({"product_id": str(raw), "error": str(e)})
    ok = [r for r in results if r.get("price")]
    if sort_by == "price":
        ok.sort(key=lambda x: x["price"])
    elif sort_by == "unit":
        ok.sort(key=lambda x: x["price"])
    return {"count": len(results), "sort_by": sort_by or "", "items": results}


def _click_add_to_cart(br, pid, options):
    page = br.page
    safe_goto(page, item_url(pid), 60000)
    page.wait_for_timeout(2000)
    chosen = []
    for opt in options or []:
        try:
            loc = page.get_by_text(str(opt), exact=False).first
            loc.click(timeout=4000)
            chosen.append(str(opt))
            page.wait_for_timeout(700)
        except Exception:
            log("SKU 选择失败：%s" % opt)
    clicked = False
    for sel in [
        'button:has-text("加入购物车")',
        'a:has-text("加入购物车")',
        '[class*="addCart"]',
        '[class*="AddCart"]',
        'text=加入购物车',
    ]:
        try:
            page.locator(sel).first.click(timeout=5000)
            clicked = True
            break
        except Exception:
            continue
    page.wait_for_timeout(2500)
    txt = body_text(page, 2000)
    success = any(k in txt for k in ("已加入购物车", "加入购物车成功", "已添加", "购物车中已有"))
    title = ""
    try:
        title = (page.inner_text("h1") or "").strip()
    except Exception:
        pass
    return {
        "product_id": pid,
        "title": title,
        "options_clicked": chosen,
        "button_clicked": clicked,
        "success": bool(clicked and success),
        "page_url": page.url,
    }


def op_cart(action="list", product_url_or_id="", options=None, confirm=False, items=None):
    b = browser()
    options = options or []

    def _do(br):
        page = br.page
        if action == "list":
            safe_goto(page, "https://cart.taobao.com/cart.htm", 60000)
            page.wait_for_timeout(3000)
            for _ in range(2):
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(700)
            rows = page.evaluate(CART_JS) or []
            # 购物车里混有“消费券官方立减…”这类促销横条，它们内部也有商品链接，要剔掉
            junk = re.compile(r"消费券|官方立减|大促价保|退货宝.*极速退款")
            cleaned = []
            for r in rows:
                title = clean(r.get("title"), 120)
                if not title or junk.search(title):
                    continue
                r["title"] = title
                r.pop("lines", None)
                cleaned.append(r)
            return {"action": "list", "count": len(cleaned), "items": cleaned,
                    "warnings": [] if cleaned else ["购物车为空或页面未加载完成（可能未登录）。"]}

        if action == "add":
            pid = extract_id(product_url_or_id)
            if not confirm:
                preview = op_preview(br, pid, options)
                preview["action"] = "add"
                preview["need_confirm"] = True
                return preview
            res = _click_add_to_cart(br, pid, options)
            res["action"] = "add"
            res["need_confirm"] = False
            if not res["success"]:
                res.setdefault("warnings", []).append(
                    "未检测到加购成功提示，请在 Chrome 窗口确认页面状态（可能需要登录或 SKU 未选全）。"
                )
            return res

        if action == "add_batch":
            batch = list(items or [])[:10]
            if not confirm:
                previews = []
                for it in batch:
                    try:
                        pid = extract_id(it.get("product_id") or it.get("id") or it.get("url") or "")
                        previews.append(op_preview(br, pid, it.get("options") or []))
                    except Exception as e:
                        previews.append({"error": str(e), "input": it})
                return {"action": "add_batch", "need_confirm": True, "count": len(batch), "previews": previews}
            done = []
            for it in batch:
                try:
                    pid = extract_id(it.get("product_id") or it.get("id") or it.get("url") or "")
                    done.append(_click_add_to_cart(br, pid, it.get("options") or []))
                except Exception as e:
                    done.append({"error": str(e), "input": it})
            return {"action": "add_batch", "need_confirm": False, "count": len(done), "results": done}

        raise ValueError("taobao_cart 的 action 只支持 list / add / add_batch")

    return b.call(_do, timeout=115)


def op_preview(br, pid, options):
    """加购预览：只读详情页，不点任何按钮。"""
    page = br.page
    safe_goto(page, item_url(pid), 60000)
    page.wait_for_timeout(1800)
    info = page.evaluate(PRODUCT_JS) or {}
    return {
        "product_id": pid,
        "title": (info.get("title") or "").strip(),
        "price": info.get("price"),
        "shop": info.get("shop") or "",
        "options_available": (info.get("skus") or [])[:20],
        "options_requested": list(options or []),
        "will_add": {"quantity": 1, "options": list(options or [])},
        "note": "这是预览，尚未加购。用户明确同意后再用 confirm=true 执行。",
    }


def op_tracking(action="list"):
    b = browser()

    def _do(br):
        page = br.page
        safe_goto(
            page,
            "https://buyertrade.taobao.com/trade/itemlist/list_bought_items.htm",
            60000,
        )
        page.wait_for_timeout(4000)
        for _ in range(3):
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(900)
        data = page.evaluate(TRACK_JS) or {}
        warnings = []
        if looks_like_login(page):
            warnings.append("订单页跳到了登录页，登录态可能失效。")
        cards = data.get("cards") or []
        if not cards:
            warnings.append("未解析到订单卡片，页面可能改版或需要登录。")

        # 同一订单会被嵌套容器重复捕获，按订单号去重并保留信息最全的一条
        merged = {}
        for card in cards:
            text = clean(" | ".join(card), 400)
            if not text:
                continue
            m = re.search(r"订单号[:：]?\s*(\d{10,})", text)
            key = m.group(1) if m else text[:40]
            if key not in merged or len(text) > len(merged[key]):
                merged[key] = text
        orders = list(merged.values())
        warnings.append("这里只给物流/订单摘要；逐单详细轨迹需要在订单页点开物流查看。")
        return {"action": "list", "url": data.get("url", page.url),
                "orders": orders, "count": len(orders), "page_head": data.get("head", ""),
                "warnings": warnings}

    return b.call(_do, timeout=115)


# ---------------------------------------------------------------- 格式化
def fmt_session(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    if d.get("logged_in"):
        return "淘宝登录状态：已登录（用户：%s）\nprofile：%s" % (d.get("nickname") or "未知", d.get("profile_dir"))
    return "淘宝登录状态：未登录\n%s\nprofile：%s" % (d.get("note", ""), d.get("profile_dir"))


def fmt_search(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    lines = ["关键词：%s（命中 %s 条，返回 %s 条）" % (d["keyword"], d["total_found"], d["returned"]), ""]
    rows = []
    for i, it in enumerate(d["items"], 1):
        rows.append([i, it.get("title", "")[:40], it.get("price"), it.get("sales", ""), it.get("shop", ""), it.get("id")])
    if rows:
        lines.append(md_table(["#", "标题", "价格", "销量", "店铺", "商品ID"], rows))
    for w in d.get("warnings") or []:
        lines.append("\n注意：%s" % w)
    return "\n".join(lines)


def fmt_product(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    lines = [
        "商品：%s" % (d.get("title") or "(未解析到标题)"),
        "ID：%s" % d["product_id"],
        "价格：%s" % (d.get("price") if d.get("price") is not None else (d.get("price_text") or "未知")),
        "店铺：%s" % (d.get("shop") or "未知"),
    ]
    if d.get("stock_text"):
        lines.append("库存提示：%s" % d["stock_text"])
    if d.get("skus"):
        lines.append("可选规格：%s" % "、".join(d["skus"][:15]))
    if d.get("reviews"):
        lines.append("")
        lines.append("评价摘录：")
        for r in d["reviews"]:
            lines.append("- " + r)
    for w in d.get("warnings") or []:
        lines.append("\n注意：%s" % w)
    return "\n".join(lines)


def fmt_compare(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    rows = []
    for it in d["items"]:
        if it.get("error"):
            rows.append([it.get("product_id"), "查询失败：" + it["error"][:40], "", "", ""])
        else:
            rows.append([it.get("product_id"), (it.get("title") or "")[:36], it.get("price"),
                         it.get("shop", ""), len(it.get("skus") or [])])
    return "对比 %s 个商品（排序：%s）\n\n" % (d["count"], d["sort_by"] or "默认") + md_table(
        ["商品ID", "标题", "价格", "店铺", "规格数"], rows)


def fmt_cart(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    act = d.get("action")
    if act == "list":
        rows = [[i, it.get("title", "")[:38], it.get("price"), it.get("qty"), it.get("id")]
                for i, it in enumerate(d["items"], 1)]
        out = ["购物车共 %s 件商品" % d["count"]]
        if rows:
            out.append(md_table(["#", "标题", "价格", "数量", "商品ID"], rows))
    elif act == "add" and d.get("need_confirm"):
        out = ["加购预览（尚未执行）", "",
               "商品：%s" % d.get("title"),
               "ID：%s" % d.get("product_id"),
               "价格：%s" % d.get("price"),
               "店铺：%s" % d.get("shop"),
               "可选规格：%s" % "、".join((d.get("options_available") or [])[:12]),
               "拟加购规格：%s" % ("、".join(d.get("options_requested") or []) or "未指定"),
               "", d.get("note", "")]
    else:
        out = [json.dumps(d, ensure_ascii=False, indent=1)]
    for w in d.get("warnings") or []:
        out.append("\n注意：%s" % w)
    return "\n".join(out)


def fmt_tracking(d, as_json):
    if as_json:
        return json.dumps(d, ensure_ascii=False, indent=1)
    orders = d.get("orders") or []
    out = ["订单/物流摘要（共 %s 单）" % d.get("count", len(orders))]
    for i, text in enumerate(orders, 1):
        out.append("\n%d. %s" % (i, text if isinstance(text, str) else " | ".join(text[:10])))
    for w in d.get("warnings") or []:
        out.append("\n注意：%s" % w)
    return "\n".join(out)


# ---------------------------------------------------------------- 工具 schema
TOOLS = [
    {
        "name": "taobao_session",
        "description": "检查淘宝登录状态或打开扫码登录（本机 Chrome）。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["status", "login"]}}, "required": ["action"]},
    },
    {
        "name": "taobao_search",
        "description": "搜索淘宝商品，支持预算、排序与结果数量限制。",
        "inputSchema": {"type": "object", "properties": {
            "keyword": {"type": "string"}, "min_price": {"type": "number"},
            "max_price": {"type": "number"}, "sort": {"type": "string"},
            "max_results": {"type": "integer"},
            "format": {"type": "string", "enum": ["json", "md"]}}, "required": ["keyword"]},
    },
    {
        "name": "taobao_product",
        "description": "查看商品详情、价格、SKU、库存提示与评价摘录。",
        "inputSchema": {"type": "object", "properties": {
            "id": {"type": "string"}, "mode": {"type": "string", "enum": ["coarse", "fine"]},
            "format": {"type": "string", "enum": ["json", "md"]}}, "required": ["id"]},
    },
    {
        "name": "taobao_compare",
        "description": "对候选商品做横向比较，可按价格或单价排序。",
        "inputSchema": {"type": "object", "properties": {
            "ids": {"type": "array", "items": {"type": "string"}},
            "sort_by": {"type": "string", "enum": ["", "price", "unit"]},
            "format": {"type": "string", "enum": ["json", "md"]}}, "required": ["ids"]},
    },
    {
        "name": "taobao_cart",
        "description": "读取购物车或加购。加购必须先 confirm=false 预览，用户明确同意后 confirm=true；绝不结算。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "add", "add_batch"]},
            "product_url_or_id": {"type": "string"}, "items": {"type": "array"},
            "options": {"type": "array", "items": {"type": "string"}},
            "confirm": {"type": "boolean"},
            "format": {"type": "string", "enum": ["json", "md"]}}, "required": ["action"]},
    },
    {
        "name": "taobao_tracking",
        "description": "读取订单物流摘要；不执行购买或付款。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list"]},
            "format": {"type": "string", "enum": ["json", "md"]}}},
    },
]


def call_tool(name, a):
    a = a or {}
    as_json = (a.get("format") or "md") == "json"
    if name == "taobao_session":
        d = op_session(a.get("action") or "status")
        return fmt_session(d, as_json)
    if name == "taobao_search":
        d = op_search(a.get("keyword", ""), a.get("min_price"), a.get("max_price"),
                      a.get("sort", ""), a.get("max_results", 10))
        return fmt_search(d, as_json)
    if name == "taobao_product":
        d = op_product(extract_id(a.get("id")), a.get("mode") or "coarse")
        return fmt_product(d, as_json)
    if name == "taobao_compare":
        d = op_compare(a.get("ids") or [], a.get("sort_by") or "")
        return fmt_compare(d, as_json)
    if name == "taobao_cart":
        d = op_cart(a.get("action") or "list", a.get("product_url_or_id") or "",
                    a.get("options") or [], bool(a.get("confirm")), a.get("items") or [])
        return fmt_cart(d, as_json)
    if name == "taobao_tracking":
        d = op_tracking(a.get("action") or "list")
        return fmt_tracking(d, as_json)
    raise ValueError("未知工具：%s" % name)


# ---------------------------------------------------------------- JSON-RPC 主循环
def handle(msg):
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": params.get("protocolVersion") or "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "taobao-local-bridge", "version": "1.0.0"},
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": False}}
        except Exception as e:
            log("工具 %s 失败：%s\n%s" % (name, e, traceback.format_exc()))
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": "执行失败：%s" % e}], "isError": True}}
    if method in ("resources/list", "prompts/list"):
        key = "resources" if method.startswith("resources") else "prompts"
        return {"jsonrpc": "2.0", "id": msg_id, "result": {key: []}}
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": -32601, "message": "Method not found: %s" % method}}


def selftest():
    """本机自检：不起 MCP 协议，直接跑一次登录状态检查。"""
    log("selftest 开始")
    d = op_session("status")
    print(json.dumps(d, ensure_ascii=False, indent=1))
    return 0


def main():
    log("stdio MCP 已启动，pid=%s" % os.getpid())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            log("收到非 JSON 行：%s" % line[:200])
            continue
        try:
            resp = handle(msg)
        except Exception as e:
            log("处理异常：%s" % e)
            if msg.get("id") is not None:
                resp = {"jsonrpc": "2.0", "id": msg.get("id"),
                        "error": {"code": -32603, "message": str(e)}}
            else:
                resp = None
        if resp is not None:
            send(resp)
    log("stdin 关闭，退出")
    if _BROWSER is not None:
        try:
            _BROWSER.close()
        except Exception:
            pass


if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(selftest())
    try:
        main()
    except KeyboardInterrupt:
        pass
