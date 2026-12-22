"""DATEV EXTF v700 Buchungsstapel CSV & ZIP Exporter (UTF-8, Kanzlei-Rechnungswesen ready)."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import date, datetime
from pathlib import Path

from book_keeper.chart_of_accounts import ChartOfAccountsRegistry
from book_keeper.models import JournalEntry, Mandant, PostingBatch


def _fmt_german_amount(cents: int) -> str:
    euros = abs(cents) / 100.0
    return f"{euros:.2f}".replace(".", ",")


def _fmt_datev_belegdatum(iso_date: str) -> str:
    d = date.fromisoformat(iso_date[:10])
    return f"{d.day:02d}{d.month:02d}"


def _fmt_yyyymmdd(iso_date: str) -> str:
    return iso_date[:10].replace("-", "")


def _csv_quote(val: str) -> str:
    clean = str(val or "").replace('"', '""').replace("\r", " ").replace("\n", " ")
    return f'"{clean}"'


EXTF_COLUMNS = [
    "Umsatz (ohne Soll/Haben-Kz)",
    "Soll/Haben-Kennzeichen",
    "WKZ Umsatz",
    "Kurs",
    "Basis-Umsatz",
    "WKZ Basis-Umsatz",
    "Konto",
    "Gegenkonto (ohne BU-Schlüssel)",
    "BU-Schlüssel",
    "Belegdatum",
    "Belegfeld 1",
    "Belegfeld 2",
    "Skonto",
    "Buchungstext",
    "Postensperre",
    "Diverse Adressnummer",
    "Geschäftspartnerbank",
    "Sachverhalt",
    "Zinssperre",
    "Beleglink",
]


class DatevExtfExporter:
    def __init__(self, coa: ChartOfAccountsRegistry):
        self.coa = coa

    def build_extf_csv(
        self,
        *,
        mandant: Mandant,
        batch: PostingBatch,
        entries: list[JournalEntry],
        actor: str = "advisor",
    ) -> bytes:
        """Generate UTF-8 semicolon-delimited DATEV EXTF v700 Buchungsstapel CSV."""
        now_ts = datetime.now().strftime("%Y%m%d%H%M%S000")
        wj_begin = f"{batch.period_year}{mandant.fiscal_year_start_month:02d}01"
        festschreibekz = "1" if batch.status == "locked" else "0"

        # Official 31-field DATEV EXTF header row
        header_fields = [
            _csv_quote("EXTF"),             # 1: Format identifier
            "700",                          # 2: Version
            "21",                           # 3: Data category (21 = Buchungsstapel)
            _csv_quote("Buchungsstapel"),   # 4: Format name
            "13",                           # 5: Format version
            now_ts,                         # 6: Created timestamp
            "",                             # 7: Imported timestamp
            _csv_quote("PB"),               # 8: Origin (Perfient Book Keeper)
            _csv_quote(actor),              # 9: Exported by
            _csv_quote(""),                 # 10: Imported by
            str(mandant.beraternummer),     # 11: Beraternummer
            str(mandant.mandantennummer),   # 12: Mandantennummer
            wj_begin,                       # 13: WJ-Beginn
            "4",                            # 14: Sachkontenlänge
            _fmt_yyyymmdd(batch.period_start),  # 15: Datum von
            _fmt_yyyymmdd(batch.period_end),    # 16: Datum bis
            _csv_quote(batch.description or f"Stapel {batch.period_year}-{batch.period_month:02d}"),  # 17: Bezeichnung
            _csv_quote("PB"),               # 18: Diktatkürzel
            "1",                            # 19: Buchungstyp (1 = FiBu)
            "0",                            # 20: Rechnungslegungszweck
            festschreibekz,                 # 21: Festschreibung (1 = locked, 0 = draft)
            _csv_quote("EUR"),              # 22: WKZ
            "", "", "", "", "", "", "", "", "",  # 23..31 reserved
        ]

        lines = [
            ";".join(header_fields),
            ";".join(EXTF_COLUMNS),
        ]

        for entry in entries:
            if entry.status == "rejected":
                continue
            bu_key = entry.datev_tax_key or "0"
            if entry.is_reversal:
                bu_key = self.coa.get_reversal_tax_key(bu_key)
                sh = "H"
            else:
                sh = "S"

            belegfeld1 = str(entry.posting_number or entry.entry_id)[:36]
            buchungstext = (entry.booking_text or "")[:60]
            beleglink = f'BEDI "{entry.document_id}"' if entry.document_id else ""

            row = [
                _fmt_german_amount(entry.gross_amount_cents),
                _csv_quote(sh),
                _csv_quote(entry.currency or "EUR"),
                "",
                "",
                "",
                str(entry.debit_account),
                str(entry.credit_account),
                _csv_quote(bu_key if bu_key != "0" else ""),
                _fmt_datev_belegdatum(entry.entry_date),
                _csv_quote(belegfeld1),
                "",
                "",
                _csv_quote(buchungstext),
                "",
                "",
                "",
                "",
                "",
                _csv_quote(beleglink),
            ]
            lines.append(";".join(row))

        return ("\r\n".join(lines) + "\r\n").encode("utf-8-sig")

    def export_batch_zip(
        self,
        *,
        ledger_store,
        vault,
        dek: bytes,
        mandant: Mandant,
        batch: PostingBatch,
        actor: str = "advisor",
        actor_role: str = "steuerberater",
    ) -> tuple[str, bytes]:
        """Package EXTF CSV, linked decrypted receipt images, and SHA-256 manifest into a ZIP."""
        entries = ledger_store.list_journal_entries(mandant.mandant_id, batch_id=batch.batch_id)
        csv_bytes = self.build_extf_csv(mandant=mandant, batch=batch, entries=entries, actor=actor)
        csv_name = f"EXTF_{mandant.beraternummer}_{mandant.mandantennummer}_{batch.period_year}{batch.period_month:02d}.csv"

        manifest_files: dict[str, str] = {csv_name: hashlib.sha256(csv_bytes).hexdigest()}
        buf = io.BytesIO()
        seen_docs: set[str] = set()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(csv_name, csv_bytes)
            for entry in entries:
                if not entry.document_id or entry.document_id in seen_docs or entry.status == "rejected":
                    continue
                doc = ledger_store.get_document(mandant.mandant_id, entry.document_id)
                if not doc:
                    continue
                try:
                    v_obj, raw_bytes = vault.read_raw(
                        ledger_store=ledger_store,
                        mandant_id=mandant.mandant_id,
                        dek=dek,
                        object_id=doc.vault_object_id,
                    )
                except Exception:
                    continue
                safe_name = Path(v_obj.original_filename).name
                arc_path = f"belege/{doc.doc_id}_{safe_name}"
                zf.writestr(arc_path, raw_bytes)
                manifest_files[arc_path] = v_obj.raw_sha256
                seen_docs.add(entry.document_id)

            manifest = {
                "mandant_id": mandant.mandant_id,
                "beraternummer": mandant.beraternummer,
                "mandantennummer": mandant.mandantennummer,
                "batch_id": batch.batch_id,
                "batch_status": batch.status,
                "festschreibekennzeichen": 1 if batch.status == "locked" else 0,
                "entries_count": sum(1 for e in entries if e.status != "rejected"),
                "exported_by": actor,
                "exported_at": datetime.now().isoformat(),
                "sha256": manifest_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

        ledger_store.append_audit_event(
            mandant_id=mandant.mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="DATEV_EXTF_EXPORTED",
            entity_type="posting_batch",
            entity_id=batch.batch_id,
            payload={
                "csv_filename": csv_name,
                "entries_count": sum(1 for e in entries if e.status != "rejected"),
                "receipts_attached": len(seen_docs),
                "festschreibekennzeichen": 1 if batch.status == "locked" else 0,
            },
        )
        zip_name = f"DATEV_{mandant.slug}_{batch.period_year}{batch.period_month:02d}.zip"
        return zip_name, buf.getvalue()
