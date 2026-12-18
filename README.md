# DataGate

DataGate is a local Python data-quality gate for e-commerce order and return batches. It rejects an entire invalid upload before that data can affect revenue reporting. The dashboard reads actual SQLite tables, not a scripted simulation.


## Run it on Windows

Install Python 3.10 or later, then open PowerShell in this folder:

```powershell
py -3 -m datagate
```

If the Python launcher is not installed, use `python -m datagate` instead. On macOS/Linux use `python3 -m datagate`. Open **http://127.0.0.1:8765**. No pip packages, API keys or cloud account are needed. Stop with Ctrl+C. The default database, `datagate.sqlite3`, persists across restarts. To replay the whole story from scratch without touching existing data, pass a new filename with `--db`.

## The 60-second demo

| Click | Result | Net published |
|---|---|---:|
| **01 · Publish clean data** | Three events accepted | ₹1,900.00 |
| **02 · Block bad data** | Duplicate event ID on line 3 and invalid amount on line 4; zero new rows | ₹1,900.00 |
| **03 · Publish the fix** | Three corrected events accepted | ₹4,200.00 |
| **03 · Publish the fix** again | Identical upload recorded as a replay; no double-counting | ₹4,200.00 |
| **Try a renamed column** | The column `total` violates the CSV contract; zero new rows | ₹4,200.00 |

The sample data is synthetic. For your own file, use UTF-8 CSV with exactly these headers (any order):

```csv
event_id,day,kind,amount_inr
ORD-42,2026-12-02,order,250.00
RET-42,2026-12-02,return,25.00
```

An ID identifies an individual event, not an order. Returns are independent events in v1, with a positive amount that reporting subtracts. IDs must be unique across published batches. A renamed column, malformed CSV, empty batch, invalid date, invalid event type, duplicate ID or invalid amount blocks the batch. Files up to 1 MB are supported.

## How it works

```text
CSV → validate schema and rows → SQLite transaction → published metrics
                  ↘ bad batch → audit history + issues (no new events)
```

- **Python:** The parser classifies row failures, converts currency to integer paise and returns typed records.
- **SQLite:** A write transaction covers the cross-batch ID lookup, history and event inserts. Identical published files are recognized by SHA-256.
- **Dashboard:** SQL aggregates count, order value, returns and daily net from published rows. The browser reloads from the database after submission.
- **Tests:** `python -m unittest discover -s tests -v` exercises transaction behavior, replays, persistence, validation rules and HTTP responses. GitHub Actions runs the suite on Python 3.10 and 3.12.

Start with the [Python walkthrough](docs/WALKTHROUGH.md). This is a single-user, loopback-only demo; it has no authentication, scheduling or cross-file order-to-return reconciliation. It records issues and file fingerprints, not copies of rejected files. Upload a corrected file to retry. UI history is capped at 20 runs and 100 displayed issues per run.

This portfolio project was initially scaffolded with AI assistance. Use the walkthrough and tests to verify and extend it yourself before presenting it.
