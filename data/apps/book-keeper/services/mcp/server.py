"""Offline HTTP JSON-RPC 2.0 MCP server exposing read + draft-creation tools ONLY."""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from book_keeper.service import BookKeeperService

PORT = int(os.environ.get("MCP_PORT", "8765"))
SERVICE = BookKeeperService(
    base_dir=Path(os.environ.get("BOOKKEEPER_DATA_DIR", "/vault/state")),
    vault_root=Path(os.environ.get("BOOKKEEPER_VAULT_ROOT", "/vault")),
)


class McpHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "mode": "read_and_draft_only"})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path not in {"/mcp", "/"}:
            self._send_json(404, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        request_obj = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        response = SERVICE.mcp.handle_request(request_obj)
        self._send_json(200, response)

    def log_message(self, format: str, *args) -> None:
        return


def main() -> None:
    HTTPServer(("0.0.0.0", PORT), McpHandler).serve_forever()


if __name__ == "__main__":
    main()
