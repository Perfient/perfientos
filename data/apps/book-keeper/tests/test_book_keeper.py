"""Comprehensive automated test suite for Perfient Book Keeper."""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from book_keeper.bank_feed import EBICSAdapter, FinTSAdapter  # noqa: E402
from book_keeper.doc_pipeline import call_local_llm_only  # noqa: E402
from book_keeper.ledger_store import compute_ustva_deadline  # noqa: E402
from book_keeper.models import (  # noqa: E402
    ApprovalDecision,
    GoBDError,
    GoBDIntegrityError,
    MandantCreate,
    OfflinePolicyError,
    ReversalRequest,
)
from book_keeper.postgres_ddl import (  # noqa: E402
    load_control_plane_ddl,
    render_mandant_schema_ddl,
    validate_mandant_identifiers,
)
from book_keeper.prebooking import PrebookingEngine  # noqa: E402
from book_keeper.service import BookKeeperService  # noqa: E402
from core.apps.manager import app_manager  # noqa: E402
from core.apps.scanner import AppSecurityScanner, SecurityStatus  # noqa: E402

SAMPLE_CAMT053_V08 = b"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
  <BkToCstmrStmt>
    <GrpHdr><MsgId>MSG-2026-001</MsgId><CreDtTm>2026-11-30T18:00:00Z</CreDtTm></GrpHdr>
    <Stmt>
      <Id>STMT-2026-11</Id>
      <Acct><Id><IBAN>DE89370400440532013000</IBAN></Id><Ccy>EUR</Ccy></Acct>
      <Bal>
        <Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="EUR">10000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>
      </Bal>
      <Bal>
        <Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="EUR">10881.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>
      </Bal>
      <Ntry>
        <Amt Ccy="EUR">1190.00</Amt>
        <CdtDbtInd>CRDT</CdtDbtInd>
        <BookgDt><Dt>2026-11-15</Dt></BookgDt>
        <ValDt><Dt>2026-11-15</Dt></ValDt>
        <BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RCDT</Cd><SubFmlyCd>ESCT</SubFmlyCd></Fmly></Domn></BkTxCd>
        <NtryDtls><TxDtls>
          <Amt Ccy="EUR">1190.00</Amt>
          <CdtDbtInd>CRDT</CdtDbtInd>
          <RltdPties>
            <Dbtr><Pty><Nm>Kunde Alpha GmbH</Nm></Pty></Dbtr>
            <DbtrAcct><Id><IBAN>DE44500105175407324931</IBAN></Id></DbtrAcct>
          </RltdPties>
          <RmtInf><Ustrd>Rechnung AR-2026-100</Ustrd></RmtInf>
        </TxDtls></NtryDtls>
      </Ntry>
      <Ntry>
        <Amt Ccy="EUR">309.00</Amt>
        <CdtDbtInd>DBIT</CdtDbtInd>
        <BookgDt><Dt>2026-11-20</Dt></BookgDt>
        <ValDt><Dt>2026-11-20</Dt></ValDt>
        <NtryDtls><TxDtls>
          <Amt Ccy="EUR">309.00</Amt>
          <CdtDbtInd>DBIT</CdtDbtInd>
          <RltdPties>
            <Cdtr><Pty><Nm>Beispiel Lieferant</Nm></Pty></Cdtr>
            <CdtrAcct><Id><IBAN>DE02120300000000202051</IBAN></Id></CdtrAcct>
          </RltdPties>
          <RmtInf><Ustrd>Ruecklastschrift Konto aufgeloest</Ustrd></RmtInf>
          <RtrInf><Rsn><Cd>AC04</Cd></Rsn><AddtlInf>Closed Account Number</AddtlInf></RtrInf>
        </TxDtls></NtryDtls>
      </Ntry>
    </Stmt>
  </BkToCstmrStmt>
</Document>
"""

SAMPLE_CAMT052_V08 = b"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.052.001.08">
  <BkToCstmrAcctRpt><Rpt>
    <Id>RPT-1</Id>
    <Acct><Id><IBAN>DE89370400440532013000</IBAN></Id><Ccy>EUR</Ccy></Acct>
    <Ntry>
      <Amt Ccy="EUR">49.90</Amt><CdtDbtInd>DBIT</CdtDbtInd>
      <BookgDt><Dt>2026-11-22</Dt></BookgDt>
      <NtryDtls><TxDtls>
        <RltdPties><Cdtr><Pty><Nm>Hetzner Online GmbH</Nm></Pty></Cdtr></RltdPties>
        <RmtInf><Ustrd>Server Hosting MCC:4816</Ustrd></RmtInf>
      </TxDtls></NtryDtls>
    </Ntry>
  </Rpt></BkToCstmrAcctRpt>
</Document>
"""

SAMPLE_MT940 = (
    ":20:STARTUMS\r\n"
    ":25:DE89370400440532013000\r\n"
    ":60F:C261101EUR5000,00\r\n"
    ":61:2611101110D119,00NTRF\r\n"
    ":86:166?20Telekom Rechnung 99?31DE44500105175407324931?32Deutsche Telekom AG\r\n"
    ":61:2611111111D55,00NDDT\r\n"
    ":86:109?20Ruecklastschrift AC04?32Kunde Beta\r\n"
    ":62F:C261111EUR4826,00\r\n"
).encode("latin-1")

SAMPLE_PAIN001 = b"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
  <CstmrCdtTrfInitn>
    <GrpHdr><MsgId>PAIN-1</MsgId><CreDtTm>2026-11-25T10:00:00Z</CreDtTm></GrpHdr>
    <PmtInf>
      <ReqdExctnDt><Dt>2026-11-26</Dt></ReqdExctnDt>
      <DbtrAcct><Id><IBAN>DE89370400440532013000</IBAN></Id></DbtrAcct>
      <CdtTrfTxInf>
        <PmtId><EndToEndId>E2E-1</EndToEndId></PmtId>
        <Amt><InstdAmt Ccy="EUR">250.00</InstdAmt></Amt>
        <Cdtr><Nm>Mietverwaltung GmbH</Nm></Cdtr>
        <CdtrAcct><Id><IBAN>DE44500105175407324931</IBAN></Id></CdtrAcct>
        <RmtInf><Ustrd>Nebenkosten Nov 2026</Ustrd></RmtInf>
      </CdtTrfTxInf>
    </PmtInf>
  </CstmrCdtTrfInitn>
</Document>
"""

SAMPLE_OFX = b"""OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKACCTFROM><ACCTID>DE89370400440532013000</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261118<TRNAMT>-89.50<FITID>OFX-1<NAME>Shell Station<MEMO>Kraftstoff MCC:5541</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

SAMPLE_CSV_DE = (
    "Auftragskonto;Buchungstag;Valutadatum;Beguenstigter/Zahlungspflichtiger;Kontonummer/IBAN;Verwendungszweck;Betrag;Waehrung;MCC\n"
    "DE89370400440532013000;12.11.2026;12.11.2026;Staples Deutschland;DE44500105175407324931;Buerobedarf;-119,00;EUR;5943\n"
).encode("utf-8")

SAMPLE_CII_XRECHNUNG = b"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocument>
    <ram:ID>RE-2026-0042</ram:ID>
    <ram:IssueDateTime><udt:DateTimeString format="102">20261115</udt:DateTimeString></ram:IssueDateTime>
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
    <ram:ApplicableHeaderTradeAgreement>
      <ram:BuyerReference>991-12345-67</ram:BuyerReference>
      <ram:SellerTradeParty>
        <ram:Name>CloudCorp GmbH</ram:Name>
        <ram:DefinedTradeContact>
          <ram:EmailURIUniversalCommunication><ram:URIID>billing@cloudcorp.de</ram:URIID></ram:EmailURIUniversalCommunication>
        </ram:DefinedTradeContact>
        <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">DE123456789</ram:ID></ram:SpecifiedTaxRegistration>
      </ram:SellerTradeParty>
      <ram:BuyerTradeParty><ram:Name>Muster GmbH</ram:Name></ram:BuyerTradeParty>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
      <ram:SpecifiedTradeSettlementPaymentMeans>
        <ram:PayeePartyCreditorFinancialAccount><ram:IBANID>DE89370400440532013000</ram:IBANID></ram:PayeePartyCreditorFinancialAccount>
      </ram:SpecifiedTradeSettlementPaymentMeans>
      <ram:ApplicableTradeTax>
        <ram:CategoryCode>S</ram:CategoryCode>
        <ram:RateApplicablePercent>19.00</ram:RateApplicablePercent>
      </ram:ApplicableTradeTax>
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:TaxBasisTotalAmount>1000.00</ram:TaxBasisTotalAmount>
        <ram:TaxTotalAmount currencyID="EUR">190.00</ram:TaxTotalAmount>
        <ram:GrandTotalAmount>1190.00</ram:GrandTotalAmount>
        <ram:DuePayableAmount>1190.00</ram:DuePayableAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>
"""

SAMPLE_UBL_13B = b"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>EU-2026-13B</cbc:ID>
  <cbc:IssueDate>2026-11-18</cbc:IssueDate>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cbc:BuyerReference>LEITWEG-01</cbc:BuyerReference>
  <cac:AccountingSupplierParty><cac:Party>
    <cac:PartyLegalEntity><cbc:RegistrationName>Dublin SaaS Ltd</cbc:RegistrationName></cac:PartyLegalEntity>
    <cac:PartyTaxScheme><cbc:CompanyID>IE1234567T</cbc:CompanyID></cac:PartyTaxScheme>
    <cac:Contact><cbc:ElectronicMail>ar@dublinsaas.example</cbc:ElectronicMail></cac:Contact>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cac:PartyLegalEntity><cbc:RegistrationName>Muster GmbH</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingCustomerParty>
  <cac:PaymentMeans><cac:PayeeFinancialAccount><cbc:ID>DE44500105175407324931</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="EUR">0.00</cbc:TaxAmount>
    <cac:TaxSubtotal><cac:TaxCategory><cbc:ID>AE</cbc:ID><cbc:Percent>0</cbc:Percent></cac:TaxCategory></cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="EUR">500.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="EUR">500.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="EUR">500.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>
"""


def _build_synthetic_zugferd_pdf(visible_gross_str: str, embedded_xml: bytes, *, embed: bool = True) -> bytes:
    """Create a real PDF using reportlab and optionally attach ZUGFeRD/Factur-X XML via PyPDF2."""
    from reportlab.pdfgen import canvas
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        from PyPDF2 import PdfReader, PdfWriter

    pdf_buf = io.BytesIO()
    c = canvas.Canvas(pdf_buf)
    c.drawString(72, 760, "CloudCorp GmbH")
    c.drawString(72, 740, "Rechnungsnummer: RE-2026-0042")
    c.drawString(72, 720, "Datum: 15.11.2026")
    c.drawString(72, 700, "USt-IdNr.: DE123456789")
    c.drawString(72, 680, "IBAN: DE89370400440532013000")
    c.drawString(72, 660, "Nettobetrag: 1.000,00 EUR")
    c.drawString(72, 640, "Umsatzsteuer 19%: 190,00 EUR")
    c.drawString(72, 620, f"Gesamtbetrag: {visible_gross_str} EUR")
    c.save()

    reader = PdfReader(io.BytesIO(pdf_buf.getvalue()))
    writer = PdfWriter()
    for p in reader.pages:
        writer.add_page(p)
    if embed:
        writer.add_attachment("factur-x.xml", embedded_xml)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture()
def bk_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BookKeeperService:
    monkeypatch.setenv("BOOKKEEPER_DISABLE_LLM_PROBE", "1")
    svc = BookKeeperService(
        base_dir=tmp_path / "state",
        vault_root=tmp_path / "vault",
        watch_root=tmp_path / "watch",
        export_root=tmp_path / "exports",
    )
    svc.key_manager.initialize("Kanzlei!2026Recovery")
    return svc


# ------------------------------------------------------------------
# 1. PerfientOS Security Scanner, Mounting & Discovery
# ------------------------------------------------------------------


def test_security_scan_100_and_app_mounting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    report = AppSecurityScanner.scan_package(APP_DIR)
    assert report.status == SecurityStatus.VERIFIED, f"Hazards: {report.hazards}"
    assert report.score == 100, f"Expected 100, got {report.score}: {report.hazards}"
    assert len(report.hazards) == 0

    app = FastAPI()
    app_manager.mount_installed_apps(app)
    mod = app_manager.get_app_module("book-keeper")
    assert mod is not None

    monkeypatch.setattr(mod.sdk.auth, "require_user", lambda request: "steuerberater_1")
    monkeypatch.setattr(
        mod,
        "service",
        BookKeeperService(
            base_dir=tmp_path / "api_state",
            vault_root=tmp_path / "api_vault",
            watch_root=tmp_path / "api_watch",
            export_root=tmp_path / "api_exports",
        ),
    )

    client = TestClient(app)
    ui = client.get("/apps/book-keeper/")
    assert ui.status_code == 200
    assert "Perfient Book Keeper" in ui.text
    assert "StBerG-Hinweis" in ui.text

    st = client.get("/api/book-keeper/status")
    assert st.status_code == 200
    assert st.json()["offline_only"] is True

    pkg = app_manager.get_app("book-keeper")
    assert pkg is not None
    assert pkg.manifest.entrypoints.compose == "docker-compose.yml"
    assert any(a["id"] == "buchhaltungs-assistent" for a in pkg.agents)
    assert any(c["id"] == "bookkeeper-mcp" for c in pkg.connectors)
    assert any(w["id"] == "daily-prebooking-pipeline" for w in pkg.workflows)


# ------------------------------------------------------------------
# 2. Crypto Isolation, Raw Vaulting, Tamper Detection & PostgreSQL DDL
# ------------------------------------------------------------------


def test_per_mandant_dek_isolation_and_vault_tamper_detection(bk_service: BookKeeperService):
    m1 = bk_service.create_mandant(
        MandantCreate(slug="alpha_gmbh", name="Alpha GmbH", mandantennummer="10001", chart_of_accounts="SKR03")
    )
    m2 = bk_service.create_mandant(
        MandantCreate(slug="beta_gmbh", name="Beta GmbH", mandantennummer="10002", chart_of_accounts="SKR04")
    )

    raw_bytes = b"SENSITIVE_INVOICE_CONTENT_ALPHA"
    expected_sha = hashlib.sha256(raw_bytes).hexdigest()
    doc = bk_service.ingest_document(mandant_id=m1.mandant_id, raw_bytes=raw_bytes, filename="alpha.xml" if False else "alpha.pdf")
    assert doc.raw_sha256 == expected_sha

    # Verify Beta's DEK CANNOT decrypt Alpha's vault object
    dek_beta, _ = bk_service.get_mandant_dek(m2.mandant_id)
    dek_alpha, _ = bk_service.get_mandant_dek(m1.mandant_id)
    v_obj, plain = bk_service.vault.read_raw(
        ledger_store=bk_service.ledger, mandant_id=m1.mandant_id, dek=dek_alpha, object_id=doc.vault_object_id
    )
    assert plain == raw_bytes
    with pytest.raises(GoBDIntegrityError):
        bk_service.vault.read_raw(
            ledger_store=bk_service.ledger, mandant_id=m1.mandant_id, dek=dek_beta, object_id=doc.vault_object_id
        )

    # Flip 1 byte in encrypted file on disk -> must fail AES-GCM authentication
    enc_file = bk_service.vault_root / v_obj.encrypted_path
    data = bytearray(enc_file.read_bytes())
    data[-1] ^= 0xFF
    enc_file.chmod(0o600)
    enc_file.write_bytes(bytes(data))
    verify = bk_service.vault.verify_object(
        ledger_store=bk_service.ledger, mandant_id=m1.mandant_id, dek=dek_alpha, object_id=doc.vault_object_id
    )
    assert verify["valid"] is False

    # Verify PostgreSQL DDL rendering & identifier validation
    ctrl_ddl = load_control_plane_ddl()
    assert "bookkeeper_control.mandanten" in ctrl_ddl
    assert "provision_mandant_schema" in ctrl_ddl
    schema, role = validate_mandant_identifiers("alpha-gmbh")
    assert schema == "mandant_alpha_gmbh"
    assert role == "role_mandant_alpha_gmbh"
    rendered = render_mandant_schema_ddl(schema)
    assert "trg_journal_entry_locked_immutable" in rendered
    assert "trg_gobd_vault_immutable" in rendered
    assert "trg_audit_events_immutable" in rendered
    assert "{{SCHEMA_NAME}}" not in rendered
    with pytest.raises(ValueError):
        validate_mandant_identifiers("bad; DROP TABLE users;--")


# ------------------------------------------------------------------
# 3. Universal Bank Feed Parsing, Return Codes & FinTS/EBICS Raw Vaulting
# ------------------------------------------------------------------


def test_bank_feed_camt_v08_mt940_pain_ofx_csv_and_adapters(tmp_path: Path):
    fints_raw_payloads = [SAMPLE_CAMT053_V08]

    class _FakeFinTSClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_sepa_accounts(self):
            return [type("Acct", (), {"iban": "DE89370400440532013000"})()]

        def get_transactions_xml(self, acct, start, end):
            return fints_raw_payloads, []

    class _FakeEbicsClient:
        def __init__(self, **kwargs):
            pass

        def download(self, order):
            assert order == "C52"
            return SAMPLE_CAMT052_V08

    svc = BookKeeperService(
        base_dir=tmp_path / "b_state",
        vault_root=tmp_path / "b_vault",
        fints_adapter=FinTSAdapter(client_factory=_FakeFinTSClient),
        ebics_adapter=EBICSAdapter(transport_factory=_FakeEbicsClient),
    )
    svc.key_manager.initialize("BankPass!2026")
    m = svc.create_mandant(MandantCreate(slug="bank_co", name="Bank Co", mandantennummer="20001"))

    # FinTS 3.0 sync vaults untouched raw payload before parsing
    c_fints = svc.ledger.save_bank_connection(
        {"mandant_id": m.mandant_id, "protocol": "fints", "label": "Sparkasse", "endpoint_url": "https://fints.local", "bank_code": "37040044", "user_id": "u1", "iban": "DE89370400440532013000", "secret_key_ref": "k1"}
    )
    stmts = svc.sync_fints_connection(mandant_id=m.mandant_id, connection_id=c_fints["connection_id"], pin="0000")
    assert len(stmts) == 1
    assert stmts[0].message_type == "camt.053.001.08"
    assert stmts[0].raw_sha256 == hashlib.sha256(SAMPLE_CAMT053_V08).hexdigest()
    assert stmts[0].opening_balance_cents == 1000000
    assert stmts[0].closing_balance_cents == 1088100
    ac04 = next(t for t in stmts[0].transactions if t.return_reason_code == "AC04")
    assert ac04.amount_cents == 30900
    assert ac04.return_additional_info == "Closed Account Number"

    # EBICS C52 sync
    c_ebics = svc.ledger.save_bank_connection(
        {"mandant_id": m.mandant_id, "protocol": "ebics", "label": "EBICS Corp", "endpoint_url": "https://ebics.local", "host_id": "H1", "partner_id": "P1", "user_id": "U1", "secret_key_ref": "k2"}
    )
    eb_stmt = svc.sync_ebics_connection(mandant_id=m.mandant_id, connection_id=c_ebics["connection_id"], passphrase="pw", order_type="C52")
    assert eb_stmt.message_type == "camt.052.001.08"
    assert eb_stmt.transactions[0].mcc == "4816"

    # MT940, PAIN.001, OFX, German CSV
    s_mt = svc.ingest_bank_statement(mandant_id=m.mandant_id, raw_bytes=SAMPLE_MT940, filename="umsatz.sta")
    assert len(s_mt.transactions) == 2
    assert any(t.return_reason_code == "AC04" for t in s_mt.transactions)

    s_pain = svc.ingest_bank_statement(mandant_id=m.mandant_id, raw_bytes=SAMPLE_PAIN001, filename="sepa.xml")
    assert s_pain.transactions[0].amount_cents == 25000

    s_ofx = svc.ingest_bank_statement(mandant_id=m.mandant_id, raw_bytes=SAMPLE_OFX, filename="bank.ofx")
    assert s_ofx.transactions[0].mcc == "5541"

    s_csv = svc.ingest_bank_statement(mandant_id=m.mandant_id, raw_bytes=SAMPLE_CSV_DE, filename="export.csv")
    assert s_csv.transactions[0].amount_cents == 11900
    assert s_csv.transactions[0].mcc == "5943"


# ------------------------------------------------------------------
# 4. E-Invoice EN 16931 / BR-DE, ZUGFeRD Mismatch & Offline LLM Policy
# ------------------------------------------------------------------


def test_einvoice_validation_mismatch_detection_and_offline_guard(bk_service: BookKeeperService):
    m = bk_service.create_mandant(MandantCreate(slug="inv_co", name="Invoice Co", mandantennummer="30001"))

    # Standalone XRechnung CII -> OCR skipped, valid EN 16931 + BR-DE
    d_cii = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=SAMPLE_CII_XRECHNUNG, filename="xr.xml")
    assert d_cii.doc_format == "xrechnung_cii"
    assert d_cii.ocr_skipped is True
    assert d_cii.en16931_valid is True
    assert d_cii.br_de_valid is True
    assert d_cii.extracted_fields["gross_amount_cents"] == 119000

    # UBL § 13b UStG reverse charge
    d_13b = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=SAMPLE_UBL_13B, filename="ubl_13b.xml")
    assert d_13b.extracted_fields["is_reverse_charge_13b"] is True
    je_13b = bk_service.prebook_document(m.mandant_id, d_13b.doc_id)
    assert je_13b.datev_tax_key == "94"
    assert je_13b.debit_account == "3123"

    # Matching hybrid ZUGFeRD PDF/A-3 -> ocr_skipped=True, no mismatch
    ok_pdf = _build_synthetic_zugferd_pdf("1.190,00", SAMPLE_CII_XRECHNUNG, embed=True)
    d_ok = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=ok_pdf, filename="zugferd_ok.pdf")
    assert d_ok.doc_format == "zugferd"
    assert d_ok.ocr_skipped is True
    assert d_ok.pdf_xml_mismatch is False

    # Tampered/mismatched hybrid ZUGFeRD PDF (visible 2.500,00 vs XML 1.190,00)
    bad_pdf = _build_synthetic_zugferd_pdf("2.500,00", SAMPLE_CII_XRECHNUNG, embed=True)
    d_bad = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=bad_pdf, filename="zugferd_mismatch.pdf")
    assert d_bad.pdf_xml_mismatch is True
    assert d_bad.pdf_visible_gross_cents == 250000
    assert d_bad.xml_gross_cents == 119000
    assert d_bad.overall_confidence <= 0.35
    assert any(i.code == "PDF_XML_TOTAL_MISMATCH" for i in d_bad.validation_issues)

    # Approval MUST be blocked until human explicitly acknowledges mismatch
    je_bad = bk_service.prebook_document(m.mandant_id, d_bad.doc_id)
    assert je_bad.requires_mismatch_review is True
    with pytest.raises(GoBDError):
        bk_service.approve_entry(
            mandant_id=m.mandant_id,
            entry_id=je_bad.entry_id,
            decision=ApprovalDecision(acknowledge_mismatch=False),
            actor="stb",
        )

    # Non-XML PDF uses text/OCR extractor with per-field confidence
    plain_pdf = _build_synthetic_zugferd_pdf("1.190,00", b"", embed=False)
    d_plain = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=plain_pdf, filename="scan.pdf")
    assert d_plain.doc_format == "pdf_ocr"
    assert d_plain.ocr_skipped is False
    assert d_plain.extracted_fields["gross_amount_cents"] == 119000
    assert d_plain.field_confidences["iban"] > 0.8

    # Offline LLM guard refuses any external cloud host
    with pytest.raises(OfflinePolicyError):
        call_local_llm_only(prompt="test", system_prompt="sys", endpoint_url="https://api.openai.com/v1/chat/completions")


# ------------------------------------------------------------------
# 5. Rules-First SKR03/SKR04 Drafts & Versioned Override Learning
# ------------------------------------------------------------------


def test_rules_first_prebooking_and_versioned_override_learning(tmp_path: Path):
    llm_calls = {"count": 0}

    def _fake_local_llm(**kwargs):
        llm_calls["count"] += 1
        return json.dumps({
            "debit_account": "4980",
            "credit_account": "1600",
            "datev_tax_key": "9",
            "confidence": 0.65,
            "booking_text": "LLM Draft",
        })

    svc = BookKeeperService(
        base_dir=tmp_path / "pb_state",
        vault_root=tmp_path / "pb_vault",
        prebooking_engine=PrebookingEngine(ChartOfAccountsRegistryProxy(), local_llm_fn=_fake_local_llm),
    )
    svc.key_manager.initialize("Prebook!2026")
    m3 = svc.create_mandant(MandantCreate(slug="skr03_co", name="SKR03 Co", mandantennummer="40001", chart_of_accounts="SKR03"))
    m4 = svc.create_mandant(MandantCreate(slug="skr04_co", name="SKR04 Co", mandantennummer="40002", chart_of_accounts="SKR04"))

    # First CloudCorp invoice -> SKR03 seeded keyword -> 4806 / 1600 BU 9 (LLM NOT called)
    doc1 = svc.ingest_document(mandant_id=m3.mandant_id, raw_bytes=SAMPLE_CII_XRECHNUNG, filename="c1.xml")
    je1 = svc.prebook_document(m3.mandant_id, doc1.doc_id)
    assert je1.debit_account == "4806"
    assert je1.credit_account == "1600"
    assert je1.status == "pending_approval"
    assert je1.is_locked is False
    assert llm_calls["count"] == 0

    # SKR04 equivalent -> 6815 / 3300 BU 9
    doc4 = svc.ingest_document(mandant_id=m4.mandant_id, raw_bytes=SAMPLE_CII_XRECHNUNG, filename="c4.xml")
    je4 = svc.prebook_document(m4.mandant_id, doc4.doc_id)
    assert je4.debit_account == "6815"
    assert je4.credit_account == "3300"

    # Human advisor overrides 4806 -> 4925 -> creates deterministic rule v1
    res1 = svc.approve_entry(
        mandant_id=m3.mandant_id,
        entry_id=je1.entry_id,
        decision=ApprovalDecision(debit_account="4925", credit_account="1600", datev_tax_key="9", save_override_rule=True),
        actor="stb_mueller",
    )
    assert res1["learned_rule"] is not None
    assert res1["learned_rule"]["version"] == 1
    assert res1["learned_rule"]["debit_account"] == "4925"

    # Second invoice uses v1 deterministically
    je2 = svc.prebook_document(m3.mandant_id, doc1.doc_id)
    assert je2.proposal_source == "mandant_rule"
    assert je2.debit_account == "4925"
    assert llm_calls["count"] == 0

    # Second override 4925 -> 4930 -> creates v2 and supersedes v1
    res2 = svc.approve_entry(
        mandant_id=m3.mandant_id,
        entry_id=je2.entry_id,
        decision=ApprovalDecision(debit_account="4930", credit_account="1600", datev_tax_key="9", save_override_rule=True),
        actor="stb_mueller",
    )
    assert res2["learned_rule"]["version"] == 2
    assert res2["learned_rule"]["rule_family_id"] == res1["learned_rule"]["rule_family_id"]
    all_rules = svc.ledger.list_rules(m3.mandant_id, active_only=False)
    v1 = next(r for r in all_rules if r.version == 1)
    assert v1.is_active is False
    assert v1.superseded_by_rule_id == res2["learned_rule"]["rule_id"]


def ChartOfAccountsRegistryProxy():
    from book_keeper.chart_of_accounts import ChartOfAccountsRegistry
    return ChartOfAccountsRegistry()


# ------------------------------------------------------------------
# 6. Festschreibung Immutability, Reversals & Hash Chain Verification
# ------------------------------------------------------------------


def test_festschreibung_immutability_reversals_and_datev_extf(bk_service: BookKeeperService):
    # UStVA deadlines: Jan 2024 (leap year) -> Feb 29, Dec 2026 -> Jan 31, 2027
    assert compute_ustva_deadline(2024, 1) == date(2024, 2, 29)
    assert compute_ustva_deadline(2026, 12) == date(2027, 1, 31)

    m = bk_service.create_mandant(
        MandantCreate(slug="gobd_gmbh", name="GoBD GmbH", beraternummer="54321", mandantennummer="90001", chart_of_accounts="SKR03")
    )
    doc = bk_service.ingest_document(mandant_id=m.mandant_id, raw_bytes=SAMPLE_CII_XRECHNUNG, filename="re_0042.xml")
    je = bk_service.prebook_document(m.mandant_id, doc.doc_id)

    # Cannot lock batch while pending_approval entries remain
    with pytest.raises(GoBDError):
        bk_service.lock_batch(mandant_id=m.mandant_id, batch_id=je.posting_batch_id, actor="stb")

    bk_service.approve_entry(mandant_id=m.mandant_id, entry_id=je.entry_id, decision=ApprovalDecision(), actor="stb")
    locked_batch = bk_service.lock_batch(mandant_id=m.mandant_id, batch_id=je.posting_batch_id, actor="stb")
    assert locked_batch.status == "locked"
    assert locked_batch.batch_hash

    # Verify DB-level triggers block direct SQL UPDATE/DELETE on locked entries, lines, batches, vault & audit
    db_path = bk_service.ledger.mandant_db_path(m.mandant_id)
    with sqlite3.connect(str(db_path)) as conn:
        for sql in [
            f"UPDATE journal_entries SET booking_text = 'TAMPER' WHERE entry_id = '{je.entry_id}'",
            f"DELETE FROM journal_entries WHERE entry_id = '{je.entry_id}'",
            f"UPDATE journal_entry_lines SET amount_cents = 1 WHERE entry_id = '{je.entry_id}'",
            f"UPDATE posting_batches SET description = 'TAMPER' WHERE batch_id = '{locked_batch.batch_id}'",
            "DELETE FROM gobd_vault_objects",
            "UPDATE audit_events SET action = 'TAMPER'",
            "DELETE FROM audit_events",
        ]:
            with pytest.raises(sqlite3.IntegrityError, match="GoBD violation"):
                conn.execute(sql)

    # Correction ONLY via Generalumkehrbuchung reversal entry linked to original
    rev = bk_service.reverse_entry(
        mandant_id=m.mandant_id,
        entry_id=je.entry_id,
        req=ReversalRequest(reason="Doppelbuchung korrigiert"),
        actor="stb",
    )
    assert rev.is_reversal is True
    assert rev.reverses_entry_id == je.entry_id
    assert rev.debit_account == je.credit_account
    assert rev.credit_account == je.debit_account
    assert rev.document_sha256 == je.document_sha256

    # GoBD SHA-256 hash chains must be 100% intact
    integrity = bk_service.verify_gobd_integrity(m.mandant_id)
    assert integrity["valid"] is True
    assert integrity["locked_entries_checked"] == 1
    assert integrity["audit_events_checked"] >= 4

    # DATEV EXTF v700 CSV & ZIP export verification
    csv_name, csv_bytes = bk_service.export_datev_csv(m.mandant_id, locked_batch.batch_id, actor="stb")
    assert csv_name == "EXTF_54321_90001_202611.csv"
    text = csv_bytes.decode("utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    header = lines[0].split(";")
    assert header[0] == '"EXTF"'
    assert header[1] == "700"
    assert header[10] == "54321"   # Beraternummer
    assert header[11] == "90001"   # Mandantennummer
    assert header[20] == "1"       # Festschreibekennzeichen = 1 (locked)
    assert "1190,00" in lines[2]
    assert "1511" in lines[2]      # DDMM Belegdatum
    assert 'BEDI "' in lines[2]

    # Reversal entry uses Generalumkehr BU key (29 for BU 9)
    rev_csv = bk_service.export_datev_csv(m.mandant_id, rev.posting_batch_id, actor="stb")[1].decode("utf-8-sig")
    assert '"29"' in rev_csv
    assert '"H"' in rev_csv

    # ZIP includes CSV + decrypted receipt image + manifest
    zip_name, zip_bytes = bk_service.export_datev_zip(m.mandant_id, locked_batch.batch_id, actor="stb")
    assert zip_name.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert csv_name in names
        assert "manifest.json" in names
        assert any(n.startswith("belege/") and n.endswith("re_0042.xml") for n in names)

    # UStVA summary & XML draft
    ustva = bk_service.get_ustva(m.mandant_id, 2026, 11)
    assert ustva["requires_human_signoff"] is True
    assert ustva["kennzahlen"]["Kz66_input_vat_cents"] == 19000
    assert "<ElsterUstvaDraft" in ustva["draft_xml"]


# ------------------------------------------------------------------
# 7. MCP Read & Draft-Only Enforcement
# ------------------------------------------------------------------


def test_mcp_read_and_draft_only_blocks_approval_and_locking(bk_service: BookKeeperService):
    m = bk_service.create_mandant(MandantCreate(slug="mcp_co", name="MCP Co", mandantennummer="70001"))

    init_r = bk_service.mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_r["result"]["serverInfo"]["name"] == "perfient-book-keeper-mcp"

    tools_r = bk_service.mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tool_names = [t["name"] for t in tools_r["result"]["tools"]]
    assert "create_draft_entry" in tool_names
    assert "approve_entry" not in tool_names
    assert "lock_batch" not in tool_names

    draft_r = bk_service.mcp.handle_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "create_draft_entry",
            "arguments": {
                "mandant_id": m.mandant_id,
                "entry_date": "2026-11-28",
                "booking_text": "MCP Draft Entry",
                "gross_amount_cents": 11900,
                "debit_account": "4930",
                "credit_account": "1600",
                "datev_tax_key": "9",
            },
        },
    })
    created = draft_r["result"]["content"][0]["json"]
    assert created["status"] == "pending_approval"
    assert created["is_locked"] is False
    assert created["proposal_source"] == "mcp_draft"

    # Attempt forbidden actions -> MUST return JSON-RPC -32003 and log audit event
    for forbidden in ("approve_entry", "lock_batch", "reverse_entry", "delete_entry", "submit_elster"):
        bad = bk_service.mcp.handle_request({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": forbidden, "arguments": {"mandant_id": m.mandant_id}},
        })
        assert bad["error"]["code"] == -32003
        assert "StBerG" in bad["error"]["message"]

    aud = bk_service.ledger.list_audit_events(m.mandant_id)
    assert any(e.action == "MCP_FORBIDDEN_ACTION_BLOCKED" for e in aud)


# ------------------------------------------------------------------
# 8. Communication Hub IMAP Discovery & File Manager Watch Folders
# ------------------------------------------------------------------


def test_imap_and_watch_folder_discovery_and_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import types
    import core.apps.files_policy as fm_policy

    monkeypatch.setenv("BOOKKEEPER_DISABLE_LLM_PROBE", "1")
    app = FastAPI()
    app_manager.mount_installed_apps(app)
    mod = app_manager.get_app_module("book-keeper")
    assert mod is not None

    watch_root = tmp_path / "watch"
    fm_root = tmp_path / "file_manager_root"
    invoices_dir = fm_root / "Mandanten" / "Alpha" / "Belege"
    invoices_dir.mkdir(parents=True, exist_ok=True)
    (invoices_dir / "re_0042.xml").write_bytes(SAMPLE_CII_XRECHNUNG)
    box_drop = watch_root / "alpha_co"
    box_drop.mkdir(parents=True, exist_ok=True)
    (box_drop / "ubl_13b.xml").write_bytes(SAMPLE_UBL_13B)

    svc = BookKeeperService(
        base_dir=tmp_path / "cfg_state",
        vault_root=tmp_path / "cfg_vault",
        watch_root=watch_root,
        export_root=tmp_path / "cfg_exports",
    )
    svc.key_manager.initialize("ConfigPass!2026")
    monkeypatch.setattr(mod, "service", svc)
    monkeypatch.setattr(mod.sdk.auth, "require_user", lambda request: "steuerberater_1")

    # Mock Communication Hub accounts (including password field that must NEVER leak)
    fake_comm = types.SimpleNamespace(
        list_email_accounts_direct=lambda: {
            "accounts": [
                {
                    "id": "kanzlei-imap-1",
                    "label": "Kanzlei Rechnungseingang",
                    "sender_email": "belege@kanzlei.local",
                    "provider": "postfix",
                    "imap_hostname": "mail.kanzlei.local",
                    "imap_port": 993,
                    "imap_use_ssl": True,
                    "imap_folder": "Rechnungen",
                    "is_default": True,
                    "password": "******",
                }
            ]
        }
    )
    orig_get_mod = app_manager.get_app_module

    def _patched_get_mod(app_id, *args, **kwargs):
        if app_id == "communication-hub":
            return fake_comm
        return orig_get_mod(app_id, *args, **kwargs)

    monkeypatch.setattr(app_manager, "get_app_module", _patched_get_mod)

    # Mock File Manager policy root
    root_obj = fm_policy.FileManagerRoot(
        key="/data",
        label="Storage",
        fs_path=fm_root,
        writable=False,
        is_os=False,
        is_data_dir=True,
    )

    def _fake_resolve(raw_path=".", *, require_write=False):
        rel = str(raw_path or ".").strip().strip("/")
        if rel in {"", ".", "data"}:
            return fm_policy.ResolvedFileManagerPath(
                fs_path=fm_root,
                virtual_path=".",
                parent=None,
                writable=False,
                is_virtual_root=False,
                is_root_entry=True,
                root_label="Storage",
                root=root_obj,
                breadcrumbs=[{"label": "Storage", "path": "."}],
                roots=[root_obj],
            )
        target = (fm_root / rel).resolve()
        if not target.is_relative_to(fm_root.resolve()):
            raise ValueError("Path outside root.")
        return fm_policy.ResolvedFileManagerPath(
            fs_path=target,
            virtual_path=rel,
            parent=".",
            writable=False,
            is_virtual_root=False,
            is_root_entry=False,
            root_label="Storage",
            root=root_obj,
            breadcrumbs=[{"label": "Storage", "path": "."}],
            roots=[root_obj],
        )

    monkeypatch.setattr(fm_policy, "resolve_file_manager_path", _fake_resolve)

    client = TestClient(app)

    # 1. Discover Communication Hub IMAP accounts without leaking secrets
    r_imap = client.get("/api/book-keeper/integrations/imap-accounts")
    assert r_imap.status_code == 200
    imap_data = r_imap.json()
    assert imap_data["available"] is True
    assert len(imap_data["accounts"]) == 1
    assert imap_data["accounts"][0]["id"] == "kanzlei-imap-1"
    assert imap_data["accounts"][0]["imap_configured"] is True
    assert "password" not in imap_data["accounts"][0]

    # 2. Browse File Manager folders safely
    r_folders = client.get("/api/book-keeper/integrations/folders?path=.")
    assert r_folders.status_code == 200
    assert any(f["name"] == "Mandanten" for f in r_folders.json()["folders"])

    # 3. Create Mandant and verify ingestion-config update + path traversal rejection
    m_res = client.post(
        "/api/book-keeper/mandanten",
        json={"slug": "alpha_co", "name": "Alpha Co", "mandantennummer": "80001"},
    )
    assert m_res.status_code == 201
    mid = m_res.json()["mandant_id"]

    bad_cfg = client.put(
        f"/api/book-keeper/mandanten/{mid}/ingestion-config",
        json={"watch_folders": ["Mandanten/../secret"]},
    )
    assert bad_cfg.status_code == 400

    ok_cfg = client.put(
        f"/api/book-keeper/mandanten/{mid}/ingestion-config",
        json={
            "imap_account_id": "kanzlei-imap-1",
            "imap_folder": "Rechnungen",
            "watch_folders": [str(box_drop), "Mandanten/Alpha/Belege"],
        },
    )
    assert ok_cfg.status_code == 200
    updated_m = ok_cfg.json()
    assert updated_m["imap_account_id"] == "kanzlei-imap-1"
    assert updated_m["imap_folder"] == "Rechnungen"
    assert len(updated_m["watch_folders"]) == 2

    # 4. Scan configured folders: ingests both; File Manager file stays untouched & deduplicates on re-scan
    scan1 = client.post(f"/api/book-keeper/mandanten/{mid}/documents/scan-watch-folder")
    assert scan1.status_code == 200
    assert len(scan1.json()["ingested"]) == 2
    assert (invoices_dir / "re_0042.xml").is_file()  # read-only File Manager file NOT moved
    assert (box_drop / ".ingested" / "ubl_13b.xml").is_file()  # watch_root file archived to .ingested/

    scan2 = client.post(f"/api/book-keeper/mandanten/{mid}/documents/scan-watch-folder")
    assert scan2.status_code == 200
    assert len(scan2.json()["ingested"]) == 0
    assert scan2.json()["skipped_duplicates"] == 1

    # 5. Confirm sync-imap returns clear 400 when Communication Hub has no configured accounts
    monkeypatch.setattr(
        fake_comm,
        "list_email_accounts_direct",
        lambda: {"accounts": []},
    )
    no_acct = client.post(f"/api/book-keeper/mandanten/{mid}/documents/sync-imap", json={"limit": 5})
    assert no_acct.status_code == 400
    assert "IMAP" in no_acct.json()["detail"]
