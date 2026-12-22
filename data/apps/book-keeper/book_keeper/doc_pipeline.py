"""Universal Document & E-Invoice Pipeline (Mustangproject + EN 16931/BR-DE + Local OCR/LLM).

Strictly offline: Local LLM helper refuses any non-loopback / non-internal Docker host.
Reuses PerfientOS File Manager path safety and Communication Hub IMAP patterns.
"""
from __future__ import annotations

import base64
import email
import io
import json
import os
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from book_keeper.models import OfflinePolicyError, ValidationIssue

try:
    import pypdf as _pdf_lib
except ImportError:
    try:
        import PyPDF2 as _pdf_lib  # type: ignore[no-redef]
    except ImportError:
        _pdf_lib = None  # type: ignore[assignment]

_ALLOWED_LOCAL_LLM_HOSTS = {
    "localhost",
    "127.0.0.1",
    "::1",
    "lemonade",
    "ollama",
    "llama-cpp",
    "vllm",
    "book-keeper-llm",
    "host.docker.internal",
}
_EINVOICE_XML_NAMES = (
    "factur-x.xml",
    "zugferd-invoice.xml",
    "xrechnung.xml",
    "order-x.xml",
    "invoice.xml",
)
_GROSS_LABEL_RE = re.compile(
    r"(?i)(?:gesamtbetrag|rechnungsbetrag|endbetrag|bruttobetrag|summe\s*brutto|zahlbetrag|fälliger\s*betrag|gross\s*total|total\s*due|grand\s*total|total\s*eur|summe\s*gesamt)\D{0,24}([\d.]+,\d{2}|\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})"
)
_NET_LABEL_RE = re.compile(
    r"(?i)(?:nettobetrag|netto|zwischensumme|summe\s*netto|subtotal|tax\s*basis)\D{0,20}([\d.]+,\d{2}|\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})"
)
_VAT_LABEL_RE = re.compile(
    r"(?i)(?:umsatzsteuer|mehrwertsteuer|mwst\.?|ust\.?|vat)\s*(?:(\d{1,2})\s*%)?\D{0,20}([\d.]+,\d{2}|\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})"
)
_IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?)\b")
_VAT_ID_RE = re.compile(r"\b(DE\s?\d{9}|ATU\d{8}|NL\d{9}B\d{2}|FR[A-Z0-9]{2}\d{9}|ES[A-Z0-9]\d{7}[A-Z0-9]|IT\d{11})\b")
_INV_NO_RE = re.compile(r"(?i)(?:rechnungs?(?:nummer|-nr\.?|nr\.?)|invoice\s*(?:no\.?|number|#))\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_]{2,32})")
_DATE_DE_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")
_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PARAGRAPH_13B_RE = re.compile(r"(?i)(§\s*13\s*b|steuerschuldnerschaft\s+des\s+leistungsempfängers|reverse\s+charge)")
_DOC_EXTENSIONS = {".pdf", ".xml", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for c in elem:
        if _local(c.tag) == name:
            return c
    return None


def _find_children(elem: ET.Element | None, name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [c for c in elem if _local(c.tag) == name]


def _find_path(elem: ET.Element | None, *names: str) -> ET.Element | None:
    cur = elem
    for name in names:
        cur = _find_child(cur, name)
        if cur is None:
            return None
    return cur


def _find_text(elem: ET.Element | None, *names: str) -> str:
    node = _find_path(elem, *names)
    return (node.text or "").strip() if node is not None and node.text else ""


def _parse_money_cents(raw: str) -> int | None:
    if not raw:
        return None
    text = raw.strip().replace(" ", "").replace("\u00a0", "").replace("€", "").replace("EUR", "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return int((Decimal(text) * 100).quantize(Decimal("1")))
    except InvalidOperation:
        return None


def _normalize_date(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{8}", text):
        try:
            return datetime.strptime(text, "%Y%m%d").date().isoformat()
        except ValueError:
            return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]):
        return text[:10]
    m = _DATE_DE_RE.search(text)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return None


def validate_iban_checksum(iban: str) -> bool:
    """Offline ISO 13616 Mod-97 IBAN validation."""
    clean = re.sub(r"\s+", "", (iban or "")).upper()
    if len(clean) < 15 or len(clean) > 34 or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", clean):
        return False
    rearranged = clean[4:] + clean[:4]
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    try:
        return int(digits) % 97 == 1
    except ValueError:
        return False


def call_local_llm_only(
    *,
    prompt: str,
    system_prompt: str,
    endpoint_url: str | None = None,
    model: str | None = None,
    max_tokens: int = 800,
    temperature: float = 0.1,
    timeout: float = 20.0,
) -> str | None:
    """Invoke ONLY loopback or internal Docker LLM hosts. Strictly refuses external cloud URLs."""
    url = (
        endpoint_url
        or os.environ.get("BOOKKEEPER_LOCAL_LLM_URL")
        or os.environ.get("LEMONADE_CHAT_URL")
        or "http://lemonade:13305/v1/chat/completions"
    ).strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_LOCAL_LLM_HOSTS:
        raise OfflinePolicyError(
            f"Offline policy violation: refusing non-local LLM host '{host}'. "
            "Perfient Book Keeper never sends Mandant data to external cloud APIs."
        )

    payload = {
        "model": model or os.environ.get("BOOKKEEPER_LOCAL_LLM_MODEL", "Qwen2.5-VL-7B-Instruct-GGUF"),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json=payload)
            if resp.status_code == 200:
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    return str(choices[0].get("message", {}).get("content", ""))
    except Exception:
        return None
    return None


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract visible text from all PDF pages via pypdf / PyPDF2."""
    if _pdf_lib is None:
        return ""
    try:
        reader = _pdf_lib.PdfReader(io.BytesIO(pdf_bytes))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        return ""


def extract_embedded_xml_from_pdf(pdf_bytes: bytes) -> tuple[str | None, bytes | None]:
    """Extract embedded ZUGFeRD / Factur-X / XRechnung XML from a PDF/A-3 document."""
    if _pdf_lib is None:
        return None, None
    try:
        reader = _pdf_lib.PdfReader(io.BytesIO(pdf_bytes))
    except Exception:
        return None, None

    # Method 1: pypdf/PyPDF2 attachments dict if available
    if hasattr(reader, "attachments"):
        try:
            atts = reader.attachments
            if isinstance(atts, dict):
                for name, items in atts.items():
                    low = str(name).lower()
                    if low in _EINVOICE_XML_NAMES or low.endswith(".xml"):
                        raw = items[0] if isinstance(items, list) and items else items
                        if isinstance(raw, bytes) and raw.strip():
                            return str(name), raw
        except Exception:
            pass

    # Method 2: Manual /Root -> /Names -> /EmbeddedFiles -> /Names tree walk (PyPDF2 3.x reliable)
    try:
        catalog = reader.trailer.get("/Root")
        if catalog is not None:
            catalog_obj = catalog.get_object()
            names_dict = catalog_obj.get("/Names")
            if names_dict is not None:
                emb = names_dict.get_object().get("/EmbeddedFiles")
                if emb is not None:
                    emb_obj = emb.get_object()
                    name_array = emb_obj.get("/Names")
                    if name_array is not None:
                        arr = list(name_array.get_object())
                        for idx in range(0, len(arr) - 1, 2):
                            fname = str(arr[idx])
                            filespec = arr[idx + 1].get_object()
                            ef = filespec.get("/EF")
                            if ef is None:
                                continue
                            ef_obj = ef.get_object()
                            f_stream = ef_obj.get("/F") or ef_obj.get("/UF")
                            if f_stream is None:
                                continue
                            data = f_stream.get_object().get_data()
                            if fname.lower() in _EINVOICE_XML_NAMES or fname.lower().endswith(".xml"):
                                return fname, bytes(data)
    except Exception:
        pass

    return None, None


class EInvoiceProcessor:
    """Offline ZUGFeRD / Factur-X / XRechnung parser, EN 16931 / BR-DE validator, and PDF-vs-XML checker."""

    def __init__(self, mustang_url: str | None = None):
        self.mustang_url = (mustang_url or os.environ.get("BOOKKEEPER_MUSTANG_URL", "")).strip()

    def try_mustang_service(self, raw_bytes: bytes, filename: str) -> dict[str, Any] | None:
        """Call internal offline Mustangproject HTTP wrapper if configured & reachable."""
        if not self.mustang_url:
            return None
        parsed = urlparse(self.mustang_url)
        host = (parsed.hostname or "").lower()
        if host not in {"localhost", "127.0.0.1", "book-keeper-mustang"}:
            raise OfflinePolicyError(f"Refusing non-local Mustang service host '{host}'.")
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    f"{self.mustang_url.rstrip('/')}/validate",
                    json={"filename": filename, "content_b64": base64.b64encode(raw_bytes).decode("ascii")},
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            return None
        return None

    def parse_and_validate_xml(self, xml_bytes: bytes) -> dict[str, Any]:
        """Parse CII (ZUGFeRD/XRechnung) or UBL (XRechnung) XML and validate EN 16931 + German BR-DE rules."""
        root = ET.fromstring(xml_bytes)
        root_name = _local(root.tag)
        if "CrossIndustryInvoice" in root_name:
            doc_format = "xrechnung_cii"
            fields = self._extract_cii(root)
        elif root_name in {"Invoice", "CreditNote"}:
            doc_format = "xrechnung_ubl"
            fields = self._extract_ubl(root)
        else:
            raise ValueError(f"Unsupported e-invoice XML root element: '{root_name}'.")

        issues: list[ValidationIssue] = []

        # EN 16931 core checks
        if not fields.get("invoice_number"):
            issues.append(ValidationIssue(code="BR-02", severity="error", message="Missing invoice number (BT-1).", rule="EN16931"))
        if not fields.get("invoice_date"):
            issues.append(ValidationIssue(code="BR-03", severity="error", message="Missing invoice issue date (BT-2).", rule="EN16931"))
        if not fields.get("currency"):
            issues.append(ValidationIssue(code="BR-05", severity="error", message="Missing currency code (BT-5).", rule="EN16931"))
        if not fields.get("vendor"):
            issues.append(ValidationIssue(code="BR-06", severity="error", message="Missing seller name (BT-27).", rule="EN16931"))
        if not fields.get("buyer_name"):
            issues.append(ValidationIssue(code="BR-07", severity="error", message="Missing buyer name (BT-44).", rule="EN16931"))

        net_c = fields.get("net_amount_cents")
        vat_c = fields.get("vat_amount_cents")
        gross_c = fields.get("gross_amount_cents")
        if gross_c is None:
            issues.append(ValidationIssue(code="BR-15", severity="error", message="Missing invoice total with VAT (BT-112).", rule="EN16931"))
        if net_c is not None and vat_c is not None and gross_c is not None:
            if abs((net_c + vat_c) - gross_c) > 1:
                issues.append(
                    ValidationIssue(
                        code="BR-CO-15",
                        severity="error",
                        message=f"Total mismatch: net ({net_c}) + VAT ({vat_c}) != gross ({gross_c}) cents.",
                        rule="EN16931",
                    )
                )

        # German BR-DE rules
        br_de_errors = False
        if not fields.get("buyer_reference") and doc_format in {"xrechnung_cii", "xrechnung_ubl"}:
            issues.append(
                ValidationIssue(
                    code="BR-DE-15",
                    severity="warning",
                    message="Buyer reference / Leitweg-ID (BT-10) is missing.",
                    rule="BR-DE",
                )
            )
        if not fields.get("vendor_vat_id") and not fields.get("vendor_tax_number"):
            br_de_errors = True
            issues.append(
                ValidationIssue(
                    code="BR-DE-16",
                    severity="error",
                    message="Seller VAT ID (BT-31) or tax number (BT-32) is required under German law.",
                    rule="BR-DE",
                )
            )
        iban = fields.get("iban")
        if iban and not validate_iban_checksum(iban):
            br_de_errors = True
            issues.append(
                ValidationIssue(
                    code="BR-DE-IBAN",
                    severity="error",
                    message=f"Invalid payee IBAN checksum: {iban}.",
                    rule="BR-DE",
                )
            )
        if not fields.get("seller_contact_email") and not fields.get("seller_contact_phone"):
            issues.append(
                ValidationIssue(
                    code="BR-DE-2",
                    severity="warning",
                    message="Seller contact details (BT-41/42/43) recommended by BR-DE.",
                    rule="BR-DE",
                )
            )

        en16931_valid = not any(i.rule == "EN16931" and i.severity == "error" for i in issues)
        br_de_valid = en16931_valid and not br_de_errors

        confidences = {k: (0.99 if v not in (None, "") else 0.0) for k, v in fields.items()}
        return {
            "doc_format": doc_format,
            "extracted_fields": fields,
            "field_confidences": confidences,
            "en16931_valid": en16931_valid,
            "br_de_valid": br_de_valid,
            "validation_issues": issues,
        }

    def cross_check_pdf_and_xml(
        self,
        *,
        pdf_bytes: bytes,
        xml_gross_cents: int | None,
    ) -> tuple[bool, int | None, ValidationIssue | None]:
        """Compare visible PDF gross total against structured XML BT-112/BT-115 total."""
        if xml_gross_cents is None:
            return False, None, None
        visible_text = extract_pdf_text(pdf_bytes)
        matches = list(_GROSS_LABEL_RE.finditer(visible_text))
        if not matches:
            return False, None, None
        visible_cents = _parse_money_cents(matches[-1].group(1))
        if visible_cents is None:
            return False, None, None
        if abs(visible_cents - xml_gross_cents) > 1:
            issue = ValidationIssue(
                code="PDF_XML_TOTAL_MISMATCH",
                severity="error",
                message=(
                    f"Visible PDF gross total ({visible_cents / 100:.2f} EUR) differs from "
                    f"embedded XML total ({xml_gross_cents / 100:.2f} EUR). Mandatory human review required."
                ),
                rule="CROSSCHECK",
            )
            return True, visible_cents, issue
        return False, visible_cents, None

    def _extract_cii(self, root: ET.Element) -> dict[str, Any]:
        doc = _find_child(root, "ExchangedDocument")
        tx = _find_child(root, "SupplyChainTradeTransaction")
        agr = _find_child(tx, "ApplicableHeaderTradeAgreement")
        settle = _find_child(tx, "ApplicableHeaderTradeSettlement")
        monetary = _find_child(settle, "SpecifiedTradeSettlementHeaderMonetarySummation")
        seller = _find_child(agr, "SellerTradeParty")
        buyer = _find_child(agr, "BuyerTradeParty")

        vat_id = ""
        tax_no = ""
        if seller is not None:
            for reg in _find_children(seller, "SpecifiedTaxRegistration"):
                id_node = _find_child(reg, "ID")
                if id_node is None or not id_node.text:
                    continue
                scheme = (id_node.attrib.get("schemeID") or "").upper()
                if scheme == "VA":
                    vat_id = id_node.text.strip()
                elif scheme == "FC":
                    tax_no = id_node.text.strip()
                elif not vat_id:
                    vat_id = id_node.text.strip()

        vat_rate = 0.0
        tax_category = "S"
        tax_node = _find_child(settle, "ApplicableTradeTax")
        if tax_node is not None:
            tax_category = _find_text(tax_node, "CategoryCode") or "S"
            rate_raw = _find_text(tax_node, "RateApplicablePercent")
            if rate_raw:
                try:
                    vat_rate = float(rate_raw)
                except ValueError:
                    vat_rate = 0.0

        iban = (
            _find_text(settle, "SpecifiedTradeSettlementPaymentMeans", "PayeePartyCreditorFinancialAccount", "IBANID")
            or ""
        ).replace(" ", "")

        return {
            "invoice_number": _find_text(doc, "ID"),
            "invoice_date": _normalize_date(
                _find_text(doc, "IssueDateTime", "DateTimeString") or _find_text(doc, "IssueDateTime")
            ),
            "currency": _find_text(settle, "InvoiceCurrencyCode") or "EUR",
            "buyer_reference": _find_text(agr, "BuyerReference"),
            "vendor": _find_text(seller, "Name"),
            "vendor_vat_id": vat_id,
            "vendor_tax_number": tax_no,
            "seller_contact_email": _find_text(seller, "DefinedTradeContact", "EmailURIUniversalCommunication", "URIID"),
            "seller_contact_phone": _find_text(seller, "DefinedTradeContact", "TelephoneUniversalCommunication", "CompleteNumber"),
            "buyer_name": _find_text(buyer, "Name"),
            "iban": iban,
            "net_amount_cents": _parse_money_cents(_find_text(monetary, "TaxBasisTotalAmount")),
            "vat_amount_cents": _parse_money_cents(_find_text(monetary, "TaxTotalAmount")),
            "gross_amount_cents": _parse_money_cents(
                _find_text(monetary, "GrandTotalAmount") or _find_text(monetary, "DuePayableAmount")
            ),
            "vat_rate": vat_rate,
            "tax_category": tax_category,
            "is_reverse_charge_13b": tax_category == "AE",
        }

    def _extract_ubl(self, root: ET.Element) -> dict[str, Any]:
        seller = _find_path(root, "AccountingSupplierParty", "Party")
        buyer = _find_path(root, "AccountingCustomerParty", "Party")
        monetary = _find_child(root, "LegalMonetaryTotal")
        tax_total = _find_child(root, "TaxTotal")
        tax_sub = _find_child(tax_total, "TaxSubtotal")
        tax_cat = _find_child(tax_sub, "TaxCategory")

        vat_rate = 0.0
        rate_raw = _find_text(tax_cat, "Percent")
        if rate_raw:
            try:
                vat_rate = float(rate_raw)
            except ValueError:
                vat_rate = 0.0
        tax_category = _find_text(tax_cat, "ID") or "S"

        return {
            "invoice_number": _find_text(root, "ID"),
            "invoice_date": _normalize_date(_find_text(root, "IssueDate")),
            "currency": _find_text(root, "DocumentCurrencyCode") or "EUR",
            "buyer_reference": _find_text(root, "BuyerReference"),
            "vendor": _find_text(seller, "PartyLegalEntity", "RegistrationName") or _find_text(seller, "PartyName", "Name"),
            "vendor_vat_id": _find_text(seller, "PartyTaxScheme", "CompanyID"),
            "vendor_tax_number": "",
            "seller_contact_email": _find_text(seller, "Contact", "ElectronicMail"),
            "seller_contact_phone": _find_text(seller, "Contact", "Telephone"),
            "buyer_name": _find_text(buyer, "PartyLegalEntity", "RegistrationName") or _find_text(buyer, "PartyName", "Name"),
            "iban": (_find_text(root, "PaymentMeans", "PayeeFinancialAccount", "ID") or "").replace(" ", ""),
            "net_amount_cents": _parse_money_cents(_find_text(monetary, "TaxExclusiveAmount")),
            "vat_amount_cents": _parse_money_cents(_find_text(tax_total, "TaxAmount")),
            "gross_amount_cents": _parse_money_cents(
                _find_text(monetary, "TaxInclusiveAmount") or _find_text(monetary, "PayableAmount")
            ),
            "vat_rate": vat_rate,
            "tax_category": tax_category,
            "is_reverse_charge_13b": tax_category == "AE",
        }


class LocalOcrLlmExtractor:
    """Extracts fields from non-XML PDFs and scans using local OCR + Perfient Box local LLM ONLY."""

    def extract(self, raw_bytes: bytes, filename: str) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        doc_format = "image_ocr" if ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff"} else "pdf_ocr"
        text = ""
        if doc_format == "pdf_ocr":
            text = extract_pdf_text(raw_bytes)
        if not text.strip():
            text = self._run_local_ocr(raw_bytes, ext)

        # Deterministic regex baseline extraction with confidence scores
        fields, confidences = self._regex_extract(text)

        # Optional local-only LLM enrichment when text is available
        if text.strip():
            llm_fields = self._llm_enrich_local(text)
            if llm_fields:
                for key, val in llm_fields.items():
                    if key == "confidences" and isinstance(val, dict):
                        for ck, cv in val.items():
                            try:
                                confidences[ck] = max(confidences.get(ck, 0.0), min(1.0, float(cv)))
                            except (TypeError, ValueError):
                                pass
                    elif val not in (None, "") and not fields.get(key):
                        fields[key] = val
                        confidences.setdefault(key, 0.72)

        vals = [v for v in confidences.values() if v > 0]
        overall = round(sum(vals) / len(vals), 3) if vals else 0.0
        return {
            "doc_format": doc_format,
            "extracted_text": text[:8000],
            "extracted_fields": fields,
            "field_confidences": confidences,
            "overall_confidence": overall,
        }

    def _run_local_ocr(self, raw_bytes: bytes, ext: str) -> str:
        if ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            try:
                from PIL import Image
                import pytesseract

                img = Image.open(io.BytesIO(raw_bytes))
                return pytesseract.image_to_string(img, lang="deu+eng")
            except Exception:
                return ""
        return ""

    def _regex_extract(self, text: str) -> tuple[dict[str, Any], dict[str, float]]:
        fields: dict[str, Any] = {
            "vendor": "",
            "invoice_number": "",
            "invoice_date": None,
            "currency": "EUR",
            "net_amount_cents": None,
            "vat_amount_cents": None,
            "gross_amount_cents": None,
            "vat_rate": 0.0,
            "iban": "",
            "vendor_vat_id": "",
            "is_reverse_charge_13b": False,
        }
        conf: dict[str, float] = {k: 0.0 for k in fields}

        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
        if lines:
            fields["vendor"] = lines[0][:96]
            conf["vendor"] = 0.60

        m_inv = _INV_NO_RE.search(text or "")
        if m_inv:
            fields["invoice_number"] = m_inv.group(1)
            conf["invoice_number"] = 0.85

        m_dt = _DATE_ISO_RE.search(text or "")
        if m_dt:
            fields["invoice_date"] = m_dt.group(1)
            conf["invoice_date"] = 0.88
        else:
            m_de = _DATE_DE_RE.search(text or "")
            if m_de:
                fields["invoice_date"] = f"{m_de.group(3)}-{m_de.group(2)}-{m_de.group(1)}"
                conf["invoice_date"] = 0.88

        m_gross = _GROSS_LABEL_RE.search(text or "")
        if m_gross:
            fields["gross_amount_cents"] = _parse_money_cents(m_gross.group(1))
            conf["gross_amount_cents"] = 0.84

        m_net = _NET_LABEL_RE.search(text or "")
        if m_net:
            fields["net_amount_cents"] = _parse_money_cents(m_net.group(1))
            conf["net_amount_cents"] = 0.80

        m_vat = _VAT_LABEL_RE.search(text or "")
        if m_vat:
            if m_vat.group(1):
                fields["vat_rate"] = float(m_vat.group(1))
                conf["vat_rate"] = 0.86
            fields["vat_amount_cents"] = _parse_money_cents(m_vat.group(2))
            conf["vat_amount_cents"] = 0.78

        if _PARAGRAPH_13B_RE.search(text or ""):
            fields["is_reverse_charge_13b"] = True
            fields["vat_rate"] = 19.0
            conf["is_reverse_charge_13b"] = 0.90

        if not fields["vat_rate"] and not fields["is_reverse_charge_13b"]:
            if "19%" in (text or "") or "19 %" in (text or ""):
                fields["vat_rate"] = 19.0
                conf["vat_rate"] = 0.72
            elif "7%" in (text or "") or "7 %" in (text or ""):
                fields["vat_rate"] = 7.0
                conf["vat_rate"] = 0.72

        m_iban = _IBAN_RE.search(text or "")
        if m_iban:
            clean_iban = re.sub(r"\s+", "", m_iban.group(1))
            fields["iban"] = clean_iban
            conf["iban"] = 0.92 if validate_iban_checksum(clean_iban) else 0.45

        m_vatid = _VAT_ID_RE.search(text or "")
        if m_vatid:
            fields["vendor_vat_id"] = m_vatid.group(1).replace(" ", "")
            conf["vendor_vat_id"] = 0.86

        # Derive missing net/vat if gross and vat_rate exist
        if fields["gross_amount_cents"] and fields["net_amount_cents"] is None and not fields["is_reverse_charge_13b"]:
            rate = Decimal(str(fields["vat_rate"] or 0.0))
            if rate > 0:
                net = int((Decimal(fields["gross_amount_cents"]) / (Decimal("1") + rate / Decimal("100"))).quantize(Decimal("1")))
                fields["net_amount_cents"] = net
                fields["vat_amount_cents"] = fields["gross_amount_cents"] - net
                conf["net_amount_cents"] = 0.65
                conf["vat_amount_cents"] = 0.65
            else:
                fields["net_amount_cents"] = fields["gross_amount_cents"]
                fields["vat_amount_cents"] = 0

        return fields, conf

    def _llm_enrich_local(self, text: str) -> dict[str, Any] | None:
        if os.environ.get("BOOKKEEPER_DISABLE_LLM_PROBE") == "1":
            return None
        sys_prompt = (
            "Extract German invoice fields strictly as JSON with keys: "
            "vendor, invoice_number, invoice_date (YYYY-MM-DD), gross_amount_cents (int), "
            "net_amount_cents (int), vat_amount_cents (int), vat_rate (19/7/0), "
            "is_reverse_charge_13b (bool), iban, vendor_vat_id, confidences (dict of 0..1 floats)."
        )
        raw = call_local_llm_only(
            prompt=f"Invoice text:\n{text[:3500]}",
            system_prompt=sys_prompt,
            max_tokens=500,
            temperature=0.0,
            timeout=5.0,
        )
        if not raw:
            return None
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


def extract_email_invoice_attachments(raw_eml_bytes: bytes) -> list[tuple[str, str, bytes]]:
    """Extract PDF/XML/image invoice attachments from a raw RFC 822 email (reused with Communication Hub)."""
    msg = email.message_from_bytes(raw_eml_bytes)
    attachments: list[tuple[str, str, bytes]] = []
    for part in msg.walk():
        filename = part.get_filename()
        if not filename:
            continue
        ext = Path(filename).suffix.lower()
        if ext not in _DOC_EXTENSIONS:
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        ctype = part.get_content_type() or "application/octet-stream"
        attachments.append((Path(filename).name, ctype, bytes(payload)))
    return attachments


def collect_watch_folder_files(watch_dir: Path) -> list[Path]:
    """Safely enumerate invoice documents inside a scoped watch folder without path traversal."""
    root = watch_dir.resolve()
    if not root.is_dir():
        return []
    found: list[Path] = []
    for entry in sorted(root.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            entry.resolve().relative_to(root)
        except ValueError:
            continue
        if entry.suffix.lower() in _DOC_EXTENSIONS:
            found.append(entry)
    return found


def new_doc_id() -> str:
    return f"doc_{uuid.uuid4().hex[:12]}"
