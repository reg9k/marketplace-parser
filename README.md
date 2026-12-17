# marketplace-parser

[English](#english) | [Русский](#русский)

## English

On-demand HTTP service that parses product cards from Wildberries, Ozon, Yandex Market and AliExpress through a real Chromium browser running on the same machine.

This is the optional browser-parser backend for the [wishlist](https://github.com/reg9k/wishlist) Telegram Mini App backend. The wishlist backend calls it over HTTP when `BROWSER_PARSER_URL` is set; links it cannot handle remain on the backend's plain HTTP parser.

### Why a browser

Marketplaces actively block simple HTTP clients. A headful Chromium (started minimized on a virtual X display) passes their anti-bot checks, which is why the latest public pages are rendered by a real browser instead of `curl`. Launching a browser is expensive, so the service is lazy: the first `/parse` request starts Xvfb and Chromium, and after `IDLE_STOP_SECONDS` without requests the browser is stopped again.

### API

`GET /health` returns `{"ok":true}`.

`GET /parse?url=<product-page-url>` returns a product card:

```json
{
  "title": "Product title",
  "description": "Short description",
  "price": {"amount": "1999.00", "currency": "RUB"},
  "image_url": "https://.../image.jpg",
  "image_base64": "...",
  "url": "https://...",
  "source": "server-browser"
}
```

| Field | Meaning |
|---|---|
| `title`, `description` | Text extracted from OpenGraph/meta tags, JSON-LD or the rendered DOM. If extraction fails, `title` falls back to the URL slug and `source` becomes `server-browser-fallback`. |
| `price` | `{"amount": "1999.00", "currency": "RUB"}` or `null` when no price was found. |
| `image_url` | Product image URL found on the page (empty when only a generic logo was found). |
| `image_base64` | The image downloaded by the service, transcoded to JPEG when Pillow is available (max 6 MB). |
| `url` | Final page URL after redirects. |
| `source` | `server-browser` for a normal parse, `server-browser-fallback` when only the URL slug was usable. |

Errors: `400 {"error":"url required"}`, `404 {"error":"not found"}` for unknown paths, `502 {"error":"..."}` when the browser could not be started.

### How it works

- A dedicated Chromium profile (`CHROMIUM_PROFILE`) is used; the user's main browser profile is never touched.
- Xvfb is started through the systemd user manager (`systemd-run --user --unit <XVFB_UNIT>`) on display `:99` unless its X socket already exists.
- Chromium is started the same way (`CHROMIUM_UNIT`) with `--remote-debugging-port=<CHROME_PORT>`, the profile directory, `--ozone-platform=x11`, SwiftShader software GL and automation-control flags. The service then polls `/json/version` for up to 30 seconds.
- Wildberries and other classic pages: `cdp.mjs nav` opens the URL and `cdp.mjs eval` polls the page every 2 seconds (up to 8 attempts) with an extraction script that combines OpenGraph, JSON-LD and DOM heuristics for title, description, price and image.
- AliExpress (including `ali.click` short links): `ae_cdp.mjs` navigates without waiting for the `load` event and polls OpenGraph/price/image; if the "punish" challenge is detected, it clears cookies and retries once.
- Ozon and Yandex Market: `mobile_cdp.mjs` emulates a mobile Chrome user agent, viewport and touch events, because their anti-bot systems accept mobile Chrome but reject desktop Chromium.
- Yandex Market: product URLs are rewritten to the search page (`/search?text=...`), and the cheapest card whose text contains all query tokens is returned. Results are cached in memory for 6 hours (up to 50 entries); a captcha response puts Yandex Market on a 5-minute cooldown.
- The service downloads the product image itself and returns it as `image_base64`, so the caller does not need access to marketplace CDNs.
- After each parse, a timer stops the Chromium unit after `IDLE_STOP_SECONDS` of inactivity and sends SIGTERM to leftover processes that use the same profile directory.
- `cdp.mjs` is a small self-contained helper for Node.js 24+ (built-in `fetch`/`WebSocket` only) with two commands: `nav --port N --url URL [--timeout ms]` and `eval --port N --js 'EXPR'`.

### Requirements

- Linux with a running systemd **user** session (`systemd-run --user`, `systemctl --user`).
- Python 3.9+ — standard library only (`Pillow` is optional and only used to convert WebP/AVIF images to JPEG).
- Node.js 24+ — built-in APIs only, no `npm install`.
- Chromium or a Chromium-based browser that accepts `--remote-debugging-port` and `--user-data-dir`. The default launch command is `flatpak run org.chromium.Chromium`; set `CHROMIUM_LAUNCH` for anything else (for example `chromium` or `google-chrome`).
- Xvfb (`/usr/bin/Xvfb`).

### Configuration

Everything is configured through environment variables. For the two ports, the command-line arguments take precedence.

| Variable | Default | Description |
|---|---|---|
| `BIND` | `127.0.0.1` | HTTP bind address. |
| `PORT` | `11082` | HTTP port (overridden by the first CLI argument). |
| `CHROME_PORT` | `9230` | Chromium remote debugging port (overridden by the second CLI argument); also passed to `ae_cdp.mjs` and `mobile_cdp.mjs`. |
| `CDP_SCRIPT` | `cdp.mjs` next to the service | CDP helper used for `nav` and `eval`. |
| `NODE_BIN` | `node` | Node.js binary. |
| `AE_CDP` | `ae_cdp.mjs` next to the service | AliExpress fetch script. |
| `MOBILE_CDP` | `mobile_cdp.mjs` next to the service | Ozon / Yandex Market mobile fetch script. |
| `CHROMIUM_PROFILE` | `~/.var/app/org.chromium.Chromium/config/marketplace-parser` | Chromium `--user-data-dir`; use a dedicated profile. |
| `CHROMIUM_LAUNCH` | `flatpak run org.chromium.Chromium` | Command used to launch Chromium, split into arguments; the debug port and profile flags are appended. |
| `CHROMIUM_UNIT` | `marketplace-parser-chromium` | systemd user unit name for the browser. |
| `XVFB_UNIT` | `marketplace-parser-xvfb` | systemd user unit name for Xvfb. |
| `XVFB_BIN` | `/usr/bin/Xvfb` | Xvfb binary. |
| `XVFB_DISPLAY` | `:99` | X display used by Xvfb and passed to Chromium as `DISPLAY`. |
| `IDLE_STOP_SECONDS` | `90` | Idle time after which the browser is stopped. |

### Quick start

```bash
python3 parse_service.py                 # HTTP 127.0.0.1:11082, Chromium CDP port 9230
python3 parse_service.py 11999 19230     # custom HTTP port and CDP port

curl http://127.0.0.1:11082/health

curl --get \
     --data-urlencode 'url=https://www.wildberries.ru/catalog/123456789/detail.aspx' \
     http://127.0.0.1:11082/parse
```

The first `/parse` request starts Xvfb and Chromium; a cold start can take tens of seconds. The browser runs headful (not headless) on the virtual display, so it looks like a regular user session to the marketplace.

To connect the wishlist backend to this service, set:

```
BROWSER_PARSER_URL=http://127.0.0.1:11082
```

### Security notes

- The HTTP server has no authentication and fetches any URL passed in `?url=`. It binds to `127.0.0.1` by default; keep it on loopback or a private network and do not expose it to untrusted clients.
- Use a dedicated Chromium profile. When the browser is stopped, the service sends SIGTERM to processes whose command line contains that profile path.

### License

MIT — see [LICENSE](LICENSE).

## Русский

HTTP-сервис, который по запросу парсит карточки товаров Wildberries, Ozon, Яндекс Маркета и AliExpress через настоящий браузер Chromium, запущенный на той же машине.

Это опциональный браузерный бэкенд для бэкенда Telegram Mini App [wishlist](https://github.com/reg9k/wishlist). Бэкенд wishlist обращается к сервису по HTTP, если задана переменная `BROWSER_PARSER_URL`; ссылки, которые сервис не обрабатывает, остаются на обычном HTTP-парсере бэкенда.

### Зачем браузер

Маркетплейсы активно блокируют простые HTTP-клиенты. Headful-Chromium (запущенный свёрнутым на виртуальном X-дисплее) проходит их анти-бот проверки, поэтому актуальные публичные страницы рендерит настоящий браузер, а не `curl`. Запуск браузера дорогой, поэтому сервис ленивый: первый запрос `/parse` поднимает Xvfb и Chromium, а после `IDLE_STOP_SECONDS` без запросов браузер останавливается.

### API

`GET /health` возвращает `{"ok":true}`.

`GET /parse?url=<ссылка-на-страницу-товара>` возвращает карточку товара:

```json
{
  "title": "Название товара",
  "description": "Краткое описание",
  "price": {"amount": "1999.00", "currency": "RUB"},
  "image_url": "https://.../image.jpg",
  "image_base64": "...",
  "url": "https://...",
  "source": "server-browser"
}
```

| Поле | Значение |
|---|---|
| `title`, `description` | Текст из OpenGraph/meta-тегов, JSON-LD или отрендеренного DOM. Если извлечь не удалось, `title` берётся из slug ссылки, а `source` становится `server-browser-fallback`. |
| `price` | `{"amount": "1999.00", "currency": "RUB"}` или `null`, если цена не найдена. |
| `image_url` | Ссылка на изображение товара со страницы (пустая, если найдена только общая заглушка-логотип). |
| `image_base64` | Изображение, скачанное сервисом; при наличии Pillow перекодируется в JPEG (не больше 6 МБ). |
| `url` | Итоговая ссылка после редиректов. |
| `source` | `server-browser` для обычного разбора, `server-browser-fallback` — если удалось использовать только slug ссылки. |

Ошибки: `400 {"error":"url required"}`, `404 {"error":"not found"}` для неизвестных путей, `502 {"error":"..."}` — если браузер не удалось запустить.

### Как это работает

- Используется отдельный профиль Chromium (`CHROMIUM_PROFILE`); основной профиль браузера пользователя не затрагивается.
- Xvfb запускается через пользовательский systemd (`systemd-run --user --unit <XVFB_UNIT>`) на дисплее `:99`, если его X-сокет ещё не существует.
- Chromium запускается так же (`CHROMIUM_UNIT`) с `--remote-debugging-port=<CHROME_PORT>`, каталогом профиля, `--ozone-platform=x11`, программным GL через SwiftShader и флагами против автоматизации. Затем сервис до 30 секунд опрашивает `/json/version`.
- Wildberries и другие обычные страницы: `cdp.mjs nav` открывает ссылку, а `cdp.mjs eval` каждые 2 секунды (до 8 попыток) опрашивает страницу скриптом, который собирает название, описание, цену и картинку из OpenGraph, JSON-LD и DOM.
- AliExpress (включая короткие ссылки `ali.click`): `ae_cdp.mjs` переходит без ожидания события `load` и опрашивает OpenGraph/цену/картинку; если обнаружена проверка "punish", скрипт очищает cookies и повторяет попытку один раз.
- Ozon и Яндекс Маркет: `mobile_cdp.mjs` эмулирует мобильный Chrome — User-Agent, viewport и касания, — потому что их анти-бот системы пропускают мобильный Chrome, но отклоняют десктопный Chromium.
- Яндекс Маркет: ссылки на товар переписываются на страницу поиска (`/search?text=...`), возвращается самая дешёвая карточка, в тексте которой есть все слова запроса. Результаты кэшируются в памяти на 6 часов (до 50 записей); ответ с капчей включает для Яндекс Маркета паузу на 5 минут.
- Сервис сам скачивает картинку товара и отдаёт её в `image_base64`, поэтому вызывающей стороне не нужен доступ к CDN маркетплейсов.
- После каждого разбора таймер останавливает unit Chromium через `IDLE_STOP_SECONDS` простоя и отправляет SIGTERM оставшимся процессам с тем же каталогом профиля.
- `cdp.mjs` — небольшой самостоятельный хелпер для Node.js 24+ (только встроенные `fetch`/`WebSocket`) с двумя командами: `nav --port N --url URL [--timeout ms]` и `eval --port N --js 'EXPR'`.

### Требования

- Linux с запущенной **пользовательской** сессией systemd (`systemd-run --user`, `systemctl --user`).
- Python 3.9+ — только стандартная библиотека (`Pillow` опционален и нужен лишь для перевода WebP/AVIF в JPEG).
- Node.js 24+ — только встроенные API, `npm install` не нужен.
- Chromium или браузер на его основе, принимающий `--remote-debugging-port` и `--user-data-dir`. По умолчанию команда запуска — `flatpak run org.chromium.Chromium`; для другого браузера задайте `CHROMIUM_LAUNCH` (например, `chromium` или `google-chrome`).
- Xvfb (`/usr/bin/Xvfb`).

### Настройка

Всё настраивается переменными окружения. Для двух портов аргументы командной строки имеют приоритет.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `BIND` | `127.0.0.1` | Адрес, на котором слушает HTTP-сервер. |
| `PORT` | `11082` | HTTP-порт (перекрывается первым аргументом CLI). |
| `CHROME_PORT` | `9230` | Порт удалённой отладки Chromium (перекрывается вторым аргументом CLI); также передаётся в `ae_cdp.mjs` и `mobile_cdp.mjs`. |
| `CDP_SCRIPT` | `cdp.mjs` рядом с сервисом | CDP-хелпер для `nav` и `eval`. |
| `NODE_BIN` | `node` | Бинарник Node.js. |
| `AE_CDP` | `ae_cdp.mjs` рядом с сервисом | Скрипт для AliExpress. |
| `MOBILE_CDP` | `mobile_cdp.mjs` рядом с сервисом | Мобильный скрипт для Ozon / Яндекс Маркета. |
| `CHROMIUM_PROFILE` | `~/.var/app/org.chromium.Chromium/config/marketplace-parser` | `--user-data-dir` для Chromium; используйте отдельный профиль. |
| `CHROMIUM_LAUNCH` | `flatpak run org.chromium.Chromium` | Команда запуска Chromium, разбивается на аргументы; флаги отладочного порта и профиля добавляются автоматически. |
| `CHROMIUM_UNIT` | `marketplace-parser-chromium` | Имя пользовательского systemd-юнита для браузера. |
| `XVFB_UNIT` | `marketplace-parser-xvfb` | Имя пользовательского systemd-юнита для Xvfb. |
| `XVFB_BIN` | `/usr/bin/Xvfb` | Бинарник Xvfb. |
| `XVFB_DISPLAY` | `:99` | X-дисплей для Xvfb и переменная `DISPLAY` для Chromium. |
| `IDLE_STOP_SECONDS` | `90` | Простой, после которого браузер останавливается. |

### Быстрый старт

```bash
python3 parse_service.py                 # HTTP 127.0.0.1:11082, CDP-порт Chromium 9230
python3 parse_service.py 11999 19230     # свои HTTP-порт и CDP-порт

curl http://127.0.0.1:11082/health

curl --get \
     --data-urlencode 'url=https://www.wildberries.ru/catalog/123456789/detail.aspx' \
     http://127.0.0.1:11082/parse
```

Первый запрос `/parse` запускает Xvfb и Chromium; холодный старт может занять десятки секунд. Браузер работает в headful-режиме (не headless) на виртуальном дисплее, поэтому для маркетплейса он выглядит как обычная сессия пользователя.

Чтобы подключить сервис к бэкенду wishlist, задайте:

```
BROWSER_PARSER_URL=http://127.0.0.1:11082
```

### Замечания по безопасности

- У HTTP-сервера нет аутентификации, и он загружает любой URL из `?url=`. По умолчанию он слушает `127.0.0.1`; держите его на loopback или в приватной сети и не открывайте для недоверенных клиентов.
- Используйте отдельный профиль Chromium. При остановке браузера сервис отправляет SIGTERM процессам, в командной строке которых есть путь к этому профилю.

### Лицензия

MIT — см. [LICENSE](LICENSE).
