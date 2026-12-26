import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from page_monitor import (
    append_alert_log, compare, extract_prices, extract_visible_text,
    fetch_url, format_report, load_state, main, make_snapshot, run_demo,
    save_state,
)


class VisibleTextTests(unittest.TestCase):
    def test_strips_script_and_style(self):
        text = extract_visible_text(
            "<style>.a{}</style><p>Hello</p><script>evil()</script>")
        self.assertEqual(text, "Hello")

    def test_whitespace_only_difference_is_no_change(self):
        a = make_snapshot("s", "<p>Price: Rs 100</p>")
        b = make_snapshot("s", "<div>\n  Price:   Rs 100\n</div>")
        self.assertEqual(compare(a, b).status, "unchanged")

    def test_entities_unescaped(self):
        self.assertIn("Fish & Chips",
                      extract_visible_text("<p>Fish &amp; Chips</p>"))

    def test_plain_text_passthrough(self):
        self.assertEqual(extract_visible_text("one\n\n two "), "one\ntwo")


class PriceTests(unittest.TestCase):
    def test_pkr_formats(self):
        prices = extract_prices("Rs 2,499 and PKR 1,999.50 and 500 rupees")
        self.assertEqual([str(p.amount) for p in prices],
                         ["2499", "1999.50", "500"])
        self.assertTrue(all(p.currency == "PKR" for p in prices))

    def test_dollar_and_dedup(self):
        prices = extract_prices("$49 then $49 again, was $79")
        self.assertEqual([p.amount for p in prices],
                         [Decimal("49"), Decimal("79")])

    def test_bare_numbers_are_not_prices(self):
        self.assertEqual(extract_prices("Only 3 left, 2026 model, 50% off"), [])

    def test_phone_number_not_a_price(self):
        self.assertEqual(extract_prices("Call 0300 1234567"), [])


class CompareTests(unittest.TestCase):
    def test_first_check_is_baseline_not_change(self):
        report = compare(None, make_snapshot("s", "Rs 100"))
        self.assertEqual(report.status, "baseline")
        self.assertFalse(report.changed)

    def test_price_drop_reported_as_drop(self):
        old = make_snapshot("s", "Earbuds Rs 2,499")
        new = make_snapshot("s", "Earbuds Rs 1,999")
        report = compare(old, new)
        self.assertIn("PKR dropped: 2,499 -> 1,999", report.price_changes)

    def test_price_rise_reported_as_rise(self):
        old = make_snapshot("s", "Rs 1,999")
        new = make_snapshot("s", "Rs 2,499")
        self.assertIn("PKR rose: 1,999 -> 2,499",
                      compare(old, new).price_changes)

    def test_keyword_appears_and_disappears(self):
        old = make_snapshot("s", "Out of stock")
        new = make_snapshot("s", "In stock now")
        report = compare(old, new, keywords=["in stock", "out of stock"])
        self.assertEqual(report.keyword_hits, ["in stock"])
        self.assertEqual(report.keyword_gone, ["out of stock"])

    def test_keyword_case_insensitive(self):
        old = make_snapshot("s", "nothing")
        new = make_snapshot("s", "SALE starts Friday")
        self.assertEqual(compare(old, new, keywords=["sale"]).keyword_hits,
                         ["sale"])

    def test_price_below_alert(self):
        old = make_snapshot("s", "Rs 2,499")
        new = make_snapshot("s", "Rs 1,999")
        report = compare(old, new, price_below=Decimal("2000"))
        self.assertTrue(any("below 2,000" in a for a in report.alerts))

    def test_no_alert_when_above_threshold(self):
        old = make_snapshot("s", "Rs 2,499")
        new = make_snapshot("s", "Rs 2,199")
        report = compare(old, new, price_below=Decimal("2000"))
        self.assertFalse(any("below" in a for a in report.alerts))

    def test_diff_lines(self):
        old = make_snapshot("s", "Line A\nLine B")
        new = make_snapshot("s", "Line A\nLine C")
        report = compare(old, new)
        self.assertEqual(report.removed_lines, ["Line B"])
        self.assertEqual(report.added_lines, ["Line C"])

    def test_demo(self):
        report = run_demo()
        self.assertTrue(report.changed)
        self.assertIn("PKR dropped: 2,499 -> 1,999", report.price_changes)
        self.assertEqual(report.keyword_hits, ["in stock"])


class StateAndCliTests(unittest.TestCase):
    def test_state_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            snap = make_snapshot("shop", "Rs 1,999 in stock")
            save_state(path, snap)
            loaded = load_state(path)
            self.assertEqual(loaded.digest, snap.digest)
            self.assertEqual(loaded.prices[0].amount, Decimal("1999"))

    def test_missing_state_is_none(self):
        self.assertIsNone(load_state(Path("/nonexistent/state.json")))

    def test_alert_log_appends_json_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "alerts.jsonl"
            report = compare(make_snapshot("s", "Rs 100"),
                             make_snapshot("s", "Rs 90"))
            append_alert_log(log, "s", report, "t1")
            append_alert_log(log, "s", report, "t2")
            entries = [json.loads(x) for x in log.read_text().splitlines()]
            self.assertEqual([e["at"] for e in entries], ["t1", "t2"])

    def test_cli_file_baseline_then_change_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "page.html"
            state = str(Path(tmp) / "state.json")
            page.write_text("<p>Rs 2,499</p>", encoding="utf-8")
            self.assertEqual(main(["--file", str(page), "--state", state]), 0)
            self.assertEqual(main(["--file", str(page), "--state", state]), 0)
            page.write_text("<p>Rs 1,999</p>", encoding="utf-8")
            self.assertEqual(main(["--file", str(page), "--state", state]), 2)

    def test_cli_refuses_state_of_another_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.html", Path(tmp) / "b.html"
            a.write_text("Rs 100", encoding="utf-8")
            b.write_text("Rs 100", encoding="utf-8")
            state = str(Path(tmp) / "state.json")
            self.assertEqual(main(["--file", str(a), "--state", state]), 0)
            self.assertEqual(main(["--file", str(b), "--state", state]), 1)

    def test_fetch_rejects_non_http(self):
        with self.assertRaises(ValueError):
            fetch_url("file:///etc/passwd")

    def test_format_baseline(self):
        report = compare(None, make_snapshot("s", "x"))
        self.assertIn("Baseline saved", format_report("s", report))


if __name__ == "__main__":
    unittest.main()
