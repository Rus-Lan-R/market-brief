"""Выбираем действие из короткого списка. Цифры и формулировки остаются в Python."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

PROMPT = Path(__file__).with_name("prompt.txt")


def ask_model(items, note):
    data = {"заметка смены": note, "товары": items}
    prompt = PROMPT.read_text(encoding="utf-8") + json.dumps(data, ensure_ascii=False)
    # Не передаём Telegram-переменные и не запускаем CLI в папке с .env.
    env = {k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")}
    with TemporaryDirectory() as tmp:
        result = subprocess.run(
            ["codex", "exec", "--ephemeral", "--ignore-user-config",
             "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-"],
            cwd=tmp, env=env, input=prompt, capture_output=True, encoding="utf-8",
            check=True, timeout=45,
        )
    return result.stdout


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повтор SKU")
    return result


def choose(alerts, use_ai, note=""):
    defaults = {a.sku: next(iter(a.actions.values())) for a in alerts}
    if not use_ai or not alerts:
        return defaults, "Правила"
    items = {a.sku: {"товар": a.name, "сигналы": a.facts, "варианты": a.actions} for a in alerts}
    try:
        selected = json.loads(ask_model(items, note), object_pairs_hook=unique_object)
        if not isinstance(selected, dict) or selected.keys() != items.keys():
            raise ValueError("Неполный ответ")
        actions = {a.sku: a.actions[selected[a.sku]] for a in alerts}
        return actions, "AI · выбор проверен"
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as error:
        return defaults, f"Правила · ответ AI недоступен или отклонён ({type(error).__name__})"
