# Read the Python in this order

## 1. CSV in, Python values out

Open [core.py](../datagate/core.py) and read `parse`. The CSV reader supplies a list of strings. `dict(zip(header, cells))` pairs each value with its column name, so column order doesn't matter. Each validation failure adds an `Issue` with a line, a rule and a description. Good rows are typed before they can be written. For example, ₹12.30 becomes the integer `1230` paise; no floating-point money is needed.

## 2. Decide whether to publish

Read `Gate.ingest`. A SHA-256 fingerprint detects exactly the same file even if someone renames it. If there are no parsing issues, each ID is checked against published events. SQLite's `BEGIN IMMEDIATE` means another writer cannot sneak in between the ID check and insert. Invalid runs still get an audit row but insert no events. Valid runs commit both their audit and events together.

## 3. Show the outcome

Read `Gate.snapshot` and then [__main__.py](../datagate/__main__.py). The server takes a consistent read of the database. SQL sums orders and returns separately. The page displays their difference. The small JavaScript file submits a sample or upload and reloads the page with the submitted run highlighted.

## Verify and make it yours

1. Run the clean → broken → fixed flow. Explain why the visible net doesn't change in step two.
2. Change an amount in a *copy* of a sample and use new event IDs. Calculate the expected change before uploading it.
3. Add a test for a rule you'd like (e.g. reject dates after a configurable reporting cutoff). Make that test fail, implement the rule, then run the suite again. Add your own design note to the README.

Useful interview questions: Why block the *whole* batch? What does a file hash catch that a unique database key doesn't? What would need to change for a shared, authenticated deployment? Discuss only what is implemented and what you personally verified or added.
