"""Seeded SKR03 / SKR04 Chart of Accounts, ISO 18245 MCC mappings, and DATEV Steuerschlüssel registry.

Metadata inspired by scka-de/german-accounting (MIT).
"""
from __future__ import annotations

import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"


class ChartOfAccountsRegistry:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = Path(data_dir)
        self._charts: dict[str, list[dict]] = {
            "SKR03": json.loads((self.data_dir / "skr03_accounts.json").read_text(encoding="utf-8")),
            "SKR04": json.loads((self.data_dir / "skr04_accounts.json").read_text(encoding="utf-8")),
        }
        self._by_num: dict[str, dict[str, dict]] = {
            chart: {row["account"]: row for row in rows}
            for chart, rows in self._charts.items()
        }
        self._by_role: dict[str, dict[str, dict]] = {
            chart: {row["role"]: row for row in rows}
            for chart, rows in self._charts.items()
        }
        self._mcc_list: list[dict] = json.loads((self.data_dir / "mcc_mappings.json").read_text(encoding="utf-8"))
        self._mcc_by_code: dict[str, dict] = {row["mcc"]: row for row in self._mcc_list}
        self._tax_keys: dict[str, dict] = json.loads((self.data_dir / "datev_tax_keys.json").read_text(encoding="utf-8"))

    def list_accounts(self, chart: str) -> list[dict]:
        key = chart.upper()
        if key not in self._charts:
            raise ValueError(f"Unsupported chart of accounts: {chart}. Expected SKR03 or SKR04.")
        return list(self._charts[key])

    def get_account(self, chart: str, account: str) -> dict | None:
        return self._by_num.get(chart.upper(), {}).get(str(account).strip())

    def get_by_role(self, chart: str, role: str) -> str:
        row = self._by_role.get(chart.upper(), {}).get(role)
        if not row:
            raise KeyError(f"Role '{role}' not found in chart '{chart}'.")
        return row["account"]

    def search(self, chart: str, query: str) -> list[dict]:
        q = (query or "").strip().lower()
        accounts = self.list_accounts(chart)
        if not q:
            return accounts
        return [
            a
            for a in accounts
            if q in a["account"].lower() or q in a["name"].lower() or q in a.get("role", "").lower()
        ]

    def list_mcc_mappings(self) -> list[dict]:
        return list(self._mcc_list)

    def lookup_mcc(self, mcc: str | None, chart: str) -> dict | None:
        if not mcc:
            return None
        entry = self._mcc_by_code.get(str(mcc).strip())
        if not entry:
            return None
        acct_key = "skr03" if chart.upper() == "SKR03" else "skr04"
        return {
            "mcc": entry["mcc"],
            "label": entry["label"],
            "account": entry[acct_key],
            "datev_tax_key": entry["datev_tax_key"],
            "vat_rate": float(entry["vat_rate"]),
        }

    def list_tax_keys(self) -> dict[str, dict]:
        return dict(self._tax_keys)

    def get_reversal_tax_key(self, tax_key: str) -> str:
        info = self._tax_keys.get(str(tax_key or "0").strip())
        if info and info.get("reversal_key"):
            return str(info["reversal_key"])
        return "20"

    def compact_prompt_table(self, chart: str) -> str:
        """Compact list of accounts for local LLM pre-booking context."""
        lines = [f"{a['account']}: {a['name']} (BU {a['default_tax_key']})" for a in self.list_accounts(chart)]
        return "\n".join(lines)
