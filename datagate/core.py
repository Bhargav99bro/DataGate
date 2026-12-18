"""Validate immutable CSV batches, then publish atomically to SQLite."""
import csv
import hashlib
import io
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

COLUMNS = ("event_id", "day", "kind", "amount_inr")
LIMIT = 1_000_000
ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
MONEY = re.compile(r"[0-9]{1,8}(?:\.[0-9]{1,2})?\Z")


@dataclass(frozen=True)
class Issue:
    line: int
    rule: str
    detail: str


@dataclass(frozen=True)
class Result:
    run_id: int
    status: str
    rows: int
    issues: list[Issue]


def parse(payload):
    """Return typed rows plus all detected issues. Money uses integer paise."""
    rows, issues, seen = [], [], set()
    if len(payload) > LIMIT:
        return [], [Issue(0, "size", "CSV must be at most 1 MB.")]
    reader = None
    try:
        reader = csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, [])
        if len(header) != len(COLUMNS) or set(header) != set(COLUMNS):
            return [], [Issue(1, "schema", "Expected exactly: " + ", ".join(COLUMNS))]
        for cells in reader:
            line = reader.line_num
            if len(cells) != len(header):
                issues.append(Issue(line, "width", "Row does not match the header."))
                continue
            fields = dict(zip(header, map(str.strip, cells)))
            event, day, kind, money = (fields[k] for k in COLUMNS)
            start = len(issues)
            if not ID.fullmatch(event):
                issues.append(Issue(line, "event_id", "Use 1–40 letters, digits, underscores or hyphens."))
            elif event in seen:
                issues.append(Issue(line, "duplicate", f"{event} already appears in this file."))
            seen.add(event)
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError
            except ValueError:
                issues.append(Issue(line, "date", "Use a valid YYYY-MM-DD date."))
            if kind not in {"order", "return"}:
                issues.append(Issue(line, "kind", "Expected order or return."))
            if not MONEY.fullmatch(money):
                issues.append(Issue(line, "amount", "Use a positive INR amount with up to two decimal places."))
            else:
                rupees, _, fraction = money.partition(".")
                paise = int(rupees) * 100 + int(fraction.ljust(2, "0"))
                if paise == 0:
                    issues.append(Issue(line, "amount", "Amount must be greater than zero."))
            if len(issues) == start:
                rows.append((line, event, day, kind, paise))
    except (UnicodeDecodeError, csv.Error):
        issues.append(Issue(reader.line_num if reader else 0, "csv", "Invalid UTF-8 or malformed CSV."))
    if not rows and not issues:
        issues.append(Issue(1, "empty", "Include at least one data row."))
    return rows, issues


class Gate:
    def __init__(self, database):
        self.database = database
        db = self.connect()
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, digest TEXT NOT NULL,
                    status TEXT NOT NULL, rows INTEGER NOT NULL,
                    created TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')));
                CREATE INDEX IF NOT EXISTS runs_digest ON runs(digest, status);
                CREATE TABLE IF NOT EXISTS issues (
                    run_id INTEGER NOT NULL REFERENCES runs(id),
                    line INTEGER NOT NULL, rule TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL,
                    paise INTEGER NOT NULL, run_id INTEGER NOT NULL REFERENCES runs(id));
            """)
        finally:
            db.close()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def ingest(self, name, payload):
        digest = hashlib.sha256(payload).hexdigest()
        rows, issues = parse(payload)
        db = self.connect()
        try:
            # One writer at a time: another run cannot insert an ID between
            # our uniqueness check and the atomic publish.
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT id FROM runs WHERE digest = ? AND status = 'published'", (digest,)
            ).fetchone()
            if previous:
                status = "replayed"
            else:
                if not issues:
                    for line, event, *_ in rows:
                        if db.execute("SELECT 1 FROM events WHERE event_id = ?", (event,)).fetchone():
                            issues.append(Issue(line, "already_published", f"{event} exists in published data."))
                status = "blocked" if issues else "published"
            count = len(rows) if status == "published" else 0
            run_id = db.execute(
                "INSERT INTO runs(name, digest, status, rows) VALUES (?, ?, ?, ?)",
                (name[:120], digest, status, count),
            ).lastrowid
            db.executemany(
                "INSERT INTO issues VALUES (?, ?, ?, ?)",
                [(run_id, i.line, i.rule, i.detail) for i in issues],
            )
            if count:
                db.executemany(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                    [(event, day, kind, paise, run_id) for _, event, day, kind, paise in rows],
                )
            db.commit()
            return Result(run_id, status, count, issues)
        finally:
            db.close()

    def snapshot(self):
        db = self.connect()
        try:
            db.execute("BEGIN")
            totals = dict(db.execute("""
                SELECT count(*) AS events,
                       coalesce(sum(CASE WHEN kind='order' THEN paise ELSE 0 END), 0) AS orders,
                       coalesce(sum(CASE WHEN kind='return' THEN paise ELSE 0 END), 0) AS returns
                FROM events
            """).fetchone())
            daily = [dict(row) for row in db.execute("""
                SELECT day, sum(CASE WHEN kind='order' THEN paise ELSE -paise END) AS net,
                       count(*) AS events FROM events GROUP BY day ORDER BY day DESC LIMIT 30
            """)]
            runs = [dict(row) for row in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 20")]
            for run in runs:
                run["issues"] = [dict(row) for row in db.execute(
                    "SELECT line, rule, detail FROM issues WHERE run_id = ? ORDER BY line, rowid LIMIT 100",
                    (run["id"],),
                )]
                run["issue_count"] = db.execute(
                    "SELECT count(*) FROM issues WHERE run_id = ?", (run["id"],)
                ).fetchone()[0]
            return totals, daily, runs
        finally:
            db.close()
