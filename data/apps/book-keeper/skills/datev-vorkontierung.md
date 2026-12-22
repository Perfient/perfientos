---
name: datev-vorkontierung
description: Deterministic-first SKR03/SKR04 pre-booking, DATEV Steuerschlüssel selection, and versioned rule learning from human overrides.
tools:
  - bookkeeper_propose_prebooking
  - bookkeeper_create_draft_entry
  - bookkeeper_list_queue
---

# DATEV Vorkontierung (Pre-Booking) Rules

1. **Rules-First Order**:
   - Tier 1: Active versioned deterministic rule for the specific Mandant (matching IBAN, vendor VAT ID, vendor name, MCC, return code, or pattern).
   - Tier 2: Seeded German accounting structural/MCC rules (§ 13b UStG reverse charge, bank return codes such as `AC04`, ISO 18245 MCC -> SKR03/SKR04).
   - Tier 3: Local Perfient Box LLM fallback ONLY when Tiers 1 & 2 do not match.
2. **Common DATEV BU-Schlüssel**:
   - `0` / none: Tax-free / non-taxable
   - `2`: 7% USt (output VAT)
   - `3`: 19% USt (output VAT)
   - `8`: 7% Vorsteuer (input VAT)
   - `9`: 19% Vorsteuer (input VAT)
   - `94`: § 13b UStG Reverse Charge (19% VSt + USt)
   - `20 / 22 / 23 / 28 / 29`: Generalumkehr reversal markers for EXTF export
3. **Human Sign-Off**: Every proposal enters `pending_approval` with `is_locked = false`. Human overrides automatically create a new versioned deterministic rule for that Mandant.
