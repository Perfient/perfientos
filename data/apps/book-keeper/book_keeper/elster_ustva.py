"""Offline UStVA (Umsatzsteuer-Voranmeldung) summary & draft ELSTER XML builder."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from book_keeper.models import JournalEntry, Mandant


class ElsterUstvaBuilder:
    """Computes German UStVA Kennzahlen from approved/locked bookings for human ELSTER review."""

    def compute_summary(
        self,
        *,
        mandant: Mandant,
        entries: list[JournalEntry],
        year: int,
        month: int,
    ) -> dict[str, Any]:
        period_prefix = f"{year:04d}-{month:02d}"
        kz81_net = 0   # Steuerpflichtige Umsätze 19%
        kz86_net = 0   # Steuerpflichtige Umsätze 7%
        kz46_net = 0   # § 13b UStG Bemessungsgrundlage
        kz47_tax = 0   # § 13b UStG Steuer
        kz66_vst = 0   # Abziehbare Vorsteuerbeträge

        for e in entries:
            if e.status not in {"approved", "locked"}:
                continue
            if not e.entry_date.startswith(period_prefix):
                continue
            sign = -1 if e.is_reversal else 1
            tk = e.datev_tax_key or "0"
            if tk == "3":
                kz81_net += sign * e.net_amount_cents
            elif tk == "2":
                kz86_net += sign * e.net_amount_cents
            elif tk in {"9", "8"}:
                kz66_vst += sign * e.vat_amount_cents
            elif tk in {"94", "95"}:
                kz46_net += sign * e.net_amount_cents
                kz47_tax += sign * e.vat_amount_cents
                kz66_vst += sign * e.vat_amount_cents

        output_vat_19 = round(kz81_net * 0.19)
        output_vat_7 = round(kz86_net * 0.07)
        kz83_payable = output_vat_19 + output_vat_7 + kz47_tax - kz66_vst

        return {
            "mandant_id": mandant.mandant_id,
            "period": period_prefix,
            "requires_human_signoff": True,
            "kennzahlen": {
                "Kz81_net_19_cents": kz81_net,
                "Kz86_net_7_cents": kz86_net,
                "Kz46_13b_base_cents": kz46_net,
                "Kz47_13b_tax_cents": kz47_tax,
                "Kz66_input_vat_cents": kz66_vst,
                "Kz83_vat_payable_cents": kz83_payable,
            },
        }

    def build_draft_xml(self, summary: dict[str, Any]) -> str:
        kz = summary["kennzahlen"]
        root = ET.Element("ElsterUstvaDraft", {"status": "DRAFT_REQUIRES_ADVISOR_SIGNOFF"})
        ET.SubElement(root, "MandantId").text = str(summary["mandant_id"])
        ET.SubElement(root, "Zeitraum").text = str(summary["period"])
        for key, val in kz.items():
            ET.SubElement(root, key.split("_")[0]).text = f"{val / 100:.2f}"
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
