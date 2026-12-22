"""Offline HTTP wrapper for Mustangproject CLI (Apache-2.0) e-invoice validation & XML extraction."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MUSTANG_JAR = Path(os.environ.get("MUSTANG_JAR", "/opt/mustang/Mustang-CLI.jar"))
PORT = int(os.environ.get("MUSTANG_PORT", "8085"))


def _jar_ready() -> bool:
    return MUSTANG_JAR.is_file() and bool(shutil.which("java"))


def _run_mustang_validate(raw_bytes: bytes, filename: str) -> dict:
    if not _jar_ready():
        return {"ok": False, "engine": "unavailable", "detail": "Mustang-CLI.jar not staged offline."}

    suffix = Path(filename).suffix or ".pdf"
    with tempfile.TemporaryDirectory(prefix="mustang_") as tmpdir:
        in_file = Path(tmpdir) / f"invoice{suffix}"
        xml_out = Path(tmpdir) / "extracted.xml"
        in_file.write_bytes(raw_bytes)

        val_proc = subprocess.run(
            ["java", "-jar", str(MUSTANG_JAR), "--action", "validate", "--source", str(in_file)],
            capture_output=True,
            text=True,
            timeout=60,
            shell=False,
        )
        extracted_xml_b64 = None
        if suffix.lower() == ".pdf":
            subprocess.run(
                [
                    "java",
                    "-jar",
                    str(MUSTANG_JAR),
                    "--action",
                    "extract",
                    "--source",
                    str(in_file),
                    "--out",
                    str(xml_out),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                shell=False,
            )
            if xml_out.is_file():
                extracted_xml_b64 = base64.b64encode(xml_out.read_bytes()).decode("ascii")

        return {
            "ok": val_proc.returncode == 0,
            "engine": "mustangproject",
            "returncode": val_proc.returncode,
            "stdout": val_proc.stdout[:16000],
            "stderr": val_proc.stderr[:4000],
            "extracted_xml_b64": extracted_xml_b64,
        }


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "jar_available": _jar_ready()})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path != "/validate":
            self._send_json(404, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        raw_b64 = payload.get("content_b64", "")
        filename = payload.get("filename", "invoice.pdf")
        try:
            raw_bytes = base64.b64decode(raw_b64)
            result = _run_mustang_validate(raw_bytes, filename)
            self._send_json(200 if result.get("engine") == "mustangproject" else 503, result)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args) -> None:
        return


def main() -> None:
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
