"""Read- and Draft-Only MCP (Model Context Protocol) JSON-RPC 2.0 Server.

Enforces StBerG (§ 2 Abs. 3, § 3, § 6 Abs. 1 Nr. 1, § 57 Abs. 1):
Agents may read status and create `pending_approval` drafts, but are STRICTLY FORBIDDEN
from approving, rejecting, locking (Festschreibung), reversing, deleting, or finalizing exports.
"""
from __future__ import annotations

from typing import Any

from book_keeper.models import DraftEntryCreate

FORBIDDEN_MCP_TOOLS = {
    "approve_entry",
    "approve_journal_entry",
    "reject_entry",
    "reject_journal_entry",
    "lock_batch",
    "lock_posting_batch",
    "festschreibung",
    "reverse_entry",
    "create_reversal_entry",
    "delete_entry",
    "delete_journal_entry",
    "export_datev_extf",
    "finalize_export",
    "submit_elster",
}

MCP_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "list_mandanten",
        "description": "List all active isolated Mandanten with chart of accounts (SKR03/SKR04).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_mandant_status",
        "description": "Read queue counts, document counts, bank tx counts, and GoBD chain status.",
        "inputSchema": {
            "type": "object",
            "properties": {"mandant_id": {"type": "string"}},
            "required": ["mandant_id"],
        },
    },
    {
        "name": "list_approval_queue",
        "description": "List pending_approval draft entries awaiting human sign-off.",
        "inputSchema": {
            "type": "object",
            "properties": {"mandant_id": {"type": "string"}},
            "required": ["mandant_id"],
        },
    },
    {
        "name": "list_documents",
        "description": "List ingested invoices and e-invoice validation status (EN 16931, BR-DE, mismatches).",
        "inputSchema": {
            "type": "object",
            "properties": {"mandant_id": {"type": "string"}},
            "required": ["mandant_id"],
        },
    },
    {
        "name": "list_bank_transactions",
        "description": "List canonical ISO 20022 CAMT v08 bank transactions including return codes.",
        "inputSchema": {
            "type": "object",
            "properties": {"mandant_id": {"type": "string"}},
            "required": ["mandant_id"],
        },
    },
    {
        "name": "create_draft_entry",
        "description": "Create a pending_approval SKR03/SKR04 draft journal entry (never approved or locked).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mandant_id": {"type": "string"},
                "entry_date": {"type": "string"},
                "booking_text": {"type": "string"},
                "gross_amount_cents": {"type": "integer"},
                "debit_account": {"type": "string"},
                "credit_account": {"type": "string"},
                "datev_tax_key": {"type": "string"},
                "document_id": {"type": "string"},
                "bank_tx_id": {"type": "string"},
            },
            "required": ["mandant_id", "entry_date", "booking_text", "gross_amount_cents", "debit_account", "credit_account"],
        },
    },
    {
        "name": "propose_prebooking",
        "description": "Run rules-first Vorkontierung for a document_id or bank_tx_id into the approval queue.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mandant_id": {"type": "string"},
                "document_id": {"type": "string"},
                "bank_tx_id": {"type": "string"},
            },
            "required": ["mandant_id"],
        },
    },
    {
        "name": "verify_gobd_integrity",
        "description": "Verify SHA-256 hash chains for audit events and locked journal entries.",
        "inputSchema": {
            "type": "object",
            "properties": {"mandant_id": {"type": "string"}},
            "required": ["mandant_id"],
        },
    },
]


class BookKeeperMcpServer:
    def __init__(self, service):
        self.service = service

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        req_id = req.get("id")
        method = str(req.get("method") or "")
        params = req.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "perfient-book-keeper-mcp", "version": "1.0.0"},
                    "capabilities": {"tools": {}, "resources": {}},
                },
            }

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SPEC}}

        if method == "resources/list":
            mandanten = self.service.list_mandanten()
            resources = [
                {
                    "uri": f"bookkeeper://mandant/{m.mandant_id}/status",
                    "name": f"{m.name} ({m.chart_of_accounts})",
                    "mimeType": "application/json",
                }
                for m in mandanten
            ]
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": resources}}

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri.startswith("bookkeeper://mandant/") and uri.endswith("/status"):
                mid = uri.removeprefix("bookkeeper://mandant/").removesuffix("/status")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": self.service.get_mandant_status(mid)}]},
                }
            return self._error(req_id, -32602, f"Unknown resource URI: {uri}")

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if tool_name in FORBIDDEN_MCP_TOOLS or any(
                k in tool_name.lower() for k in ("approve", "lock", "festschreib", "reverse", "delete", "submit")
            ):
                mid = args.get("mandant_id")
                if mid and self.service.ledger.get_mandant(mid):
                    self.service.ledger.append_audit_event(
                        mandant_id=mid,
                        actor="mcp-agent",
                        actor_role="mcp_agent",
                        action="MCP_FORBIDDEN_ACTION_BLOCKED",
                        entity_type="mcp_tool",
                        entity_id=tool_name,
                        payload={"reason": "StBerG policy: MCP agents cannot approve, lock, reverse, or delete entries."},
                    )
                return self._error(
                    req_id,
                    -32003,
                    f"StBerG policy violation: MCP tool '{tool_name}' is forbidden. Human advisor sign-off required.",
                )

            try:
                result = self._dispatch_tool(tool_name, args)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "json", "json": result}]}}
            except Exception as exc:
                return self._error(req_id, -32000, str(exc))

        return self._error(req_id, -32601, f"Method not found: {method}")

    def _dispatch_tool(self, tool_name: str, args: dict[str, Any]) -> Any:
        if tool_name == "list_mandanten":
            return {"mandanten": [m.model_dump() for m in self.service.list_mandanten()]}
        mid = str(args.get("mandant_id") or "")
        if not mid:
            raise ValueError("mandant_id is required.")
        if tool_name == "get_mandant_status":
            return self.service.get_mandant_status(mid)
        if tool_name == "list_approval_queue":
            return {"queue": [e.model_dump() for e in self.service.list_queue(mid)]}
        if tool_name == "list_documents":
            return {"documents": [d.model_dump() for d in self.service.ledger.list_documents(mid)]}
        if tool_name == "list_bank_transactions":
            return {"transactions": [t.model_dump() for t in self.service.ledger.list_bank_transactions(mid)]}
        if tool_name == "verify_gobd_integrity":
            return self.service.verify_gobd_integrity(mid)
        if tool_name == "create_draft_entry":
            draft = DraftEntryCreate(
                entry_date=args["entry_date"],
                booking_text=args["booking_text"],
                gross_amount_cents=int(args["gross_amount_cents"]),
                debit_account=str(args["debit_account"]),
                credit_account=str(args["credit_account"]),
                datev_tax_key=str(args.get("datev_tax_key", "0")),
                document_id=args.get("document_id"),
                bank_tx_id=args.get("bank_tx_id"),
            )
            created = self.service.create_draft_entry(
                mandant_id=mid,
                payload=draft,
                proposed_by="mcp-agent",
                proposal_source="mcp_draft",
            )
            return created.model_dump()
        if tool_name == "propose_prebooking":
            if args.get("document_id"):
                return self.service.prebook_document(mid, str(args["document_id"]), proposed_by="mcp-agent").model_dump()
            if args.get("bank_tx_id"):
                return self.service.prebook_bank_transaction(mid, str(args["bank_tx_id"]), proposed_by="mcp-agent").model_dump()
            raise ValueError("Provide either document_id or bank_tx_id.")
        raise ValueError(f"Unknown MCP tool: {tool_name}")

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
