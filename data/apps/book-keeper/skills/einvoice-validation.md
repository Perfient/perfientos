---
name: einvoice-validation
description: ZUGFeRD / Factur-X / XRechnung extraction, EN 16931 & BR-DE validation, and PDF-vs-XML visual total mismatch detection.
tools:
  - bookkeeper_list_documents
---

# E-Invoice Validation (EN 16931 & BR-DE)

1. For PDF/A-3 hybrid invoices (ZUGFeRD / Factur-X) and standalone XRechnung XML (CII / UBL), extract and validate the embedded XML first using Mustangproject (Apache-2.0 offline) or the built-in EN 16931 / BR-DE validator.
2. Skip OCR (`ocr_skipped = true`) when valid structured XML is present.
3. Always cross-check visible PDF gross totals against XML `BT-112` / `BT-115`. Flag any difference > 0.01 EUR as `PDF_XML_TOTAL_MISMATCH` and force mandatory human review.
4. For non-XML scans/images/PDFs, run local Tesseract OCR + local Perfient Box LLM extraction with per-field confidence scores. Never send documents to cloud APIs.
