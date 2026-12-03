from __future__ import annotations

import json

from docextract.schema import LLMExtraction

from .fewshot import FewShotExample

EXTRACT_SYSTEM = """You extract structured data from invoices and receipts.
The input is the document text with its visual layout kept (columns are separated by spaces, one \
text line per visual line). It may come from OCR and contain small errors.

For every field return `value` (a string, or null when the document does not state it) and \
`source`: the exact text copied from the document where you read the value (one line or a short \
span, never invented). Never guess: if a field is not in the document, use null.

Rules:
- Dates: ISO YYYY-MM-DD. For numeric dates decide day/month order from the document (a day > 12 \
settles it; otherwise day-first for EUR/GBP/UZS/JPY documents, month-first for USD).
- Money: plain decimal with '.' as the decimal separator, no thousands separators, no currency \
symbols (1234.56). Currencies without minor units (JPY, UZS) are integers.
- currency: 3-letter ISO 4217 code ($=USD, £=GBP, €=EUR, ¥=JPY).
- vendor_name: the company that issued the document (the seller), not the customer.
- bill_to_name: the customer billed; null if absent.
- invoice_number: the invoice / receipt / reference / document number; null if absent.
- vendor_tax_id: the seller's tax / VAT / registration id; null if absent.
- subtotal: the sum of line items before tax, shipping and discount. tax: total tax amount. \
total: the final amount payable.
- discount: positive amount if the document has a discount line, else null. shipping: \
shipping / delivery / freight charge, else null.
- line_items: every row of the items table in order, each with description, quantity, \
unit_price, amount (strings) and source. Include all rows on all pages."""

CLASSIFY_SYSTEM = (
    "Classify the document. doc_type is 'invoice' (a bill requesting payment), 'receipt' (proof "
    "of a completed payment / point-of-sale ticket) or 'other' (quotation, order, delivery note, "
    "anything else)."
)


def extract_user(text: str, examples: list[FewShotExample]) -> str:
    parts = []
    if examples:
        parts.append(
            "Examples of corrected extractions from the same vendor (follow their conventions):"
        )
        for k, ex in enumerate(examples, 1):
            parts.append(
                f"--- example {k} document ---\n{ex.text[:1800]}\n"
                f"--- example {k} correct values ---\n{json.dumps(ex.fields, ensure_ascii=False)}"
            )
        parts.append("Now the document to extract:")
    parts.append(f"DOCUMENT:\n{text}")
    return "\n\n".join(parts)


def _compact(raw: LLMExtraction) -> str:
    d = raw.model_dump()
    out = {
        k: v["value"] for k, v in d.items() if isinstance(v, dict) and v.get("value") is not None
    }
    out["line_items"] = [
        {k: it[k] for k in ("description", "quantity", "unit_price", "amount")}
        for it in d["line_items"]
    ]
    return json.dumps(out, ensure_ascii=False)


def repair_user(text: str, prev: LLMExtraction, problems: list[str]) -> str:
    plist = "\n".join(f"- {p}" for p in problems)
    return (
        f"DOCUMENT:\n{text}\n\nA previous extraction was:\n{_compact(prev)}\n\n"
        f"Automatic checks found these problems:\n{plist}\n\n"
        "Re-read the document and return the full corrected extraction. Fix a value only when "
        "the document supports it; keep everything that is already right."
    )
