# Architecture and database

![Architecture](architecture.svg)

## How a document moves through the system

```mermaid
flowchart LR
  U[Browser<br/>React] -->|upload, correct, search| A[API<br/>FastAPI]
  A -->|file| F[(File store)]
  A -->|document + job| D[(PostgreSQL<br/>data, job queue,<br/>search, vectors)]
  D -->|jobs| R[Reading workers ×N<br/>PDF text, OCR, sheets]
  R -->|pages, 10 per job,<br/>saved one by one| D
  D -->|one job per invoice| X[Extraction worker<br/>local model or API]
  X -->|values + evidence + issues| D
  F --> R
```

```mermaid
flowchart TB
  P[prepare<br/>open file, count pages] --> G[pages<br/>text layer, OCR or cells]
  G --> S[assemble<br/>split file into invoices]
  S -->|spreadsheet with one<br/>invoice per row| C
  S -->|everything else| T{Does the item table<br/>add up when code<br/>reads it?}
  T -->|yes| H[AI reads header fields]
  T -->|no| I[AI reads header fields<br/>and rows]
  H --> C[Checks on every value]
  I --> C
  C -->|nothing open| OK[Checks passed]
  C -->|any open question| Q[Review queue]
  Q -->|person corrects:<br/>rules run again| C
  Q -->|person approves| AP[Approved]
```

## The checks

Asking a model how sure it is gives another model output, not evidence. Values are tested by something that can disagree with them:

| Check | What it catches | What it cannot catch |
|---|---|---|
| The value must be printed in the document | Invented values | A real number placed in the wrong field |
| The label beside the value is read by separate code | Wrong field: subtotal as total, due date as invoice date | Labels that code does not know |
| A second OCR engine reads the same spot on scans | Misread digits | Both engines making the same mistake |
| Rows, subtotal, tax and total must agree | Misread or misplaced amounts; genuine invoice errors | Errors in names, dates and numbers |
| A date or currency with two meanings is not guessed | 03/04/2026; a bare "$" | – |

Not every value gets every check. On scans, the currency and the numbers in item rows get no second reading; rows are protected only by the arithmetic. The interface says "Checks passed", not "verified", for this reason.

An issue is labelled **May be misread**, **Invoice looks wrong** or **May be a duplicate**. The first asks the reviewer to look at the scan, the second to contact the supplier, the third to open the earlier invoice.

## Decisions

| Choice | Instead of | Reason | What it costs |
|---|---|---|---|
| Jobs in PostgreSQL | Redis with BullMQ | A result and the job that follows it are saved in one transaction, so a crash cannot leave one without the other. One service less to run. | Less throughput than Redis. Jobs here take tenths of a second to seconds, so the queue is not the limit. |
| Python for the API too | NestJS | OCR, spreadsheet and model libraries are in Python. One language means one set of validation rules. | – |
| pgvector in PostgreSQL | A separate vector database | Filters and meaning are searched in one query, and deleting an invoice deletes its vector. | Would need another look at tens of millions of invoices. |
| Local 4B model by default | A hosted API | Runs without a key, a fee, or sending invoices to a third party. | Slower and weaker than a large model. The Claude adapter is one setting. |
| Code reads tables that add up | AI for everything | More accurate and faster in tuning; see the evaluation report. | Two paths to maintain |
| Page jobs of 10, saved page by page | One job per file | A 1,000-page file is shared between workers, and a crash loses at most one page per worker. | More rows |
| React with Vite | Next.js | The app sits behind a login, so server rendering brings nothing, and the API can serve the built files. | – |

Left out on purpose: Kubernetes (nothing here needs it yet), a custom-trained model (no labeled company data), and a chatbot (nobody in the brief asks questions; they process invoices).

## Database

```mermaid
erDiagram
  users ||--o{ documents : uploads
  users ||--o{ corrections : makes
  documents ||--o{ pages : has
  documents ||--o{ invoices : contains
  documents ||--o{ events : "history of"
  documents ||--o{ jobs : "work for"
  documents ||--o{ ai_cache : "answers for"
  invoices ||--o{ issues : has
  invoices ||--o{ corrections : "changed by"
  users { uuid id PK
    string email UK
    string password_hash
    string role "viewer, reviewer, admin" }
  documents { uuid id PK
    string filename
    string stored_name "random"
    string sha256 UK "same file is not stored twice"
    string kind
    string status "queued, reading, extracting, done, partial, failed"
    int page_count
    string error_code
    json options "column mapping, page ranges" }
  pages { uuid id PK
    uuid document_id FK
    int number "unique per document"
    string method "text, ocr, sheet"
    text text
    json lines "text with positions or cells"
    float confidence
    string status }
  invoices { uuid id PK
    uuid document_id FK
    int segment "unique per document"
    int page_from
    int page_to
    json fields "value, source, checks, problems"
    json line_items
    string status "pending, passed, needs_review, approved, failed"
    int version "blocks overwriting another reviewer"
    string invoice_key "for duplicates and matching"
    date invoice_date
    numeric subtotal
    numeric tax
    numeric total
    tsvector tsv "keyword search"
    vector embedding "384, semantic search" }
  issues { uuid id PK
    uuid invoice_id FK
    string code
    string category "reading, invoice, duplicate"
    string severity "review, note"
    string field
    string message }
  corrections { uuid id PK
    uuid invoice_id FK
    string field
    string old_value
    string new_value
    uuid user_id FK }
  events { bigint id PK
    uuid document_id FK
    string stage
    string message
    int ms }
  jobs { bigint id PK
    uuid document_id FK
    string kind "prepare, pages, assemble, extract"
    string status
    int attempts
    datetime lease_until }
  ai_cache { string key PK
    uuid document_id FK
    json answer }
```

Money is `numeric(18,2)` in the database and text in JSON, never a floating-point number.

## Crashes and errors

- A worker holds a job for a limited time and keeps renewing it. If it dies, the time runs out and another worker takes over, skipping pages already saved.
- Every step can run twice with the same result. A test repeats each step on purpose.
- Temporary errors are tried three times. A damaged or locked file fails at once, with a message the user can act on.
- One bad page or invoice makes the document "Partly done"; the rest is usable, and "Retry failed parts" runs only what failed.

## Security

| Threat | Measure |
|---|---|
| Unauthorized access | Sign-in on every data route (a test walks through all of them), three roles, bcrypt passwords, limited sign-in attempts |
| Stolen session, forged requests | httpOnly SameSite=Strict cookie, required custom header, content security policy |
| Harmful uploads | Type decided by content, not name; limits on size, pages, pixels and unpacked size; random stored names |
| Instructions hidden in a document | The model has no tools and can only fill a fixed form; its answers must pass the same checks |
| Known holes in libraries | npm audit reports none. pip-audit reports one, in Pillow (CVE-2026-137940, no fixed version on 23 December 2026). It is in ImageMath, which this code never calls. |
| Formulas in exported CSV | Cells starting with `=`, `+`, `-`, `@` are neutralized |
| Data leaving the company | Default model, OCR and search run locally. With the Claude option, invoice text goes to Anthropic. |

Needed before production: HTTPS with `DOCINTEL_COOKIE_SECURE=true`, encryption and backup of the disk, a virus scanner on uploads, single sign-on, a retention period, and running the file parsers in a sandbox. The sign-in limit is kept in memory per API process; several API processes need a shared one.
