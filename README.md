# Релей для «Крестики-нолики v2.0»

Небольшой сервер на Python (только стандартная библиотека), который позволяет играть
по интернету с телефона и компьютера в разных сетях — без проброса портов и без VPN.
Игровые ходы пересылаются через этот сервер (HTTP long-poll).

## Файлы

| Файл | Назначение |
|------|------------|
| `server.py` | сам сервер |
| `requirements.txt` | пустой: зависимостей нет |
| `render.yaml` | описание службы для Render (Blueprint) |
| `README.md` | эта инструкция |

## Шаг 1. Положить файлы на GitHub

1. Откройте [github.com](https://github.com) и войдите в аккаунт.
2. Справа вверху нажмите **+** → **New repository**.
3. Repository name: `krestiki-relay`. Тип: **Public** (можно и Private — Render работает с обоими). Больше ничего не отмечайте. Нажмите **Create repository**.
4. На странице пустого репозитория нажмите ссылку **uploading an existing file**.
5. Перетащите в окно браузера файлы из этой папки: `server.py`, `requirements.txt`, `render.yaml`, `README.md`.
6. Внизу нажмите **Commit changes**.

## Шаг 2. Запустить на Render (бесплатно)

1. Зайдите на [render.com](https://render.com) → **Get Started** → **Sign in with GitHub** → разрешите доступ (Authorize).
2. Нажмите **New +** → **Blueprint**.
3. Найдите репозиторий `krestiki-relay` → **Connect** (если Render попросит доступ к репозиторию — дайте его).
4. Render сам прочитает `render.yaml`: служба `krestiki-relay`, тариф Free, регион Frankfurt. Нажмите **Apply** / **Deploy**.
5. Подождите 1–2 минуты, пока статус службы станет **Live** (синим).
6. Скопируйте адрес службы вида `https://krestiki-relay.onrender.com` (если имя занято, будет суффикс, например `https://krestiki-relay-abc1.onrender.com`).
7. Проверьте: откройте этот адрес в браузере — должно появиться
   `{"ok":true,"service":"krestiki-relay","rooms":0}`.

Готово: это и есть адрес сервера. Пришлите его в чат — он будет встроен в игру.

### Если Blueprint не сработал (запасной вариант)

**New +** → **Web Service** → подключить репозиторий `krestiki-relay` → Runtime: **Python** →
Build Command: `pip install -r requirements.txt` → Start Command: `python server.py` →
Instance Type: **Free** → **Deploy Web Service**.

## Особенности бесплатного тарифа Render

- Служба засыпает после ~15 минут без игроков. Первое подключение после паузы может занять
  30–60 секунд — клиент игры ждёт до 90 секунд на запросы создания/входа.
- Если через 90 дней бесплатный веб-сервис будет удалён Render (политика тарифа), его можно
  создать заново тем же Blueprint — адрес может измениться, тогда его нужно снова указать в игре.

## Проверка локально (необязательно)

```powershell
python server.py
# затем в другом окне:
curl http://127.0.0.1:8080/health
```

## API (кратко)

Все тела — UTF-8 JSON, ответы всегда HTTP 200.

- `GET /health` → `{"ok":true,"service":"krestiki-relay","rooms":0}`
- `POST /api/create` `{"nick":"Имя"}` → `{"ok":true,"code":48213,"token":"..."}`
- `POST /api/join` `{"code":48213,"nick":"Имя"}` → `{"ok":true,"token":"...","hostNick":"..."}` или `{"ok":false,"error":"..."}`
- `POST /api/auto` `{"nick":"Имя","elo":1000}` → `{"ok":true,"matched":true,"code":...,"token":"...","host":true|false,"peerNick":"..."}` или `{"ok":true,"matched":false}` (ждёт 20 с)
- `POST /api/send` `{"code":...,"token":"...","msg":"MOVE 3"}` → `{"ok":true}`
- `GET /api/poll?code=...&token=...&wait=20` → `{"ok":true,"messages":[...],"closed":false}`; сообщения: `{"type":"peer","nick":"..."}`, `{"type":"msg","msg":"..."}`, `{"type":"closed"}`
- `POST /api/leave` `{"code":...,"token":"..."}` → `{"ok":true}`

Игровые строки внутри `msg` те же, что в LAN-режиме: `MOVE n`, `RESTART`, `RESTART_OK`.
