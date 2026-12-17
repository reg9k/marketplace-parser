#!/usr/bin/env node
// Minimal Chrome DevTools Protocol helper for the marketplace parser.
// Requires Node.js 24+ (built-in fetch/WebSocket only, no npm packages).
//
// Usage:
//   node cdp.mjs nav  --port <port> --url <url> [--timeout <ms>]
//   node cdp.mjs eval --port <port> --js '<expression>' [--timeout <ms>]
//
// Output: one JSON object on stdout.
//   nav  -> {"ok":true,"action":"nav","title":"...","url":"..."}
//   eval -> {"ok":true,"action":"eval","result":<value>,"type":"string"}
// On failure: {"ok":false,"error":"..."} and a non-zero exit code.

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function fail(message) {
  console.log(JSON.stringify({ ok: false, error: String(message) }));
  process.exit(1);
}

function parseArgs(argv) {
  const opts = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (!arg.startsWith('--')) continue;
    const key = arg.slice(2);
    const value = argv[i + 1];
    if (value === undefined) fail(`missing value for --${key}`);
    opts[key] = value;
    i++;
  }
  return opts;
}

function intOption(value, fallback, name) {
  if (value === undefined || value === '') return fallback;
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) fail(`--${name} must be a positive number`);
  return Math.round(n);
}

function needPort(value) {
  const port = Number(value);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    fail('--port <1-65535> is required');
  }
  return port;
}

async function pageSocketUrl(port) {
  let res;
  try {
    res = await fetch(`http://127.0.0.1:${port}/json/list`, {
      signal: AbortSignal.timeout(5000),
    });
  } catch (err) {
    fail(`cannot reach Chromium on port ${port}: ${err && err.message ? err.message : err}`);
  }
  if (!res.ok) fail(`CDP /json/list returned HTTP ${res.status}`);
  const targets = await res.json();
  const pages = targets.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  const page = pages.find((t) => !String(t.url || '').startsWith('devtools://')) || pages[0];
  if (!page) fail(`no page target on port ${port}`);
  return page.webSocketDebuggerUrl;
}

async function connect(port) {
  const ws = new WebSocket(await pageSocketUrl(port));
  let nextId = 0;
  const pending = new Map();
  const waiters = [];

  ws.addEventListener('message', (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
      else resolve(msg.result || {});
      return;
    }
    if (msg.method) {
      for (let i = 0; i < waiters.length; i++) {
        if (waiters[i].method === msg.method) {
          const waiter = waiters.splice(i, 1)[0];
          waiter.resolve(msg.params || {});
          break;
        }
      }
    }
  });

  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('WebSocket open timeout')), 10000);
      ws.addEventListener(
        'open',
        () => {
          clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
      ws.addEventListener(
        'error',
        () => {
          clearTimeout(timer);
          reject(new Error('WebSocket connection error'));
        },
        { once: true },
      );
    });
  } catch (err) {
    fail(err.message);
  }

  ws.addEventListener('close', () => {
    for (const { reject } of pending.values()) reject(new Error('WebSocket closed'));
    pending.clear();
    for (const waiter of waiters.splice(0)) waiter.reject(new Error('WebSocket closed'));
  });

  return {
    send(method, params = {}) {
      return new Promise((resolve, reject) => {
        const id = ++nextId;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      });
    },
    waitEvent(method, timeoutMs) {
      return new Promise((resolve, reject) => {
        const waiter = {
          method,
          resolve: (params) => {
            clearTimeout(timer);
            resolve(params);
          },
          reject,
        };
        const timer = setTimeout(() => {
          const idx = waiters.indexOf(waiter);
          if (idx !== -1) waiters.splice(idx, 1);
          reject(new Error(`timeout waiting for ${method}`));
        }, timeoutMs);
        waiters.push(waiter);
      });
    },
    close() {
      try {
        ws.close();
      } catch {
        // ignore
      }
    },
  };
}

async function cmdNav(opts) {
  const port = needPort(opts.port);
  const url = String(opts.url || '');
  if (!url) fail('--url is required');
  const timeoutMs = intOption(opts.timeout, 30000, 'timeout');
  const cdp = await connect(port);
  try {
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    const loaded = cdp.waitEvent('Page.loadEventFired', timeoutMs).catch(() => null);
    await cdp.send('Page.navigate', { url });
    await loaded;
    await sleep(500);
    const info = await cdp.send('Runtime.evaluate', {
      expression: '({title: document.title, url: location.href})',
      returnByValue: true,
    });
    const value = (info.result && info.result.value) || {};
    console.log(JSON.stringify({ ok: true, action: 'nav', ...value }));
  } finally {
    cdp.close();
  }
}

async function cmdEval(opts) {
  const port = needPort(opts.port);
  const expression = String(opts.js || '');
  if (!expression) fail('--js is required');
  const timeoutMs = intOption(opts.timeout, 30000, 'timeout');
  const cdp = await connect(port);
  try {
    await cdp.send('Runtime.enable');
    const result = await cdp.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
      userGesture: true,
      timeout: timeoutMs,
    });
    if (result.exceptionDetails) {
      const details = result.exceptionDetails;
      const text =
        (details.exception && (details.exception.description || details.exception.value)) ||
        details.text ||
        'exception';
      fail(`evaluation failed: ${text}`);
    }
    console.log(
      JSON.stringify({
        ok: true,
        action: 'eval',
        result: result.result && result.result.value !== undefined ? result.result.value : null,
        type: result.result && result.result.type,
      }),
    );
  } finally {
    cdp.close();
  }
}

const [command, ...rest] = process.argv.slice(2);

try {
  if (command === 'nav') {
    await cmdNav(parseArgs(rest));
  } else if (command === 'eval') {
    await cmdEval(parseArgs(rest));
  } else {
    fail(
      "usage: node cdp.mjs nav --port <port> --url <url> [--timeout <ms>] | " +
        "eval --port <port> --js '<expression>' [--timeout <ms>]",
    );
  }
} catch (err) {
  fail(err && err.message ? err.message : err);
}
