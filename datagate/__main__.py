"""Run with: python -m datagate"""
import argparse
import json
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .core import Gate, LIMIT

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = {
    "01-clean.csv": "01 · Publish clean data",
    "02-broken.csv": "02 · Block bad data",
    "03-fixed.csv": "03 · Publish the fix",
    "04-schema-change.csv": "Try a renamed column",
}


def inr(paise):
    sign = "−" if paise < 0 else ""
    whole, remainder = divmod(abs(paise), 100)
    return f"{sign}₹{whole:,}.{remainder:02d}"


def dashboard(gate):
    totals, daily, runs = gate.snapshot()
    net = totals["orders"] - totals["returns"]
    max_net = max((abs(x["net"]) for x in daily), default=1) or 1
    bars = "".join(
        f'<div class="bar"><span>{escape(x["day"])}</span>'
        f'<meter min="0" max="{max_net}" value="{abs(x["net"])}" aria-label="Absolute net amount"></meter>'
        f'<strong>{inr(x["net"])}</strong></div>' for x in reversed(daily)
    ) or '<p class="muted">No published data yet. Start with the clean sample.</p>'
    samples = "".join(f'<button type="button" data-sample="{key}">{label}</button>' for key, label in SAMPLES.items())
    history = []
    for run in runs:
        rid, status = run["id"], escape(run["status"])
        details = "".join(
            f'<tr><td>{i["line"] or "File"}</td><td><code>{escape(i["rule"])}</code></td>'
            f'<td>{escape(i["detail"])}</td></tr>' for i in run["issues"]
        )
        table = (f'<div class="scroll"><table><thead><tr><th>Line</th><th>Rule</th><th>Detail</th></tr></thead>'
                 f'<tbody>{details}</tbody></table></div>' if details else "")
        suffix = '<p class="muted">Showing the first 100 issues.</p>' if run["issue_count"] > 100 else ""
        history.append(
            f'<article class="run" id="run-{rid}"><div><div class="eyebrow">Run {rid:03d} · {escape(run["created"])} UTC</div>'
            f'<h3>{escape(run["name"])}</h3></div><span class="pill {status}">{status}</span>'
            f'<p class="muted wide">{run["rows"]} new rows · {run["issue_count"]} issues · <code>{run["digest"][:12]}</code></p>'
            f'<div class="wide">{table}{suffix}</div></article>'
        )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DataGate | Quality Console</title>
<link rel="stylesheet" href="/style.css"><script src="/app.js" defer></script></head><body>
<header><div class="wrap nav"><span class="brand">▣ DataGate</span><span class="tag">LOCAL WORKSPACE</span></div></header>
<main class="wrap"><section class="intro"><p class="eyebrow">DATA OPERATIONS / ORDER EVENTS</p>
<h1>Trust the numbers.</h1><p>A CSV batch must pass every check before it can change this dashboard.</p></section>
<section class="metrics" aria-label="Published totals">
<div><span>Order value</span><strong>{inr(totals["orders"])}</strong></div>
<div><span>Return value</span><strong>{inr(totals["returns"])}</strong></div>
<div><span>Net published</span><strong>{inr(net)}</strong></div>
<div><span>Published events</span><strong>{totals["events"]}</strong></div></section>
<div class="grid"><section class="panel"><div class="eyebrow">01 / INGEST</div><h2>Run a batch</h2>
<p class="muted">Start with the three synthetic samples in order, or test your own CSV.</p>
<div class="buttons">{samples}</div>
<form id="upload"><label for="csv">Upload a CSV (up to 1 MB)</label><div class="upload">
<input id="csv" name="csv" type="file" accept=".csv,text/csv" required>
<button type="submit">Validate &amp; publish</button></div></form>
<p id="feedback" role="status"></p></section>
<section class="panel"><div class="eyebrow">02 / WAREHOUSE</div><h2>Daily net value</h2>
<p class="muted">Published orders minus returns, grouped by event date.</p>{bars}</section></div>
<section class="panel"><div class="eyebrow">03 / AUDIT</div><h2>Batch history</h2>
<p class="muted">Latest 20 runs. A blocked batch publishes zero rows. An identical replay adds nothing.</p>
{''.join(history) or '<p class="muted">Your runs will appear here.</p>'}</section></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send(self, status, content, media):
        payload = content if isinstance(content, bytes) else content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def json(self, status, data):
        self.send(status, json.dumps(data), "application/json")

    def local(self):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return host in allowed and (origin is None or origin == f"http://{host}")

    def do_GET(self):
        if not self.local():
            return self.json(403, {"error": "Local requests only."})
        path = urlsplit(self.path).path
        if path == "/":
            self.send(200, dashboard(self.server.gate), "text/html; charset=utf-8")
        elif path in {"/style.css", "/app.js"}:
            media = "text/css" if path.endswith(".css") else "text/javascript"
            self.send(200, (ROOT / "datagate" / path[1:]).read_bytes(), media)
        else:
            self.json(404, {"error": "Not found."})

    def do_POST(self):
        if not self.local() or self.headers.get("X-DataGate") != "1":
            return self.json(403, {"error": "Open DataGate directly in your browser."})
        path = urlsplit(self.path).path
        if path.startswith("/sample/") and path[8:] in SAMPLES:
            name = path[8:]
            payload = (ROOT / "samples" / name).read_bytes()
        elif path == "/ingest":
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if not 0 < size <= LIMIT:
                return self.json(413, {"error": "Choose a non-empty CSV up to 1 MB."})
            name = unquote(self.headers.get("X-Filename", "upload.csv"))
            payload = self.rfile.read(size)
            if len(payload) != size:
                return self.json(400, {"error": "Incomplete upload."})
        else:
            return self.json(404, {"error": "Not found."})
        result = self.server.gate.ingest(name, payload)
        self.json(200, {"run_id": result.run_id, "status": result.status})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="datagate.sqlite3", help="SQLite file path")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.gate = Gate(args.db)
        print(f"DataGate: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
