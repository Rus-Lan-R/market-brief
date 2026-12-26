"""Подключение личного чата и доставка одной сводки через Telegram Bot API."""

import json
import os
import re
import secrets
import ssl
from getpass import getpass
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

ENV_FILE = Path(__file__).with_name(".env")


def _api(token: str, method: str, **params):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise RuntimeError("Проверьте формат токена Telegram.")
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        context = ssl.create_default_context()
        if not context.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").is_file():
            context.load_verify_locations(cafile="/etc/ssl/cert.pem")
        with urlopen(request, timeout=10, context=context) as response:
            data = json.load(response)
    except (OSError, HTTPException, ValueError):
        # URL в исключении urllib может содержать токен.
        raise RuntimeError(f"Нет подтверждения Telegram ({method}). Проверьте сеть и доступ бота.") from None
    if not isinstance(data, dict) or data.get("ok") is not True or "result" not in data:
        raise RuntimeError(f"Telegram не подтвердил запрос {method}.")
    return data["result"]


def send(text: str) -> int:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        try:
            lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lines = []
        except (OSError, UnicodeError):
            raise RuntimeError("Не удалось прочитать .env.") from None
        values = dict(line.split("=", 1) for line in lines if "=" in line)
        token = token or values.get("TELEGRAM_BOT_TOKEN")
        chat_id = chat_id or values.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Задайте TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID или подключите бота.")
    result = _api(token, "sendMessage", chat_id=chat_id, text=text)
    message_id = result.get("message_id") if isinstance(result, dict) else None
    if type(message_id) is not int or message_id <= 0:
        raise RuntimeError("Telegram не вернул номер сообщения. Проверьте чат.")
    return message_id


def connect() -> None:
    if ENV_FILE.exists():
        raise RuntimeError("Файл .env уже есть. Настройки сохранены без изменений.")
    token = getpass("Токен нового бота из @BotFather (ввод скрыт): ").strip()
    bot = _api(token, "getMe")
    if not isinstance(bot, dict) or not bot.get("username"):
        raise RuntimeError("Не удалось определить имя бота.")
    command = "/start " + secrets.token_hex(6)
    print(f"Откройте https://t.me/{bot['username']} и отправьте в личный чат команду\n{command}")
    input("После отправки нажмите Enter. ")
    updates = _api(token, "getUpdates")
    if not isinstance(updates, list):
        raise RuntimeError("Не удалось получить сообщения Telegram.")
    matches = set()
    for update in updates:
        message = update.get("message") if isinstance(update, dict) else None
        chat = message.get("chat") if isinstance(message, dict) else None
        if not isinstance(chat, dict):
            continue
        if chat.get("type") == "private" and message.get("text") == command:
            if type(chat.get("id")) is int and chat["id"] > 0:
                matches.add(chat["id"])
    if len(matches) != 1:
        raise RuntimeError("Не удалось привязать один личный чат. Повторите подключение.")
    try:
        fd = os.open(ENV_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(f"TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_CHAT_ID={matches.pop()}\n")
    except OSError:
        raise RuntimeError("Не удалось создать новый .env. Проверьте папку и права доступа.") from None
    print("Личный чат подключён. Настройки сохранены в .env.")
