# Perfient Book Keeper

Offline, on-premise German double-entry bookkeeping (*doppelte Buchführung* with **SKR03** and **SKR04**) and GoBD pre-accounting app for **PerfientOS** / **Perfient Box**, built for German tax advisor offices (*Steuerkanzleien*).

## Key Principles
- **100% Offline / Zero Cloud Calls**: Runs locally inside `bookkeeper-internal` Docker network. Uses only Perfient Box local LLM endpoints (`lemonade`, `ollama`, `llama-cpp`, `vllm`, `localhost`) and refuses external cloud LLM fallbacks.
- **Human Sign-Off (StBerG)**: Compliant with § 2 Abs. 3, § 3, § 6 Abs. 1 Nr. 1, and § 57 Abs. 1 StBerG. Automation and MCP agents may ONLY read and prepare `pending_approval` drafts. Approval, batch locking (*Festschreibung*), reversals (*Generalumkehrbuchung*), and DATEV/ELSTER finalization require a qualified human professional.
- **GoBD Immutability & Encryption**:
  - Per-Mandant isolated PostgreSQL schemas & roles (`db/postgres/`) and isolated SQLite ledgers (for in-process PerfientOS runtime).
  - Per-Mandant AES-256-GCM DEKs wrapped by the Kanzlei Master KEK (TPM 2.0 unseal probe + Scrypt advisor passphrase recovery).
  - Raw unmodified bytes hashed with **SHA-256** immediately upon ingestion in an append-only vault.
  - Database-level `BEFORE UPDATE` / `BEFORE DELETE` triggers block edits to locked postings (*Festschreibung*), vault objects, and hash-chained `audit_events`.
  - Corrections only via linked *Generalumkehrbuchung* reversal entries.
- **Reuse of PerfientOS Apps**:
  - **File Manager** (`core.apps.files_policy`): Safe watch-folder scanning and upload path validation.
  - **Communication Hub** (`communication-hub`): Reuses configured IMAP accounts and SSL/TLS connection patterns for invoice email ingestion.

## Architecture & Building Blocks
- Inspired by **Speicherstadt/haben** (EÜR/Bilanz, ZUGFeRD/XRechnung, receipt matching, ELSTER worker slot, DATEV export, MCP support).
- Seeded chart-of-accounts metadata (SKR03 & SKR04) and ISO 18245 MCC mappings inspired by **scka-de/german-accounting** (MIT).
- Deterministic-first pre-booking inspired by **GalieJJ/accounti**.
- **Universal Bank Feed Service**: Canonical ISO 20022 **CAMT v08** (`camt.052/053/054.001.08`), **FinTS 3.0** (`python-fints`, raw `rawDocuments` preserved before parsing), **EBICS** (`ebics-api-client-python`, C52/C53/C54/STA/VMK), and manual uploads (CAMT, MT940/MT942, PAIN.001, OFX, CSV, PDF) preserving SEPA return reason codes (e.g. `AC04`).
- **Universal Document & E-Invoice Pipeline**: Offline **Mustangproject** (Apache-2.0) wrapper + built-in EN 16931 / German **BR-DE** validator, OCR skip on valid XML, PDF-vs-XML visible total cross-check (`PDF_XML_TOTAL_MISMATCH`), and local Tesseract OCR + local-only LLM fallback.
- **DATEV EXTF v700 Export**: UTF-8 semicolon-delimited *Buchungsstapel* CSV + ZIP with `Beraternummer`, `Mandantennummer`, `Steuerschlüssel`, `Festschreibekennzeichen`, Generalumkehr BU keys, `Beleglink`, and decrypted receipt images.

## Running the Offline Docker Compose Stack
```bash
cp .env.example .env
# Edit BOOKKEEPER_PG_PASSWORD in .env
docker compose up -d
# Optional offline ELSTER/ERiC worker:
docker compose --profile elster up -d
```

## Security & Testing
```bash
# From PerfientOS repo root
PYTHONPATH=src pytest data/apps/book-keeper/tests/test_book_keeper.py -v
```
