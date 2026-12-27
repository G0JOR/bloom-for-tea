#!/usr/bin/env python3
"""
bloom-for-tea — Telegram-бот для Mini App «Для тебя Лия 🌸».

Сценарий:
  /start (или любое сообщение в личке) → «Добро пожаловать, госпожа💝 что вы желаете?»
  + inline-кнопки «Увидеть подарок» (роза) и «Секрет» (secret.html?view=secret).

Работает только на стандартной библиотеке Python 3.8+ (без pip-зависимостей).
Токен берётся из переменных окружения или из файла .env рядом со скриптом.

Команды:
    python bot.py                  запустить бота (long polling)
    python bot.py --get-me         проверить BOT_TOKEN через getMe
    python bot.py --setup          getMe + команда + Menu Button + сохранить username
    python bot.py --set-menu       настроить только Menu Button (WebApp)
    python bot.py --send CHAT_ID   отправить «Добро пожаловать, госпожа💝 что вы желаете?»
                                   с кнопкой «Увидеть подарок» (web_app)
    python bot.py --delete-webhook снять webhook, чтобы заработал long polling
    python bot.py --status         показать текущую конфигурацию (без секретов)
    python bot.py --dry-run        показать готовые payload-ы, не обращаясь к Telegram
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"

# ── Тексты сообщений ────────────────────────────────────────────────
OFFER_TEXT_PLAIN = "Добро пожаловать, госпожа💝 что вы желаете?"
OFFER_TEXT_HTML = f"<b>{OFFER_TEXT_PLAIN}</b>"
OFFER_BUTTON_TEXT = "Увидеть подарок"
SECRET_BUTTON_TEXT = "Секрет"
MENU_BUTTON_TEXT = "Увидеть подарок"

BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Увидеть подарок"},
]


class ConfigError(RuntimeError):
    """Не хватает настройки в .env / окружении."""


class TelegramError(RuntimeError):
    """Ошибка Telegram Bot API."""

    def __init__(
        self,
        method: str,
        description: str,
        code: Optional[int] = None,
        parameters: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(f"{method}: {description}")
        self.method = method
        self.description = description
        self.code = code
        self.parameters = parameters or {}


# ── .env ────────────────────────────────────────────────────────────
def load_env(path: Path = ENV_PATH) -> None:
    """Загрузить KEY=VALUE из .env, не перетирая уже заданные env-переменные."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def set_env_value(key: str, value: str, path: Path = ENV_PATH) -> None:
    """Аккуратно обновить одну строку в .env (создать файл, если его нет)."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    prefix = key + "="
    updated: List[str] = []
    replaced = False
    for line in lines:
        if line.strip().startswith(prefix):
            updated.append(prefix + value)
            replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated.append(prefix + value)
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")


def get_token() -> str:
    token = (os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise ConfigError(
            "BOT_TOKEN не задан. Получи токен у @BotFather и впиши его в .env: "
            "BOT_TOKEN=123456:ABC… (файл .env лежит рядом с bot.py)."
        )
    if ":" not in token:
        raise ConfigError("BOT_TOKEN выглядит некорректно (ожидается формат 123456:ABC…).")
    return token


def get_webapp_url() -> str:
    url = (os.environ.get("WEBAPP_URL") or "").strip()
    if not url:
        raise ConfigError(
            "WEBAPP_URL не задан. Укажи HTTPS-адрес задеплоенного index.html в .env: "
            "WEBAPP_URL=https://<user>.github.io/<repo>/"
        )
    if not url.startswith("https://"):
        raise ConfigError(
            "WEBAPP_URL должен начинаться с https:// — Telegram открывает Mini App только по HTTPS."
        )
    return url


# ── Telegram Bot API ────────────────────────────────────────────────
def api_call(token: str, method: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 35.0) -> Any:
    """Вызвать метод Bot API. Токен никогда не попадает в тексты ошибок."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            raise TelegramError(method, f"HTTP {exc.code}", exc.code) from None
        raise TelegramError(
            method,
            str(body.get("description") or f"HTTP {exc.code}"),
            int(body.get("error_code") or exc.code),
            body.get("parameters") if isinstance(body.get("parameters"), dict) else None,
        ) from None
    except urllib.error.URLError as exc:
        raise TelegramError(method, f"сетевая ошибка: {exc.reason}") from None
    except TimeoutError:
        raise TelegramError(method, "таймаут запроса") from None

    if not isinstance(body, dict) or not body.get("ok"):
        description = body.get("description", "неизвестная ошибка") if isinstance(body, dict) else "некорректный ответ"
        code = body.get("error_code") if isinstance(body, dict) else None
        raise TelegramError(method, str(description), code)
    return body.get("result")


def explain_telegram_error(exc: TelegramError) -> str:
    if exc.code == 401:
        return "❌ 401 Unauthorized: BOT_TOKEN неверный или отозван. Перепроверь токен у @BotFather."
    if exc.code == 404 and exc.description == "Not Found":
        return "❌ 404 Not Found: проверь BOT_TOKEN (или адрес метода)."
    if exc.code == 409:
        return (
            "❌ 409 Conflict: у бота активен webhook или запущен второй polling. "
            "Сними webhook командой: python bot.py --delete-webhook"
        )
    if exc.code == 400:
        return f"❌ 400 Bad Request: {exc.description}"
    if exc.code == 403:
        return f"❌ 403 Forbidden: {exc.description}"
    if exc.code == 429:
        retry = (exc.parameters or {}).get("retry_after", "?")
        return f"⏳ 429 Too Many Requests: подожди {retry} сек."
    return f"❌ Ошибка Telegram ({exc.method}): {exc.description}"


# ── Логика подарка ──────────────────────────────────────────────────
def secret_view_url(webapp_url: str) -> str:
    """URL второго экрана: тот же Mini App с ?view=secret (существующие query сохраняются)."""
    parts = urlsplit(webapp_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["view"] = "secret"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def build_offer_message(
    chat_id: Any,
    webapp_url: str,
    *,
    private_chat: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """
    Приглашение для Лии:
      «Добро пожаловать, госпожа💝 что вы желаете?» (жирный HTML)
      + ряд из двух inline-кнопок:
          «Увидеть подарок» → web_app: {url: WEBAPP_URL}
          «Секрет»          → web_app: {url: WEBAPP_URL?view=secret}
    В группах Telegram не показывает web_app-кнопки, поэтому там используем обычные url-кнопки.
    """
    if not webapp_url.startswith("https://"):
        raise ConfigError("WEBAPP_URL должен начинаться с https://")

    secret_url = secret_view_url(webapp_url)
    if private_chat:
        offer_button: Dict[str, Any] = {"text": OFFER_BUTTON_TEXT, "web_app": {"url": webapp_url}}
        secret_button: Dict[str, Any] = {"text": SECRET_BUTTON_TEXT, "web_app": {"url": secret_url}}
    else:
        offer_button = {"text": OFFER_BUTTON_TEXT, "url": webapp_url}
        secret_button = {"text": SECRET_BUTTON_TEXT, "url": secret_url}

    return (
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": OFFER_TEXT_HTML,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[offer_button, secret_button]]},
        },
    )


def send_offer(
    token: str,
    chat_id: Any,
    webapp_url: str,
    *,
    private_chat: bool = True,
    api: Optional[Callable[..., Any]] = None,
) -> Any:
    """Отправить приглашение с кнопкой «Увидеть подарок» (открывает Mini App)."""
    method, payload = build_offer_message(chat_id, webapp_url, private_chat=private_chat)
    return (api or api_call)(token, method, payload)


def send_text(
    token: str,
    chat_id: Any,
    text: str,
    *,
    api: Optional[Callable[..., Any]] = None,
) -> Any:
    return (api or api_call)(token, "sendMessage", {"chat_id": chat_id, "text": text})


# ── Обработка апдейтов ──────────────────────────────────────────────
def _command_of(text: str) -> str:
    first = text.strip().split()[0] if text.strip() else ""
    if first.startswith("/"):
        return first.split("@", 1)[0].lower()
    return ""


def handle_update(
    token: str,
    webapp_url: str,
    update: Dict[str, Any],
    *,
    api: Optional[Callable[..., Any]] = None,
) -> None:
    """Обработать один update из getUpdates."""
    call = api or api_call

    if "callback_query" in update:
        cq = update["callback_query"]
        try:
            call(token, "answerCallbackQuery", {"callback_query_id": cq.get("id", "")})
        except TelegramError:
            pass
        message = cq.get("message") or {}
        chat = message.get("chat") or {}
        if chat.get("id") is not None:
            send_offer(
                token,
                chat["id"],
                webapp_url,
                private_chat=chat.get("type", "private") == "private",
                api=call,
            )
        return

    message = update.get("message") or update.get("edited_message")
    if not isinstance(message, dict):
        return

    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    is_private = chat.get("type", "private") == "private"
    text = (message.get("text") or message.get("caption") or "").strip()
    command = _command_of(text)

    if command == "/id":
        user = message.get("from") or {}
        send_text(
            token,
            chat_id,
            f"chat_id: {chat_id}\n" + (f"user_id: {user.get('id')}\n" if user.get("id") is not None else "")
            + f"\nОтправка с компьютера:\npython bot.py --send {chat_id}",
            api=call,
        )
        return

    if command in ("/start", "/open", "/gift", "/help"):
        send_offer(token, chat_id, webapp_url, private_chat=is_private, api=call)
        return

    if not is_private:
        return

    # В личке любое сообщение (текст, стикер, фото) снова показывает приглашение с кнопкой.
    send_offer(token, chat_id, webapp_url, private_chat=True, api=call)


def poll_loop(
    token: str,
    webapp_url: str,
    *,
    api: Optional[Callable[..., Any]] = None,
    max_runtime: float = 0.0,
) -> None:
    """Long polling getUpdates. max_runtime > 0 — остановиться через N секунд (для GitHub Actions)."""
    call = api or api_call
    deadline = time.monotonic() + max_runtime if max_runtime > 0 else None
    print("✨ Бот запущен. Открой чат с ботом в Telegram и нажми /start (Ctrl+C — остановить).")
    offset = 0
    while True:
        poll_timeout = 30
        wait_timeout = 40.0
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print("⏱ Лимит времени работы истёк — выхожу (бот снова онлайн при следующем запуске).")
                return
            poll_timeout = int(min(30, max(1, remaining)))
            wait_timeout = min(40.0, remaining + 5.0)
        try:
            updates = call(
                token,
                "getUpdates",
                {"offset": offset, "timeout": poll_timeout, "allowed_updates": ["message", "edited_message", "callback_query"]},
                wait_timeout,
            )
        except TelegramError as exc:
            if exc.code == 409:
                print(explain_telegram_error(exc))
                time.sleep(5)
                continue
            print(explain_telegram_error(exc))
            time.sleep(3)
            continue
        except KeyboardInterrupt:
            raise
        for update in updates or []:
            try:
                offset = max(offset, int(update.get("update_id", 0)) + 1)
                handle_update(token, webapp_url, update, api=call)
            except ConfigError as exc:
                print(f"⚠️ {exc}")
            except TelegramError as exc:
                print(explain_telegram_error(exc))
        if not updates:
            continue


# ── Настройка бота ──────────────────────────────────────────────────
def delete_webhook(token: str, *, api: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """Снять webhook (например, от Livegram), чтобы заработал long polling."""
    call = api or api_call
    info = call(token, "getWebhookInfo")
    had_webhook = bool(info.get("url")) if isinstance(info, dict) else False
    result = call(token, "deleteWebhook", {"drop_pending_updates": False})
    return {"had_webhook": had_webhook, "result": result}


def setup_bot(
    token: str,
    webapp_url: str,
    *,
    api: Optional[Callable[..., Any]] = None,
    env_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """getMe → getWebhookInfo → setMyCommands → setChatMenuButton (WebApp) → сохранить BOT_USERNAME в .env."""
    call = api or api_call
    target_env = env_path or ENV_PATH
    me = call(token, "getMe")
    username = str(me.get("username") or "")
    hook = call(token, "getWebhookInfo")
    webhook_active = bool(hook.get("url")) if isinstance(hook, dict) else False

    call(token, "setMyCommands", {"commands": BOT_COMMANDS})
    call(
        token,
        "setChatMenuButton",
        {
            "menu_button": {
                "type": "web_app",
                "text": MENU_BUTTON_TEXT,
                "web_app": {"url": webapp_url},
            }
        },
    )

    if username:
        set_env_value("BOT_USERNAME", username, path=target_env)

    return {
        "id": me.get("id"),
        "username": username,
        "first_name": me.get("first_name"),
        "webapp_url": webapp_url,
        "menu_button": MENU_BUTTON_TEXT,
        "webhook_active": webhook_active,
    }


def set_menu_button(
    token: str,
    webapp_url: str,
    *,
    api: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    call = api or api_call
    call(
        token,
        "setChatMenuButton",
        {
            "menu_button": {
                "type": "web_app",
                "text": MENU_BUTTON_TEXT,
                "web_app": {"url": webapp_url},
            }
        },
    )
    return {"menu_button": MENU_BUTTON_TEXT, "webapp_url": webapp_url}


# ── CLI ─────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bot.py",
        description="Telegram-бот «Для тебя Лия 🌸»: «Добро пожаловать, госпожа💝 что вы желаете?» + кнопка «Увидеть подарок» (Mini App).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Примеры:\n"
            "  python bot.py                     запустить бота (long polling)\n"
            "  python bot.py --setup             проверить токен, настроить меню и команду /start\n"
            "  python bot.py --send 123456789    отправить приглашение с кнопкой «Увидеть подарок»\n"
            "  python bot.py --get-me            проверить BOT_TOKEN\n"
            "  python bot.py --status            показать конфигурацию без секретов\n"
        ),
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--get-me", action="store_true", help="проверить токен через getMe")
    group.add_argument("--setup", action="store_true", help="getMe + команды + Menu Button + сохранить username")
    group.add_argument("--set-menu", action="store_true", help="настроить только Menu Button (WebApp)")
    group.add_argument("--delete-webhook", action="store_true", help="снять webhook, чтобы заработал long polling")
    group.add_argument("--send", metavar="CHAT_ID", help="отправить приглашение с кнопкой «Увидеть подарок» в чат CHAT_ID")
    group.add_argument("--status", action="store_true", help="показать конфигурацию (без секретов)")
    parser.add_argument("--dry-run", action="store_true", help="показать payload-ы сообщений и выйти (можно вместе с --send CHAT_ID)")
    parser.add_argument("--max-runtime", type=float, default=0.0, metavar="SECONDS", help="для polling: выйти через N секунд (0 — без лимита; для GitHub Actions)")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    load_env(ENV_PATH)
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.status:
        token_set = bool((os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip())
        print(f"BOT_TOKEN: {'задан' if token_set else 'НЕ задан'}")
        print(f"WEBAPP_URL: {os.environ.get('WEBAPP_URL') or 'НЕ задан'}")
        print(f"BOT_USERNAME: {os.environ.get('BOT_USERNAME') or 'не сохранён (появится после --setup)'}")
        return 0

    if args.dry_run:
        url = (os.environ.get("WEBAPP_URL") or "https://example.github.io/bloom-for-tea/").strip()
        chat_id = args.send or "CHAT_ID"
        method, payload = build_offer_message(chat_id, url)
        print(method, json.dumps(payload, ensure_ascii=False))
        print("setChatMenuButton", json.dumps({"menu_button": {"type": "web_app", "text": MENU_BUTTON_TEXT, "web_app": {"url": url}}}, ensure_ascii=False))
        return 0

    try:
        token = get_token()

        if args.get_me:
            me = api_call(token, "getMe")
            print(f"✅ Токен рабочий: @{me.get('username')} (id={me.get('id')}, name={me.get('first_name', '')})")
            return 0

        if args.delete_webhook:
            res = delete_webhook(token)
            if res["had_webhook"]:
                print("✅ Webhook снят — теперь long polling работает. Запусти: python bot.py")
            else:
                print("✅ Webhook не был установлен — long polling и так доступен.")
            return 0

        if args.setup:
            webapp_url = get_webapp_url()
            info = setup_bot(token, webapp_url)
            print(f"✅ Бот: @{info['username']} (id={info['id']})")
            print(f"✅ Mini App URL: {webapp_url}")
            print(f"✅ Menu Button: WebApp «{MENU_BUTTON_TEXT}»")
            print("✅ Команды: /start")
            if info.get("webhook_active"):
                print("⚠️ У бота активен webhook (например, Livegram) — он мешает polling. Сними: python bot.py --delete-webhook")
            print(f"👉 Открой бота: https://t.me/{info['username']}")
            print("Дальше: запусти `python bot.py` и нажми /start (или сразу `python bot.py --send <chat_id>`).")
            return 0

        if args.set_menu:
            webapp_url = get_webapp_url()
            set_menu_button(token, webapp_url)
            print(f"✅ Menu Button настроена: WebApp «{MENU_BUTTON_TEXT}» → {webapp_url}")
            return 0

        if args.send:
            webapp_url = get_webapp_url()
            raw_chat = args.send.strip()
            try:
                chat_id: Any = int(raw_chat)
            except ValueError:
                chat_id = raw_chat  # например, @username канала/пользователя
            result = send_offer(token, chat_id, webapp_url)
            mid = result.get("message_id") if isinstance(result, dict) else None
            print(f"✅ Отправлено в чат {chat_id}: message_id={mid}")
            return 0

        # default: polling
        webapp_url = get_webapp_url()
        me = api_call(token, "getMe")
        print(f"✅ Токен рабочий: @{me.get('username')} (id={me.get('id')})")
        print(f"✅ Mini App URL: {webapp_url}")
        poll_loop(token, webapp_url, max_runtime=args.max_runtime)
        return 0

    except ConfigError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2
    except TelegramError as exc:
        print(explain_telegram_error(exc), file=sys.stderr)
        if exc.code == 401:
            print("Проверь BOT_TOKEN в .env (токен можно перевыпустить у @BotFather).", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n👋 Остановлено.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
