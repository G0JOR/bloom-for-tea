"""Тесты bloom-for-tea (только стандартная библиотека: unittest)."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402

URL = "https://g0jor.github.io/bloom-for-tea/"
TOKEN = "123456:TEST_TOKEN_NOT_REAL"


def make_message(text: str, chat_id: int = 777, chat_type: str = "private", user_id: int = 42) -> dict:
    return {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "text": text,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": user_id, "is_bot": False, "first_name": "Lia"},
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
        if method == "sendMessage":
            return {"message_id": self.next_id, "chat": {"id": (payload or {}).get("chat_id")}}
        return True

    def methods(self) -> list[str]:
        return [c[1] for c in self.calls]

    def payloads(self, method: str) -> list[object]:
        return [c[2] for c in self.calls if c[1] == method]


class BotTestCase(unittest.TestCase):
    ENV_KEYS = ("BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "WEBAPP_URL", "BOT_USERNAME")

    def setUp(self):
        self._saved_env = {k: os.environ.get(k) for k in self.ENV_KEYS}
        for key in self.ENV_KEYS:
            os.environ.pop(key, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._orig_env_path = bot.ENV_PATH
        bot.ENV_PATH = self.tmp_path / "missing.env"

    def tearDown(self):
        bot.ENV_PATH = self._orig_env_path
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    # ── сообщения подарка ──────────────────────────────────────────
    def test_build_gift_messages_private(self):
        messages = bot.build_gift_messages(123, URL)
        self.assertEqual([m[0] for m in messages], ["sendMessage", "sendMessage"])

        first = messages[0][1]
        self.assertEqual(first["chat_id"], 123)
        self.assertEqual(first["text"], "смотри что есть для тебя")

        second = messages[1][1]
        self.assertEqual(second["chat_id"], 123)
        self.assertEqual(second["parse_mode"], "HTML")
        self.assertIn("Для тебя Лия 🌸", second["text"])
        self.assertTrue(second["text"].startswith("<i>") and second["text"].endswith("</i>"))
        keyboard = second["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(keyboard), 1)
        self.assertEqual(len(keyboard[0]), 1)
        self.assertEqual(keyboard[0][0], {"text": "открыть", "web_app": {"url": URL}})

    def test_build_gift_messages_group_uses_url_button(self):
        messages = bot.build_gift_messages(-100123, URL, private_chat=False)
        button = messages[1][1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button, {"text": "открыть", "url": URL})
        self.assertNotIn("web_app", button)

    def test_build_gift_messages_requires_https(self):
        with self.assertRaises(bot.ConfigError):
            bot.build_gift_messages(1, "http://insecure.example/")
        with self.assertRaises(bot.ConfigError):
            bot.build_gift_messages(1, "")

    def test_send_gift_calls_two_messages_in_order(self):
        api = FakeApi()
        results = bot.send_gift(TOKEN, 555, URL, delay=0, api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[0]["text"], "смотри что есть для тебя")
        self.assertEqual(
            api.payloads("sendMessage")[1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"],
            URL,
        )
        self.assertEqual([r["message_id"] for r in results], [101, 102])

    # ── команды и апдейты ──────────────────────────────────────────
    def test_start_command_sends_gift(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/start"), api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"], URL)

    def test_start_with_deeplink_and_bot_username(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/start@my_bloom_bot ref123"), api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])

    def test_open_and_gift_aliases_work(self):
        for cmd in ("/open", "/gift"):
            api = FakeApi()
            bot.handle_update(TOKEN, URL, make_message(cmd), api=api)
            self.assertEqual(api.methods(), ["sendMessage", "sendMessage"], cmd)

    def test_id_command_replies_chat_id(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/id", chat_id=987654321, user_id=42), api=api)
        self.assertEqual(api.methods(), ["sendMessage"])
        text = api.payloads("sendMessage")[0]["text"]
        self.assertIn("chat_id: 987654321", text)
        self.assertIn("user_id: 42", text)
        self.assertIn("python bot.py --send 987654321", text)

    def test_help_command(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("/help"), api=api)
        self.assertEqual(api.methods(), ["sendMessage"])
        self.assertIn("Для тебя Лия", api.payloads("sendMessage")[0]["text"])

    def test_plain_text_private_triggers_gift(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("Что это?"), api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])

    def test_group_plain_text_ignored_but_start_works(self):
        api = FakeApi()
        bot.handle_update(TOKEN, URL, make_message("привет", chat_id=-1001, chat_type="supergroup"), api=api)
        self.assertEqual(api.calls, [])

        bot.handle_update(TOKEN, URL, make_message("/start", chat_id=-1001, chat_type="supergroup"), api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])
        button = api.payloads("sendMessage")[1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button, {"text": "открыть", "url": URL})

    def test_callback_query_answered_and_gift_sent(self):
        api = FakeApi()
        update = {
            "update_id": 5,
            "callback_query": {
                "id": "cq_1",
                "from": {"id": 42},
                "message": {"message_id": 10, "chat": {"id": 777, "type": "private"}},
            },
        }
        bot.handle_update(TOKEN, URL, update, api=api)
        self.assertEqual(api.methods(), ["answerCallbackQuery", "sendMessage", "sendMessage"])
        self.assertEqual(api.payloads("answerCallbackQuery")[0]["callback_query_id"], "cq_1")

    def test_sticker_or_photo_without_text_private_still_gifts(self):
        api = FakeApi()
        update = {
            "update_id": 6,
            "message": {"message_id": 1, "chat": {"id": 777, "type": "private"}, "photo": [{"file_id": "x"}]},
        }
        bot.handle_update(TOKEN, URL, update, api=api)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])

    # ── настройка бота ─────────────────────────────────────────────
    def test_setup_bot_configures_menu_and_commands(self):
        api = FakeApi({"getMe": {"id": 999, "username": "bloom_test_bot", "first_name": "Bloom"}})
        env_file = self.tmp_path / ".env"
        env_file.write_text("# comment\nBOT_TOKEN=\nWEBAPP_URL=\nBOT_USERNAME=\n", encoding="utf-8")

        info = bot.setup_bot(TOKEN, URL, api=api, env_path=env_file)

        self.assertEqual(info["username"], "bloom_test_bot")
        self.assertEqual(info["webapp_url"], URL)
        self.assertFalse(info["webhook_active"])
        self.assertEqual(api.methods(), ["getMe", "getWebhookInfo", "setMyCommands", "setChatMenuButton"])

        commands = api.payloads("setMyCommands")[0]["commands"]
        self.assertEqual([c["command"] for c in commands], ["start", "help", "id"])

        menu = api.payloads("setChatMenuButton")[0]["menu_button"]
        self.assertEqual(menu["type"], "web_app")
        self.assertEqual(menu["text"], "Для тебя Лия 🌸")
        self.assertEqual(menu["web_app"]["url"], URL)

        saved = env_file.read_text(encoding="utf-8")
        self.assertIn("BOT_USERNAME=bloom_test_bot", saved)
        self.assertIn("# comment", saved)
        self.assertNotIn(TOKEN, saved)

    def test_set_menu_button_only(self):
        api = FakeApi()
        bot.set_menu_button(TOKEN, URL, api=api)
        self.assertEqual(api.methods(), ["setChatMenuButton"])
        self.assertEqual(api.payloads("setChatMenuButton")[0]["menu_button"]["web_app"]["url"], URL)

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

    def test_setup_reports_active_webhook(self):
        api = FakeApi({
            "getMe": {"id": 999, "username": "bloom_test_bot"},
            "getWebhookInfo": {"url": "https://livegram.io/_run/bot/secret"},
        })
        info = bot.setup_bot(TOKEN, URL, api=api, env_path=self.tmp_path / ".env")
        self.assertTrue(info["webhook_active"])

    def test_explain_error_409_mentions_delete_webhook(self):
        err = bot.TelegramError("getUpdates", "Conflict: can't use getUpdates method while webhook is active", 409)
        msg = bot.explain_telegram_error(err)
        self.assertIn("python bot.py --delete-webhook", msg)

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
        self.assertIn('"text": "смотри что есть для тебя"', text)
        self.assertIn("Для тебя Лия 🌸", text)
        self.assertIn('"web_app": {"url": "' + URL + '"}', text)
        self.assertIn("setChatMenuButton", text)

    def test_main_send_success(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        api = FakeApi()
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with mock.patch.object(bot.time, "sleep", return_value=None):
                with redirect_stdout(out):
                    code = bot.main(["--send", "12345"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["sendMessage", "sendMessage"])
        self.assertEqual(api.payloads("sendMessage")[0]["chat_id"], 12345)
        self.assertIn("message_id=[101, 102]", out.getvalue())

    def test_main_setup_success_writes_username(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        env_file = self.tmp_path / ".env"
        env_file.write_text("BOT_TOKEN=\nWEBAPP_URL=\nBOT_USERNAME=\n", encoding="utf-8")
        bot.ENV_PATH = env_file
        api = FakeApi({"getMe": {"id": 999, "username": "bloom_test_bot", "first_name": "Bloom"}})
        out = io.StringIO()
        with mock.patch.object(bot, "api_call", side_effect=api):
            with redirect_stdout(out):
                code = bot.main(["--setup"])
        self.assertEqual(code, 0)
        self.assertEqual(api.methods(), ["getMe", "getWebhookInfo", "setMyCommands", "setChatMenuButton"])
        self.assertIn("BOT_USERNAME=bloom_test_bot", env_file.read_text(encoding="utf-8"))
        self.assertIn("https://t.me/bloom_test_bot", out.getvalue())

    def test_main_setup_warns_about_active_webhook(self):
        os.environ["BOT_TOKEN"] = TOKEN
        os.environ["WEBAPP_URL"] = URL
        bot.ENV_PATH = self.tmp_path / ".env"
        api = FakeApi({
            "getMe": {"id": 999, "username": "bloom_test_bot"},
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
