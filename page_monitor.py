#!/usr/bin/env python3
"""Price / Page Change Monitor — Day 38.

Watch a page (URL or local file), remember a snapshot, and report only
what actually changed: visible text, prices, and watched keywords.
Standard library only. No API key, nothing to install.

Design choices that keep alerts trustworthy:
- HTML is reduced to *visible text* first (script/style/nav noise and
  whitespace-only edits never trigger an alert).
- Prices are extracted with their currency, so "Rs 2,499 -> Rs 1,999"
  is reported as a price drop, not a generic text change.
- The first check only saves a baseline. It never claims a change.
- State is a small JSON file you can read, diff, or delete to reset.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import html
import json
import re
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path

USER_AGENT = "page-monitor-day38/1.0 (+stdlib demo; check politely, not often)"
SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "title"}
PRICE_RE = re.compile(
    r"(?P<cur>PKR|Rs\.?|USD|\$|€|£)\s?(?P<amt>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"|(?P<amt2>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?)\s?(?P<cur2>PKR|rupees?)",
    re.IGNORECASE,
)
CURRENCY_ALIASES = {"rs": "PKR", "rs.": "PKR", "pkr": "PKR", "rupee": "PKR",
                    "rupees": "PKR", "$": "USD", "usd": "USD", "€": "EUR", "£": "GBP"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
        if tag in {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def extract_visible_text(raw: str) -> str:
    """HTML (or plain text) -> normalised visible lines.

    Whitespace, tag order noise and script/style content are removed, so
    two fetches of the same page compare equal even if the markup moved.
    """
    if "<" in raw and ">" in raw:
        parser = _TextExtractor()
        parser.feed(raw)
        text = "".join(parser.parts)
    else:
        text = raw
    lines = []
    for line in html.unescape(text).splitlines():
        cleaned = re.sub(r"\s+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


@dataclass(frozen=True)
class Price:
    currency: str
    amount: Decimal

    def __str__(self) -> str:
        return f"{self.currency} {self.amount:,.2f}".rstrip("0").rstrip(".")

    def to_json(self) -> dict:
        return {"currency": self.currency, "amount": str(self.amount)}


def extract_prices(text: str) -> list[Price]:
    """All prices in order, de-duplicated. Bare numbers are not prices."""
    seen: list[Price] = []
    for m in PRICE_RE.finditer(text):
        cur_raw = (m.group("cur") or m.group("cur2") or "").lower()
        amt_raw = (m.group("amt") or m.group("amt2") or "").replace(",", "")
        currency = CURRENCY_ALIASES.get(cur_raw)
        if not currency:
            continue
        try:
            amount = Decimal(amt_raw)
        except InvalidOperation:
            continue
        price = Price(currency, amount)
        if price not in seen:
            seen.append(price)
    return seen


@dataclass
class Snapshot:
    source: str
    text: str
    prices: list[Price] = field(default_factory=list)
    checked_at: str = ""

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def to_json(self) -> dict:
        return {"source": self.source, "text": self.text,
                "prices": [p.to_json() for p in self.prices],
                "sha256": self.digest, "checked_at": self.checked_at}

    @classmethod
    def from_json(cls, data: dict) -> "Snapshot":
        return cls(source=data["source"], text=data["text"],
                   prices=[Price(p["currency"], Decimal(p["amount"]))
                           for p in data.get("prices", [])],
                   checked_at=data.get("checked_at", ""))


def make_snapshot(source: str, raw: str, now: str | None = None) -> Snapshot:
    text = extract_visible_text(raw)
    return Snapshot(source=source, text=text, prices=extract_prices(text),
                    checked_at=now or datetime.now(timezone.utc).isoformat(timespec="seconds"))


@dataclass
class ChangeReport:
    status: str  # baseline | unchanged | changed
    added_lines: list[str] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)
    price_changes: list[str] = field(default_factory=list)
    keyword_hits: list[str] = field(default_factory=list)
    keyword_gone: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.status == "changed"

    def to_json(self) -> dict:
        return {"status": self.status, "added_lines": self.added_lines,
                "removed_lines": self.removed_lines,
                "price_changes": self.price_changes,
                "keyword_hits": self.keyword_hits,
                "keyword_gone": self.keyword_gone, "alerts": self.alerts}


def compare(old: Snapshot | None, new: Snapshot,
            keywords: list[str] | None = None,
            price_below: Decimal | None = None) -> ChangeReport:
    keywords = [k.strip() for k in (keywords or []) if k.strip()]
    report = ChangeReport(status="baseline" if old is None else "unchanged")

    new_low = new.text.lower()
    old_low = old.text.lower() if old else ""
    for kw in keywords:
        if kw.lower() in new_low and kw.lower() not in old_low:
            report.keyword_hits.append(kw)
        elif old is not None and kw.lower() in old_low and kw.lower() not in new_low:
            report.keyword_gone.append(kw)

    if price_below is not None:
        for price in new.prices:
            if price.amount < price_below:
                report.alerts.append(f"Price below {price_below:,.0f}: {price}")

    if old is None:
        return report
    if old.digest == new.digest:
        # Keywords/prices cannot differ if text is identical.
        report.keyword_hits, report.keyword_gone = [], []
        return report

    report.status = "changed"
    diff = difflib.unified_diff(old.text.splitlines(), new.text.splitlines(),
                                lineterm="", n=0)
    for line in diff:
        if line.startswith("+") and not line.startswith("+++"):
            report.added_lines.append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            report.removed_lines.append(line[1:])

    old_by_cur: dict[str, list[Decimal]] = {}
    for p in old.prices:
        old_by_cur.setdefault(p.currency, []).append(p.amount)
    for p in new.prices:
        previous = old_by_cur.get(p.currency, [])
        if p.amount not in previous:
            if previous:
                nearest = min(previous, key=lambda a: abs(a - p.amount))
                direction = "dropped" if p.amount < nearest else "rose"
                report.price_changes.append(
                    f"{p.currency} {direction}: {nearest:,.0f} -> {p.amount:,.0f}")
            else:
                report.price_changes.append(f"New price seen: {p}")
    for kw in report.keyword_hits:
        report.alerts.append(f"Keyword appeared: {kw!r}")
    for kw in report.keyword_gone:
        report.alerts.append(f"Keyword disappeared: {kw!r}")
    report.alerts.extend(report.price_changes)
    return report


def fetch_url(url: str, timeout: float = 15.0) -> str:
    if not re.match(r"^https?://", url, re.IGNORECASE):
        raise ValueError(f"Only http/https URLs are fetched, got: {url!r}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def load_state(path: Path) -> Snapshot | None:
    if not path.exists():
        return None
    return Snapshot.from_json(json.loads(path.read_text(encoding="utf-8")))


def save_state(path: Path, snapshot: Snapshot) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot.to_json(), indent=2, ensure_ascii=False),
                    encoding="utf-8")


def append_alert_log(path: Path, source: str, report: ChangeReport,
                     when: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": when, "source": source, **report.to_json()}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


DEMO_BEFORE = """<html><head><title>Shop</title><style>.x{color:red}</style></head>
<body><h1>Wireless Earbuds</h1><p>Price: Rs 2,499</p>
<p>Stock: Out of stock</p><script>track(1)</script></body></html>"""
DEMO_AFTER = """<html><head><title>Shop</title></head><body>
<h1>Wireless Earbuds</h1><p>Price: Rs 1,999</p>
<p>Stock: In stock — order now</p></body></html>"""


def run_demo() -> ChangeReport:
    before = make_snapshot("demo-shop", DEMO_BEFORE, now="demo-t0")
    after = make_snapshot("demo-shop", DEMO_AFTER, now="demo-t1")
    return compare(before, after, keywords=["in stock"],
                   price_below=Decimal("2000"))


def format_report(source: str, report: ChangeReport) -> str:
    if report.status == "baseline":
        return (f"Baseline saved for {source}. No change claimed — "
                "run again later to compare.")
    if report.status == "unchanged" and not report.alerts:
        return f"No change on {source}."
    lines = [f"Change detected on {source}:"]
    lines += [f"  ALERT: {a}" for a in report.alerts]
    lines += [f"  - {line}" for line in report.removed_lines]
    lines += [f"  + {line}" for line in report.added_lines]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Watch a page for price/text changes.")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--url", help="http/https page to fetch")
    src.add_argument("--file", help="local HTML/text file to read")
    src.add_argument("--demo", action="store_true", help="built-in before/after demo")
    ap.add_argument("--state", default="monitor_state.json",
                    help="snapshot file (delete it to reset the baseline)")
    ap.add_argument("--keyword", action="append", default=[],
                    help="alert when this phrase appears/disappears (repeatable)")
    ap.add_argument("--price-below", type=Decimal, default=None,
                    help="alert when any extracted price is below this amount")
    ap.add_argument("--log", default=None, help="append change reports as JSON lines")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)

    if args.demo:
        report = run_demo()
        print(json.dumps(report.to_json(), indent=2) if args.json
              else format_report("demo-shop", report))
        return 2 if report.changed else 0
    if not args.url and not args.file:
        ap.error("give --url, --file, or --demo")

    source = args.url or args.file
    try:
        raw = fetch_url(args.url) if args.url else Path(args.file).read_text(
            encoding="utf-8", errors="replace")
    except (OSError, ValueError) as exc:
        print(f"Could not read {source}: {exc}", file=sys.stderr)
        return 1

    state_path = Path(args.state)
    old = load_state(state_path)
    if old is not None and old.source != source:
        print(f"State file belongs to {old.source!r}, not {source!r}. "
              "Use a different --state file per page.", file=sys.stderr)
        return 1
    new = make_snapshot(source, raw)
    report = compare(old, new, keywords=args.keyword,
                      price_below=args.price_below)
    save_state(state_path, new)
    if args.log and report.changed:
        append_alert_log(Path(args.log), source, report, new.checked_at)
    print(json.dumps(report.to_json(), indent=2) if args.json
          else format_report(source, report))
    return 2 if report.changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
