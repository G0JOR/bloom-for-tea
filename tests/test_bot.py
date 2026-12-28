"""Тесты bloom-for-tea (только стандартная библиотека: unittest)."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402

URL = "https://g0jor.github.io/bloom-for-tea/"
SECRET_URL = URL + "?view=secret"
TOKEN = "123456:TEST_TOKEN_NOT_REAL"
GREETING = "Добро пожаловать, госпожа💝 что вы желаете?"
GREETING_HTML = f"<b>{GREETING}</b>"
BUTTON = "Увидеть подарок"
SECRET_BUTTON = "Секрет"
ADMIN_USERNAME = "G0jor"
SECOND_ADMIN = "avagiiiiaaan"
WL_BUTTON = "Добавить в белый список"
WL_PROMPT = "Напишите @Username человека, которого хотите добавить в белый список бота"
DENIED_TEXT = "Этот бот создан не для тебя 🔒"
GBOT_DENIED = "⛔ Добавлять людей в белый список могут только владельцы бота."


def make_message(
    text: str,
    chat_id: int = 777,
    chat_type: str = "private",
    user_id: int = 42,
    username: str | None = ADMIN_USERNAME,
) -> dict:
    user: dict = {"id": user_id, "is_bot": False, "first_name": "Lia"}
    if username is not None:
        user["username"] = username
    return {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "text": text,
            "chat": {"id": chat_id, "type": chat_type},
            "from": user,
        },
    }


def make_callback(data: str, chat_id: int = 777, user_id: int = 42, username: str | None = ADMIN_USERNAME, chat_type: str = "private") -> dict:
    user: dict = {"id": user_id, "is_bot": False, "first_name": "Lia"}
    if username is not None:
        user["username"] = username
    return {
        "update_id": 5,
        "callback_query": {
            "id": "cq_1",
            "data": data,
            "from": user,
            "message": {"message_id": 10, "chat": {"id": chat_id, "type": chat_type}},
        },
    }


class FakeApi:
    def __init__(self, responses: dict | None = None):
        self.calls: list[tuple[str, str, object]] = []
        self.responses = responses or {}
        self.next_id = 100

    def __call__(self, token: str, method: str, payload=None, timeout: float = 35.0):
        self.calls.append((token, method, payload))
        if method in self.responses:
            response = self.responses[method]
            return response(payload) if callable(response) else response
        self.next_id += 1
        if method == "getWebhookInfo":
            return {"url": "", "pending_update_count": 0}
        if method == "getChatMenuButton":
            return {"type": "commands"}
        if method == "sendMessage":
            return {"message_id": self.next_id, "chat": {"id": (payload or {}).get("chat_id")}}
        return True

    def methods(self) -> list[str]:
        return [c[1] for c in self.calls]

    def payloads(self, method: str) -> list[object]:
        return [c[2] for c in self.calls if c[1] == method]


class BotTestCase(unittest.TestCase):
    ENV_KEYS = (
        "BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "WEBAPP_URL", "BOT_USERNAME",
        "ALLOWED_USER_IDS", "GITHUB_TOKEN", "GH_TOKEN", "GITHUB_REPOSITORY",
        "WHITELIST_SYNC_GITHUB", "WHITELIST_BRANCH",
    )

    def setUp(self):
        self._saved_env = {k: os.environ.get(k) for k in self.ENV_KEYS}
        for key in self.ENV_KEYS:
            os.environ.pop(key, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._orig_env_path = bot.ENV_PATH
        bot.ENV_PATH = self.tmp_path / "missing.env"
        self._orig_wl_path = bot.WHITELIST_PATH
        bot.WHITELIST_PATH = self.tmp_path / "whitelist.json"
        bot._whitelist_store_cache = None
        bot._pending_add.clear()
        self.store = bot.WhitelistStore(self.tmp_path / "whitelist.json")
        self.pending: dict = {}

    def tearDown(self):
        bot.ENV_PATH = self._orig_env_path
        bot.WHITELIST_PATH = self._orig_wl_path
        bot._whitelist_store_cache = None
        bot._pending_add.clear()
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def handle(self, api, update):
        bot.handle_update(TOKEN, URL, update, api=api, whitelist=self.store, pending=self.pending)

    # ── сообщение-приглашение ──────────────────────────────────────
    def test_constants_match_requested_copy(self):
        self.assertEqual(bot.OFFER_TEXT_PLAIN, GREETING)
        self.assertEqual(bot.OFFER_TEXT_HTML, GREETING_HTML)
        self.assertEqual(bot.OFFER_BUTTON_TEXT, BUTTON)
        self.assertEqual(bot.SECRET_BUTTON_TEXT, SECRET_BUTTON)
        # Menu Button «Увидеть подарок» (WebApp) полностью убрана: только меню команд.
        self.assertFalse(hasattr(bot, "MENU_BUTTON_TEXT"))
        self.assertEqual(bot.MENU_BUTTON_COMMANDS, {"type": "commands"})
        self.assertEqual(bot.BOT_COMMANDS, [{"command": "start", "description": "Запустить бота"}])

    def test_secret_view_url_preserves_existing_query(self):
        self.assertEqual(bot.secret_view_url(URL), SECRET_URL)
        self.assertEqual(
            bot.secret_view_url("https://example.com/app/?foo=1&x=2#frag"),
            "https://example.com/app/?foo=1&x=2&view=secret#frag",
        )

    def test_build_offer_message_private(self):
        method, payload = bot.build_offer_message(123, URL)
        self.assertEqual(method, "sendMessage")
        self.assertEqual(payload["chat_id"], 123)
        self.assertEqual(payload["text"], GREETING_HTML)
        self.assertIn(GREETING, payload["text"])
        self.assertEqual(payload["parse_mode"], "HTML")
        keyboard = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(keyboard), 1)
        self.assertEqual(len(keyboard[0]), 2)
        self.assertEqual(keyboard[0][0], {"text": BUTTON, "web_app": {"url": URL}})
        self.assertEqual(keyboard[0][1], {"text": SECRET_BUTTON, "web_app": {"url": SECRET_URL}})

    def test_build_offer_message_group_uses_url_button(self):
        _, payload = bot.build_offer_message(-100123, URL, private_chat=False)
        row = payload["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(row, [
            {"text": BUTTON, "url": URL},
            {"text": SECRET_BUTTON, "url": SECRET_URL},
        ])
        self.assertNotIn("web_app", row[0])
        self.assertNotIn("web_app", row[1])

    def test_build_offer_message_requires_https(self):
        with self.assertRaises(bot.ConfigError):
            bot.build_offer_message(1, "http://insecure.example/")
        with self.assertRaises(bot.ConfigError):
            bot.build_offer_message(1, "")

    def test_send_offer_calls_single_message(self):
        api = FakeApi()
        result = bot.send_offer(TOKEN, 555, URL, api=api)
        self.assertEqual(api.methods(), ["sendMessage"])
        payload = api.payloads("sendMessage")[0]
        self.assertEqual(payload["chat_id"], 555)
        self.assertEqual(payload["text"], GREETING_HTML)
        row = payload["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(row[0]["text"], BUTTON)
        self.assertEqual(row[0]["web_app"]["url"], URL)
        self.assertEqual(row[1], {"text": SECRET_BUTTON, "web_app": {"url": SECRET_URL}})
        self.assertEqual(result["message_id"], 101)

    # ── команды и апдейты ──────────────────────────────────────────
    def test_start_command_sends_offer(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/start"), api=api, whitelist=self.store, pending=self.pending)
        self.assertEqual(api.methods(), ["sendMessage"])
        payload = api.payloads("sendMessage")[0]
        self.assertEqual(payload["text"], GREETING_HTML)
        rows = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(rows[0][0]["web_app"]["url"], URL)
        self.assertEqual(rows[0][1]["web_app"]["url"], SECRET_URL)
        # Владелец дополнительно получает кнопку добавления в белый список.
        self.assertEqual(rows[1], [{"text": WL_BUTTON, "callback_data": "wl:add"}])

    def test_start_with_deeplink_and_bot_username(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/start@for_my_girl_ai ref123"), api=api)
        self.assertEqual(api.methods(), ["sendMessage"])

    def test_open_gift_help_aliases_work(self):
        for cmd in ("/open", "/gift", "/help"):
            api = FakeApi()
            bot.handle_update(TOKEN, URL, make_message(cmd), api=api)
            self.assertEqual(api.methods(), ["sendMessage"], cmd)
            self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)

    def test_plain_text_private_sends_offer(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("Что это?"), api=api)
        self.assertEqual(api.methods(), ["sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)

    def test_id_command_replies_chat_id(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/id", chat_id=987654321, user_id=42), api=api)
        self.assertEqual(api.methods(), ["sendMessage"])
        text = api.payloads("sendMessage")[0]["text"]
        self.assertIn("chat_id: 987654321", text)
        self.assertIn("user_id: 42", text)
        self.assertIn("python bot.py --send 987654321", text)

    def test_groups_are_ignored_for_everyone(self):
        # В группах бот не отвечает никому (посторонние не получат кнопки/ссылки даже если /start нажал владелец).
        for username in ("stranger", ADMIN_USERNAME, None):
            api = FakeApi()
            self.handle(api, make_message("привет", chat_id=-1001, chat_type="supergroup", username=username))
            self.assertEqual(api.calls, [], f"plain text in group ignored for {username}")
            self.handle(api, make_message("/start", chat_id=-1001, chat_type="supergroup", username=username))
            self.assertEqual(api.calls, [], f"/start in group ignored for {username}")
            self.handle(api, make_callback("wl:add", chat_id=-1001, username=username, chat_type="supergroup"))
            self.assertEqual(api.methods(), ["answerCallbackQuery"], f"callback in group only answered for {username}")

    def test_callback_query_answered_and_offer_sent_to_admin(self):
        api = FakeApi()
        self.handle(api, make_callback("menu"))
        self.assertEqual(api.methods(), ["answerCallbackQuery", "sendMessage"])
        self.assertEqual(api.payloads("answerCallbackQuery")[0]["callback_query_id"], "cq_1")
        payload = api.payloads("sendMessage")[0]
        self.assertEqual(payload["text"], GREETING_HTML)
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][1][0]["callback_data"], "wl:add")

    def test_sticker_or_photo_private_still_sends_offer(self):
        api = FakeApi()
        update = {
            "update_id": 6,
            "message": {
                "message_id": 1,
                "chat": {"id": 777, "type": "private"},
                "from": {"id": 42, "username": ADMIN_USERNAME},
                "photo": [{"file_id": "x"}],
            },
        }
        self.handle(api, update)
        self.assertEqual(api.methods(), ["sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)

    # ── доступ, владельцы, гости и белый список ─────────────────────
    def test_username_normalization_and_case_insensitive_admins(self):
        self.assertEqual(bot.normalize_username("  @@G0Jor "), "g0jor")
        self.assertEqual(bot.normalize_username("@Avagiiiiaaan"), "avagiiiiaaan")
        self.assertTrue(bot.is_admin_username("G0JOR"))
        self.assertTrue(bot.is_admin_username("@avagiiiiaaan"))
        self.assertFalse(bot.is_admin_username("g0jor_extra"))
        self.assertEqual(bot.user_access({"id": 1, "username": "G0JOR"}), "admin")
        self.assertEqual(bot.user_access({"id": 2, "username": "AVAGIIIIAAAN"}), "admin")
        self.assertEqual(bot.user_access({"id": 3, "username": "stranger"}, self.store), "denied")
        self.assertEqual(bot.user_access({"id": 4}, self.store), "denied")
        self.assertEqual(bot.user_access(None, self.store), "denied")

    def test_build_offer_message_admin_has_whitelist_button(self):
        _, payload = bot.build_offer_message(123, URL, admin=True)
        rows = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], [
            {"text": BUTTON, "web_app": {"url": URL}},
            {"text": SECRET_BUTTON, "web_app": {"url": SECRET_URL}},
        ])
        self.assertEqual(rows[1], [{"text": WL_BUTTON, "callback_data": "wl:add"}])
        # у гостя (admin=False) кнопки белого списка нет
        _, guest_payload = bot.build_offer_message(123, URL)
        self.assertEqual(len(guest_payload["reply_markup"]["inline_keyboard"]), 1)

    def test_admin_button_starts_add_flow_and_adds_guest(self):
        api = FakeApi()
        self.handle(api, make_callback("wl:add"))
        self.assertEqual(api.methods(), ["answerCallbackQuery", "sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[0]["text"], WL_PROMPT)
        self.assertIn(42, self.pending)

        # следующее сообщение владельца — @Username → добавляем
        api2 = FakeApi()
        self.handle(api2, make_message("@Lia_Friend"))
        self.assertEqual(api2.methods(), ["sendMessage"])
        payload = api2.payloads("sendMessage")[0]
        self.assertEqual(payload["text"], "✅ @lia_friend добавлен в белый список.")
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "wl:del:lia_friend")
        self.assertTrue(self.store.contains("LIA_FRIEND"))
        self.assertEqual(self.pending, {})
        saved = json.loads((self.tmp_path / "whitelist.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["guests"], ["lia_friend"])
        self.assertEqual(saved["admins"], ["g0jor", "avagiiiiaaan"])

        # повторное добавление — «уже в белом списке», дубля нет
        api3 = FakeApi()
        self.handle(api3, make_message("/whitelist_add @Lia_Friend"))
        self.assertEqual(api3.payloads("sendMessage")[0]["text"], "ℹ️ @lia_friend уже в белом списке.")
        self.assertEqual(self.store.sorted_guests(), ["lia_friend"])

    def test_admin_command_flow_validation_cancel_and_admin_target(self):
        api = FakeApi()
        self.handle(api, make_message("/whitelist_add"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], WL_PROMPT)
        self.assertIn(42, self.pending)

        # некорректный username — подсказка, ожидание сохраняется
        api = FakeApi()
        self.handle(api, make_message("это не юзернейм"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], bot.WHITELIST_INVALID_TEXT)
        self.assertIn(42, self.pending)

        # /cancel отменяет ожидание
        api = FakeApi()
        self.handle(api, make_message("/cancel"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], bot.WHITELIST_CANCELLED_TEXT)
        self.assertEqual(self.pending, {})

        # после отмены @Username — уже обычное сообщение (меню), никого не добавляем
        api = FakeApi()
        self.handle(api, make_message("@Lia_Friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)
        self.assertFalse(self.store.contains("lia_friend"))

        # владелец в качестве цели — не гость
        api = FakeApi()
        self.handle(api, make_message("/whitelist_add @G0JOR"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "ℹ️ @g0jor — владелец бота, доступ уже есть.")
        self.assertEqual(self.store.sorted_guests(), [])

        # короткий/невалидный username в команде
        api = FakeApi()
        self.handle(api, make_message("/whitelist_add @ab"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], bot.WHITELIST_INVALID_TEXT)

        # другая slash-команда во время ожидания сбрасывает ожидание и обрабатывается обычно
        self.pending[42] = 1e18
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/start"), api=api, whitelist=self.store, pending=self.pending, now=1e18 + 1)
        self.assertEqual(self.pending, {})
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)

    def test_added_guest_gets_buttons_but_no_whitelist_button(self):
        self.store.add("Lia_Friend")
        guest = {"id": 501, "username": "lIA_fRIEND"}  # регистр не важен
        api = FakeApi()
        self.handle(api, make_message("/start", user_id=501, username=guest["username"]))
        self.assertEqual(api.methods(), ["sendMessage"])
        payload = api.payloads("sendMessage")[0]
        self.assertEqual(payload["text"], GREETING_HTML)
        rows = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], [
            {"text": BUTTON, "web_app": {"url": URL}},
            {"text": SECRET_BUTTON, "web_app": {"url": SECRET_URL}},
        ])
        self.assertNotIn("wl:add", json.dumps(payload, ensure_ascii=False))

        # обычный текст гостю — снова меню; callback — тоже меню без кнопки белого списка
        api = FakeApi()
        self.handle(api, make_message("спасибо", user_id=501, username="Lia_Friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GREETING_HTML)
        api = FakeApi()
        self.handle(api, make_callback("menu", user_id=501, username="Lia_Friend"))
        self.assertEqual(api.methods(), ["answerCallbackQuery", "sendMessage"])
        self.assertEqual(len(api.payloads("sendMessage")[0]["reply_markup"]["inline_keyboard"]), 1)

    def test_guest_cannot_add_remove_or_open_whitelist(self):
        self.store.add("lia_friend")
        self.store.add("other_guest")
        guest = dict(user_id=501, username="Lia_Friend")
        for update in (
            make_message("/whitelist_add @third_user", **guest),
            make_message("/whitelist_add", **guest),
            make_message("/wl_add @third_user", **guest),
            make_message("/whitelist", **guest),
            make_message("/whitelist_remove @other_guest", **guest),
            make_message("/cancel", **guest),
            make_callback("wl:add", **guest),
            make_callback("wl:del:other_guest", **guest),
            make_callback("wl:cancel", **guest),
        ):
            api = FakeApi()
            self.handle(api, update)
            msgs = api.payloads("sendMessage")
            self.assertEqual(len(msgs), 1, f"guest must get exactly one refusal for {update}")
            self.assertEqual(msgs[0]["text"], GBOT_DENIED)
            self.assertNotIn("reply_markup", msgs[0])
            self.assertEqual(self.store.sorted_guests(), ["lia_friend", "other_guest"])
            self.assertEqual(self.pending, {})

    def test_stranger_blocked_no_buttons_or_links(self):
        stranger = dict(user_id=900, username="SomeStranger")
        for cmd in ("/start", "/open", "/gift", "/help", "/start@for_my_girl_ai ref"):
            api = FakeApi()
            self.handle(api, make_message(cmd, **stranger))
            self.assertEqual(api.methods(), ["sendMessage"], cmd)
            payload = api.payloads("sendMessage")[0]
            self.assertEqual(payload["text"], DENIED_TEXT)
            self.assertNotIn("reply_markup", payload)
            self.assertNotIn("http", json.dumps(payload))

        # прочие сообщения постороннему — тишина
        api = FakeApi()
        self.handle(api, make_message("привет", **stranger))
        self.assertEqual(api.calls, [])
        # пользователь без username тоже посторонний
        api = FakeApi()
        self.handle(api, make_message("/start", user_id=901, username=None))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], DENIED_TEXT)
        self.assertNotIn("reply_markup", api.payloads("sendMessage")[0])
        # callback от постороннего — только answerCallbackQuery, без сообщений
        api = FakeApi()
        self.handle(api, make_callback("wl:add", **stranger))
        self.assertEqual(api.methods(), ["answerCallbackQuery"])
        api = FakeApi()
        self.handle(api, make_callback("menu", **stranger))
        self.assertEqual(api.methods(), ["answerCallbackQuery"])
        # /whitelist_add от постороннего — игнор, не отказ с подсказкой
        api = FakeApi()
        self.handle(api, make_message("/whitelist_add @someone_else", **stranger))
        self.assertEqual(api.calls, [])
        self.assertEqual(self.pending, {})

    def test_whitelist_persists_to_file_and_survives_restart(self):
        self.assertTrue(self.store.add("New_Guest_1"))
        path = self.tmp_path / "whitelist.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["guests"], ["new_guest_1"])
        self.assertEqual(data["admins"], ["g0jor", "avagiiiiaaan"])
        # никаких временных файлов после атомарной записи
        leftovers = [p.name for p in self.tmp_path.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])
        # «перезапуск»: новый экземпляр читает файл с диска
        restarted = bot.WhitelistStore(path)
        self.assertTrue(restarted.contains("@NEW_GUEST_1"))
        self.assertEqual(bot.user_access({"id": 700, "username": "New_Guest_1"}, restarted), "guest")
        self.assertEqual(bot.user_access({"id": 700, "username": "New_Guest_1"}, bot.WhitelistStore(self.tmp_path / "missing.json")), "denied")
        # битый файл не роняет загрузку
        broken = self.tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        self.assertEqual(bot.WhitelistStore(broken).sorted_guests(), [])

    def test_remove_guest_via_button_and_command(self):
        self.store.add("lia_friend")
        # кнопка «Удалить @lia_friend» в подтверждении
        api = FakeApi()
        self.handle(api, make_callback("wl:del:lia_friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "🗑 @lia_friend удалён из белого списка.")
        self.assertFalse(self.store.contains("lia_friend"))
        self.assertEqual(json.loads((self.tmp_path / "whitelist.json").read_text(encoding="utf-8"))["guests"], [])
        # гость после удаления снова заблокирован
        api = FakeApi()
        self.handle(api, make_message("/start", user_id=501, username="Lia_Friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], DENIED_TEXT)
        # удаление команды: нет в списке / админ
        api = FakeApi()
        self.handle(api, make_message("/whitelist_remove @lia_friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "ℹ️ @lia_friend нет в белом списке.")
        api = FakeApi()
        self.handle(api, make_message("/whitelist_remove @G0jor"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "ℹ️ @g0jor — владелец бота, доступ уже есть.")
        self.assertFalse(self.store.contains("g0jor"))
        # удаление команды: успех
        self.store.add("lia_friend")
        api = FakeApi()
        self.handle(api, make_message("/whitelist_remove @Lia_Friend"))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "🗑 @lia_friend удалён из белого списка.")
        self.assertEqual(self.store.sorted_guests(), [])

    def test_allowed_user_ids_env_grants_guest_access(self):
        os.environ["ALLOWED_USER_IDS"] = "123, 456; 789"
        self.assertEqual(bot.allowed_user_ids(), {123, 456, 789})
        self.assertEqual(bot.user_access({"id": 456}), "guest")
        self.assertEqual(bot.user_access({"id": 457, "username": "nobody"}), "denied")
        api = FakeApi()
        self.handle(api, make_message("/start", user_id=456, username=None))
        rows = api.payloads("sendMessage")[0]["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1]["web_app"]["url"], SECRET_URL)
        # по id из env — только гостевые права, не владельческие
        api = FakeApi()
        self.handle(api, make_callback("wl:add", user_id=456, username=None))
        self.assertEqual(api.payloads("sendMessage")[0]["text"], GBOT_DENIED)
        self.assertEqual(self.pending, {})
        # владелец по username остаётся владельцем
        self.assertEqual(bot.user_access({"id": 42, "username": "G0JOR"}), "admin")

    def test_whitelist_list_command_and_cli(self):
        self.store.add("lia_friend")
        api = FakeApi()
        self.handle(api, make_message("/whitelist"))
        text = api.payloads("sendMessage")[0]["text"]
        self.assertIn("Владельцы: @g0jor, @avagiiiiaaan", text)
        self.assertIn("Гости: @lia_friend", text)

        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--whitelist-add", "@New_Guest_1"])
        self.assertEqual(code, 0)
        self.assertIn("✅ @new_guest_1 добавлен в белый список.", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--whitelist-list"])
        self.assertEqual(code, 0)
        self.assertIn("@new_guest_1", out.getvalue())
        self.assertIn("@lia_friend", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--status"])
        self.assertEqual(code, 0)
        self.assertIn("Владельцы (admins): @g0jor, @avagiiiiaaan", out.getvalue())
        self.assertIn("Гости (whitelist.json): @lia_friend, @new_guest_1", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--whitelist-remove", "@Lia_Friend"])
        self.assertEqual(code, 0)
        self.assertIn("🗑 @lia_friend удалён из белого списка.", out.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            code = bot.main(["--whitelist-add", "@ab"])
        self.assertEqual(code, 2)
        self.assertIn("Некорректный username", err.getvalue())

    def test_remote_sync_uses_github_contents_api_when_enabled(self):
        os.environ["GITHUB_TOKEN"] = "ghs_test_token"
        os.environ["GITHUB_REPOSITORY"] = "G0JOR/bloom-for-tea"
        os.environ["WHITELIST_BRANCH"] = "main"
        calls = []

        def fake_api(method, url, token, payload=None):
            calls.append((method, url, token, payload))
            if method == "GET":
                err = urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=None)
                err.close()
                raise err
            return {"content": {"sha": "newsha"}}

        content = self.store.to_json()
        self.assertTrue(bot.sync_whitelist_to_github(self.tmp_path / "whitelist.json", content, api=fake_api))
        self.assertEqual(calls[0][0], "GET")
        self.assertIn("/contents/whitelist.json?ref=main", calls[0][1])
        self.assertEqual(calls[1][0], "PUT")
        put = calls[1][3]
        self.assertEqual(put["branch"], "main")
        self.assertNotIn("sha", put)  # файла ещё не было → без sha
        import base64
        self.assertEqual(base64.b64decode(put["content"]).decode("utf-8"), content)

        # если файл уже есть — PUT с sha
        calls.clear()
        def fake_api_existing(method, url, token, payload=None):
            calls.append((method, url, token, payload))
            return {"sha": "oldsha"} if method == "GET" else {"content": {"sha": "newsha"}}
        self.assertTrue(bot.sync_whitelist_to_github(self.tmp_path / "whitelist.json", content, api=fake_api_existing))
        self.assertEqual(calls[1][3]["sha"], "oldsha")

        # без токена/репозитория синк не выполняется
        os.environ.pop("GITHUB_TOKEN", None)
        self.assertFalse(bot.sync_whitelist_to_github(self.tmp_path / "whitelist.json", content, api=fake_api_existing))

        # сохранение стора в облачном режиме вызывает синк
        os.environ["GITHUB_TOKEN"] = "ghs_test_token"
        os.environ["WHITELIST_SYNC_GITHUB"] = "1"
        with mock.patch.object(bot, "sync_whitelist_to_github", return_value=True) as synced:
            with redirect_stdout(io.StringIO()):
                self.store.add("cloud_guest")
        self.assertEqual(synced.call_count, 1)
        self.assertEqual(synced.call_args[0][0], self.tmp_path / "whitelist.json")
        self.assertIn("cloud_guest", synced.call_args[0][1])

    def test_poll_loop_passes_shared_whitelist_and_pending(self):
        state = {"n": 0}

        def get_updates(payload=None):
            state["n"] += 1
            if state["n"] == 1:
                return [make_message("/start")]
            return []

        api = FakeApi({"getUpdates": get_updates})
        with mock.patch.object(bot.time, "sleep", return_value=None):
            with redirect_stdout(io.StringIO()):
                bot.poll_loop(TOKEN, URL, api=api, max_runtime=0.05)
        sent = api.payloads("sendMessage")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["text"], GREETING_HTML)
        self.assertEqual(sent[0]["reply_markup"]["inline_keyboard"][1][0]["callback_data"], "wl:add")

    # ── настройка бота ─────────────────────────────────────────────
    def test_setup_bot_configures_menu_and_commands(self):
        api = FakeApi({"getMe": {"id": 999, "username": "for_my_girl_ai", "first_name": "ForMyGirl"}})
        env_file = self.tmp_path / ".env"
        env_file.write_text("# comment\nBOT_TOKEN=\nWEBAPP_URL=\nBOT_USERNAME=\n", encoding="utf-8")

        info = bot.setup_bot(TOKEN, URL, api=api, env_path=env_file)

        self.assertEqual(info["username"], "for_my_girl_ai")
        self.assertEqual(info["webapp_url"], URL)
        self.assertFalse(info["webhook_active"])
        self.assertEqual(info["menu_button"], "commands")
        self.assertEqual(api.methods(), ["getMe", "getWebhookInfo", "setMyCommands", "setChatMenuButton"])

        commands = api.payloads("setMyCommands")[0]["commands"]
        self.assertEqual(commands, [{"command": "start", "description": "Запустить бота"}])

        menu_payload = api.payloads("setChatMenuButton")[0]
        self.assertEqual(menu_payload, {"menu_button": {"type": "commands"}})
        dumped = json.dumps(menu_payload, ensure_ascii=False)
        self.assertNotIn("web_app", dumped)
        self.assertNotIn(BUTTON, dumped)

        saved = env_file.read_text(encoding="utf-8")
        self.assertIn("BOT_USERNAME=for_my_girl_ai", saved)
        self.assertIn("# comment", saved)
        self.assertNotIn(TOKEN, saved)

    def test_setup_reports_active_webhook(self):
        api = FakeApi({
            "getMe": {"id": 999, "username": "for_my_girl_ai"},
            "getWebhookInfo": {"url": "https://livegram.io/_run/bot/secret"},
        })
        info = bot.setup_bot(TOKEN, URL, api=api, env_path=self.tmp_path / ".env")
        self.assertTrue(info["webhook_active"])

    def test_commands_menu_button_only_no_webapp(self):
        api = FakeApi()
        res = bot.set_commands_menu_button(TOKEN, api=api)
        self.assertEqual(api.methods(), ["setChatMenuButton"])
        payload = api.payloads("setChatMenuButton")[0]
        self.assertEqual(payload, {"menu_button": {"type": "commands"}})
        dumped = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("web_app", dumped)
        self.assertNotIn(BUTTON, dumped)
        self.assertNotIn("chat_id", payload)  # без chat_id = кнопка по умолчанию для всех личек (включая посторонних)
        self.assertEqual(res, {"menu_button": {"type": "commands"}})
        self.assertFalse(hasattr(bot, "set_menu_button"), "старый метод установки WebApp-кнопки удалён")

    def test_menu_button_payload_and_get_menu_button(self):
        self.assertEqual(bot.menu_button_payload(), {"menu_button": {"type": "commands"}})
        api = FakeApi()
        res = bot.get_menu_button(TOKEN, api=api)
        self.assertEqual(api.methods(), ["getChatMenuButton"])
        self.assertEqual(api.payloads("getChatMenuButton")[0], {})
        self.assertEqual(res, {"type": "commands"})
        api = FakeApi({"getChatMenuButton": {"type": "web_app", "text": BUTTON, "web_app": {"url": URL}}})
        res = bot.get_menu_button(TOKEN, chat_id=777, api=api)
        self.assertEqual(api.payloads("getChatMenuButton")[0], {"chat_id": 777})
        self.assertEqual(res["type"], "web_app")

    def test_updates_never_set_menu_button_or_commands(self):
        # Ни /start, ни обычные сообщения, ни callback-и не должны трогать Menu Button / команды.
        updates = [
            make_message("/start"),
            make_message("привет"),
            make_message("/start", user_id=501, username="Lia_Friend"),
            make_message("/start", user_id=900, username="SomeStranger"),
            make_callback("menu"),
            make_callback("wl:add"),
        ]
        self.store.add("lia_friend")
        for update in updates:
            api = FakeApi()
            self.handle(api, update)
            allowed = {"sendMessage", "answerCallbackQuery"}
            self.assertTrue(set(api.methods()) <= allowed, f"only replies expected for {update}, got {api.methods()}")
            self.assertNotIn("setChatMenuButton", api.methods(), f"no menu button on {update}")
            self.assertNotIn("setMyCommands", api.methods(), f"no setMyCommands on {update}")

    def test_delete_webhook_when_active(self):
        api = FakeApi({"getWebhookInfo": {"url": "https://livegram.io/_run/bot/secret", "pending_update_count": 0}, "deleteWebhook": True})
        res = bot.delete_webhook(TOKEN, api=api)
        self.assertTrue(res["had_webhook"])
        self.assertEqual(api.methods(), ["getWebhookInfo", "deleteWebhook"])
        self.assertEqual(api.payloads("deleteWebhook")[0], {"drop_pending_updates": False})

    def test_delete_webhook_when_none(self):
        api = FakeApi({"deleteWebhook": True})
        res = bot.delete_webhook(TOKEN, api=api)
        self.assertFalse(res["had_webhook"])
        self.assertEqual(api.methods(), ["getWebhookInfo", "deleteWebhook"])

    # ── .env / конфиг ──────────────────────────────────────────────
    def test_env_loader_and_priority(self):
        env_file = self.tmp_path / ".env"
        env_file.write_text(
            "# comment\nBOT_TOKEN=\"from_file\"\nWEBAPP_URL='https://file.example/'\nEMPTY=\n",
            encoding="utf-8",
        )
        os.environ["BOT_TOKEN"] = "from_env"
        bot.load_env(env_file)
        self.assertEqual(os.environ["BOT_TOKEN"], "from_env")
        self.assertEqual(os.environ["WEBAPP_URL"], "https://file.example/")
        self.assertEqual(os.environ["EMPTY"], "")

    def test_get_token_errors(self):
        with self.assertRaises(bot.ConfigError):
            bot.get_token()
        os.environ["BOT_TOKEN"] = "no_colon_token"
        with self.assertRaises(bot.ConfigError):
            bot.get_token()
        os.environ["BOT_TOKEN"] = "123:abc"
        self.assertEqual(bot.get_token(), "123:abc")

    def test_get_webapp_url_requires_https(self):
        with self.assertRaises(bot.ConfigError):
            bot.get_webapp_url()
        os.environ["WEBAPP_URL"] = "http://example.com/"
        with self.assertRaises(bot.ConfigError):
            bot.get_webapp_url()
        os.environ["WEBAPP_URL"] = URL
        self.assertEqual(bot.get_webapp_url(), URL)

    def test_explain_error_401(self):
        err = bot.TelegramError("getMe", "Unauthorized", 401)
        self.assertIn("BOT_TOKEN неверный", bot.explain_telegram_error(err))

    def test_explain_error_409_mentions_delete_webhook(self):
        err = bot.TelegramError("getUpdates", "Conflict: can't use getUpdates method while webhook is active", 409)
        msg = bot.explain_telegram_error(err)
        self.assertIn("python bot.py --delete-webhook", msg)

    def test_poll_loop_stops_after_max_runtime(self):
        api = FakeApi({"getUpdates": []})
        out = io.StringIO()
        with mock.patch.object(bot.time, "sleep", return_value=None):
            with redirect_stdout(out):
                bot.poll_loop(TOKEN, URL, api=api, max_runtime=0.05)
        self.assertGreaterEqual(len(api.methods()), 1)
        self.assertEqual(set(api.methods()), {"getUpdates"})
        self.assertIn("Лимит времени работы истёк", out.getvalue())

    # ── CLI ────────────────────────────────────────────────────────
    def test_main_status_hides_token(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--status"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("BOT_TOKEN: задан", text)
        self.assertIn(f"WEBAPP_URL: {URL}", text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("TEST_TOKEN_NOT_REAL", text)

    def test_main_dry_run_prints_payloads(self):
        os.environ["WEBAPP_URL"] = URL
        out = io.StringIO()
        with redirect_stdout(out):
            code = bot.main(["--dry-run", "--send", "12345"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn(GREETING, text)
        self.assertIn(BUTTON, text)
        self.assertIn(SECRET_BUTTON, text)
        self.assertIn('"web_app": {"url": "' + URL + '"}', text)
        self.assertIn('"web_app": {"url": "' + SECRET_URL + '"}', text)
        menu_lines = [ln for ln in text.splitlines() if ln.startswith("setChatMenuButton")]
        self.assertEqual(len(menu_lines), 1)
        self.assertEqual(menu_lines[0], 'setChatMenuButton {"menu_button": {"type": "commands"}}')
        self.assertNotIn("web_app", menu_lines[0])
        self.assertNotIn(BUTTON, menu_lines[0])

    def test_main_send_success(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        api = FakeApi()
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--send", "12345"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["sendMessage"])
        payload = api.payloads("sendMessage")[0]
        self.assertEqual(payload["chat_id"], 12345)
        self.assertEqual(payload["text"], GREETING_HTML)
        row = payload["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(row, [
            {"text": BUTTON, "web_app": {"url": URL}},
            {"text": SECRET_BUTTON, "web_app": {"url": SECRET_URL}},
        ])
        self.assertIn("message_id=101", out.getvalue())

    def test_main_setup_success_writes_username(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        env_file = self.tmp_path / ".env"
        env_file.write_text("BOT_TOKEN=\nWEBAPP_URL=\nBOT_USERNAME=\n", encoding="utf-8")
        bot.ENV_PATH = env_file
        api = FakeApi({"getMe": {"id": 999, "username": "for_my_girl_ai", "first_name": "ForMyGirl"}})
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--setup"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["getMe", "getWebhookInfo", "setMyCommands", "setChatMenuButton"])
        self.assertIn("BOT_USERNAME=for_my_girl_ai", env_file.read_text(encoding="utf-8"))
        self.assertIn("https://t.me/for_my_girl_ai", out.getvalue())
        self.assertEqual(api.payloads("setChatMenuButton")[0], {"menu_button": {"type": "commands"}})
        self.assertIn("WebApp-кнопка «Увидеть подарок» не ставится", out.getvalue())

    def test_main_remove_menu_sets_commands_and_verifies_get_chat_menu_button(self):
        os.environ["BOT_TOKEN"] = TOKEN
        api = FakeApi()
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--remove-menu"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["setChatMenuButton", "getChatMenuButton"])
        self.assertEqual(api.payloads("setChatMenuButton")[0], {"menu_button": {"type": "commands"}})
        self.assertEqual(api.payloads("getChatMenuButton")[0], {})
        text = out.getvalue()
        self.assertIn('"type": "commands"', text)
        self.assertIn("WebApp-кнопки «Увидеть подарок» больше нет", text)
        self.assertNotIn("web_app", text)

    def test_main_remove_menu_fails_if_web_app_button_still_active(self):
        os.environ["BOT_TOKEN"] = TOKEN
        api = FakeApi({"getChatMenuButton": {"type": "web_app", "text": BUTTON, "web_app": {"url": URL}}})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out), redirect_stderr(err):
                code = bot.main(["--remove-menu"])
        self.assertEqual(code, 1)
        self.assertIn("всё ещё возвращает не commands/default", err.getvalue())

    def test_main_menu_status_reports_current_button(self):
        os.environ["BOT_TOKEN"] = TOKEN
        api = FakeApi({"getChatMenuButton": {"type": "web_app", "text": BUTTON, "web_app": {"url": URL}}})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out), redirect_stderr(err):
                code = bot.main(["--menu-status"])
        self.assertEqual(code, 1)
        self.assertIn('"type": "web_app"', out.getvalue())
        self.assertIn("WebApp-кнопка меню", err.getvalue())

        api = FakeApi()  # getChatMenuButton → {"type": "commands"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out), redirect_stderr(err):
                code = bot.main(["--menu-status"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["getChatMenuButton"])
        self.assertIn("WebApp-кнопки меню нет", out.getvalue())

    def test_set_menu_flag_is_gone_and_workflow_removes_menu_at_start(self):
        err = io.StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                bot.main(["--set-menu"])
        self.assertEqual(ctx.exception.code, 2)  # argparse: unrecognized arguments
        wf = (ROOT / ".github" / "workflows" / "bot-online.yml").read_text(encoding="utf-8")
        self.assertIn("python bot.py --remove-menu", wf, "cloud workflow must reset menu button to commands at start")
        self.assertNotIn('"type": "web_app"', wf)
        self.assertNotIn("Увидеть подарок", wf)
        src = (ROOT / "bot.py").read_text(encoding="utf-8")
        self.assertNotIn("MENU_BUTTON_TEXT", src)
        self.assertNotIn("set_menu_button", src)

    def test_main_setup_warns_about_active_webhook(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        bot.ENV_PATH = self.tmp_path / ".env"
        api = FakeApi({
            "getMe": {"id": 999, "username": "for_my_girl_ai"},
            "getWebhookInfo": {"url": "https://livegram.io/_run/bot/secret"},
        })
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--setup"])
        self.assertEqual(code, 0)
        self.assertIn("webhook", out.getvalue().lower())
        self.assertIn("--delete-webhook", out.getvalue())

    def test_main_delete_webhook(self):
        os.environ["BOT_TOKEN"] = TOKEN
        api = FakeApi({
            "getWebhookInfo": {"url": "https://livegram.io/_run/bot/secret"},
            "deleteWebhook": True,
        })
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--delete-webhook"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["getWebhookInfo", "deleteWebhook"])
        self.assertIn("Webhook снят", out.getvalue())

    def test_main_missing_token_is_friendly(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = bot.main(["--send", "12345"])
        self.assertEqual(code, 2)
        self.assertIn("BOT_TOKEN не задан", err.getvalue())

    def test_main_send_rejects_http_url(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = "http://example.com/"
        err = io.StringIO()
        with redirect_stderr(err):
            code = bot.main(["--send", "12345"])
        self.assertEqual(code, 2)
        self.assertIn("https://", err.getvalue())

    def test_cli_help_flag(self):
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                bot.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("--setup", out.getvalue())
        self.assertIn("--send", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
