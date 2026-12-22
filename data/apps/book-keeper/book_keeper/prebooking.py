"""Rules-first, local-LLM-assisted pre-booking (Vorkontierung) with versioned override rule learning.

Follows the deterministic-first pattern:
1. Per-Mandant versioned deterministic rules (IBAN / VAT ID / vendor / MCC / return code / regex)
2. Seeded German accounting structural & ISO 18245 MCC rules (SKR03 & SKR04)
3. Local Perfient Box LLM fallback (ONLY when Tiers 1 & 2 miss; never cloud)

Never auto-locks: every proposed entry enters `pending_approval` with `is_locked=False`.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from book_keeper.chart_of_accounts import ChartOfAccountsRegistry
from book_keeper.doc_pipeline import call_local_llm_only
from book_keeper.models import (
    CanonicalBankTransaction,
    DocumentRecord,
    JournalEntry,
    JournalEntryLine,
    Mandant,
    PrebookingRule,
)

_KEYWORD_ROLE_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(?:aws|hetzner|azure|cloud|saas|software|lizenz|github|slack|zoom|microsoft|adobe|hosting|domain)"), "software_saas"),
    (re.compile(r"(?i)\b(telekom|vodafone|o2|telefon|mobilfunk)\b"), "telecom"),
    (re.compile(r"(?i)\b(deutsche\s*bahn|\bdb\s+fernverkehr|bahncard|ice\s+ticket)\b"), "transport"),
    (re.compile(r"(?i)\b(hotel|übernachtung|ibis|motel\s*one|marriott)\b"), "lodging"),
    (re.compile(r"(?i)\b(shell|aral|esso|totalenergies|tankstelle|kraftstoff|benzin|diesel)\b"), "fuel"),
    (re.compile(r"(?i)\b(restaurant|bewirtung|gaststätte|bistro|café)\b"), "hospitality_70"),
    (re.compile(r"(?i)\b(bürobedarf|staples|viking|druckerpapier|toner)\b"), "office_supplies"),
    (re.compile(r"(?i)\b(miete|vermietung|kaltmiete|nebenkosten)\b"), "rent"),
    (re.compile(r"(?i)\b(strom|gas|stadtwerke|vattenfall|energie|wasser)\b"), "utilities"),
    (re.compile(r"(?i)\b(versicherung|allianz|huk|ergo|axa|haftpflicht)\b"), "insurance"),
    (re.compile(r"(?i)\b(kontoführung|bankgebühr|entgelt|zinsen|kartenentgelt)\b"), "bank_fees"),
    (re.compile(r"(?i)\b(steuerberater|rechtsanwalt|notar|kanzlei|datev|wirtschaftsprüfer)\b"), "legal_tax_advisory"),
    (re.compile(r"(?i)\b(deutsche\s*post|dhl|porto|briefmarke|dpd|ups|hermes)\b"), "postage"),
]


class PrebookingEngine:
    def __init__(
        self,
        coa: ChartOfAccountsRegistry,
        *,
        local_llm_fn: Callable[..., str | None] | None = None,
    ):
        self.coa = coa
        self._local_llm_fn = local_llm_fn or call_local_llm_only

    def _match_mandant_rule(
        self,
        rules: list[PrebookingRule],
        *,
        iban: str = "",
        vendor: str = "",
        vat_id: str = "",
        mcc: str = "",
        text: str = "",
        return_code: str = "",
    ) -> PrebookingRule | None:
        clean_iban = re.sub(r"\s+", "", iban or "").upper()
        clean_vendor = (vendor or "").strip().lower()
        clean_vat = re.sub(r"\s+", "", vat_id or "").upper()
        clean_mcc = (mcc or "").strip()
        clean_ret = (return_code or "").strip().upper()
        haystack = f"{vendor} {text}".strip()

        for rule in rules:
            if not rule.is_active:
                continue
            criteria = 0
            matched = 0
            if rule.match_iban:
                criteria += 1
                if clean_iban and clean_iban == re.sub(r"\s+", "", rule.match_iban).upper():
                    matched += 1
            if rule.match_vat_id:
                criteria += 1
                if clean_vat and clean_vat == re.sub(r"\s+", "", rule.match_vat_id).upper():
                    matched += 1
            if rule.match_vendor:
                criteria += 1
                if clean_vendor and rule.match_vendor.strip().lower() in clean_vendor:
                    matched += 1
            if rule.match_mcc:
                criteria += 1
                if clean_mcc and clean_mcc == rule.match_mcc.strip():
                    matched += 1
            if rule.match_return_code:
                criteria += 1
                if clean_ret and clean_ret == rule.match_return_code.strip().upper():
                    matched += 1
            if rule.match_pattern:
                criteria += 1
                try:
                    if re.search(rule.match_pattern, haystack, flags=re.I):
                        matched += 1
                except re.error:
                    pass
            if criteria > 0 and matched == criteria:
                return rule
        return None

    def _match_seeded_rule(
        self,
        chart: str,
        *,
        mcc: str = "",
        text: str = "",
        return_code: str = "",
        is_reverse_charge_13b: bool = False,
        vat_rate: float = 0.0,
        credit_debit: str = "DBIT",
    ) -> dict[str, Any] | None:
        # 1. SEPA return debit codes (e.g. AC04, AM04)
        if return_code:
            return {
                "debit_account": self.coa.get_by_role(chart, "return_debit_suspense"),
                "credit_account": self.coa.get_by_role(chart, "bank"),
                "datev_tax_key": "0",
                "vat_rate": 0.0,
                "label": f"Rücklastschrift ({return_code})",
                "confidence": 0.90,
            }

        # 2. § 13b UStG Reverse Charge
        if is_reverse_charge_13b:
            return {
                "debit_account": self.coa.get_by_role(chart, "reverse_charge_13b_expense"),
                "credit_account": self.coa.get_by_role(chart, "payables"),
                "datev_tax_key": "94",
                "vat_rate": 19.0,
                "label": "§ 13b UStG Reverse Charge",
                "confidence": 0.89,
            }

        # 3. ISO 18245 MCC table
        mcc_hit = self.coa.lookup_mcc(mcc, chart)
        if mcc_hit:
            return {
                "debit_account": mcc_hit["account"],
                "credit_account": self.coa.get_by_role(chart, "bank" if credit_debit else "payables"),
                "datev_tax_key": mcc_hit["datev_tax_key"],
                "vat_rate": mcc_hit["vat_rate"],
                "label": f"MCC {mcc_hit['mcc']} ({mcc_hit['label']})",
                "confidence": 0.86,
            }

        # 4. German accounting keyword structural fallback
        if credit_debit == "CRDT":
            rev_role = "revenue_7" if abs(vat_rate - 7.0) < 0.1 else "revenue_19"
            rev_acct = self.coa.get_by_role(chart, rev_role)
            acct_info = self.coa.get_account(chart, rev_acct) or {}
            return {
                "debit_account": self.coa.get_by_role(chart, "bank"),
                "credit_account": rev_acct,
                "datev_tax_key": acct_info.get("default_tax_key", "3"),
                "vat_rate": 7.0 if rev_role == "revenue_7" else 19.0,
                "label": "Erlösbuchung",
                "confidence": 0.78,
            }

        for pattern, role in _KEYWORD_ROLE_HINTS:
            if pattern.search(text or ""):
                acct = self.coa.get_by_role(chart, role)
                info = self.coa.get_account(chart, acct) or {}
                tax_key = info.get("default_tax_key", "9")
                if abs(vat_rate - 7.0) < 0.1 and tax_key == "9":
                    tax_key = "8"
                elif vat_rate == 0.0 and role in {"rent", "insurance", "bank_fees", "postage"}:
                    tax_key = "0"
                return {
                    "debit_account": acct,
                    "credit_account": self.coa.get_by_role(chart, "payables"),
                    "datev_tax_key": tax_key,
                    "vat_rate": vat_rate or (7.0 if tax_key == "8" else (19.0 if tax_key == "9" else 0.0)),
                    "label": info.get("name", role),
                    "confidence": 0.82,
                }
        return None

    def _local_llm_propose(self, chart: str, context: dict[str, Any]) -> dict[str, Any] | None:
        if os.environ.get("BOOKKEEPER_DISABLE_LLM_PROBE") == "1" and self._local_llm_fn is call_local_llm_only:
            return None
        prompt = (
            f"Chart of accounts: {chart}\n"
            f"Allowed accounts:\n{self.coa.compact_prompt_table(chart)}\n\n"
            f"Transaction/Document:\n{json.dumps(context, ensure_ascii=False)}\n\n"
            "Return STRICT JSON ONLY with keys: debit_account, credit_account, datev_tax_key, "
            "confidence (0.0..0.85), booking_text."
        )
        raw = self._local_llm_fn(
            prompt=prompt,
            system_prompt="You are a German Finanzbuchhalter assistant proposing SKR03/SKR04 Vorkontierung drafts. Never invent accounts.",
            max_tokens=300,
            temperature=0.0,
        )
        if not raw:
            return None
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
            if not isinstance(data, dict) or not data.get("debit_account") or not data.get("credit_account"):
                return None
            return data
        except json.JSONDecodeError:
            return None

    def propose_for_document(
        self,
        *,
        ledger_store,
        mandant: Mandant,
        doc: DocumentRecord,
        proposed_by: str = "prebooking-engine",
    ) -> JournalEntry:
        fields = doc.extracted_fields or {}
        chart = mandant.chart_of_accounts
        vendor = str(fields.get("vendor") or "")
        iban = str(fields.get("iban") or "")
        vat_id = str(fields.get("vendor_vat_id") or "")
        inv_no = str(fields.get("invoice_number") or "")
        inv_date = str(fields.get("invoice_date") or date.today().isoformat())[:10]
        gross_cents = int(fields.get("gross_amount_cents") or 0)
        if gross_cents <= 0:
            gross_cents = 0
        net_cents = fields.get("net_amount_cents")
        vat_cents = fields.get("vat_amount_cents")
        vat_rate = float(fields.get("vat_rate") or 0.0)
        is_13b = bool(fields.get("is_reverse_charge_13b"))
        text_ctx = f"{vendor} {inv_no} {doc.original_filename}"

        rules = ledger_store.list_rules(mandant.mandant_id, active_only=True)
        tier_rule = self._match_mandant_rule(
            rules,
            iban=iban,
            vendor=vendor,
            vat_id=vat_id,
            text=text_ctx,
        )
        proposal_source = "manual"
        rule_id = None
        debit_account = self.coa.get_by_role(chart, "operating_supplies")
        credit_account = self.coa.get_by_role(chart, "payables")
        tax_key = "9" if abs(vat_rate - 19.0) < 0.1 else ("8" if abs(vat_rate - 7.0) < 0.1 else "0")
        confidence = 0.45
        booking_text = f"{vendor or doc.original_filename} {inv_no}".strip()[:60]

        if tier_rule is not None:
            proposal_source = "mandant_rule"
            rule_id = tier_rule.rule_id
            debit_account = tier_rule.debit_account
            credit_account = tier_rule.credit_account
            tax_key = tier_rule.datev_tax_key
            confidence = 0.96
            if tier_rule.booking_text_template:
                booking_text = tier_rule.booking_text_template.format(vendor=vendor, invoice_number=inv_no)[:60]
        else:
            seeded = self._match_seeded_rule(
                chart,
                text=text_ctx,
                is_reverse_charge_13b=is_13b,
                vat_rate=vat_rate,
                credit_debit="DBIT",
            )
            if seeded is not None:
                proposal_source = "mcc_rule"
                debit_account = seeded["debit_account"]
                credit_account = seeded["credit_account"]
                tax_key = seeded["datev_tax_key"]
                confidence = float(seeded["confidence"])
            else:
                llm_hit = self._local_llm_propose(
                    chart,
                    {
                        "vendor": vendor,
                        "invoice_number": inv_no,
                        "iban": iban,
                        "vat_rate": vat_rate,
                        "gross_amount_cents": gross_cents,
                        "filename": doc.original_filename,
                    },
                )
                if llm_hit:
                    proposal_source = "local_llm"
                    debit_account = str(llm_hit["debit_account"])
                    credit_account = str(llm_hit["credit_account"])
                    tax_key = str(llm_hit.get("datev_tax_key", tax_key))
                    confidence = min(0.85, float(llm_hit.get("confidence", 0.68)))
                    if llm_hit.get("booking_text"):
                        booking_text = str(llm_hit["booking_text"])[:60]

        if doc.pdf_xml_mismatch:
            confidence = min(confidence, 0.35)

        if net_cents is None or vat_cents is None:
            if is_13b or tax_key in {"94", "95"}:
                net_cents = gross_cents
                vat_cents = int((Decimal(gross_cents) * Decimal("0.19")).quantize(Decimal("1")))
            elif tax_key in {"9", "3"}:
                net_cents = int((Decimal(gross_cents) / Decimal("1.19")).quantize(Decimal("1")))
                vat_cents = gross_cents - net_cents
                vat_rate = 19.0
            elif tax_key in {"8", "2"}:
                net_cents = int((Decimal(gross_cents) / Decimal("1.07")).quantize(Decimal("1")))
                vat_cents = gross_cents - net_cents
                vat_rate = 7.0
            else:
                net_cents = gross_cents
                vat_cents = 0

        batch = ledger_store.get_or_create_open_batch(mandant.mandant_id, inv_date)
        entry_id = f"je_{uuid.uuid4().hex[:12]}"
        entry = JournalEntry(
            entry_id=entry_id,
            posting_batch_id=batch.batch_id,
            entry_date=inv_date,
            document_id=doc.doc_id,
            document_sha256=doc.raw_sha256,
            booking_text=booking_text or "Eingangsrechnung",
            currency=str(fields.get("currency") or "EUR"),
            gross_amount_cents=gross_cents,
            net_amount_cents=int(net_cents),
            vat_amount_cents=int(vat_cents),
            vat_rate=vat_rate,
            datev_tax_key=tax_key,
            debit_account=debit_account,
            credit_account=credit_account,
            status="pending_approval",
            proposal_source=proposal_source,  # type: ignore[arg-type]
            rule_id=rule_id,
            confidence=round(confidence, 3),
            requires_mismatch_review=bool(doc.pdf_xml_mismatch),
            is_locked=False,
            is_reversal=False,
            proposed_by=proposed_by,
        )
        saved = ledger_store.insert_journal_entry(mandant.mandant_id, entry)
        ledger_store.append_audit_event(
            mandant_id=mandant.mandant_id,
            actor=proposed_by,
            actor_role="mcp_agent",
            action="PREBOOKING_DRAFT_CREATED",
            entity_type="journal_entry",
            entity_id=saved.entry_id,
            payload={
                "document_id": doc.doc_id,
                "proposal_source": proposal_source,
                "rule_id": rule_id,
                "debit_account": debit_account,
                "credit_account": credit_account,
                "datev_tax_key": tax_key,
                "confidence": saved.confidence,
                "requires_mismatch_review": saved.requires_mismatch_review,
            },
        )
        return saved

    def propose_for_bank_transaction(
        self,
        *,
        ledger_store,
        mandant: Mandant,
        tx: CanonicalBankTransaction,
        proposed_by: str = "prebooking-engine",
    ) -> JournalEntry:
        chart = mandant.chart_of_accounts
        text_ctx = f"{tx.counterparty_name} {tx.remittance_unstructured}".strip()
        rules = ledger_store.list_rules(mandant.mandant_id, active_only=True)
        tier_rule = self._match_mandant_rule(
            rules,
            iban=tx.counterparty_iban,
            vendor=tx.counterparty_name,
            mcc=tx.mcc or "",
            text=tx.remittance_unstructured,
            return_code=tx.return_reason_code or "",
        )

        bank_acct = self.coa.get_by_role(chart, "bank")
        proposal_source = "manual"
        rule_id = None
        debit_account = self.coa.get_by_role(chart, "operating_supplies") if tx.credit_debit == "DBIT" else bank_acct
        credit_account = bank_acct if tx.credit_debit == "DBIT" else self.coa.get_by_role(chart, "revenue_19")
        tax_key = "0"
        vat_rate = 0.0
        confidence = 0.45

        if tier_rule is not None:
            proposal_source = "mandant_rule"
            rule_id = tier_rule.rule_id
            debit_account = tier_rule.debit_account
            credit_account = tier_rule.credit_account
            tax_key = tier_rule.datev_tax_key
            confidence = 0.96
        else:
            seeded = self._match_seeded_rule(
                chart,
                mcc=tx.mcc or "",
                text=text_ctx,
                return_code=tx.return_reason_code or "",
                credit_debit=tx.credit_debit,
            )
            if seeded is not None:
                proposal_source = "mcc_rule"
                debit_account = seeded["debit_account"]
                credit_account = seeded["credit_account"]
                if tx.credit_debit == "DBIT" and credit_account == self.coa.get_by_role(chart, "payables"):
                    credit_account = bank_acct
                tax_key = seeded["datev_tax_key"]
                vat_rate = float(seeded["vat_rate"])
                confidence = float(seeded["confidence"])
            else:
                llm_hit = self._local_llm_propose(
                    chart,
                    {
                        "counterparty_name": tx.counterparty_name,
                        "counterparty_iban": tx.counterparty_iban,
                        "mcc": tx.mcc,
                        "return_reason_code": tx.return_reason_code,
                        "remittance": tx.remittance_unstructured,
                        "credit_debit": tx.credit_debit,
                        "amount_cents": tx.amount_cents,
                    },
                )
                if llm_hit:
                    proposal_source = "local_llm"
                    debit_account = str(llm_hit["debit_account"])
                    credit_account = str(llm_hit["credit_account"])
                    tax_key = str(llm_hit.get("datev_tax_key", "0"))
                    confidence = min(0.85, float(llm_hit.get("confidence", 0.65)))

        gross = tx.amount_cents
        if tax_key in {"9", "3"}:
            net = int((Decimal(gross) / Decimal("1.19")).quantize(Decimal("1")))
            vat = gross - net
            vat_rate = 19.0
        elif tax_key in {"8", "2"}:
            net = int((Decimal(gross) / Decimal("1.07")).quantize(Decimal("1")))
            vat = gross - net
            vat_rate = 7.0
        else:
            net = gross
            vat = 0

        booking_text = (
            f"[{tx.return_reason_code}] {tx.counterparty_name} {tx.remittance_unstructured}"
            if tx.return_reason_code
            else f"{tx.counterparty_name} {tx.remittance_unstructured}"
        ).strip()[:60] or "Bankumsatz"

        batch = ledger_store.get_or_create_open_batch(mandant.mandant_id, tx.booking_date)
        entry = JournalEntry(
            entry_id=f"je_{uuid.uuid4().hex[:12]}",
            posting_batch_id=batch.batch_id,
            entry_date=tx.booking_date,
            document_id=tx.matched_document_id,
            bank_tx_id=tx.tx_id,
            booking_text=booking_text,
            currency=tx.currency,
            gross_amount_cents=gross,
            net_amount_cents=net,
            vat_amount_cents=vat,
            vat_rate=vat_rate,
            datev_tax_key=tax_key,
            debit_account=debit_account,
            credit_account=credit_account,
            status="pending_approval",
            proposal_source=proposal_source,  # type: ignore[arg-type]
            rule_id=rule_id,
            confidence=round(confidence, 3),
            is_locked=False,
            proposed_by=proposed_by,
        )
        saved = ledger_store.insert_journal_entry(mandant.mandant_id, entry)
        ledger_store.append_audit_event(
            mandant_id=mandant.mandant_id,
            actor=proposed_by,
            actor_role="mcp_agent",
            action="PREBOOKING_DRAFT_CREATED",
            entity_type="journal_entry",
            entity_id=saved.entry_id,
            payload={
                "bank_tx_id": tx.tx_id,
                "return_reason_code": tx.return_reason_code,
                "proposal_source": proposal_source,
                "rule_id": rule_id,
                "debit_account": debit_account,
                "credit_account": credit_account,
                "datev_tax_key": tax_key,
            },
        )
        return saved

    def learn_rule_from_override(
        self,
        *,
        ledger_store,
        mandant_id: str,
        original_entry: JournalEntry,
        debit_account: str,
        credit_account: str,
        datev_tax_key: str,
        actor: str,
        actor_role: str,
    ) -> PrebookingRule | None:
        """Persist human advisor override as a new versioned deterministic rule for this Mandant."""
        changed = (
            debit_account != original_entry.debit_account
            or credit_account != original_entry.credit_account
            or datev_tax_key != original_entry.datev_tax_key
        )
        if not changed:
            return None

        match_iban = None
        match_vendor = None
        match_vat_id = None
        match_mcc = None
        match_return_code = None

        if original_entry.document_id:
            doc = ledger_store.get_document(mandant_id, original_entry.document_id)
            if doc:
                fields = doc.extracted_fields or {}
                match_iban = fields.get("iban") or None
                match_vendor = fields.get("vendor") or None
                match_vat_id = fields.get("vendor_vat_id") or None
        if original_entry.bank_tx_id:
            tx = ledger_store.get_bank_transaction(mandant_id, original_entry.bank_tx_id)
            if tx:
                match_iban = match_iban or (tx.counterparty_iban or None)
                match_vendor = match_vendor or (tx.counterparty_name or None)
                match_mcc = tx.mcc or None
                match_return_code = tx.return_reason_code or None

        if not any([match_iban, match_vendor, match_vat_id, match_mcc, match_return_code]):
            match_vendor = original_entry.booking_text[:40] or None

        # Determine if an existing active rule family matches or was used
        existing_rules = ledger_store.list_rules(mandant_id, active_only=True)
        prev_rule = None
        if original_entry.rule_id:
            prev_rule = next((r for r in existing_rules if r.rule_id == original_entry.rule_id), None)
        if prev_rule is None:
            prev_rule = self._match_mandant_rule(
                existing_rules,
                iban=match_iban or "",
                vendor=match_vendor or "",
                vat_id=match_vat_id or "",
                mcc=match_mcc or "",
                return_code=match_return_code or "",
            )

        if prev_rule is not None:
            family_id = prev_rule.rule_family_id
            version = prev_rule.version + 1
            priority = min(prev_rule.priority, 50)
        else:
            family_id = f"rf_{uuid.uuid4().hex[:10]}"
            version = 1
            priority = 50

        new_rule = PrebookingRule(
            rule_id=f"rule_{uuid.uuid4().hex[:12]}",
            rule_family_id=family_id,
            version=version,
            is_active=True,
            priority=priority,
            match_iban=match_iban,
            match_vendor=match_vendor,
            match_vat_id=match_vat_id,
            match_mcc=match_mcc,
            match_return_code=match_return_code,
            debit_account=debit_account,
            credit_account=credit_account,
            datev_tax_key=datev_tax_key,
            created_by=actor,
            source="advisor_override",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        saved = ledger_store.insert_rule(mandant_id, new_rule)
        if prev_rule is not None:
            ledger_store.supersede_rule(mandant_id, prev_rule.rule_id, saved.rule_id)

        ledger_store.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="PREBOOKING_RULE_VERSION_CREATED",
            entity_type="prebooking_rule",
            entity_id=saved.rule_id,
            payload={
                "rule_family_id": family_id,
                "version": version,
                "superseded_rule_id": prev_rule.rule_id if prev_rule else None,
                "debit_account": debit_account,
                "credit_account": credit_account,
                "datev_tax_key": datev_tax_key,
                "match_vendor": match_vendor,
                "match_iban": match_iban,
            },
        )
        return saved

    def match_receipts_to_bank(self, *, ledger_store, mandant_id: str) -> list[dict[str, Any]]:
        """Score & link unlinked documents to CAMT v08 bank transactions."""
        docs = ledger_store.list_documents(mandant_id)
        txs = ledger_store.list_bank_transactions(mandant_id)
        matches: list[dict[str, Any]] = []
        used_docs: set[str] = {t.matched_document_id for t in txs if t.matched_document_id}

        for tx in txs:
            if tx.matched_document_id:
                continue
            best_doc: DocumentRecord | None = None
            best_score = 0
            for doc in docs:
                if doc.doc_id in used_docs:
                    continue
                fields = doc.extracted_fields or {}
                score = 0
                doc_gross = fields.get("gross_amount_cents")
                if doc_gross and int(doc_gross) == tx.amount_cents:
                    score += 50
                doc_iban = re.sub(r"\s+", "", str(fields.get("iban") or "")).upper()
                tx_iban = re.sub(r"\s+", "", tx.counterparty_iban or "").upper()
                if doc_iban and tx_iban and doc_iban == tx_iban:
                    score += 30
                inv_no = str(fields.get("invoice_number") or "").strip().lower()
                if inv_no and inv_no in (tx.remittance_unstructured or "").lower():
                    score += 25
                if score > best_score:
                    best_score = score
                    best_doc = doc
            if best_doc and best_score >= 50:
                ledger_store.link_transaction_document(mandant_id, tx.tx_id, best_doc.doc_id)
                used_docs.add(best_doc.doc_id)
                matches.append({"tx_id": tx.tx_id, "doc_id": best_doc.doc_id, "score": best_score})
        return matches
