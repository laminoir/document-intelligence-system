# AI-Powered Document Intelligence System: submission report

## 1. Summary

The company receives thousands of invoices, receipts and spreadsheets a day. People type them in, check the sums and compare files by hand.

I built a working system that does this from upload to export. Its main idea: **reading a document is not enough; the company has to know which results it can use without looking.** So every value keeps its place in the document, is tested by something other than the AI that produced it, and goes to a person with a stated reason when a test fails.

**Result on 60 new synthetic invoices with unfamiliar layouts:** using the AI's answers directly, 30% of invoices contained a wrong value that nobody was told about. With all checks, 37% of invoices passed without review, and 3 of those 22 (14%) were wrong. All 19 planted faults were caught. I fixed the causes and measured twice more, each time on 60 new invoices. With the submitted version, 28% passed, **none of those 17 was wrong**, and all 19 faults were caught. Seventeen is a small sample: the true error rate could still be as high as 18%.

**What this does not show.** No file failed, but only 33 of those 60 invoices (55%) were completely right, item rows included. The system's strength is knowing which ones they are not, so it reduces checking; it does not end it. No real invoices were available, so these are signs of how the system behaves, not a promise. A typical invoice took about 10 seconds on one Apple M4 computer.

## 2. The problem behind the task

**Automating the typing does not remove the checking.** If a system reads 97% of values correctly but does not say which 3% are wrong, someone must still check all of them. With eight header values per invoice and 97% per value, only 0.97⁸ ≈ 78% of invoices are fully right (assuming errors are independent). One invoice in five has an error, and nobody knows which.

That leads to three design rules:

1. A value the system is unsure of must say so. An empty field is seen and filled in; a wrong value may be paid before anyone notices.
2. The reviewer needs the reason and the place, not only a warning.
3. Two numbers must be reported together: how many invoices pass without review, and how many of those are wrong. Either one alone can be made to look good.

**What the brief leaves open, and what I assumed:**

| Open point | Assumption | What changes if it is wrong |
|---|---|---|
| "PDF pages are approximately 1000 pages": per file or per day? | Per file, the harder case; files up to 2,000 pages are accepted | If per day, the system is already larger than needed |
| What does "PDF–Excel cross verification" compare? | The same invoice in two places: date, supplier, customer, currency, amounts and every item row. A ledger has no item rows, so there only the first group is compared, and the page says so. | Matching an invoice to a purchase order or delivery note would need rules for partial deliveries |
| Languages | English, with European and South Asian number and date formats | Other scripts need another OCR language file and new labels |
| Who approves payments? | Another system. This one ends at checked data and export | – |

## 3. How it works

A document is opened, read page by page, split into invoices, extracted, checked, and either passed or queued for review. Diagrams, database schema and the table of decisions are in [ARCHITECTURE.md](ARCHITECTURE.md).

### Decisions that shaped the result

**Let code do what code does better.** A spreadsheet with an invoice in each row already names its columns, so no AI is used there. A printed table whose rows multiply out and add up to the printed subtotal is read by code. The AI reads what has no fixed form: which of two companies is the supplier, which of three dates is the invoice date.

**The AI copies; it does not interpret.** It returns the text as printed and its line number. Code then looks for that text in the document. If it is not there, it is refused and the reviewer sees what was refused. Dates and amounts are converted by code, which can say "03/04/2026 has two meanings" where a model would pick one.

**Say whose mistake it is.** "May be misread" sends the reviewer to the scan. "Invoice looks wrong" sends them to the supplier. An early version blamed suppliers for digits that OCR had misread; the rule now needs certain readings before it blames the invoice.

**Large files are many small jobs.** A 1,000-page file becomes 100 jobs of 10 pages, and every page is saved as it is read. A crash costs seconds, not the file.

### Example

`dev-001.pdf` prints subtotal 725.92, tax 108.89 and total 825.81. All three are read correctly, so accuracy alone would call this a success. The system reports: *"Subtotal 725.92 + tax 108.89 = 834.81, but the total is 825.81."* That 9.00 difference is what a clerk checks for by hand.

## 4. Requirements

| Task | Where to see it |
|---|---|
| 1. PDF, JPG, PNG, TIFF, XLSX, XLS, CSV; several pages and sheets; poor scans; damaged files | `readers.py`, `ocr.py`, `intake.py`; `test_reading.py` |
| 2. All requested fields and line items as JSON; nothing invented | `extract.py`, `checks.py`; "Structured result" on the invoice page |
| 3. Missing fields, wrong numbers, duplicates, totals that disagree, review flags | `checks.py`, `pipeline.duplicates`; `test_rules.py` |
| 4. Upload, status, results, search, corrections, reprocessing; background jobs | `api.py`, `jobs.py`, `worker.py`; `/docs` |
| 5. Metadata, text, results, errors, history; keyword and semantic search | `db.py`, `search.py` |
| 6. Upload, progress, inspection, errors, correction, search | `frontend/src` |
| 7. Tests and measured evaluation | [TEST_RESULTS.md](TEST_RESULTS.md), [EVALUATION.md](EVALUATION.md) |
| PDF–PDF and PDF–Excel cross-verification | `compare.py`, **Compare** page; measured in section 7 of [EVALUATION.md](EVALUATION.md) |
| Security | "Security" in ARCHITECTURE.md |

### The nine deliverables

| Deliverable | Where |
|---|---|
| 1. Git repository | https://github.com/laminoir/document-intelligence-system |
| 2. README and setup | [README.md](../README.md) |
| 3. Architecture diagram, database schema | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 4. Working API and interface | `backend/app`, `frontend/src`; runs locally with one command after setup |
| 5. PDF, image, Excel and CSV pipelines | `readers.py`, `ocr.py`, `tables.py`, `pipeline.py` |
| 6. Tests and results | `backend/tests`, `frontend/src/app.test.tsx`, [TEST_RESULTS.md](TEST_RESULTS.md) |
| 7. Evaluation with measured metrics | [EVALUATION.md](EVALUATION.md), raw results in `eval/results` |
| 8. Recorded walkthrough | [Video in Google Drive](https://drive.google.com/file/d/1hUuDj-sGwBdbsrBYYUBf-rucSe7y9ScC/view), recorded before item rows were added to the comparison |
| 9. Prompts and AI disclosure | [AI_USE.md](AI_USE.md) |

## 5. What the measurements changed

Details are in [EVALUATION.md](EVALUATION.md). Four findings changed the design:

- **A bigger role for plain code.** The 4B model often left table numbers empty. Code reads tables that add up, which was more accurate and cut the AI time from about 16 to 10 seconds.
- **Names needed a check of their own.** Arithmetic protects amounts, but not the supplier. Text hidden in two test PDFs changed the supplier, and both passed. Now the supplier is compared with the letterhead.
- **Safety costs review time.** That comparison stopped the wrong suppliers but also sent 6 of 60 invoices to a person although nothing was wrong with them (last run). Whether this is worth it depends on what a wrong payment costs, so it should be the company's decision.
- **Equal totals do not mean equal invoices.** Two chairs at 100 and four at 50 have the same total. Comparing header values found 3 of 15 planted differences between two files; comparing item rows as well found 11, with no false alarm in 15 unchanged pairs. The other 4 could not be paired because a number or supplier was misread, and were listed as unmatched.

A 1% error rate among passed invoices is not claimed. Showing it would take about 300 passed invoices without an error.

## 6. Where it stops

One Apple M4 computer can process about 7,400 invoices a day, calculated from the measured time per invoice. Reading is fast (about 430 scanned pages a minute). The AI step is the limit. If "thousands of documents" means thousands of 1,000-page files, that step needs a hosted model or GPU servers. The rest of the design stays as it is.

## 7. Bringing it into the company

| Step | What is done | Move on when |
|---|---|---|
| 1. Measure (weeks 1–2) | Label 200 of the company's own documents, chosen across suppliers and scan quality. Run the same evaluation. | The error rate among passed invoices is known on real data |
| 2. Side by side (weeks 3–6) | The system works beside the present process. People see its results but still enter data as before. | Its passed invoices are at least as accurate as manual entry |
| 3. Review only what is flagged | Passed invoices go through export. A person still checks a random sample every week. | The sample stays within the limit the company chose |
| 4. Grow | More reading and AI workers, hosted model if needed, connection to the accounting system | – |

The weeks are my planning estimate, not a measurement. The limit in step 2 is the company's decision: it depends on what a wrong payment costs.

**Is it worth it?** Use the company's own figures:

> monthly value = invoices passed without review × minutes saved per invoice × cost per minute − review time for the rest − running cost

*Illustration with invented inputs:* 60,000 invoices a month, half passed, 3 minutes saved on each, 0.25 per minute gives 30,000 × 3 × 0.25 = 22,500 a month before review and running costs. At the 28% measured with the submitted version, it is 12,600. The share that passes matters most, which is why the evaluation reports it.

## 8. Risks

| Risk | What reduces it | What remains |
|---|---|---|
| A wrong value passes | Independent checks, weekly sample | Names and dates have fewer checks than amounts. Currency and item rows on scans get no second reading; one wrong row passed in the first test. |
| Reviewers approve without looking | Specific reasons; the place is highlighted | No measure of it yet; planted test cases would show it |
| Too many flags | Two kinds of issue: "review" and "note" | Poor scans are flagged often, on purpose |
| Real suppliers differ from my test files | Evaluation script for real files | Unknown until step 1 is done |
| Confidential data leaves the company | Everything runs locally by default | The Claude option sends text out and must be a deliberate choice |

## 9. Next steps, in order of value

1. Real labeled documents. Nothing else would teach more.
2. A stronger model for names and invoice numbers, and a better reader for poor scans: the weakest parts today.
3. Supplier history: a new bank account or an unusual amount is a strong sign of error or fraud.
4. Suggesting likely pairs to a person when the number or supplier differs slightly between two files. Unpaired files caused every miss in cross-verification.

## 10. Disclosure

This project was built with extensive help from Claude Code: analysis, code, tests and documents. Details and prompts are in [AI_USE.md](AI_USE.md). Not tested: the live Claude API, the AI model inside Docker, and any real company document.
