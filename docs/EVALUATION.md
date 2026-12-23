# Evaluation

All figures come from running the scripts in this repository on one Apple M4 computer with 16 GB of memory. Result files are in [`eval/results`](../eval/results).

**The test documents are synthetic.** No real company invoices were available. The figures show how the system behaves and which part of it earns its place. They do not predict accuracy on the company's own documents. [How to measure that](../eval/real/README.md).

## 1. What was tested

| Set | Files | Use |
|---|---|---|
| Tuning | 24 invoices + 2 spreadsheets of 12 invoices, three page layouts | Finding and fixing problems |
| Held-out 1 | 60 invoices + 2 spreadsheets of 12 invoices, **three other layouts, other companies** | Main result. The code was committed before these files were made, and run once. |
| Held-out 2 | Same size, new content, same layouts as held-out 1 | Checking the fix that held-out 1 made necessary |

The 60 invoices are 20 digital PDFs, 20 light scans, 10 poor scans and 10 Excel or CSV forms. 19 of them carry a fault that a person must see: a wrong total, a wrong line, no invoice number, a bare "$", or a date with two meanings. Others carry traps: extra dates, or hidden text that tries to instruct the AI.

Each invoice has eight header values: number, date, supplier, customer, currency, subtotal, tax and total.

## 2. Main result: held-out 1

Rows of the two spreadsheets are left out here, because they need no AI: 24 of 24 were read correctly and would only flatter the numbers.

| Version | Values right | Passed without review | Of those, with a wrong value | Faults missed | Item rows right |
|---|---|---|---|---|---|
| Label matching, no AI | 452/480 (94%) | 60/60 | 4 (7%) | 19/19 | 128/191 (67%) |
| AI, used as given | 428/480 (89%) | 60/60 | 18 (30%) | 19/19 | 180/191 (94%) |
| AI + arithmetic and missing-field rules | 428/480 (89%) | 25/60 | 7 (28%) | 0/19 | 180/191 (94%) |
| **Full system** | 432/480 (90%) | **22/60 (37%)** | **3 (14%, 95% range 5–33%)** | **0/19** | 180/191 (94%) |

| | |
|---|---|
| Files processed successfully | 62 of 62 |
| Files failed | 0 of 62 (damaged files are covered by tests, not by this set) |
| Time per invoice | median 10.2 s, 95% under 19.0 s, longest 22.2 s |

What this says:

1. **The small model is not the strong part.** Label matching gets more header values right. That comparison is generous to label matching, since I wrote both its label list and the test layouts. Real invoices use labels nobody listed. The AI is clearly better at item rows.
2. **The rules matter more than the model.** They found every planted fault.
3. **The first version was not safe enough.** 3 of the 22 passed invoices had a wrong supplier. In two, hidden text in the PDF made the AI name "Acme Payments". In one, OCR read "plc" as "pic". Arithmetic cannot catch a wrong name, and at that point nothing else checked it.

"Values right" counts an unread value as not right, even where refusing was correct, such as a date that has two meanings.

## 3. After the fix: held-out 2

The supplier and customer are now compared with the letterhead and labels, and supplier names on scans get a second OCR reading.

| | Held-out 1, before | Held-out 2, after |
|---|---|---|
| Values right | 432/480 (90%) | 453/480 (94%) |
| Passed without review | 22/60 (37%) | 19/60 (32%) |
| Of those, with a wrong value | 3 (14%, range 5–33%) | 1 (5%, range 1–25%) |
| Planted faults missed | 0/19 | 1/19 |
| All eight values and all rows right, no fault, but still flagged | 0/60 | 5/60 |

The two columns use different documents, and the ranges overlap, so the size of the improvement is uncertain. The hidden-text attack still misled the AI in two files, and both were stopped.

**The cost:** five invoices with nothing wrong went to a person. In each, the AI had missed the supplier, the label reader supplied the right name, and a person has to confirm it.

The one that slipped through had no invoice number, and the AI used the purchase order number. A check for this was added afterwards. **It is covered by a test but not by the figures above.**

## 4. By value and by type of file

| Value | Held-out 1 | Held-out 2 |
|---|---|---|
| Invoice number | 87% | 82% |
| Invoice date | 93% | 95% |
| Supplier | 63% | 95% |
| Customer | 90% | 93% |
| Currency | 98% | 97% |
| Subtotal | 97% | 98% |
| Tax | 93% | 97% |
| Total | 98% | 98% |

| File type | Values right (1 / 2) | Passed (1 / 2) | Median time (1) |
|---|---|---|---|
| Digital PDF, 20 | 91% / 94% | 10 / 7 | 9.7 s |
| Light scan, 20 | 90% / 94% | 6 / 6 | 10.2 s |
| Poor scan, 10 | 80% / 90% | 0 / 0 | 15.4 s |
| Excel or CSV form, 10 | 99% / 100% | 6 / 6 | 9.3 s |

Known weak points: "SI/2026" read as "S1/2026" on scans (flagged, but not repaired); no poor scan passed without review; invoice number is the weakest value.

## 5. Speed and size

| Measured | Result |
|---|---|
| 1,000-page digital PDF, 4 workers: all pages read | 1.4 s |
| Same file, all 1,000 invoices finished, label matching in place of the AI | 5.5 s |
| 60 scanned pages, 4 workers | 8.3 s, or about 430 pages a minute |
| AI step, one invoice | 9.7 s (digital PDF, median) |
| Same step when the AI also reads the item table | 16.1 s |
| All checks, including the second OCR reading | about 0.05 s on a light scan |

The test pages are simple. Dense real pages will take longer to read.

**Crash test.** A worker process was killed while it held a job, after 260 of 1,000 pages. Another took over when its claim ran out. All 1,000 invoices were there once each. The file took 12.4 s in place of 5.5 s. The same test on scanned pages also lost nothing.

**Capacity, calculated from these figures** with an average of 11.6 s per invoice:

| Case | On one such computer |
|---|---|
| 3,000 one-page invoices a day | 3,000 × 11.6 s ≈ 9.7 hours: fits in a day |
| Most it can do in a day | 86,400 ÷ 11.6 ≈ 7,400 invoices |
| 3,000 files × 1,000 scanned pages, one invoice per page | Reading: about 5 computers. AI: about 400. Not sensible this way. |

The last row is the honest limit. At that volume, the AI step needs a hosted model or GPU servers, and label matching should handle known suppliers before any AI is used. The queue and workers would not have to change.

## 6. Search

40 invoices and 20 queries whose answers were written down before the first run. The queries describe the goods and share no words with the invoices.

| | Right invoice first | Wanted invoices in the first five |
|---|---|---|
| Keyword search | 0/20 | 0/24 |
| Semantic search | 15/20 | 23/24 |

Keyword search scores zero by design here. It remains the right tool for names and numbers, so the default combines both. Semantic search also returns weak matches when nothing fits: "roof repair" returned a plumber.

## 7. Limits of this evaluation

- Synthetic documents; six layouts; English only.
- 60 invoices per run give wide ranges. About 200–300 *passed* invoices with no error would be needed to claim an error rate near 1%.
- The same person and tools made the documents, the label list and the system.
- The goods on the invoices come from one list for all sets.
- The Claude option was not measured.
