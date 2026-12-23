# Test results

Run on 23 December 2026, macOS, Python 3.12.16: **136 passed, 0 failed:** 129 for the service and 7 for the browser interface. 128 run with `python -m pytest -n 4 --dist loadfile` in about 30 seconds. One uses the real language model: `python -m pytest -m model`. The interface tests run with `npm test` in `frontend`.

The tests use a real PostgreSQL and real files made during the test. Only the AI's answers are replaced, so that wrong answers can be tried on purpose.

| File | Tests | Covers |
|---|---|---|
| test_reading.py | 26 | File types, digital PDF, OCR, tilted and upside-down scans, spreadsheets, encodings, damaged and locked files |
| test_extraction.py | 23 + 1 | Invented, misplaced and missing answers; hidden instructions; long invoices; Claude request format against a fake server; the real local model |
| test_rules.py | 21 | Arithmetic, missing fields, dates, splitting files, comparison |
| test_api.py | 18 | Upload to result, corrections, review queue, duplicates, search, export, roles, sign-in, deletion |
| test_recovery.py | 10 | Killed worker, repeated steps, retries, failed parts run again |
| test_values.py | 30 | Amounts, dates and currencies from different countries |
| frontend/src/app.test.tsx | 7 | Upload with a refused file; reason shown; correction, conflict and approval; read-only role; amounts |

## Problems the tests and evaluation found, now fixed

- Excel files failed in the running service, though the reader worked alone: stored files have no extension, and the library refused them.
- Money left the API as floating-point numbers.
- Splitting a file could happen twice if a worker died at the wrong moment.
- Upside-down scans were not recognized.
- Item rows that the AI left empty passed without a warning.
- A ledger row was reported as a duplicate of the invoice it lists.
- Hidden text in a PDF could change the supplier unnoticed.

Checked by hand only: search, comparison and sign-in in the browser. Not tested: Docker and the live Claude API.
