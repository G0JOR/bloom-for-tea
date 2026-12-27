# Для тебя Лия 🌸 — Telegram Mini App + бот

Мини-приложение по мотивам видео `IMG_26804.mp4`: на чёрном фоне распускается 3D-роза, целиком
собранная из повторяющейся фразы **«Для тебя Лия »**, а внизу плавно прокручивается тёмное окно
редактора `bloom.py — main()` с «настоящим» кодом этой розы (`petal`, `shade`, `render`, `dissolve`, `main`).
Через ~10.6 секунды роза рассыпается на частицы, гаснет и цикл повторяется каждые 15 секунд.

**Живая версия (GitHub Pages):** https://g0jor.github.io/bloom-for-tea/  
**Бот в Telegram:** https://t.me/G0jors_bot

## Состав проекта

| Файл | Что это |
|---|---|
| `index.html` | Mini App: чистый HTML/CSS/JS без фреймворков + `telegram-web-app.js`. Всё в одном файле, без внешних ассетов. |
| `bot.py` | Telegram-бот на стандартной библиотеке Python (long polling, `/start`, `/help`, `/id`, кнопки `web_app`, настройка Menu Button). |
| `.env` | Локальные настройки (`BOT_TOKEN`, `WEBAPP_URL`, `BOT_USERNAME`). **Не коммитится** (в `.gitignore`). |
| `.env.example` | Шаблон `.env` для публикации/другой машины. |
| `tests/test_bot.py` | 32 юнит-теста бота (`unittest`, без внешних зависимостей). |
| `requirements.txt` | Пусто: `bot.py` использует только стандартную библиотеку Python 3.8+. |
| `.nojekyll` | Чтобы GitHub Pages отдавал статику как есть. |

## Mini App (`index.html`)

- Чёрный фон `#000000`, вертикальная раскладка под iPhone (учёт `viewport-fit=cover`, `100dvh`, `safe-area-inset-bottom`), на широких экранах приложение центрируется колонкой до 520px.
- Вызывает `Telegram.WebApp.ready()` и `expand()`, красит шапку/фон в `#000000`, отключает вертикальные свайпы (Bot API 7.7+), корректно работает и без Telegram (в обычном браузере).
- **Роза** — честный 3D-рендер в реальном времени на `<canvas>`:
  - 6 слоёв лепестков, 30 лепестков, параметрические поверхности (`petal(layer, i, u, v, bloom)`);
  - поворот вокруг оси (`yaw = 0.35 + 0.45·t`), наклон камеры сверху (`pitch`);
  - **Z-буфер** по символьной сетке `62 × rows` (ближние лепестки перекрывают дальние);
  - освещение **diffuse + rim** (`shade`), глубина и затухание к краям;
  - градиент от тёмно-розового/малинового к белому, мягкое свечение (два полупрозрачных blur-слоя);
  - **рассыпание на частицы** с 10.6 сек и плавное затухание к 14.85 сек, затем цикл `t % 15`;
  - символы берутся по формуле `WORD[(x + y * 3) % len(WORD)]`, где `WORD = "Для тебя Лия "`.
- **Окно редактора**: заголовок `bloom.py — main()`, кнопки-«светофор» (красная/жёлтая/зелёная), крестик, номера строк, подсветка синтаксиса и плавная прокрутка кода по сценарию из видео (строки 3 → 8 → 14 → 19 → 22 → 28 → 38 → 40).
- Для отладки/скриншотов есть `window.__bloom` (`seek(sec)`, `play()`, `pause()`, `getStats()`) и параметры URL `?t=6.0` (пауза на заданном времени) / `?autoplay=0`.
- Скорость: один проход `fillText` по видимым ячейкам + копирование в glow-слои половинного разрешения; canvas ограничен DPR 2 (на Retina iPhone символы остаются чёткими, а растеризация в ~2 раза легче). В headless Chromium ~55 FPS при 390×844 @2x.

## Бот (`bot.py`)

Сообщения в стиле переписки из видео:

1. `смотри что есть для тебя`
2. *`Для тебя Лия 🌸`* (курсив, HTML) + inline-кнопка **`открыть`** с `web_app: {url: WEBAPP_URL}`.

Команды и режимы:

```powershell
# из папки bloom-for-tea
python bot.py                  # запустить бота (long polling)
python bot.py --setup          # getMe + команды /start,/help,/id + Menu Button (WebApp) + сохранить BOT_USERNAME
python bot.py --send 123456789 # отправить 2 сообщения с кнопкой «открыть» в чат CHAT_ID
python bot.py --get-me         # проверить BOT_TOKEN
python bot.py --set-menu       # настроить только Menu Button
python bot.py --delete-webhook # снять webhook (Livegram и т.п.), чтобы заработал long polling
python bot.py --status         # показать конфигурацию (без секретов)
python bot.py --dry-run --send 123456789  # показать готовые payload-ы, не обращаясь к Telegram
python -m unittest discover -s tests -v   # 32 теста бота
```

В самом чате с ботом:

- `/start` (или `/open`, `/gift`) — присылает сообщение с кнопкой «открыть»;
- любое текстовое сообщение в личке (например, «Что это?») — тоже присылает подарок;
- `/id` — показывает `chat_id` и готовую команду `python bot.py --send <chat_id>`;
- `/help` — краткая справка;
- Menu Button (слева от поля ввода) — открывает Mini App по `WEBAPP_URL`.

Токен и URL берутся из переменных окружения или из `.env` (env имеет приоритет). Секреты никогда не печатаются в вывод и не коммитятся.

## Настройка и запуск

1. Установи Python 3.8+ (уже установлен `C:\Python315`). Зависимостей нет — `pip install` не нужен.
2. Впиши токен бота от [@BotFather](https://t.me/BotFather) в `.env`:

   ```dotenv
   BOT_TOKEN=123456789:AA...твой_токен...
   WEBAPP_URL=https://g0jor.github.io/bloom-for-tea/
   ```

3. Один раз настрой бота (проверит токен, поставит команды и Menu Button, сохранит `BOT_USERNAME`):

   ```powershell
   python bot.py --setup
   ```

4. Если у бота ранее был подключён webhook (например, Livegram) — сними его, иначе long polling получит `409 Conflict`:

   ```powershell
   python bot.py --delete-webhook
   ```

5. Запусти бота:

   ```powershell
   python bot.py
   ```

6. Открой чат с ботом → `/start` → кнопка **«открыть»** (или Menu Button) → откроется роза.
   Чтобы отправить сообщение другому человеку (например, Лие), запусти:

   ```powershell
   python bot.py --send <chat_id>
   ```

   (`chat_id` можно узнать командой `/id` в чате с ботом или переслав сообщение боту и посмотрев `chat.id` в `getUpdates`.)

## Деплой (GitHub Pages)

Сайт уже задеплоен из ветки `main` публичного репозитория `G0JOR/bloom-for-tea`:
https://g0jor.github.io/bloom-for-tea/

Обновить сайт после правок `index.html`:

```powershell
git add index.html
git commit -m "update mini app"
git push
```

GitHub Pages сам пересоберёт статику за ~30–60 секунд. `.env` и `tests/` в репозиторий не попадают
(достаточно `.env` в `.gitignore`).

## Чеклист (что осталось вручную)

1. Открой бота [@G0jors_bot](https://t.me/G0jors_bot) → нажми **/start** (или кнопку «Для тебя Лия 🌸» слева от поля ввода) → придут два сообщения с кнопкой **«открыть»**.
2. Чтобы отправить те же сообщения Лие, узнай `chat_id` (команда `/id` в чате с ботом) и выполни: `python bot.py --send <chat_id>`.
3. Токен и `WEBAPP_URL` хранятся только в локальном `.env` (он в `.gitignore` и не попадает в публичный репозиторий). Если у бота снова появится webhook (Livegram и т.п.) и polling напишет `409 Conflict` — сними его: `python bot.py --delete-webhook`.
