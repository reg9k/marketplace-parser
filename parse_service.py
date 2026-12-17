#!/usr/bin/env python3
"""On-demand marketplace parser service.

Headful Chromium is launched minimized (no visible window) only when a parse
request arrives, and is stopped after an idle period. This passes marketplace
anti-bot checks (Ozon/WB) while keeping the host clean and RAM usage low.

GET /parse?url=<url> -> {title, description, price:{amount,currency}|null,
                         image_url, image_base64, url, source}
"""
import base64
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote

HERE = os.path.dirname(os.path.abspath(__file__))

CDP = os.environ.get("CDP_SCRIPT", os.path.join(HERE, "cdp.mjs"))
NODE = os.environ.get("NODE_BIN", "node")
MOBILE_CDP = os.environ.get("MOBILE_CDP", os.path.join(HERE, "mobile_cdp.mjs"))
AE_CDP = os.environ.get("AE_CDP", os.path.join(HERE, "ae_cdp.mjs"))
BIND = os.environ.get("BIND", "127.0.0.1")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "11082"))
CHROME_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else int(os.environ.get("CHROME_PORT", "9230"))
PROFILE = os.path.expanduser(os.environ.get(
    "CHROMIUM_PROFILE",
    "~/.var/app/org.chromium.Chromium/config/marketplace-parser",
))
CHROMIUM_LAUNCH = os.environ.get("CHROMIUM_LAUNCH", "flatpak run org.chromium.Chromium")
UNIT = os.environ.get("CHROMIUM_UNIT", "marketplace-parser-chromium")
XVFB_UNIT = os.environ.get("XVFB_UNIT", "marketplace-parser-xvfb")
XVFB_BIN = os.environ.get("XVFB_BIN", "/usr/bin/Xvfb")
DISPLAY = os.environ.get("XVFB_DISPLAY", ":99")
IDLE_STOP_SECONDS = int(os.environ.get("IDLE_STOP_SECONDS", "90"))
LOCK = threading.Lock()

_last_parse = 0.0
_stop_timer = None
YM_CACHE = {}
YM_CACHE_TTL = 6 * 3600
YM_BLOCK_UNTIL = 0.0
YM_COOLDOWN = 300

JS = r"""
JSON.stringify((function(){
  function meta(p){var m=document.querySelector('meta[property="'+p+'"]')||document.querySelector('meta[name="'+p+'"]');return m?m.content:null}
  var body=(document.body&&document.body.innerText)||"";
  var ld=[];
  try{ld=Array.from(document.querySelectorAll('script[type="application/ld+json"]')).map(function(s){try{return JSON.parse(s.textContent)}catch(e){return null}}).filter(Boolean)}catch(e){}
  var price=null,cur=null;
  function scan(o){
    if(!o||typeof o!=='object')return;
    if(o.price!==undefined&&o.price!==null&&price===null){price=String(o.price)}
    if(o.priceCurrency&&cur===null){cur=String(o.priceCurrency)}
    for(var k in o){if(typeof o[k]==='object')scan(o[k])}
  }
  ld.forEach(scan);

  var generic=/интернет.?магазин|wildberries|ozon|каталог|яндекс.?маркет|купить|валюта|язык|москва|wibes|покупател|продавц|отели|авиабилеты|туры|бренды|поддержк|сравн/i;
  var ogt=(meta('og:title')||'').trim();
  var title='';
  if(ogt && !generic.test(ogt)) title=ogt;
  if(!title){
    var sels=['h2[class*="productTitle"]','h1[class*="productTitle"]','span[class*="productImtName"]','h1'];
    for(var si=0;si<sels.length && !title;si++){
      var els=Array.from(document.querySelectorAll(sels[si]));
      for(var i=0;i<els.length;i++){
        var t=(els[i].innerText||'').trim();
        if(t.length>5 && !generic.test(t)){title=t;break}
      }
    }
  }
  if(!title){
    title=(document.title||'').replace(/\s*купить за.*$/,'').replace(/\s*[—|].*$/,'').trim();
  }
  if(!title) title=document.title||'';
  if(!cur) cur='RUB';

  function money(text){
    var m=text.match(/(\d{1,3}(?:[\s\u00a0]\d{3})+|\d{3,})\s*₽/);
    return m?m[1].replace(/[\s\u00a0]/g,'')+'.00':null;
  }
  if(price===null){
    price=money((document.title||'')+' '+(meta('og:description')||'')+' '+(meta('description')||'')+' '+body);
  }
  var ymPrice=null, ymImg=null;
  if(location.hostname.indexOf('market.yandex')>=0 && location.pathname.indexOf('/search')===0){
    var cards=[];
    var as=Array.from(document.querySelectorAll('a[href*="/card/"]'));
    for(var ai=0;ai<as.length;ai++){
      var a=as[ai], p=a;
      for(var pi=0;pi<8 && p;pi++){ if(/₽/.test(p.innerText||'')) break; p=p.parentElement; }
      var txt=((a.innerText||'')+' '+(p?p.innerText:'')).replace(/\s+/g,' ');
      var m=txt.match(/(\d{1,3}(?:[\s\u00a0]\d{3})+|\d{3,})\s*₽/);
      if(!m) continue;
      var n=parseInt(m[1].replace(/[^\d]/g,''),10);
      if(!n) continue;
      var img=a.querySelector('img')||(p&&p.querySelector('img'));
      cards.push({n:n,img:img?img.src:null,txt:txt.slice(0,300)});
    }
    cards.sort(function(a,b){return a.n-b.n});
    var q=(new URLSearchParams(location.search).get('text')||'').toLowerCase();
    var toks=q.split(/\s+/).filter(function(t){return t.length>1});
    var best=null;
    for(var ci=0;ci<cards.length;ci++){
      var c=cards[ci], ok=true;
      for(var ti=0;ti<toks.length;ti++){ if(c.txt.toLowerCase().indexOf(toks[ti])<0){ok=false;break} }
      if(ok){best=c;break}
    }
    if(!best) best=cards[0];
    if(best){ ymPrice=best.n+'.00'; ymImg=best.img; }
  }
  if(ymPrice!==null){ price=ymPrice; cur='RUB'; }
  var badImg=/marketplace-og|static-basket-01\.wbbasket\.ru\/vol2\/site|favicon|sprite|logo\.(svg|png)/i;
  var img=ymImg||null;
  var ogi=meta('og:image');
  if(!img && ogi && !badImg.test(ogi)) img=ogi;
  if(!img){
    var imgs=Array.from(document.images||[]);
    for(var ii=0;ii<imgs.length;ii++){
      var src=imgs[ii].currentSrc||imgs[ii].src||'';
      if(!src||badImg.test(src)) continue;
      if(/wbbasket\.ru\/vol|ir\.ozone\.ru|mds\.yandex\.net|avatars|cdn1\.ozone\.ru/.test(src) && (imgs[ii].naturalWidth||0)>=200){ img=src; break; }
    }
  }
  if(!img && ogi) img=ogi;
  return {
    title: title,
    description: meta('og:description') || meta('description') || body.slice(0,400),
    image_url: img,
    price: price, currency: cur,
    url: location.href
  };
})())
"""


def run_cdp(args, timeout=35):
    r = subprocess.run([NODE, CDP] + args, capture_output=True, text=True, timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def to_jpeg(raw):
    """The backend accepts only JPEG/PNG; marketplaces often serve WebP/AVIF."""
    if not raw:
        return raw
    if raw[:2] == b"\xff\xd8" or raw[:8] == b"\x89PNG\r\n\x1a\n":
        return raw
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        return buf.getvalue()
    except Exception:
        return raw


def run_node_script(path, arg, timeout=120):
    env = dict(os.environ, CHROME_PORT=str(CHROME_PORT))
    r = subprocess.run([NODE, path, arg], capture_output=True, text=True, timeout=timeout, env=env)
    return (r.stdout or "") + (r.stderr or "")


def parse_cdp_json(out):
    i = out.find('{')
    while i != -1:
        try:
            obj, idx = json.JSONDecoder().raw_decode(out[i:])
            return obj
        except Exception:
            i = out.find('{', i + 1)
    return None


def cdp_alive():
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{CHROME_PORT}/json/version", timeout=1.5
        ) as r:
            return r.status == 200
    except Exception:
        return False


def cleanup_profile():
    import glob, os, signal
    me = os.getpid()
    profile = os.path.abspath(PROFILE)
    for p in glob.glob('/proc/[0-9]*/cmdline'):
        try:
            pid = int(p.split('/')[2])
        except Exception:
            continue
        if pid == me:
            continue
        try:
            cmd = open(p, 'rb').read().replace(b'\0', b' ').decode('utf-8', 'ignore')
        except Exception:
            continue
        if profile not in cmd:
            continue
        if '/app/chromium/' in cmd or 'bwrap' in cmd or 'flatpak' in cmd or 'crashpad' in cmd:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass


def stop_browser():
    subprocess.run(
        ["systemctl", "--user", "stop", UNIT],
        capture_output=True,
        text=True,
        timeout=20,
    )
    cleanup_profile()


def ensure_xvfb():
    if os.path.exists(f'/tmp/.X11-unix/X{DISPLAY.lstrip(":")}'):
        return True
    subprocess.run(
        ["systemctl", "--user", "reset-failed", XVFB_UNIT],
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["systemd-run", "--user", "--unit", XVFB_UNIT, "--collect", "--no-block",
         XVFB_BIN, DISPLAY, "-screen", "0", "1280x800x24", "-ac"],
        capture_output=True, text=True, timeout=20,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        if os.path.exists(f'/tmp/.X11-unix/X{DISPLAY.lstrip(":")}'):
            return True
        time.sleep(0.5)
    return False


def ensure_browser():
    if cdp_alive():
        return True
    if not ensure_xvfb():
        return False
    subprocess.run(
        ["systemctl", "--user", "reset-failed", UNIT],
        capture_output=True,
        text=True,
    )
    launch = shlex.split(CHROMIUM_LAUNCH)
    if not launch:
        return False
    args = [
        "systemd-run", "--user", "--unit", UNIT, "--collect", "--no-block",
        "/usr/bin/env", f"DISPLAY={DISPLAY}",
    ] + launch + [
        "--ozone-platform=x11",
        f"--user-data-dir={PROFILE}",
        f"--remote-debugging-port={CHROME_PORT}",
        "--remote-allow-origins=*",
        "--disable-quic",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        "about:blank",
    ]
    subprocess.run(args, capture_output=True, text=True, timeout=20)
    deadline = time.time() + 30
    while time.time() < deadline:
        if cdp_alive():
            return True
        time.sleep(1)
    return False


def schedule_stop():
    global _stop_timer
    if _stop_timer is not None:
        _stop_timer.cancel()
    _stop_timer = threading.Timer(IDLE_STOP_SECONDS, _maybe_stop)
    _stop_timer.daemon = True
    _stop_timer.start()


def _maybe_stop():
    if time.time() - _last_parse >= IDLE_STOP_SECONDS - 1:
        stop_browser()


def is_ali_click_url(raw_url):
    """True for AliExpress short links on ali.click or its subdomains."""
    try:
        host = (urlparse(raw_url or "").hostname or "").lower().rstrip(".")
    except Exception:
        return False
    return host == "ali.click" or host.endswith(".ali.click")


def extract(url):
    global _last_parse, YM_BLOCK_UNTIL
    is_ym = "market.yandex" in (url or "")
    ym_key = ""
    if is_ym:
        try:
            ym_key = urlparse(url).path
        except Exception:
            ym_key = url
        cached = YM_CACHE.get(ym_key)
        if cached and time.time() - cached[0] < YM_CACHE_TTL:
            return dict(cached[1])
        if time.time() < YM_BLOCK_UNTIL:
            return {}
    with LOCK:
        _last_parse = time.time()
        if not ensure_browser():
            raise RuntimeError("browser did not start")
        if "aliexpress." in (url or "") or is_ali_click_url(url):
            out = run_node_script(AE_CDP, url, timeout=90)
            data = parse_cdp_json(out) or {}
            if data.get("error"):
                data = {}
            _last_parse = time.time()
            schedule_stop()
            return data
        if "ozon.ru" in (url or "") or "market.yandex" in (url or ""):
            target = ym_search_url(url) if "market.yandex" in (url or "") else url
            out = run_node_script(MOBILE_CDP, target)
            data = parse_cdp_json(out) or {}
            if data.get("error"):
                data = {}
            _last_parse = time.time()
            schedule_stop()
            return data
        nav_url = ym_search_url(url)
        run_cdp(["nav", "--port", str(CHROME_PORT), "--url", nav_url], 45)
        data = {}
        for _ in range(8):
            time.sleep(2)
            out = run_cdp(["eval", "--port", str(CHROME_PORT), "--js", JS], 40)
            obj = parse_cdp_json(out)
            if isinstance(obj, dict) and isinstance(obj.get("result"), str):
                try:
                    candidate = json.loads(obj["result"])
                except Exception:
                    candidate = {}
                if candidate:
                    data = candidate
                    if "showcaptcha" in (data.get("url") or ""):
                        break
                    if "робот" in (data.get("title") or "").lower():
                        break
                    title_ok = bool(data.get("title")) and len(data["title"]) > 4
                    bad = (data.get("title") or "").strip().lower()
                    if bad in ("валюта", "язык"):
                        title_ok = False
                    img_ok = bool(data.get("image_url")) and not re.search(
                        r"marketplace-og|static-basket-01\.wbbasket\.ru/vol2/site", data["image_url"] or "")
                    if title_ok and data.get("price") and (img_ok or is_ym):
                        break
        _last_parse = time.time()
        schedule_stop()
        if is_ym and ym_key:
            bad = is_bad_title(data.get("title"), data.get("url")) or not data.get("price")
            if not bad:
                YM_CACHE[ym_key] = (time.time(), dict(data))
                if len(YM_CACHE) > 50:
                    oldest = sorted(YM_CACHE.items(), key=lambda kv: kv[1][0])[:10]
                    for k, _ in oldest:
                        YM_CACHE.pop(k, None)
            else:
                if "showcaptcha" in (data.get("url") or "") or "робот" in (data.get("title") or "").lower():
                    YM_BLOCK_UNTIL = time.time() + YM_COOLDOWN
                cached = YM_CACHE.get(ym_key)
                if cached:
                    return dict(cached[1])
    return data


def fallback_title(raw_url):
    try:
        path = urlparse(raw_url).path
    except Exception:
        return ""
    m = re.search(r'/product--([^/]+)/', path) or re.search(r'/product/([^/]+)/', path)
    if m:
        return m.group(1).replace('-', ' ').strip().capitalize()
    host = urlparse(raw_url).hostname or ''
    return host


def ym_search_url(raw_url):
    """For a Yandex Market product URL, use the search page instead of the
    captcha-protected product card. Search results expose title/price/photo."""
    try:
        u = urlparse(raw_url)
    except Exception:
        return raw_url
    host = (u.hostname or "").lower()
    if "market.yandex" not in host:
        return raw_url
    if u.path.startswith("/search"):
        return raw_url
    m = re.search(r"/product--([^/]+)/", u.path) or re.search(r"/product/([^/]+)/", u.path)
    if not m:
        return raw_url
    query = m.group(1).replace("-", " ")
    return "https://market.yandex.ru/search?text=" + quote(query)


def is_bad_title(title, final_url):
    t = (title or '').strip().lower()
    if not t or t in ('валюта', 'язык'):
        return True
    if 'showcaptcha' in (final_url or ''):
        return True
    if t in ('яндекс маркет', 'market.yandex.ru', 'wildberries', 'ozon', 'ozon.ru'):
        return True
    return bool(re.search(r'робот|captcha|доступ ограничен|похоже, нет соединения', t))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            self._json({"ok": True})
            return
        if u.path != "/parse":
            self._json({"error": "not found"}, 404)
            return
        qs = parse_qs(u.query)
        url = (qs.get("url") or [""])[0].strip()
        if not url:
            self._json({"error": "url required"}, 400)
            return
        try:
            d = extract(url)
        except Exception as e:
            self._json({"error": str(e)}, 502)
            return
        fallback = False
        if is_bad_title(d.get("title"), d.get("url")):
            alt = fallback_title(url)
            if alt:
                d["title"] = alt
                fallback = True
        if fallback and not d.get("price") and "showcaptcha" not in (d.get("url") or ""):
            # Cold start can land on a half-rendered page; retry once while
            # the browser is still warm.
            try:
                d2 = extract(url)
                if not is_bad_title(d2.get("title"), d2.get("url")):
                    d = d2
                    fallback = False
            except Exception:
                pass
        if fallback:
            # Do not attach a generic marketplace logo as the wish photo.
            d["image_url"] = ""
        if "market.yandex" in (url or "") and d.get("title"):
            d["title"] = re.sub(r"\s+в\s+[^,—]+$", "", d["title"]).strip()
            d["title"] = re.split(r"\s+[—–-]\s+", d["title"])[0].strip()
        price = None
        try:
            if d.get("price"):
                amt = re.sub(r"[^0-9.]", "", str(d["price"]))
                if amt:
                    price = {
                        "amount": f"{float(amt):.2f}",
                        "currency": d.get("currency") or "RUB",
                    }
        except Exception:
            price = None

        # Download the image here: the parser host normally has direct access
        # to marketplace CDNs, whereas the backend server may not. Return it
        # as base64 so the backend does not need a second network request.
        image_b64 = ""
        img_url = d.get("image_url") or ""
        if img_url:
            if img_url.startswith("//"):
                img_url = "https:" + img_url
            try:
                req = urllib.request.Request(img_url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
                    "Accept": "image/jpeg,image/png,image/webp;q=0.9,image/*;q=0.5,*/*;q=0.3",
                })
                with urllib.request.urlopen(req, timeout=15) as r:
                    if r.status == 200:
                        raw = r.read(6 * 1024 * 1024)
                        if raw and len(raw) <= 6 * 1024 * 1024:
                            raw = to_jpeg(raw)
                            if raw and len(raw) <= 6 * 1024 * 1024:
                                image_b64 = base64.b64encode(raw).decode()
            except Exception:
                image_b64 = ""

        self._json({
            "title": d.get("title") or "",
            "description": (d.get("description") or "")[:1000],
            "price": price,
            "image_url": d.get("image_url") or "",
            "image_base64": image_b64,
            "url": d.get("url") or url,
            "source": "server-browser-fallback" if fallback else "server-browser",
        })

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


if __name__ == "__main__":
    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
