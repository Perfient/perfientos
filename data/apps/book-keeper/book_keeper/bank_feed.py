"""Universal Bank Feed Service: canonical ISO 20022 CAMT v08, FinTS 3.0, EBICS, and manual parsers.

Raw-first GoBD guarantee: every ingestion method vaults unmodified raw payloads BEFORE parsing.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from book_keeper.models import CanonicalBankStatement, CanonicalBankTransaction

try:
    import pypdf as _pdf_lib
except ImportError:
    try:
        import PyPDF2 as _pdf_lib  # type: ignore[no-redef]
    except ImportError:
        _pdf_lib = None  # type: ignore[assignment]

_RETURN_CODE_RE = re.compile(r"\b(AC01|AC04|AC06|AG01|AM04|AM05|BE01|DNOR|FF01|MD01|MD02|MD06|MD07|MS02|MS03|RC01|RR01|RR02|RR03|RR04|SL01|TM01)\b")
_MCC_RE = re.compile(r"\bMCC[:\s-]?(\d{4})\b", re.IGNORECASE)
_IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}[A-Z0-9]{11,30})\b")


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _local(child.tag) == name:
            return child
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


def _parse_amount_cents(raw: str) -> int:
    text = (raw or "").strip().replace("\u00a0", "").replace(" ", "").replace("€", "").replace("EUR", "")
    if not text:
        return 0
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
        return 0


def _parse_date_iso(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return date.today().isoformat()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y%m%d", "%y%m%d"):
        try:
            return datetime.strptime(text[:10] if "-" in text or "." in text else text[:len(fmt) + 2], fmt).date().isoformat()
        except ValueError:
            continue
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    m2 = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})", text)
    if m2:
        return f"{m2.group(3)}-{m2.group(2)}-{m2.group(1)}"
    return date.today().isoformat()


def _extract_return_code(text: str) -> str | None:
    if not text:
        return None
    m = _RETURN_CODE_RE.search(text.upper())
    return m.group(1) if m else None


def _extract_mcc(text: str) -> str | None:
    if not text:
        return None
    m = _MCC_RE.search(text)
    return m.group(1) if m else None


def _detect_format(raw_bytes: bytes, filename: str) -> str:
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    head = raw_bytes[:2048].decode("utf-8", errors="ignore").lstrip()
    if head.startswith("<?xml") or head.startswith("<Document") or "<BkToCstmr" in head or "<CstmrCdtTrfInitn" in head:
        if "camt.052" in head or "BkToCstmrAcctRpt" in head:
            return "camt052"
        if "camt.054" in head or "BkToCstmrDbtCdtNtfctn" in head:
            return "camt054"
        if "pain.001" in head or "CstmrCdtTrfInitn" in head:
            return "pain001"
        return "camt053"
    if "OFXHEADER" in head or "<OFX>" in head:
        return "ofx"
    if raw_bytes.startswith(b"%PDF") or ext == "pdf":
        return "pdf"
    if ext in {"sta", "mt940", "mt942"} or (":20:" in head and ":60" in head) or (":61:" in head):
        return "mt940"
    if ext == "csv" or (";" in head and "\n" in head):
        return "csv"
    return "camt053" if ext == "xml" else "csv"


class BankStatementNormalizer:
    """Normalizes CAMT.052/053/054 (v02..v08), MT940/MT942, PAIN.001, OFX, CSV, and PDF into CAMT v08."""

    def parse(
        self,
        raw_bytes: bytes,
        *,
        filename: str,
        vault_object_id: str,
        raw_sha256: str,
        format_hint: str | None = None,
    ) -> CanonicalBankStatement:
        fmt = (format_hint or "").lower().strip() or _detect_format(raw_bytes, filename)
        if fmt in {"camt052", "camt053", "camt054", "camt"}:
            return self._parse_camt(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256, fmt_hint=fmt)
        if fmt in {"mt940", "mt942", "sta", "vmk"}:
            return self._parse_mt940(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256, fmt_hint=fmt)
        if fmt == "pain001":
            return self._parse_pain001(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256)
        if fmt in {"ofx", "qfx"}:
            return self._parse_ofx(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256)
        if fmt == "pdf":
            return self._parse_pdf(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256)
        return self._parse_csv(raw_bytes, vault_object_id=vault_object_id, raw_sha256=raw_sha256)

    def _parse_camt(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
        fmt_hint: str,
    ) -> CanonicalBankStatement:
        root = ET.fromstring(raw_bytes)
        msg_container = _find_child(root, "BkToCstmrStmt")
        if msg_container is None:
            msg_container = _find_child(root, "BkToCstmrAcctRpt")
        if msg_container is None:
            msg_container = _find_child(root, "BkToCstmrDbtCdtNtfctn")
        if msg_container is None:
            msg_container = root
        root_tag = _local(msg_container.tag)
        if root_tag == "BkToCstmrAcctRpt" or fmt_hint == "camt052":
            message_type = "camt.052.001.08"
            report_node = _find_child(msg_container, "Rpt")
            source_fmt = "camt052"
        elif root_tag == "BkToCstmrDbtCdtNtfctn" or fmt_hint == "camt054":
            message_type = "camt.054.001.08"
            report_node = _find_child(msg_container, "Ntfctn")
            source_fmt = "camt054"
        else:
            message_type = "camt.053.001.08"
            report_node = _find_child(msg_container, "Stmt")
            source_fmt = "camt053"

        if report_node is None:
            report_node = msg_container

        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        account_iban = _find_text(report_node, "Acct", "Id", "IBAN")
        currency = _find_text(report_node, "Acct", "Ccy") or "EUR"
        stmt_ref = _find_text(report_node, "Id") or _find_text(msg_container, "GrpHdr", "MsgId")
        stmt_date_raw = _find_text(report_node, "CreDtTm") or _find_text(msg_container, "GrpHdr", "CreDtTm")
        stmt_date = _parse_date_iso(stmt_date_raw) if stmt_date_raw else None

        opening_cents = 0
        closing_cents = 0
        for bal in _find_children(report_node, "Bal"):
            code = _find_text(bal, "Tp", "CdOrPrtry", "Cd")
            amt_node = _find_child(bal, "Amt")
            if amt_node is None:
                continue
            cents = _parse_amount_cents(amt_node.text or "0")
            if _find_text(bal, "CdtDbtInd") == "DBIT":
                cents = -abs(cents)
            if amt_node.attrib.get("Ccy"):
                currency = amt_node.attrib["Ccy"]
            if code in {"OPBD", "PRCD"}:
                opening_cents = cents
            elif code == "CLBD":
                closing_cents = cents

        transactions: list[CanonicalBankTransaction] = []
        for ntry in _find_children(report_node, "Ntry"):
            amt_node = _find_child(ntry, "Amt")
            entry_cents = abs(_parse_amount_cents(amt_node.text if amt_node is not None and amt_node.text else "0"))
            entry_ccy = amt_node.attrib.get("Ccy", currency) if amt_node is not None else currency
            cdt_dbt = _find_text(ntry, "CdtDbtInd")
            cd_norm = "CRDT" if cdt_dbt == "CRDT" else "DBIT"
            b_dt = _parse_date_iso(_find_text(ntry, "BookgDt", "Dt") or _find_text(ntry, "BookgDt", "DtTm"))
            v_dt = _parse_date_iso(_find_text(ntry, "ValDt", "Dt") or _find_text(ntry, "ValDt", "DtTm") or b_dt)

            domn = _find_path(ntry, "BkTxCd", "Domn")
            bank_tx_code = "/".join(
                p
                for p in [
                    _find_text(domn, "Cd"),
                    _find_text(domn, "Fmly", "Cd"),
                    _find_text(domn, "Fmly", "SubFmlyCd"),
                ]
                if p
            ) or _find_text(ntry, "BkTxCd", "Prtry", "Cd") or None

            ntry_addtl = _find_text(ntry, "AddtlNtryInf")
            tx_dtls_nodes = _find_children(_find_child(ntry, "NtryDtls"), "TxDtls")
            if not tx_dtls_nodes:
                ret_code = _extract_return_code(ntry_addtl)
                transactions.append(
                    CanonicalBankTransaction(
                        tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                        statement_id=stmt_id,
                        booking_date=b_dt,
                        value_date=v_dt,
                        amount_cents=entry_cents,
                        currency=entry_ccy,
                        credit_debit=cd_norm,  # type: ignore[arg-type]
                        bank_tx_code=bank_tx_code,
                        return_reason_code=ret_code,
                        remittance_unstructured=ntry_addtl,
                        mcc=_extract_mcc(ntry_addtl),
                    )
                )
                continue

            for txd in tx_dtls_nodes:
                t_amt = _find_child(txd, "Amt")
                t_cents = abs(_parse_amount_cents(t_amt.text if t_amt is not None and t_amt.text else "0")) or entry_cents
                t_ccy = t_amt.attrib.get("Ccy", entry_ccy) if t_amt is not None else entry_ccy
                t_cd_raw = _find_text(txd, "CdtDbtInd") or cd_norm
                t_cd = "CRDT" if t_cd_raw == "CRDT" else "DBIT"

                rltd = _find_child(txd, "RltdPties")
                if t_cd == "CRDT":
                    cp_name = (
                        _find_text(rltd, "Dbtr", "Pty", "Nm")
                        or _find_text(rltd, "Dbtr", "Nm")
                        or _find_text(rltd, "UltmtDbtr", "Pty", "Nm")
                        or _find_text(rltd, "UltmtDbtr", "Nm")
                    )
                    cp_iban = _find_text(rltd, "DbtrAcct", "Id", "IBAN")
                else:
                    cp_name = (
                        _find_text(rltd, "Cdtr", "Pty", "Nm")
                        or _find_text(rltd, "Cdtr", "Nm")
                        or _find_text(rltd, "UltmtCdtr", "Pty", "Nm")
                        or _find_text(rltd, "UltmtCdtr", "Nm")
                    )
                    cp_iban = _find_text(rltd, "CdtrAcct", "Id", "IBAN")

                ustrd_parts = [
                    (u.text or "").strip()
                    for u in _find_children(_find_child(txd, "RmtInf"), "Ustrd")
                    if u.text
                ]
                remittance = " ".join(p for p in ustrd_parts if p) or ntry_addtl
                strd_ref = (
                    _find_text(txd, "RmtInf", "Strd", "CdtrRefInf", "Ref")
                    or _find_text(txd, "Refs", "EndToEndId")
                )

                # Preserve SEPA return codes (e.g. AC04, AM04, MD01, MS03)
                ret_code = (
                    _find_text(txd, "RtrInf", "Rsn", "Cd")
                    or _find_text(txd, "RtrInf", "Rsn", "Prtry")
                    or _extract_return_code(remittance)
                    or _extract_return_code(ntry_addtl)
                )
                ret_info = _find_text(txd, "RtrInf", "AddtlInf") or None
                mcc = _find_text(txd, "MrchntCtgyCd") or _extract_mcc(remittance) or _extract_mcc(ntry_addtl)

                tx_code_node = _find_path(txd, "BkTxCd", "Domn")
                tx_code = (
                    "/".join(
                        p
                        for p in [
                            _find_text(tx_code_node, "Cd"),
                            _find_text(tx_code_node, "Fmly", "Cd"),
                            _find_text(tx_code_node, "Fmly", "SubFmlyCd"),
                        ]
                        if p
                    )
                    or bank_tx_code
                )

                transactions.append(
                    CanonicalBankTransaction(
                        tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                        statement_id=stmt_id,
                        booking_date=b_dt,
                        value_date=v_dt,
                        amount_cents=t_cents,
                        currency=t_ccy,
                        credit_debit=t_cd,  # type: ignore[arg-type]
                        bank_tx_code=tx_code,
                        return_reason_code=ret_code,
                        return_additional_info=ret_info,
                        counterparty_name=cp_name,
                        counterparty_iban=cp_iban,
                        remittance_unstructured=remittance,
                        remittance_structured_ref=strd_ref,
                        mcc=mcc,
                    )
                )

        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format=source_fmt,
            message_type=message_type,
            account_iban=account_iban,
            statement_ref=stmt_ref,
            currency=currency,
            opening_balance_cents=opening_cents,
            closing_balance_cents=closing_cents,
            statement_date=stmt_date,
            transactions=transactions,
        )

    def _parse_mt940(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
        fmt_hint: str,
    ) -> CanonicalBankStatement:
        text = raw_bytes.decode("latin-1", errors="replace").replace("\r\n", "\n")
        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        account_iban = ""
        stmt_ref = ""
        opening_cents = 0
        closing_cents = 0
        currency = "EUR"
        stmt_date = None
        transactions: list[CanonicalBankTransaction] = []
        current_tx: dict[str, Any] | None = None

        def _flush_tx() -> None:
            nonlocal current_tx
            if current_tx is None:
                return
            remit = current_tx.get("remit", "")
            ret_code = _extract_return_code(remit)
            iban_m = _IBAN_RE.search(remit.replace(" ", ""))
            transactions.append(
                CanonicalBankTransaction(
                    tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                    statement_id=stmt_id,
                    booking_date=current_tx["booking_date"],
                    value_date=current_tx["value_date"],
                    amount_cents=current_tx["amount_cents"],
                    currency=currency,
                    credit_debit=current_tx["credit_debit"],
                    bank_tx_code=current_tx.get("bank_tx_code"),
                    return_reason_code=ret_code,
                    counterparty_name=current_tx.get("counterparty_name", ""),
                    counterparty_iban=current_tx.get("counterparty_iban", "") or (iban_m.group(1) if iban_m else ""),
                    remittance_unstructured=remit.strip(),
                    mcc=_extract_mcc(remit),
                )
            )
            current_tx = None

        def _parse_mt_bal(val: str) -> tuple[int, str, str]:
            m = re.match(r"^([CD])(\d{6})([A-Z]{3})([\d,]+)$", val.strip())
            if not m:
                return 0, "EUR", date.today().isoformat()
            sign = 1 if m.group(1) == "C" else -1
            dt = _parse_date_iso(m.group(2))
            return sign * _parse_amount_cents(m.group(4)), m.group(3), dt

        for line in text.split("\n"):
            if line.startswith(":20:"):
                stmt_ref = line[4:].strip()
            elif line.startswith(":25:"):
                raw_acct = line[4:].strip().replace(" ", "")
                iban_m = _IBAN_RE.search(raw_acct)
                account_iban = iban_m.group(1) if iban_m else raw_acct
            elif line.startswith(":60F:") or line.startswith(":60M:"):
                opening_cents, currency, stmt_date = _parse_mt_bal(line[5:])
            elif line.startswith(":62F:") or line.startswith(":62M:"):
                _flush_tx()
                closing_cents, currency, stmt_date = _parse_mt_bal(line[5:])
            elif line.startswith(":61:"):
                _flush_tx()
                body = line[4:].strip()
                m = re.match(r"^(\d{6})(\d{4})?(RC|RD|C|D)[A-Z]?([\d,]+)([A-Z0-9]{4})", body)
                if m:
                    val_dt = _parse_date_iso(m.group(1))
                    bkg_dt = val_dt
                    if m.group(2):
                        bkg_dt = f"{val_dt[:4]}-{m.group(2)[:2]}-{m.group(2)[2:]}"
                    ind = m.group(3)
                    cd = "CRDT" if ind in {"C", "RD"} else "DBIT"
                    amt = _parse_amount_cents(m.group(4))
                    current_tx = {
                        "value_date": val_dt,
                        "booking_date": bkg_dt,
                        "credit_debit": cd,
                        "amount_cents": amt,
                        "bank_tx_code": m.group(5),
                        "remit": "",
                        "counterparty_name": "",
                        "counterparty_iban": "",
                    }
            elif line.startswith(":86:") and current_tx is not None:
                info = line[4:].strip()
                if "?20" in info or "?32" in info:
                    name_parts = re.findall(r"\?3[23]([^?]+)", info)
                    if name_parts:
                        current_tx["counterparty_name"] = " ".join(p.strip() for p in name_parts)
                    iban_parts = re.findall(r"\?31([^?]+)", info)
                    if iban_parts:
                        current_tx["counterparty_iban"] = iban_parts[0].strip().replace(" ", "")
                    remit_parts = re.findall(r"\?2\d([^?]+)", info)
                    current_tx["remit"] = " ".join(p.strip() for p in remit_parts) if remit_parts else info
                else:
                    current_tx["remit"] = info
            elif current_tx is not None and not line.startswith(":"):
                current_tx["remit"] = (current_tx.get("remit", "") + " " + line.strip()).strip()

        _flush_tx()
        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format=fmt_hint,
            message_type="camt.053.001.08",
            account_iban=account_iban,
            statement_ref=stmt_ref,
            currency=currency,
            opening_balance_cents=opening_cents,
            closing_balance_cents=closing_cents,
            statement_date=stmt_date,
            transactions=transactions,
        )

    def _parse_pain001(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
    ) -> CanonicalBankStatement:
        root = ET.fromstring(raw_bytes)
        initn = _find_child(root, "CstmrCdtTrfInitn")
        if initn is None:
            initn = root
        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        transactions: list[CanonicalBankTransaction] = []
        account_iban = ""
        stmt_date = _parse_date_iso(_find_text(initn, "GrpHdr", "CreDtTm"))
        for pmt in _find_children(initn, "PmtInf"):
            if not account_iban:
                account_iban = _find_text(pmt, "DbtrAcct", "Id", "IBAN")
            exec_dt = _parse_date_iso(_find_text(pmt, "ReqdExctnDt", "Dt") or _find_text(pmt, "ReqdExctnDt") or stmt_date)
            for tx in _find_children(pmt, "CdtTrfTxInf"):
                amt_node = _find_path(tx, "Amt", "InstdAmt")
                amt_cents = abs(_parse_amount_cents(amt_node.text if amt_node is not None and amt_node.text else "0"))
                ccy = amt_node.attrib.get("Ccy", "EUR") if amt_node is not None else "EUR"
                cp_name = _find_text(tx, "Cdtr", "Nm")
                cp_iban = _find_text(tx, "CdtrAcct", "Id", "IBAN")
                remit = _find_text(tx, "RmtInf", "Ustrd")
                ref = _find_text(tx, "PmtId", "EndToEndId")
                transactions.append(
                    CanonicalBankTransaction(
                        tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                        statement_id=stmt_id,
                        booking_date=exec_dt,
                        value_date=exec_dt,
                        amount_cents=amt_cents,
                        currency=ccy,
                        credit_debit="DBIT",
                        bank_tx_code="PMNT/ICDT/STDO",
                        counterparty_name=cp_name,
                        counterparty_iban=cp_iban,
                        remittance_unstructured=remit,
                        remittance_structured_ref=ref,
                    )
                )
        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format="pain001",
            message_type="camt.054.001.08",
            account_iban=account_iban,
            statement_ref=_find_text(initn, "GrpHdr", "MsgId"),
            statement_date=stmt_date,
            transactions=transactions,
        )

    def _parse_ofx(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
    ) -> CanonicalBankStatement:
        text = raw_bytes.decode("utf-8", errors="replace")
        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        acct_m = re.search(r"<ACCTID>([^<\r\n]+)", text)
        ccy_m = re.search(r"<CURDEF>([A-Z]{3})", text)
        currency = ccy_m.group(1) if ccy_m else "EUR"
        transactions: list[CanonicalBankTransaction] = []
        for block in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", text, flags=re.S | re.I):
            dt_m = re.search(r"<DTPOSTED>(\d{8})", block)
            amt_m = re.search(r"<TRNAMT>([-+]?[\d.,]+)", block)
            name_m = re.search(r"<NAME>([^<\r\n]+)", block)
            memo_m = re.search(r"<MEMO>([^<\r\n]+)", block)
            fit_m = re.search(r"<FITID>([^<\r\n]+)", block)
            amt = _parse_amount_cents(amt_m.group(1) if amt_m else "0")
            dt = _parse_date_iso(dt_m.group(1) if dt_m else "")
            remit = (memo_m.group(1).strip() if memo_m else "")
            transactions.append(
                CanonicalBankTransaction(
                    tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                    statement_id=stmt_id,
                    booking_date=dt,
                    value_date=dt,
                    amount_cents=abs(amt),
                    currency=currency,
                    credit_debit="CRDT" if amt >= 0 else "DBIT",
                    return_reason_code=_extract_return_code(remit),
                    counterparty_name=name_m.group(1).strip() if name_m else "",
                    remittance_unstructured=remit,
                    remittance_structured_ref=fit_m.group(1).strip() if fit_m else "",
                    mcc=_extract_mcc(remit),
                )
            )
        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format="ofx",
            message_type="camt.053.001.08",
            account_iban=acct_m.group(1).strip() if acct_m else "",
            currency=currency,
            transactions=transactions,
        )

    def _parse_csv(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
    ) -> CanonicalBankStatement:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        delim = ";" if text.count(";") >= text.count(",") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        transactions: list[CanonicalBankTransaction] = []
        account_iban = ""
        for row in reader:
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            if not any(norm.values()):
                continue
            b_dt = _parse_date_iso(
                norm.get("buchungstag") or norm.get("booking_date") or norm.get("datum") or norm.get("date") or ""
            )
            v_dt = _parse_date_iso(norm.get("valutadatum") or norm.get("value_date") or b_dt)
            amt_raw = norm.get("betrag") or norm.get("amount") or norm.get("umsatz") or "0"
            amt = _parse_amount_cents(amt_raw)
            ccy = norm.get("waehrung") or norm.get("währung") or norm.get("currency") or "EUR"
            cp_name = (
                norm.get("beguenstigter/zahlungspflichtiger")
                or norm.get("empfaenger")
                or norm.get("counterparty")
                or norm.get("name")
                or ""
            )
            cp_iban = norm.get("kontonummer/iban") or norm.get("iban") or norm.get("counterparty_iban") or ""
            remit = norm.get("verwendungszweck") or norm.get("memo") or norm.get("description") or ""
            ret_code = norm.get("return_code") or norm.get("rueckgabe") or _extract_return_code(remit)
            mcc = norm.get("mcc") or _extract_mcc(remit)
            if not account_iban and norm.get("auftragskonto"):
                account_iban = norm["auftragskonto"]
            transactions.append(
                CanonicalBankTransaction(
                    tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                    statement_id=stmt_id,
                    booking_date=b_dt,
                    value_date=v_dt,
                    amount_cents=abs(amt),
                    currency=ccy,
                    credit_debit="CRDT" if amt >= 0 else "DBIT",
                    return_reason_code=ret_code,
                    counterparty_name=cp_name,
                    counterparty_iban=cp_iban.replace(" ", ""),
                    remittance_unstructured=remit,
                    mcc=mcc,
                )
            )
        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format="csv",
            message_type="camt.053.001.08",
            account_iban=account_iban,
            transactions=transactions,
        )

    def _parse_pdf(
        self,
        raw_bytes: bytes,
        *,
        vault_object_id: str,
        raw_sha256: str,
    ) -> CanonicalBankStatement:
        stmt_id = f"stmt_{uuid.uuid4().hex[:12]}"
        extracted_text = ""
        if _pdf_lib is not None:
            reader = _pdf_lib.PdfReader(io.BytesIO(raw_bytes))
            extracted_text = "\n".join((p.extract_text() or "") for p in reader.pages)
        iban_m = _IBAN_RE.search(extracted_text.replace(" ", ""))
        line_re = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s+(.+?)\s+([-+]?\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:EUR|€)?$")
        transactions: list[CanonicalBankTransaction] = []
        for line in extracted_text.splitlines():
            m = line_re.search(line.strip())
            if not m:
                continue
            dt = _parse_date_iso(m.group(1))
            desc = m.group(2).strip()
            amt = _parse_amount_cents(m.group(3))
            transactions.append(
                CanonicalBankTransaction(
                    tx_id=f"tx_{uuid.uuid4().hex[:12]}",
                    statement_id=stmt_id,
                    booking_date=dt,
                    value_date=dt,
                    amount_cents=abs(amt),
                    currency="EUR",
                    credit_debit="CRDT" if amt >= 0 else "DBIT",
                    return_reason_code=_extract_return_code(desc),
                    remittance_unstructured=desc,
                    mcc=_extract_mcc(desc),
                )
            )
        return CanonicalBankStatement(
            statement_id=stmt_id,
            vault_object_id=vault_object_id,
            raw_sha256=raw_sha256,
            source_format="pdf",
            message_type="camt.053.001.08",
            account_iban=iban_m.group(1) if iban_m else "",
            transactions=transactions,
        )


class FinTSAdapter:
    """FinTS 3.0 adapter preserving raw unmodified payloads (rawDocuments) prior to parsing."""

    def __init__(self, client_factory: Callable[..., Any] | None = None):
        self._client_factory = client_factory

    def fetch_raw_documents(
        self,
        *,
        blz: str,
        user_id: str,
        pin: str,
        endpoint_url: str,
        iban: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        product_id: str = "PERFIENTBOX001",
    ) -> list[tuple[str, bytes]]:
        """Fetch raw FinTS XML/MT940 documents without modifying bytes."""
        if self._client_factory is not None:
            client = self._client_factory(blz, user_id, pin, endpoint_url, product_id)
        else:
            try:
                from fints.client import FinTS3PinTanClient  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "python-fints is not installed in this runtime. Run inside book-keeper-bank-worker container."
                ) from exc
            client = FinTS3PinTanClient(blz, user_id, pin, endpoint_url, product_id=product_id)

        raw_docs: list[tuple[str, bytes]] = []
        with client:
            accounts = client.get_sepa_accounts()
            for acct in accounts:
                acct_iban = getattr(acct, "iban", "") or ""
                if iban and acct_iban.replace(" ", "").upper() != iban.replace(" ", "").upper():
                    continue
                if hasattr(client, "get_transactions_xml"):
                    booked, _pending = client.get_transactions_xml(acct, start_date, end_date)
                    for idx, payload in enumerate(booked or []):
                        raw = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
                        raw_docs.append((f"fints_{acct_iban or 'acct'}_{idx}.xml", raw))
                elif hasattr(client, "get_raw_documents"):
                    for idx, payload in enumerate(client.get_raw_documents(acct, start_date, end_date)):
                        raw = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
                        raw_docs.append((f"fints_{acct_iban or 'acct'}_{idx}.xml", raw))
        return raw_docs


class EBICSAdapter:
    """EBICS adapter for C52, C53, C54, STA, and VMK reports with raw GoBD vaulting."""

    SUPPORTED_ORDERS = {"C52", "C53", "C54", "STA", "VMK"}

    def __init__(self, transport_factory: Callable[..., Any] | None = None):
        self._transport_factory = transport_factory

    def fetch_order(
        self,
        *,
        url: str,
        host_id: str,
        partner_id: str,
        user_id: str,
        passphrase: str,
        order_type: str = "C53",
        key_file_path: str | None = None,
    ) -> tuple[str, bytes]:
        order = order_type.upper().strip()
        if order not in self.SUPPORTED_ORDERS:
            raise ValueError(f"Unsupported EBICS order type '{order}'. Expected one of {sorted(self.SUPPORTED_ORDERS)}.")

        if self._transport_factory is not None:
            client = self._transport_factory(
                url=url,
                host_id=host_id,
                partner_id=partner_id,
                user_id=user_id,
                passphrase=passphrase,
                key_file_path=key_file_path,
            )
            payload = client.download(order)
            raw = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
            ext = "xml" if order in {"C52", "C53", "C54"} else "sta"
            return f"ebics_{order.lower()}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}", raw

        try:
            import ebics  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "ebics-api-client-python is not installed in this runtime. Run inside book-keeper-bank-worker container."
            ) from exc

        client = ebics.EbicsClient(key_file_path, passphrase)
        data = getattr(client, order)()
        raw = data if isinstance(data, bytes) else str(data).encode("utf-8")
        ext = "xml" if order in {"C52", "C53", "C54"} else "sta"
        return f"ebics_{order.lower()}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}", raw
