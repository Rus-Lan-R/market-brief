"""Утренняя сводка по последнему полному дню выгрузки."""

import argparse
import csv
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
import re
import sys

from advice import choose
import telegram_bot

ROOT = Path(__file__).resolve().parent
FIELDS = ["date", "sku", "name", "orders", "revenue", "ad_spend", "stock"]
MAX_ITEMS = 5


@dataclass(frozen=True)
class Sales:
    name: str
    orders: int
    revenue: int
    ad_spend: int
    stock: int


@dataclass
class Alert:
    sku: str
    name: str
    facts: list[str]
    actions: dict[str, str]
    priority: int


def load_sales(path):
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        if reader.fieldnames is None or sorted(reader.fieldnames) != sorted(FIELDS):
            raise ValueError("Ожидаются колонки " + ", ".join(FIELDS))
        for row in reader:
            error = f"Строка {reader.line_num}"
            if None in row or not all(row.values()):
                raise ValueError(f"{error} — пропуск или лишнее поле")
            try:
                day = date.fromisoformat(row["date"])
            except ValueError:
                raise ValueError(f"{error} — нужна дата ГГГГ-ММ-ДД") from None
            sku, name = row["sku"], row["name"].strip()
            if not re.fullmatch(r"[A-Z0-9_-]{1,32}", sku) or not name.isprintable() or not 1 <= len(name) <= 60:
                raise ValueError(f"{error} — проверьте SKU и название")
            if day in rows.setdefault(sku, {}):
                raise ValueError(f"{error} — повтор {sku} за {day}")
            numbers = [row[key] for key in FIELDS[3:]]
            if not all(re.fullmatch(r"[0-9]{1,12}", n) for n in numbers):
                raise ValueError(f"{error} — нужны целые неотрицательные числа")
            rows[sku][day] = Sales(name, *map(int, numbers))

    days = sorted({day for history in rows.values() for day in history})
    if len(days) not in (2, 3) or days[-1] - days[0] != timedelta(days=len(days) - 1):
        raise ValueError("Нужны два или три последовательных дня")
    for sku, history in rows.items():
        if len(history) != len(days):
            raise ValueError(f"{sku} — заполните все даты, пропуск нельзя принять за ноль")
    return days[-1], {sku: [history[d] for d in days] for sku, history in rows.items()}


def number(n):
    return f"{n:,.1f}".removesuffix(".0").replace(",", " ").replace(".", ",")


def coverage(days):
    if days < 0.1:
        return "запас меньше 0,1 дня"
    if days >= 6.95:
        return "запас чуть меньше недели"
    n = number(days)
    unit = "день" if n == "1" else ("дня" if n in {"2", "3", "4"} or "," in n else "дней")
    return f"запас ≈ {n} {unit}"


def analyze(sku, history):
    today = history[-1]
    sales = sum(d.orders for d in history)
    previous = sales - today.orders
    prior_days = len(history) - 1
    # Сравниваем до округления. У каждого сигнала свой приоритет и набор действий.
    signals = []
    if today.stock == 0:
        signals.append((0, "Нет в наличии", {
            "delivery": "Уточнить срок пополнения и проверить активные кампании.",
            "warehouse": "Проверить другие склады и доступность для заказа.",
        }))
    elif today.stock * len(history) < 7 * sales:
        days = today.stock * len(history) / sales
        signals.append((1 if days <= 2 else 3, f"{today.stock} шт. · {coverage(days)}", {
            "supply": "Уточнить дату поставки и сверить её с остатком.",
            "volume": "Сверить объём ближайшей поставки с темпом продаж.",
        }))

    if today.ad_spend and not today.revenue:
        signals.append((2, f"Реклама {number(today.ad_spend)} ₽ при нулевой выручке", {
            "listing": "Проверить, можно ли заказать товар с витрины.",
            "delay": "Сверить время обновления заказов и расходов.",
        }))
    elif today.ad_spend * 100 > 15 * today.revenue:
        share = number(today.ad_spend * 100 / today.revenue)
        signals.append((4, "ДРР " + ("> 15%" if share == "15" else f"{share}%"), {
            "campaigns": "Найти кампании с расходами без заказов.",
            "margin": "Сверить расходы с маржой после комиссии и доставки.",
        }))

    if previous >= 10 * prior_days and 100 * today.orders * prior_days <= 70 * previous:
        drop = 100 * (previous - today.orders * prior_days) / previous
        fact = f"Заказы −{number(drop)}% · {today.orders} против {number(previous / prior_days)} в среднем"
        signals.append((5, fact, {
            "traffic": "Сравнить показы и позиции с предыдущими днями.",
            "price": "Сравнить цену и конверсию с предыдущими днями.",
        }))

    if signals:
        signals.sort(key=lambda signal: signal[0])
        priority, _, actions = signals[0]
        return Alert(sku, today.name, [fact for _, fact, _ in signals], actions, priority)


def render(day, rows, alerts, actions, limit=None):
    today = [history[-1] for history in rows.values()]
    revenue = sum(d.revenue for d in today)
    spend = sum(d.ad_spend for d in today)
    ads = f"ДРР {number(100 * spend / revenue)}%" if revenue else f"реклама {number(spend)} ₽"
    header = (f"{day:%d.%m.%Y} · Внимания требуют {len(alerts)} из {len(rows)}\n"
              f"Всего заказов — {sum(d.orders for d in today)} · {number(revenue)} ₽ · {ads}")
    blocks = [header]
    for alert in alerts[:limit]:
        blocks.append(f"{alert.name} · {alert.sku}\n" + " · ".join(alert.facts)
                      + "\n→ " + actions[alert.sku])
    if limit and len(alerts) > limit:
        blocks.append(f"Ещё {len(alerts) - limit} в полном отчёте за {day:%d.%m}.")
    if not alerts:
        blocks.append("Сигналов нет. Вмешательство по этим правилам не требуется.")
    return "\n\n".join(blocks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="?", type=Path, default=ROOT / "data/sales.csv")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--send", action="store_true", help="Отправить в Telegram")
    mode.add_argument("--connect", action="store_true", help="Подключить нового бота")
    parser.add_argument("--ai", action="store_true", help="Выбрать действия через Codex CLI")
    parser.add_argument("--note", default="", help="Заметка смены для AI")
    args = parser.parse_args()
    if args.connect:
        return telegram_bot.connect()
    if len(args.note) > 500:
        parser.error("Заметка смены может содержать до 500 символов")
    if args.note and not args.ai:
        parser.error("Для заметки включите --ai")
    day, rows = load_sales(args.csv)
    alerts = [a for sku, history in rows.items() if (a := analyze(sku, history))]
    alerts.sort(key=lambda a: (a.priority, a.sku))
    print(f"Обработано строк — {sum(map(len, rows.values()))} · Товаров — {len(rows)} · С сигналами — {len(alerts)}", flush=True)
    actions, source = choose(alerts, args.ai, args.note)
    message = render(day, rows, alerts, actions, MAX_ITEMS)
    path = ROOT / "reports" / f"{day}.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(render(day, rows, alerts, actions) + "\n", encoding="utf-8")
    print(f"{source} · {path.relative_to(ROOT)}\n\n{message}", flush=True)
    if args.send:
        print(f"\nTelegram принял сообщение №{telegram_bot.send(message)}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, csv.Error) as exc:
        sys.exit(f"Ошибка — {exc}")
