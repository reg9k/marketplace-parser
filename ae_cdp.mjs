// Fast AliExpress product fetch through Chromium (port 9230 by default,
// override with CHROME_PORT): navigate without waiting for the load event,
// then poll og/price/image. If AliExpress answers with its "punish"
// challenge, drop cookies and retry once.
const PORT = process.env.CHROME_PORT || '9230';
const url = process.argv[2];
if (!url) { console.log(JSON.stringify({error: 'url required'})); process.exit(2); }
const base = 'http://127.0.0.1:' + PORT;
const list = await (await fetch(base + '/json/list')).json();
const page = list.find(t => t.type === 'page');
if (!page) { console.log(JSON.stringify({error: 'no page'})); process.exit(3); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map();
function send(method, params = {}) { return new Promise((res, rej) => { const i = ++id; pending.set(i, {res, rej}); ws.send(JSON.stringify({id: i, method, params})); }); }
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); } };
await new Promise(r => ws.onopen = r);
await send('Page.enable');
await send('Network.enable');

const JS = `JSON.stringify((function(){
  function meta(p){var m=document.querySelector('meta[property="'+p+'"]')||document.querySelector('meta[name="'+p+'"]');return m?m.content:null}
  var t=(meta('og:title')||document.title||'')
    .replace(/\\s*[|—]\\s*AliExpress\\s*$/i,'')
    .replace(/\\s+на\\s+AliExpress\\.?\\s*$/i,'')
    .replace(/\\s*[.,]\\s*$/,'')
    .trim();
  var body=(document.body&&document.body.innerText)||'';
  var m=body.match(/(\\d{1,3}(?:[\\s\\u00a0]\\d{3})+|\\d{3,})\\s*₽/);
  var price=m?m[1].replace(/[\\s\\u00a0]/g,'')+'.00':null;
  var img=meta('og:image')||null;
  return {title:t, description:body.slice(0,400), image_url:img, price:price, currency:'RUB', url:location.href};
})())`;

const BAD = /похоже, нет соединения|пройдите проверку|вы не робот|доступ ограничен|подтвердите|just a moment/i;
const PUNISH = /_____tmd_____|\/punish|\/showcaptcha/i;

async function attempt() {
  await send('Page.navigate', {url});
  let best = null;
  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 700));
    let r; try { r = await send('Runtime.evaluate', {expression: JS, returnByValue: true}); } catch (e) { continue; }
    const v = r && r.result && r.result.value;
    if (!v) continue;
    let d; try { d = JSON.parse(v); } catch (e) { continue; }
    if (!d || !d.title || d.title.length < 4) continue;
    const target = d.url || '';
    if (PUNISH.test(target) || BAD.test(d.title)) continue;
    best = d;
    if (d.price && d.image_url) break;
  }
  return best;
}

let data = await attempt();
if (!data) {
  // AliExpress punish page: reset the browser cookies and try once more.
  try { await send('Network.clearBrowserCookies'); } catch (e) {}
  data = await attempt();
}
console.log(JSON.stringify(data || {error: 'blocked'}));
ws.close();
