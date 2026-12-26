import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from advice import choose
from brief import ROOT, Sales, analyze, load_sales, main, render


def sample(orders=(10, 10, 10), *, stock=70, ad=1500, revenue=10000):
    history = [Sales("Чашка", n, revenue, ad, stock) for n in orders]
    return analyze("CUP", history)


class RulesTest(unittest.TestCase):
    def test_thresholds_before_rounding(self):
        self.assertIsNone(sample())  # 7 дней, 15%
        self.assertEqual(sample(stock=69).facts, ["69 шт. · запас ≈ 6,9 дня"])
        self.assertEqual(sample(ad=1501).facts, ["ДРР > 15%"])
        self.assertIn("−30%", sample((10, 10, 7)).facts[0])
        self.assertIsNone(sample((10, 10, 8)))
        self.assertIsNone(sample((9, 9, 0), revenue=0, ad=0))

    def test_zero_sales_and_no_stock(self):
        self.assertIsNone(sample((0, 0, 0), ad=0, revenue=0))
        lamp = sample((0, 0, 0), ad=680, revenue=0)
        self.assertEqual(lamp.facts, ["Реклама 680 ₽ при нулевой выручке"])
        empty = sample((20, 20, 0), stock=0, revenue=0)
        self.assertEqual(empty.priority, 0)
        self.assertEqual(len(empty.facts), 3)
        self.assertIn("delivery", empty.actions)

    def test_highest_priority_drives_action(self):
        alert = sample((15, 15, 0), stock=60, revenue=0)
        self.assertEqual(alert.priority, 2)
        self.assertIn("listing", alert.actions)
        self.assertEqual(len(alert.facts), 3)

    def test_two_days(self):
        self.assertIn("−50%", sample((20, 10), stock=200).facts[0])

    def test_bad_export(self):
        header = "date,sku,name,orders,revenue,ad_spend,stock\n"
        one = "2026-01-01,A,Товар,10,500,40,80\n"
        two = one.replace("01-01", "01-02")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sales.csv"
            for rows in (one + one, one + two.replace("01-02", "01-03"),
                         one + two.replace(",A,", ",B,"), one + two.replace("500", "-1"),
                         one + two.replace("500", ""), one + two.replace("40", "NaN")):
                path.write_text(header + rows, encoding="utf-8")
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    load_sales(path)
            path.write_text(header + two + one, encoding="utf-8-sig")
            self.assertEqual(load_sales(path)[0].isoformat(), "2026-01-02")


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.day, self.rows = load_sales(ROOT / "data/sales.csv")
        self.alerts = sorted(filter(None, (analyze(k, v) for k, v in self.rows.items())),
                             key=lambda a: a.priority)

    def test_example_and_totals(self):
        self.assertEqual([a.sku for a in self.alerts], ["KETTLE-01", "LAMP-07", "TOWEL-03"])
        actions, _ = choose(self.alerts, False)
        text = render(self.day, self.rows, self.alerts, actions)
        for phrase in ("3 из 12", "117", "92 990 ₽", "ДРР 12,2%", "20 шт.", "2 дня",
                       "ДРР 22%", "680 ₽", "−40%", "12 против 20"):
            self.assertIn(phrase, text)
        self.assertEqual(text.count("KETTLE-01"), 1)
        self.assertNotIn("MUG-02", text)
        short = render(self.day, self.rows, self.alerts, actions, limit=2)
        self.assertIn("Ещё 1", short)
        self.assertNotIn("TOWEL-03", short)

    @patch("advice.ask_model")
    def test_ai_selects_actions_without_changing_facts(self, model):
        response = {"KETTLE-01": "volume", "LAMP-07": "delay", "TOWEL-03": "price"}
        model.return_value = json.dumps(response)
        selected, source = choose(self.alerts, True, "Поставка завтра")
        self.assertTrue(source.startswith("AI"))
        self.assertIn("объём", selected["KETTLE-01"])
        self.assertEqual(model.call_args.args[1], "Поставка завтра")
        self.assertNotIn("MUG-02", model.call_args.args[0])

    @patch("advice.ask_model")
    def test_ai_fallback(self, model):
        valid = {"KETTLE-01": "volume", "LAMP-07": "delay", "TOWEL-03": "price"}
        default, _ = choose(self.alerts, False)
        choose([], True)
        model.assert_not_called()
        for reply in ("???", "[]", '{"KETTLE-01":"volume"}', json.dumps(dict(valid, X="price")),
                      json.dumps({**valid, "KETTLE-01": "price"}),
                      '{"KETTLE-01": "supply", ' + json.dumps(valid)[1:],
                      json.dumps({**valid, "TOWEL-03": "Потери 9000 ₽"}),
                      subprocess.TimeoutExpired("codex", 45)):
            with self.subTest(reply=reply):
                model.side_effect = [reply]
                actions, source = choose(self.alerts, True)
                self.assertEqual(actions, default)
                self.assertIn("отклонён", source)

    @patch("telegram_bot.send")
    @patch("builtins.print")
    def test_cli_preserves_report_if_telegram_fails(self, log, send):
        with TemporaryDirectory() as folder, patch("brief.ROOT", Path(folder)):
            args = ["brief.py", str(ROOT / "data/sales.csv")]
            with patch("sys.argv", args):
                main()
                send.assert_not_called()
            send.side_effect = RuntimeError("Сеть недоступна")
            with patch("sys.argv", args + ["--send"]), self.assertRaises(RuntimeError):
                main()
            report = Path(folder) / "reports/2026-10-07.txt"
            send.assert_called_once_with(report.read_text(encoding="utf-8").strip())
