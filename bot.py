#!/usr/bin/env python3
"""
bloom-for-tea — Telegram-бот для Mini App «Для тебя Лия 🌸».

Сценарий:
  /start (или любое сообщение в личке) → «Добро пожаловать, госпожа💝 что вы желаете?»
  + inline-кнопки «Увидеть подарок» (роза) и «Секрет» (secret.html?view=secret).

Доступ по белому списку:
  владельцы @G0jor и @avagiiiiaaan — подарок, секрет и управление белым списком;
  гости из whitelist.json (или ALLOWED_USER_IDS из .env) — только подарок и секрет;
  остальные — «Этот бот создан не для тебя 🔒» (без кнопок и ссылок); группы игнорируются.

Работает только на стандартной библиотеке Python 3.8+ (без pip-зависимостей).
Токен берётся из переменных окружения или из файла .env рядом со скриптом.

Команды:
    python bot.py                  запустить бота (long polling)
    python bot.py --get-me         проверить BOT_TOKEN через getMe
    python bot.py --setup          getMe + команды + меню команд (без WebApp-кнопки) + сохранить username
    python bot.py --remove-menu    снять WebApp Menu Button: setChatMenuButton {"type": "commands"} + getChatMenuButton
    python bot.py --menu-status    показать текущую Menu Button через getChatMenuButton
    python bot.py --send CHAT_ID   отправить «Добро пожаловать, госпожа💝 что вы желаете?»
                                   с кнопкой «Увидеть подарок» (web_app)
    python bot.py --delete-webhook снять webhook, чтобы заработал long polling
    python bot.py --status         показать текущую конфигурацию (без секретов) и белый список
    python bot.py --whitelist-list | --whitelist-add USER | --whitelist-remove USER
    python bot.py --dry-run        показать готовые payload-ы, не обращаясь к Telegram
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"
WHITELIST_PATH = ROOT / "whitelist.json"  # динамический белый список (гости), переживает перезапуск

# ── Тексты сообщений ────────────────────────────────────────────────
OFFER_TEXT_PLAIN = "Добро пожаловать, госпожа💝 что вы желаете?"
OFFER_TEXT_HTML = f"<b>{OFFER_TEXT_PLAIN}</b>"
OFFER_BUTTON_TEXT = "Увидеть подарок"
SECRET_BUTTON_TEXT = "Секрет"

# Menu Button в чате с ботом: только стандартное меню команд, БЕЗ WebApp-кнопки «Увидеть подарок».
# setChatMenuButton без chat_id меняет кнопку по умолчанию сразу для всех приватных чатов (и для посторонних тоже).
MENU_BUTTON_COMMANDS: Dict[str, Any] = {"type": "commands"}

# ── Доступ и белый список ───────────────────────────────────────────
# Владельцы (admins): только им доступны кнопка/команды белого списка.
ADMIN_USERNAMES: Tuple[str, ...] = ("g0jor", "avagiiiiaaan")
ACCESS_DENIED_TEXT = "Этот бот создан не для тебя 🔒"
WHITELIST_BUTTON_TEXT = "Добавить в белый список"
WHITELIST_PROMPT_TEXT = "Напишите @Username человека, которого хотите добавить в белый список бота"
WHITELIST_GUEST_DENIED_TEXT = "⛔ Добавлять людей в белый список могут только владельцы бота."
WHITELIST_CANCELLED_TEXT = "Добавление отменено."
WHITELIST_INVALID_TEXT = "Некорректный username. Напишите @username (5–32 символа: латиница, цифры, «_») или /cancel для отмены."
WHITELIST_ADDED_TEMPLATE = "✅ @{username} добавлен в белый список."
WHITELIST_ALREADY_TEMPLATE = "ℹ️ @{username} уже в белом списке."
WHITELIST_ALREADY_ADMIN_TEMPLATE = "ℹ️ @{username} — владелец бота, доступ уже есть."
WHITELIST_REMOVED_TEMPLATE = "🗑 @{username} удалён из белого списка."
WHITELIST_NOT_FOUND_TEMPLATE = "ℹ️ @{username} нет в белом списке."
WHITELIST_REMOVE_BUTTON_TEMPLATE = "Удалить @{username}"
WHITELIST_SYNC_FLAG = "WHITELIST_SYNC_GITHUB"  # = "1" в облаке: коммитить whitelist.json через GitHub API
USERNAME_RE = re.compile(r"^[a-z0-9_]{5,32}$")
PENDING_TTL_SECONDS = 900.0  # сколько владелец может вводить @Username после нажатия кнопки

BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Запустить бота"},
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


# ── Доступ и белый список ──────────────────────────────────────────
def normalize_username(raw: Any) -> str:
    """'@G0jor' / 'g0jor' / '@Avagiiiiaaan' → нижний регистр без ведущих @."""
    return str(raw or "").strip().lower().lstrip("@")


def is_valid_username(raw: Any) -> bool:
    return bool(USERNAME_RE.match(normalize_username(raw)))


def is_admin_username(raw: Any) -> bool:
    return normalize_username(raw) in ADMIN_USERNAMES


def allowed_user_ids() -> Set[int]:
    """Опциональный числовой белый список из .env: ALLOWED_USER_IDS=123,456."""
    raw = os.environ.get("ALLOWED_USER_IDS") or ""
    ids: Set[int] = set()
    for part in re.split(r"[\s,;]+", raw.strip()):
        if part and re.fullmatch(r"-?\d+", part):
            ids.add(int(part))
    return ids


def user_id_int(user: Optional[Dict[str, Any]]) -> Optional[int]:
    uid = (user or {}).get("id")
    try:
        return int(uid) if uid is not None else None
    except (TypeError, ValueError):
        return None


def _github_api_call(method: str, url: str, token: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "bloom-for-tea-bot",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_whitelist_to_github(
    path: Path,
    content: str,
    *,
    api: Optional[Callable[..., Any]] = None,
) -> bool:
    """В облаке (GitHub Actions) сохранить whitelist.json коммитом в ветку,
    чтобы динамический белый список переживал перезапуск/новый запуск раннера."""
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        return False
    branch = (os.environ.get("WHITELIST_BRANCH") or "main").strip() or "main"
    call = api or _github_api_call
    base = f"https://api.github.com/repos/{repo}/contents/{path.name}"
    sha: Optional[str] = None
    try:
        info = call("GET", f"{base}?ref={branch}", token, None)
        if isinstance(info, dict):
            sha = info.get("sha")
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        if exc.code != 404:
            raise
    payload: Dict[str, Any] = {
        "message": "chore(bot): update whitelist.json",
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    call("PUT", base, token, payload)
    return True


class WhitelistStore:
    """Динамический белый список гостей (username в нижнем регистре) в whitelist.json.

    Запись атомарная: временный файл в той же папке + fsync + os.replace.
    Владельцы (ADMIN_USERNAMES) гостями не хранятся и удалить их нельзя.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else WHITELIST_PATH
        self.guests: Set[str] = set()
        self.load()

    def load(self) -> None:
        self.guests = set()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return
        try:
            data = json.loads(raw)
        except ValueError:
            return
        items = data.get("guests", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            return
        for item in items:
            u = normalize_username(item)
            if is_valid_username(u) and u not in ADMIN_USERNAMES:
                self.guests.add(u)

    def to_json(self) -> str:
        payload = {
            "version": 1,
            "admins": list(ADMIN_USERNAMES),
            "guests": sorted(self.guests),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    def save(self) -> None:
        content = self.to_json()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.tmp.{os.getpid()}")
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        if (os.environ.get(WHITELIST_SYNC_FLAG) or "").strip() == "1":
            try:
                if sync_whitelist_to_github(self.path, content):
                    print("☁️ whitelist.json отправлен в GitHub")
            except Exception as exc:  # сеть/права — не роняем бота, локальный файл уже сохранён
                print(f"⚠️ Не удалось сохранить whitelist.json в GitHub: {exc}")

    def contains(self, username: Any) -> bool:
        return normalize_username(username) in self.guests

    def add(self, username: Any) -> bool:
        u = normalize_username(username)
        if not is_valid_username(u) or u in ADMIN_USERNAMES or u in self.guests:
            return False
        self.guests.add(u)
        self.save()
        return True

    def remove(self, username: Any) -> bool:
        u = normalize_username(username)
        if u in self.guests:
            self.guests.discard(u)
            self.save()
            return True
        return False

    def sorted_guests(self) -> List[str]:
        return sorted(self.guests)


_whitelist_store_cache: Optional[WhitelistStore] = None


def get_whitelist_store(path: Optional[Path] = None) -> WhitelistStore:
    """Общий экземпляр хранилища (или новый, если путь переопределён — удобно для тестов)."""
    global _whitelist_store_cache
    target = Path(path) if path is not None else WHITELIST_PATH
    if _whitelist_store_cache is None or _whitelist_store_cache.path != target:
        _whitelist_store_cache = WhitelistStore(target)
    return _whitelist_store_cache


def user_access(user: Optional[Dict[str, Any]], whitelist: Optional[WhitelistStore] = None) -> str:
    """'admin' — владелец (@G0jor / @avagiiiiaaan), 'guest' — добавленный гость
    или user_id из ALLOWED_USER_IDS, 'denied' — всем остальным доступ закрыт."""
    u = user or {}
    if is_admin_username(u.get("username")):
        return "admin"
    uid = user_id_int(u)
    if uid is not None and uid in allowed_user_ids():
        return "guest"
    if whitelist is not None and whitelist.contains(u.get("username")):
        return "guest"
    return "denied"


_pending_add: Dict[int, float] = {}  # user_id владельца → время нажатия «Добавить в белый список»


def format_whitelist(store: WhitelistStore) -> str:
    guests = store.sorted_guests()
    lines = [
        "Белый список бота:",
        "Владельцы: " + ", ".join("@" + a for a in ADMIN_USERNAMES),
        "Гости: " + (", ".join("@" + g for g in guests) if guests else "—"),
    ]
    ids = sorted(allowed_user_ids())
    if ids:
        lines.append("ID из ALLOWED_USER_IDS: " + ", ".join(str(i) for i in ids))
    lines.append("Добавить: «" + WHITELIST_BUTTON_TEXT + "» или /whitelist_add @username")
    lines.append("Удалить: /whitelist_remove @username")
    return "\n".join(lines)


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
    admin: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """
    Приглашение для Лии (только для владельцев и гостей из белого списка):
      «Добро пожаловать, госпожа💝 что вы желаете?» (жирный HTML)
      + ряд из двух inline-кнопок:
          «Увидеть подарок» → web_app: {url: WEBAPP_URL}
          «Секрет»          → web_app: {url: WEBAPP_URL?view=secret}
      + для владельцев (admin=True) второй ряд: «Добавить в белый список» (callback_data wl:add).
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

    rows: List[List[Dict[str, Any]]] = [[offer_button, secret_button]]
    if admin:
        rows.append([{"text": WHITELIST_BUTTON_TEXT, "callback_data": "wl:add"}])

    return (
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": OFFER_TEXT_HTML,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": rows},
        },
    )


def send_offer(
    token: str,
    chat_id: Any,
    webapp_url: str,
    *,
    private_chat: bool = True,
    admin: bool = False,
    api: Optional[Callable[..., Any]] = None,
) -> Any:
    """Отправить приглашение с кнопками «Увидеть подарок» и «Секрет» (владельцу — ещё и белый список)."""
    method, payload = build_offer_message(chat_id, webapp_url, private_chat=private_chat, admin=admin)
    return (api or api_call)(token, method, payload)


def send_text(
    token: str,
    chat_id: Any,
    text: str,
    *,
    api: Optional[Callable[..., Any]] = None,
    remove_username: Optional[str] = None,
) -> Any:
    payload: Dict[str, Any] = {"chat_id": chat_id, "text": text}
    if remove_username:
        payload["reply_markup"] = {
            "inline_keyboard": [[{
                "text": WHITELIST_REMOVE_BUTTON_TEMPLATE.format(username=remove_username),
                "callback_data": "wl:del:" + remove_username,
            }]]
        }
    return (api or api_call)(token, "sendMessage", payload)


# ── Обработка апдейтов ──────────────────────────────────────────────
def _command_of(text: str) -> str:
    first = text.strip().split()[0] if text.strip() else ""
    if first.startswith("/"):
        return first.split("@", 1)[0].lower()
    return ""


def _command_arg(text: str) -> str:
    parts = text.strip().split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _pending_valid(pend: Dict[int, float], uid: Optional[int], now_ts: float) -> bool:
    if uid is None or uid not in pend:
        return False
    if now_ts - pend[uid] > PENDING_TTL_SECONDS:
        pend.pop(uid, None)
        return False
    return True


def _add_guest_and_reply(
    token: str,
    chat_id: Any,
    candidate: str,
    store: WhitelistStore,
    *,
    api: Optional[Callable[..., Any]] = None,
) -> str:
    """Добавить гостя в белый список и ответить владельцу с кнопкой удаления."""
    u = normalize_username(candidate)
    if is_admin_username(u):
        send_text(token, chat_id, WHITELIST_ALREADY_ADMIN_TEMPLATE.format(username=u), api=api)
        return "admin"
    if store.contains(u):
        send_text(token, chat_id, WHITELIST_ALREADY_TEMPLATE.format(username=u), api=api, remove_username=u)
        return "exists"
    store.add(u)
    send_text(token, chat_id, WHITELIST_ADDED_TEMPLATE.format(username=u), api=api, remove_username=u)
    return "added"


def handle_update(
    token: str,
    webapp_url: str,
    update: Dict[str, Any],
    *,
    api: Optional[Callable[..., Any]] = None,
    whitelist: Optional[WhitelistStore] = None,
    pending: Optional[Dict[int, float]] = None,
    now: Optional[float] = None,
) -> None:
    """Обработать один update из getUpdates.

    Доступ: владельцы (@G0jor, @avagiiiiaaan) — подарок, секрет и управление белым списком;
    гости (whitelist.json или ALLOWED_USER_IDS) — только подарок и секрет;
    все остальные — без кнопок и ссылок (на /start — нейтральный отказ).
    Группы и каналы игнорируются полностью.
    """
    call = api or api_call
    store = whitelist if whitelist is not None else get_whitelist_store()
    pend = pending if pending is not None else _pending_add
    now_ts = time.time() if now is None else float(now)

    if "callback_query" in update:
        cq = update["callback_query"]
        cq_data = str(cq.get("data") or "")
        user = cq.get("from") or {}
        access = user_access(user, store)
        uid = user_id_int(user)
        try:
            call(token, "answerCallbackQuery", {"callback_query_id": cq.get("id", "")})
        except TelegramError:
            pass
        message = cq.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        is_private = chat.get("type", "private") == "private"
        # Никаких кнопок/ссылок в группы и посторонним.
        if chat_id is None or not is_private or access == "denied":
            return

        if cq_data == "wl:add":
            if access != "admin":
                send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
                return
            if uid is not None:
                pend[uid] = now_ts
            send_text(token, chat_id, WHITELIST_PROMPT_TEXT, api=call)
            return

        if cq_data.startswith("wl:del:"):
            if access != "admin":
                send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
                return
            target = normalize_username(cq_data.split(":", 2)[2])
            if is_admin_username(target):
                send_text(token, chat_id, WHITELIST_ALREADY_ADMIN_TEMPLATE.format(username=target), api=call)
            elif store.remove(target):
                send_text(token, chat_id, WHITELIST_REMOVED_TEMPLATE.format(username=target), api=call)
            else:
                send_text(token, chat_id, WHITELIST_NOT_FOUND_TEMPLATE.format(username=target), api=call)
            return

        if cq_data == "wl:cancel":
            if access != "admin":
                send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
                return
            if uid is not None:
                pend.pop(uid, None)
            send_text(token, chat_id, WHITELIST_CANCELLED_TEXT, api=call)
            return

        # Любая другая кнопка — снова показать меню (владельцу — с кнопкой белого списка).
        send_offer(token, chat_id, webapp_url, private_chat=True, admin=(access == "admin"), api=call)
        return

    message = update.get("message") or update.get("edited_message")
    if not isinstance(message, dict):
        return

    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    is_private = chat.get("type", "private") == "private"
    if not is_private:
        return  # группы/каналы: бот работает только в личке, посторонние ничего не получают

    user = message.get("from") or {}
    access = user_access(user, store)
    uid = user_id_int(user)
    text = (message.get("text") or message.get("caption") or "").strip()
    command = _command_of(text)
    arg = _command_arg(text)

    if command == "/id":
        if access == "denied":
            send_text(token, chat_id, ACCESS_DENIED_TEXT, api=call)
            return
        send_text(
            token,
            chat_id,
            f"chat_id: {chat_id}\n" + (f"user_id: {user.get('id')}\n" if user.get("id") is not None else "")
            + f"\nОтправка с компьютера:\npython bot.py --send {chat_id}",
            api=call,
        )
        return

    # Владелец в состоянии ожидания @Username после кнопки «Добавить в белый список».
    if access == "admin" and _pending_valid(pend, uid, now_ts):
        if command == "/cancel":
            pend.pop(uid, None)
            send_text(token, chat_id, WHITELIST_CANCELLED_TEXT, api=call)
            return
        if not command:
            candidate = normalize_username(text)
            if is_valid_username(candidate):
                pend.pop(uid, None)
                _add_guest_and_reply(token, chat_id, candidate, store, api=call)
            else:
                send_text(token, chat_id, WHITELIST_INVALID_TEXT, api=call)
            return
        # другая slash-команда — сбрасываем ожидание и обрабатываем её как обычно
        pend.pop(uid, None)

    if command in ("/start", "/open", "/gift", "/help"):
        if access == "denied":
            # Посторонним — только нейтральный отказ, без кнопок и ссылок.
            send_text(token, chat_id, ACCESS_DENIED_TEXT, api=call)
            return
        send_offer(token, chat_id, webapp_url, private_chat=True, admin=(access == "admin"), api=call)
        return

    if command in ("/whitelist_add", "/wl_add"):
        if access == "denied":
            return
        if access != "admin":
            send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
            return
        if arg:
            candidate = normalize_username(arg.split()[0])
            if not is_valid_username(candidate):
                send_text(token, chat_id, WHITELIST_INVALID_TEXT, api=call)
                return
            if uid is not None:
                pend.pop(uid, None)
            _add_guest_and_reply(token, chat_id, candidate, store, api=call)
        else:
            if uid is not None:
                pend[uid] = now_ts
            send_text(token, chat_id, WHITELIST_PROMPT_TEXT, api=call)
        return

    if command in ("/whitelist", "/wl"):
        if access == "denied":
            return
        if access != "admin":
            send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
            return
        send_text(token, chat_id, format_whitelist(store), api=call)
        return

    if command in ("/whitelist_remove", "/whitelist_del", "/wl_remove", "/wl_del"):
        if access == "denied":
            return
        if access != "admin":
            send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
            return
        raw_target = arg.split()[0] if arg else ""
        target = normalize_username(raw_target)
        if not is_valid_username(target):
            send_text(token, chat_id, WHITELIST_INVALID_TEXT, api=call)
            return
        if is_admin_username(target):
            send_text(token, chat_id, WHITELIST_ALREADY_ADMIN_TEMPLATE.format(username=target), api=call)
        elif store.remove(target):
            send_text(token, chat_id, WHITELIST_REMOVED_TEMPLATE.format(username=target), api=call)
        else:
            send_text(token, chat_id, WHITELIST_NOT_FOUND_TEMPLATE.format(username=target), api=call)
        return

    if command == "/cancel":
        if access == "denied":
            return
        if access != "admin":
            send_text(token, chat_id, WHITELIST_GUEST_DENIED_TEXT, api=call)
            return
        if uid is not None:
            pend.pop(uid, None)
        send_text(token, chat_id, WHITELIST_CANCELLED_TEXT, api=call)
        return

    if access == "denied":
        # Посторонним в личке — тишина (кроме /start-подобных команд и /id выше).
        return

    if command.startswith("/") and command not in ("/start", "/open", "/gift", "/help"):
        return  # неизвестные команды гостей/владельцев не спамим меню

    # В личке любое сообщение (текст, стикер, фото) от владельца/гостя снова показывает приглашение.
    send_offer(token, chat_id, webapp_url, private_chat=True, admin=(access == "admin"), api=call)


def poll_loop(
    token: str,
    webapp_url: str,
    *,
    api: Optional[Callable[..., Any]] = None,
    max_runtime: float = 0.0,
) -> None:
    """Long polling getUpdates. max_runtime > 0 — остановиться через N секунд (для GitHub Actions)."""
    call = api or api_call
    store = get_whitelist_store()
    pending: Dict[int, float] = {}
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
                handle_update(token, webapp_url, update, api=call, whitelist=store, pending=pending)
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
    """getMe → getWebhookInfo → setMyCommands → setChatMenuButton (только меню команд, без WebApp) → сохранить BOT_USERNAME."""
    call = api or api_call
    target_env = env_path or ENV_PATH
    me = call(token, "getMe")
    username = str(me.get("username") or "")
    hook = call(token, "getWebhookInfo")
    webhook_active = bool(hook.get("url")) if isinstance(hook, dict) else False

    call(token, "setMyCommands", {"commands": BOT_COMMANDS})
    set_commands_menu_button(token, api=call)

    if username:
        set_env_value("BOT_USERNAME", username, path=target_env)

    return {
        "id": me.get("id"),
        "username": username,
        "first_name": me.get("first_name"),
        "webapp_url": webapp_url,
        "menu_button": MENU_BUTTON_COMMANDS["type"],
        "webhook_active": webhook_active,
    }


def menu_button_payload() -> Dict[str, Any]:
    """Payload для setChatMenuButton: {"menu_button": {"type": "commands"}} — без WebApp-кнопки."""
    return {"menu_button": dict(MENU_BUTTON_COMMANDS)}


def set_commands_menu_button(
    token: str,
    *,
    api: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Снять WebApp-кнопку меню у всех: setChatMenuButton без chat_id → {"type": "commands"}.

    Telegram не поддерживает разные Menu Button для разных пользователей в одном чате;
    кнопка по умолчанию (chat_id не указан) действует для всех приватных чатов с ботом.
    """
    call = api or api_call
    payload = menu_button_payload()
    call(token, "setChatMenuButton", payload)
    return payload


def get_menu_button(
    token: str,
    *,
    chat_id: Any = None,
    api: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Текущая Menu Button (getChatMenuButton). Без chat_id — кнопка по умолчанию для всех личек."""
    call = api or api_call
    payload: Dict[str, Any] = {}
    if chat_id is not None:
        payload["chat_id"] = chat_id
    result = call(token, "getChatMenuButton", payload)
    return result if isinstance(result, dict) else {"raw": result}


# ── CLI ─────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bot.py",
        description="Telegram-бот «Для тебя Лия 🌸»: «Добро пожаловать, госпожа💝 что вы желаете?» + кнопка «Увидеть подарок» (Mini App).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Примеры:\n"
            "  python bot.py                     запустить бота (long polling)\n"
            "  python bot.py --setup             проверить токен, настроить команды и меню команд (без WebApp-кнопки)\n"
            "  python bot.py --remove-menu       снять WebApp Menu Button: setChatMenuButton → {\"type\": \"commands\"}\n"
            "  python bot.py --send 123456789    отправить приглашение с кнопкой «Увидеть подарок»\n"
            "  python bot.py --get-me            проверить BOT_TOKEN\n"
            "  python bot.py --status            показать конфигурацию без секретов\n"
        ),
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--get-me", action="store_true", help="проверить токен через getMe")
    group.add_argument("--setup", action="store_true", help="getMe + команды + меню команд (без WebApp-кнопки) + сохранить username")
    group.add_argument("--remove-menu", action="store_true", help="снять WebApp Menu Button у всех (setChatMenuButton type=commands) и проверить getChatMenuButton")
    group.add_argument("--menu-status", action="store_true", help="показать текущую Menu Button через getChatMenuButton")
    group.add_argument("--delete-webhook", action="store_true", help="снять webhook, чтобы заработал long polling")
    group.add_argument("--send", metavar="CHAT_ID", help="отправить приглашение с кнопкой «Увидеть подарок» в чат CHAT_ID")
    group.add_argument("--status", action="store_true", help="показать конфигурацию (без секретов)")
    group.add_argument("--whitelist-list", action="store_true", help="показать белый список гостей и выйти")
    group.add_argument("--whitelist-add", metavar="USERNAME", help="добавить @username в белый список (локально, без Telegram)")
    group.add_argument("--whitelist-remove", metavar="USERNAME", help="удалить @username из белого списка (локально, без Telegram)")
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
        store = get_whitelist_store()
        print(f"BOT_TOKEN: {'задан' if token_set else 'НЕ задан'}")
        print(f"WEBAPP_URL: {os.environ.get('WEBAPP_URL') or 'НЕ задан'}")
        print(f"BOT_USERNAME: {os.environ.get('BOT_USERNAME') or 'не сохранён (появится после --setup)'}")
        print("Владельцы (admins): " + ", ".join("@" + a for a in ADMIN_USERNAMES))
        guests = store.sorted_guests()
        print("Гости (whitelist.json): " + (", ".join("@" + g for g in guests) if guests else "—"))
        print(f"WHITELIST_PATH: {store.path}" + ("" if store.path.exists() else " (файла ещё нет)"))
        ids = sorted(allowed_user_ids())
        print("ALLOWED_USER_IDS: " + (", ".join(str(i) for i in ids) if ids else "—"))
        print("Menu Button: type=commands (WebApp-кнопка не используется; живая проверка: python bot.py --menu-status)")
        return 0

    if args.whitelist_list:
        store = get_whitelist_store()
        print(format_whitelist(store))
        return 0

    if args.whitelist_add is not None or args.whitelist_remove is not None:
        store = get_whitelist_store()
        if args.whitelist_add is not None:
            u = normalize_username(args.whitelist_add)
            if not is_valid_username(u):
                print(WHITELIST_INVALID_TEXT, file=sys.stderr)
                return 2
            if is_admin_username(u):
                print(WHITELIST_ALREADY_ADMIN_TEMPLATE.format(username=u))
                return 0
            added = store.add(u)
            print(WHITELIST_ADDED_TEMPLATE.format(username=u) if added else WHITELIST_ALREADY_TEMPLATE.format(username=u))
            return 0
        u = normalize_username(args.whitelist_remove)
        if is_admin_username(u):
            print(WHITELIST_ALREADY_ADMIN_TEMPLATE.format(username=u))
            return 0
        removed = store.remove(u)
        print(WHITELIST_REMOVED_TEMPLATE.format(username=u) if removed else WHITELIST_NOT_FOUND_TEMPLATE.format(username=u))
        return 0

    if args.dry_run:
        url = (os.environ.get("WEBAPP_URL") or "https://example.github.io/bloom-for-tea/").strip()
        chat_id = args.send or "CHAT_ID"
        method, payload = build_offer_message(chat_id, url)
        print(method, json.dumps(payload, ensure_ascii=False))
        print("admin_offer", json.dumps(build_offer_message(chat_id, url, admin=True)[1], ensure_ascii=False))
        print("setChatMenuButton", json.dumps(menu_button_payload(), ensure_ascii=False))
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
            print("✅ Menu Button: меню команд (type=commands), WebApp-кнопка «Увидеть подарок» не ставится")
            print("✅ Команды: /start — Запустить бота")
            if info.get("webhook_active"):
                print("⚠️ У бота активен webhook (например, Livegram) — он мешает polling. Сними: python bot.py --delete-webhook")
            print(f"👉 Открой бота: https://t.me/{info['username']}")
            print("Дальше: запусти `python bot.py` и нажми /start (или сразу `python bot.py --send <chat_id>`).")
            return 0

        if args.remove_menu:
            payload = set_commands_menu_button(token)
            actual = get_menu_button(token)
            print("✅ setChatMenuButton:", json.dumps(payload, ensure_ascii=False))
            print("ℹ️ getChatMenuButton:", json.dumps(actual, ensure_ascii=False))
            if actual.get("type") in ("commands", "default") and "web_app" not in actual:
                print("✅ Menu Button снята: WebApp-кнопки «Увидеть подарок» больше нет (у всех личек с ботом — меню команд)")
                return 0
            print("⚠️ getChatMenuButton всё ещё возвращает не commands/default — проверь кнопку вручную", file=sys.stderr)
            return 1

        if args.menu_status:
            actual = get_menu_button(token)
            print("getChatMenuButton:", json.dumps(actual, ensure_ascii=False))
            if actual.get("type") in ("commands", "default") and "web_app" not in actual:
                print("✅ WebApp-кнопки меню нет (type=" + str(actual.get("type")) + ")")
                return 0
            print("⚠️ У бота всё ещё установлена WebApp-кнопка меню", file=sys.stderr)
            return 1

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
