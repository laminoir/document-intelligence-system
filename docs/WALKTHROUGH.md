# Walkthrough script (about 7 minutes)

The video has to be recorded by the applicant. Prepare: run `python scripts/run.py`, sign in, and make the sample files with `python -m eval.generate --split dev --count 24`. Put the recording's link in the README.

| Time | Show | Say |
|---|---|---|
| 0:00 | Documents page | The company types in thousands of invoices by hand. Reading them is the easy half. The hard half is knowing which results to trust, so that is where I put the effort. |
| 0:30 | Upload a digital PDF, a photo, an Excel file, a CSV and one damaged file together | Each file is judged on its own. The damaged one is explained and does not stop the others. |
| 1:15 | Open a scanned invoice; click two fields | Each value shows where it came from and which checks it passed. |
| 2:00 | Open `dev-001.pdf`, where the total does not add up | "Invoice looks wrong" is different from "May be misread": one means call the supplier, the other means look at the scan. |
| 2:45 | Correct a value and save | The rules run again, and the original value stays in the history. |
| 3:15 | Review queue | Doubtful totals first, then large amounts. Old items move up, so small ones are not forgotten. |
| 3:45 | Compare a PDF with a spreadsheet | Differences, and what is missing on each side. |
| 4:30 | Search "office furniture" | It finds desks and chairs, though the words "office furniture" are not in the invoice. |
| 5:00 | Terminal: `python -m eval.scale` | A worker is killed in the middle of a 1,000-page file, and nothing is lost or done twice. |
| 5:45 | `docs/EVALUATION.md` | Say the main result, then the weakest one. State that the test documents are synthetic. |
| 6:30 | Closing | First step in a real rollout: label 200 of the company's own invoices and run the same evaluation. |

Questions to be ready for:

- **Why not only a large model?** Show the table of versions in the evaluation: the rules caught every planted fault, while the AI alone passed 30% of invoices with a wrong value.
- **What breaks first at 10 times the volume?** The AI step. See the capacity section in the evaluation.
- **What would you change?** Answer from your own view after using it.
