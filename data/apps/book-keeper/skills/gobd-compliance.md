---
name: gobd-compliance
description: GoBD immutability, append-only vaulting, SHA-256 hash chaining, Festschreibung deadlines, and Generalumkehrbuchung reversal rules.
tools:
  - bookkeeper_verify_gobd_chain
  - bookkeeper_get_mandant_status
---

# GoBD Compliance Guidelines

1. **Unveränderbarkeit (Immutability)**: Every incoming bank statement (FinTS, EBICS, manual upload) and invoice/document MUST be hashed (SHA-256) on untouched raw bytes and archived in the append-only GoBD vault before parsing.
2. **Per-Mandant Isolation**: Each Mandant lives in an isolated database schema/file with its own AES-256-GCM DEK wrapped by the Kanzlei Master KEK (TPM 2.0 + advisor passphrase recovery).
3. **Festschreibung (Batch Locking)**: Lock posting batches by the end of the following month (UStVA deadline). Database triggers reject any `UPDATE` or `DELETE` on locked batches, entries, lines, vault objects, and audit events.
4. **Generalumkehrbuchung (Reversal Only)**: Corrections to locked postings are permitted ONLY via a linked reversal entry referencing the original `entry_id` with a mandatory reason.
