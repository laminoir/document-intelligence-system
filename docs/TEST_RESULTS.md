# Test results

Run on 23 December 2026, macOS, Python 3.12.16: **141 passed, 0 failed:** 133 for the service and 8 for the browser interface. 132 run with `python -m pytest -n 4 --dist loadfile` in about 30 seconds. One uses the real language model: `python -m pytest -m model`. The interface tests run with `npm test` in `frontend`.

The tests use a real PostgreSQL and real files made during the test. Only the AI's answers are replaced, so that wrong answers can be tried on purpose.

| File | Tests | Covers |
|---|---|---|
| test_reading.py | 26 | File types, digital PDF, OCR, tilted and upside-down scans, spreadsheets, encodings, damaged and locked files |
| test_extraction.py | 23 + 1 | Invented, misplaced and missing answers; hidden instructions; long invoices; Claude request format against a fake server; the real local model |
| test_rules.py | 25 | Arithmetic, missing fields, dates, splitting files, comparison of values and item rows |
| test_api.py | 18 | Upload to result, corrections, review queue, duplicates, search, export, roles, sign-in, deletion |
| test_recovery.py | 10 | Killed worker, repeated steps, retries, failed parts run again |
| test_values.py | 30 | Amounts, dates and currencies from different countries |
| frontend/src/app.test.tsx | 8 | Upload with a refused file; reason shown; correction, conflict and approval; read-only role; amounts; comparison |

## Problems the tests and evaluation found, now fixed

- Excel files failed in the running service, though the reader worked alone: stored files have no extension, and the library refused them.
- Money left the API as floating-point numbers.
- Splitting a file could happen twice if a worker died at the wrong moment.
- Upside-down scans were not recognized.
- Item rows that the AI left empty passed without a warning.
- A ledger row was reported as a duplicate of the invoice it lists.
- Hidden text in a PDF could change the supplier unnoticed.
- The comparison page said "Match" without saying which values one side did not have.
- Two invoices with equal totals but different item rows counted as a match.
- The Docker setup could not download its models, and then could not start because a display library was missing.

**On Linux:** GitHub Actions runs the 132 service tests and the 8 interface tests on every push. It also builds and starts the Docker setup, signs in, processes two CSV files and finds the one planted difference between them. The [test runs](https://github.com/laminoir/document-intelligence-system/actions) are public.

Checked by hand only: search, comparison and sign-in in the browser. Not tested: the AI model and scans inside Docker, and the live Claude API.
