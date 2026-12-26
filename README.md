# Price / Page Change Monitor — Day 38

Watch a product page, a job posting, or a competitor's price list, and get
told only when something real changes: a price drops, "out of stock"
becomes "in stock", a watched keyword appears. This is the automation
service small businesses actually ask for — *tell me when it changes, I
don't want to keep refreshing.*

**Standard library only.** No API key, nothing to install.

## How it avoids false alarms

1. **Visible text first** — HTML is reduced to the text a human sees
   (script/style removed, whitespace normalised), so a markup shuffle or
   a tracking-script change never triggers an alert.
2. **Prices with currency** — `Rs 2,499`, `PKR 1,999.50`, `$49` are
   extracted as money (`Decimal`, never float). Bare numbers — "3 left",
   a phone number, "50% off" — are not prices. A drop is reported as
   `PKR dropped: 2,499 -> 1,999`, not a generic text diff.
3. **Baseline honesty** — the first check only saves a snapshot and says
   so. It never claims a change it did not see.
4. **One state file per page** — the JSON snapshot is readable and
   deletable; pointing a state file at a different page is refused
   instead of silently comparing two different shops.

## Run it

```bash
python3 page_monitor.py --demo                       # built-in before/after
python3 page_monitor.py --file sample_page.html      # baseline, then compare
python3 page_monitor.py --url https://example.com/product \
    --keyword "in stock" --price-below 2000 --log alerts.jsonl
python3 -m unittest discover                         # 24 tests
```

Exit codes make it cron-friendly: `0` = baseline or no change,
`2` = change detected, `1` = could not read the page. A daily cron job
that only messages you on exit `2` is the whole product.

## Demo result

The demo shop drops earbuds from Rs 2,499 to Rs 1,999 and flips
"out of stock" to "in stock". The report:

```
Change detected on demo-shop:
  ALERT: Price below 2,000: PKR 1,999
  ALERT: Keyword appeared: 'in stock'
  ALERT: PKR dropped: 2,499 -> 1,999
  - Price: Rs 2,499
  - Stock: Out of stock
  + Price: Rs 1,999
  + Stock: In stock — order now
```

## Honest limitations

- It reads server-rendered HTML. Pages that build their price with
  JavaScript after load will show the monitor an empty shell — that
  needs a real browser, which is a different (heavier) tool.
- Price matching is nearest-amount per currency, so a page with many
  products can pair a new price with the wrong old one. One product per
  watched page works best.
- Check politely: a few times a day, not every minute. Some sites'
  terms disallow automated checking — that is the operator's call to
  make before pointing this at someone else's shop.
- Alerts are printed / logged to a JSON-lines file. Sending them to
  WhatsApp or email is a separate integration step.
