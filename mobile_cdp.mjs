// Fetch an Ozon / Yandex Market page through Chromium (port 9230 by default,
// override with CHROME_PORT) with a mobile Chrome profile: both sites' antibots
// pass mobile Chrome but reject desktop Chromium.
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
await send('Network.enable');
const UA = 'Mozilla/5.0 (Linux; Android 14; SM-S908N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36';
await send('Emulation.setUserAgentOverride', {userAgent: UA, platform: 'Linux armv8l', acceptLanguage: 'ru-RU,ru', userAgentMetadata: {brands: [{brand:'Google Chrome',version:'158'},{brand:'Chromium',version:'158'},{brand:'Not_A Brand',version:'24'}], fullVersionList: [{brand:'Google Chrome',version:'158.0.8127.107'},{brand:'Chromium',version:'158.0.8127.107'},{brand:'Not_A Brand',version:'24.0.0.0'}], fullVersion: '158.0.8127.107', platform: 'Android', platformVersion: '14.0.0', architecture: '', model: 'SM-S908N', mobile: true, bitness: ''}});
await send('Emulation.setDeviceMetricsOverride', {width: 412, height: 915, deviceScaleFactor: 2.625, mobile: true});
await send('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5});

// what the final URL must contain so we do not accept a promo/redirect page
let expect = 'market.yandex.ru/search';
const pm = url.match(/\/product\/[^/]*?(\d{5,})/);
if (pm) expect = pm[1]; else if (/market\.yandex/.test(url)) expect = 'market.yandex.ru'; else expect = 'ozon.ru';

const JS = `JSON.stringify((function(){
  function meta(p){var m=document.querySelector('meta[property="'+p+'"]')||document.querySelector('meta[name="'+p+'"]');return m?m.content:null}
  var t=(meta('og:title')||document.title||'').trim();
  var body=(document.body&&document.body.innerText)||'';
  var m=body.match(/(\\d{1,3}(?:[\\s\\u00a0]\\d{3})+|\\d{3,})\\s*₽/);
  var price=m?m[1].replace(/[\\s\\u00a0]/g,'')+'.00':null;
  return {title:t, description:(meta('og:description')||body.slice(0,300)), image_url:meta('og:image')||null, price:price, currency:'RUB', url:location.href};
})())`;
let best = null;
try {
  await send('Page.navigate', {url});
  for (let i = 0; i < 15; i++) {
    await new Promise(r => setTimeout(r, 2000));
    const x = 60 + Math.round(Math.random() * 290), y = 150 + Math.round(Math.random() * 650);
    try { await send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]}); await send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []}); } catch (e) {}
    let r; try { r = await send('Runtime.evaluate', {expression: JS, returnByValue: true}); } catch (e) { continue; }
    const v = r && r.result && r.result.value;
    if (!v) continue;
    let d; try { d = JSON.parse(v); } catch (e) { continue; }
    if (!d || !d.title) continue;
    if (!best || (d.price && !best.price)) best = d;
    const badTitle = /похоже, нет соединения|вы не робот|доступ ограничен|подтвердите/i.test(d.title);
    if (!badTitle && d.price && (d.url || '').indexOf(expect) >= 0) { best = d; break; }
  }
} finally {
  try { await send('Emulation.clearDeviceMetricsOverride'); } catch (e) {}
  try { await send('Emulation.setTouchEmulationEnabled', {enabled: false}); } catch (e) {}
  try { await send('Emulation.setUserAgentOverride', {userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36', platform: 'Linux x86_64'}); } catch (e) {}
  ws.close();
}
console.log(JSON.stringify(best || {error: 'blocked'}));
