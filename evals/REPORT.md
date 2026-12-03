# Evaluation report

Test split: 200 labelled documents (provider `claude_cli`, model `haiku`). Dev split (100 docs) was used for prompt work, the few-shot pool and threshold tuning; every number below is on test unless stated.

## Headline

| metric | value |
|---|---|
| field F1 (micro) | 0.994 |
| field precision / recall | 0.995 / 0.993 |
| document exact match (all header fields) | 0.965 |
| line-item F1 | 0.947 |
| validation pass rate | 0.960 |
| auto-approve precision @ 0.85 | 1.000 |
| auto-approve coverage @ 0.85 | 0.840 |

## Per field

| field | precision | recall | F1 | accuracy |
|---|---|---|---|---|
| doc_type | 1.000 | 1.000 | 1.000 | 1.000 |
| vendor_name | 0.995 | 0.995 | 0.995 | 0.995 |
| vendor_tax_id | 0.965 | 0.965 | 0.965 | 0.975 |
| invoice_number | 0.994 | 0.994 | 0.994 | 0.995 |
| issue_date | 0.995 | 0.990 | 0.993 | 0.990 |
| due_date | 1.000 | 0.992 | 0.996 | 0.995 |
| currency | 1.000 | 1.000 | 1.000 | 1.000 |
| bill_to_name | 0.994 | 0.989 | 0.992 | 0.990 |
| subtotal | 1.000 | 0.995 | 0.998 | 0.995 |
| tax | 1.000 | 0.995 | 0.998 | 0.995 |
| total | 0.995 | 0.995 | 0.995 | 0.995 |

## Digital vs scanned

| kind | docs | field F1 | doc exact | line-item F1 |
|---|---|---|---|---|
| digital | 136 | 1.000 | 1.000 | 1.000 |
| scanned | 64 | 0.981 | 0.891 | 0.814 |

## By template

| template | docs | field F1 | doc exact | line-item F1 |
|---|---|---|---|---|
| classic | 37 | 0.985 | 0.946 | 0.887 |
| european | 30 | 1.000 | 1.000 | 0.839 |
| handwritten | 38 | 0.998 | 0.974 | 0.930 |
| multipage | 29 | 1.000 | 1.000 | 0.964 |
| receipt | 33 | 0.993 | 0.939 | 0.966 |
| two_column | 33 | 0.990 | 0.939 | 1.000 |

## Calibration (header-field confidence vs accuracy)

| confidence bucket | fields | accuracy |
|---|---|---|
| 0.00-0.50 | 31 | 0.871 |
| 0.50-0.70 | 21 | 0.762 |
| 0.70-0.85 | 21 | 0.952 |
| 0.85-0.95 | 292 | 0.990 |
| 0.95-1.00 | 1635 | 0.999 |

## Auto-approve trade-off

**test**

| threshold | auto-approved docs | coverage | precision |
|---|---|---|---|
| 0.5 | 176 | 0.880 | 0.989 |
| 0.6 | 176 | 0.880 | 0.989 |
| 0.7 | 173 | 0.865 | 1.000 |
| 0.75 | 173 | 0.865 | 1.000 |
| 0.8 | 171 | 0.855 | 1.000 |
| 0.85 | 168 | 0.840 | 1.000 |
| 0.9 | 162 | 0.810 | 1.000 |
| 0.92 | 142 | 0.710 | 1.000 |
| 0.95 | 54 | 0.270 | 1.000 |
| 0.97 | 30 | 0.150 | 1.000 |
| 0.99 | 30 | 0.150 | 1.000 |

**dev (used to pick the threshold)**

| threshold | auto-approved docs | coverage | precision |
|---|---|---|---|
| 0.5 | 86 | 0.860 | 0.988 |
| 0.6 | 86 | 0.860 | 0.988 |
| 0.7 | 86 | 0.860 | 0.988 |
| 0.75 | 86 | 0.860 | 0.988 |
| 0.8 | 86 | 0.860 | 0.988 |
| 0.85 | 85 | 0.850 | 1.000 |
| 0.9 | 85 | 0.850 | 1.000 |
| 0.92 | 69 | 0.690 | 1.000 |
| 0.95 | 25 | 0.250 | 1.000 |
| 0.97 | 17 | 0.170 | 1.000 |
| 0.99 | 15 | 0.150 | 1.000 |

## Ablations (test)

| config | field F1 | doc exact | line-item F1 | validation pass | auto-approve precision | coverage | cost/doc |
|---|---|---|---|---|---|---|---|
| full | 0.994 | 0.965 | 0.947 | 0.960 | 1.000 | 0.840 | $0.0017 |
| no repair | 0.991 | 0.960 | 0.941 | 0.940 | 1.000 | 0.835 | $0.0012 |
| no few-shot | 0.992 | 0.950 | 0.951 | 0.945 | 0.982 | 0.845 | $0.0014 |

## Learning from corrections

Five vendors with the worst dev accuracy; 3 of their dev documents were corrected (ground truth) and stored as few-shot examples; their test documents were re-run.

| vendor | dev acc | test docs | field acc before | field acc after | doc exact before | doc exact after |
|---|---|---|---|---|---|---|
| Vienna Coffee House | 0.849 | 9 | 1.000 | 1.000 | 1.000 | 1.000 |
| Samarkand Trade LLC | 0.955 | 10 | 1.000 | 1.000 | 1.000 | 1.000 |
| Kofi Corner Cafe | 0.955 | 8 | 0.989 | 1.000 | 0.875 | 1.000 |
| Fergana Fruits LLC | 0.955 | 6 | 0.970 | 0.985 | 0.833 | 0.833 |
| Tashkent Digital MChJ | 0.987 | 5 | 0.946 | 0.982 | 0.600 | 0.800 |

Overall (38 docs): field F1 0.984 -> 0.995, doc exact 0.895 -> 0.947.

## Cost and latency (test, full config)

| metric | value |
|---|---|
| latency p50 / p95 (excl. OCR) | 11.0s / 28.3s |
| OCR p50 / p95 (scanned only) | 2.7s / 12.5s |
| tokens per doc | 6551 |
| LLM calls per doc | 1.08 |
| USD per doc | $0.0017 |
| USD for the whole test split | $0.34 |

## Where it fails (test, full)

vendor_tax_id: 5, issue_date: 2, bill_to_name: 2, vendor_name: 1, subtotal: 1, tax: 1, total: 1, invoice_number: 1, due_date: 1

Examples:

- doc_000 vendor_name: pred='uhwind cloud Lid'
- doc_000 issue_date: pred=None
- doc_000 subtotal: pred=None
- doc_000 tax: pred=None
- doc_000 total: pred='1348.89'
- doc_274 issue_date: pred='2028-02-27'
