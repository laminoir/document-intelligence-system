# Evaluating your own invoices

1. Make a folder `eval/out/real/` and put 100–200 real files in it. That folder is not committed to Git.
2. Add `labels.json`, one entry per file, filled in by a person who has not seen the system's output:

```json
[{"file": "scan-001.pdf", "form": "scan", "style": "supplier A", "fault": null, "must_flag": false,
  "invoices": [{"invoice_number": "4471", "invoice_date": "2026-03-12", "supplier_name": "…", "customer_name": "…",
    "currency": "EUR", "subtotal": "60.00", "tax": "12.00", "total": "72.00",
    "items": [{"description": "…", "quantity": "10", "unit_price": "4.50", "amount": "45.00"}]}]}]
```

Use `null` for a value that is not printed. Set `must_flag` to true for documents a person has to see, such as one whose total is wrong. `form` and `style` are free text used to group results.

3. Run `python -m eval.run --split real --errors`.
