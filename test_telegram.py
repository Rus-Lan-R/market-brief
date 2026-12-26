import io
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import telegram_bot as tg


class TelegramTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = Path(folder.name) / ".env"
        self.settings = {"TELEGRAM_BOT_TOKEN": "123:test", "TELEGRAM_CHAT_ID": "45"}
        self.start(patch.object(tg, "ENV_FILE", self.env))
        self.start(patch.object(tg.os, "getenv", side_effect=self.settings.get))
        self.http = self.start(patch.object(tg, "urlopen"))
        self.start(patch.object(tg.ssl, "create_default_context"))

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_send_plain_text(self):
        self.http.return_value = io.BytesIO(b'{"ok":true,"result":{"message_id":87}}')
        self.assertEqual(tg.send("Чайник < 7 дней"), 87)
        request = self.http.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data), {"chat_id": "45", "text": "Чайник < 7 дней"})
        self.assertGreater(self.http.call_args.kwargs["timeout"], 0)

    def test_no_confirmation_no_retry_or_secrets(self):
        for reply in (OSError("123:test"), io.BytesIO(b'{"ok":false}'), io.BytesIO(b'{"ok":true,"result":{}}')):
            with self.subTest(reply=reply):
                self.http.reset_mock()
                self.http.side_effect = [reply]
                with self.assertRaises(RuntimeError) as error:
                    tg.send("Сводка")
                self.assertNotIn("123:test", str(error.exception))
                self.http.assert_called_once()

    def test_connect_and_send_from_file(self):
        self.settings.clear()
        self.start(patch.object(tg, "getpass", return_value="456:fake"))
        self.start(patch.object(tg.secrets, "token_hex", return_value="abc"))
        self.start(patch("builtins.input", return_value=""))
        self.start(patch("builtins.print"))
        updates = [
            {"message": {"text": "/start abc", "chat": {"type": "group", "id": -1}}},
            {"message": {"text": "/start old", "chat": {"type": "private", "id": 74}}},
            {"message": {"text": "/start abc", "chat": {"type": "private", "id": 96}}},
        ]
        with patch.object(tg, "_api", side_effect=[{"username": "test_bot"}, updates, {"message_id": 3}]) as api:
            tg.connect()
            self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
            with self.assertRaises(RuntimeError):
                tg.connect()
            self.assertEqual(tg.send("Тест"), 3)
            api.assert_called_with("456:fake", "sendMessage", chat_id="96", text="Тест")
