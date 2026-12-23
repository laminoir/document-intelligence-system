# Document Intelligence

Reads invoices and receipts from PDF, JPG, PNG, TIFF, XLSX, XLS and CSV files, checks every value against the document, and sends doubtful ones to a person with the reason.

- [Submission report](docs/SUBMISSION.md): the problem, the decisions and how each requirement is met
- [Evaluation](docs/EVALUATION.md): measured accuracy, speed and failures
- [Architecture and database](docs/ARCHITECTURE.md)
- [Test results](docs/TEST_RESULTS.md)
- [Prompts and AI use](docs/AI_USE.md)
- [Walkthrough video (6 minutes) and report as PDF](https://drive.google.com/drive/folders/1Jcpn3ZNYZ8CVy1QUbEv0Ap5pOPBJb9dh)

## Run it

Needs Python 3.12, Node 20 or newer, about 4 GB of disk and 8 GB of free memory. Developed and tested on macOS with an Apple M4 chip. PostgreSQL does not have to be installed.

```bash
python3.12 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
python scripts/get_models.py
```

```bash
(cd frontend && npm ci && npm run build)
```

```bash
python scripts/run.py
```

Open http://localhost:8000. The first start writes `.env` with a random password for `admin@example.com`; read it there. API documentation is at http://localhost:8000/docs.

To try it without the 2.5 GB model, use `python scripts/get_models.py --without-llm` and set `DOCINTEL_EXTRACTOR=rules` in `.env`. Fields are then read by label matching alone.

To use Claude, set `DOCINTEL_EXTRACTOR=anthropic` and provide credentials: `ant auth login   # or set ANTHROPIC_API_KEY`, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart. This path is tested against a fake server only, not the live service.

### With Docker

Create `.env` with `DOCINTEL_SECRET_KEY`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` and `POSTGRES_PASSWORD`. Then:

```bash
docker compose build
```

```bash
docker compose run --rm models
```

```bash
docker compose up -d
```

GitHub Actions builds and starts this setup on every push, signs in, processes two CSV files and compares them. That run uses label matching; the local AI model and scans have not been tried inside Docker.

### Sample files

```bash
python -m eval.generate --split dev --count 24
```

They appear in `eval/out/dev`. For a comparison, upload the two `dev-register` files and open **Compare**.

## Test and measure

```bash
python -m pytest -n 4 --dist loadfile
```

```bash
python -m pytest -m model
```

```bash
(cd frontend && npm test)
```

```bash
python -m eval.generate --split test --count 60 && python -m eval.run --split test --errors
```

```bash
python -m eval.scale && python -m eval.scale --scanned --pages 60
```

```bash
python -m eval.search_quality
```

```bash
python -m eval.crosscheck --seed 202
```

The second command checks the real language model, the third the browser interface. The fourth takes about 25 minutes on an M4. The run on the submitted version (held-out 3) uses `--seed 101 --name heldout3` to generate and `--split heldout3 --quick` to measure. To measure your own invoices, see [eval/real](eval/real/README.md).

## API

All routes need the session cookie from `/api/login`. Requests that change something also need the header `X-Requested-With: docintel`.

| Task | Route |
|---|---|
| Upload several files | `POST /api/documents` |
| List, status and progress, history | `GET /api/documents`, `GET /api/documents/{id}` |
| Page text and image, original file | `GET /api/documents/{id}/pages/{n}`, `…/image`, `GET /api/documents/{id}/file` |
| Structured result | `GET /api/invoices/{id}` |
| Correct, approve | `PATCH /api/invoices/{id}`, `POST /api/invoices/{id}/approve` |
| Review queue | `GET /api/review` |
| Run failed parts or everything again | `POST /api/documents/{id}/reprocess` |
| Set page ranges or column mapping | `PUT /api/documents/{id}/page-groups`, `PUT /api/documents/{id}/columns` |
| Search by words, meaning and filters | `GET /api/search` |
| Compare two sources | `POST /api/compare` |
| Export | `GET /api/export.csv` |

```bash
curl -c jar -H 'Content-Type: application/json' -d '{"email":"admin@example.com","password":"…"}' localhost:8000/api/login
```

```bash
curl -b jar -H 'X-Requested-With: docintel' -F files=@invoice.pdf -F files=@ledger.xlsx localhost:8000/api/documents
```

## Layout

```
backend/app    api, pipeline, jobs, worker      the service
               readers, ocr, layout             files to text with positions
               extract, rules, tables, split    text to fields and rows
               checks, compare, search          validation, cross-checking, search
backend/tests  automated tests
frontend/src   React interface and its tests
eval           sample files, accuracy, speed, search quality
scripts        run.py, get_models.py
```
