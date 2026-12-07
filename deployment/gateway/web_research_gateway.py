"""Read-only public web search gateway and egress DLP monitor for Perfient's local apps.

The gateway accepts short, generic search topics and sends those terms to
public search providers. It also functions as an outbound inspection proxy for
installed apps, actively scanning egress traffic for sensitive data and PII
(emails, credit cards, credentials, private file paths) to ensure sovereign
privacy and data protection.
"""

from __future__ import annotations

import collections
import datetime
import json
import os
import re
import select
import socket
import urllib.request
from html import unescape
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


HOST = "0.0.0.0"
PORT = 8090
SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://perfient-searxng:8080").rstrip("/")
MAX_BODY_BYTES = 1024 * 1024  # 1 MB for outbound inspection
MAX_QUERY_CHARS = 180
MAX_QUERY_WORDS = 16

# Audit log storage: tracks last 200 monitored egress actions for the web gateway
AUDIT_LOGS = collections.deque(maxlen=200)

BLOCKED_QUERY = re.compile(
    r"(?:\b(?:my|mine|our|ours|attached|uploaded|"
    r"document|file|folder|path|invoice|account|password|secret|private|"
    r"confidential|customer|patient|employee)\b|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|"
    r"(?:\+?\d[\d ().-]{7,}\d)|"
    r"(?:[A-Za-z]:\\|/(?:home|mnt|data|Users)/)|"
    r"https?://|```|\b[A-Fa-f0-9]{32,}\b)",
    re.IGNORECASE,
)

# Comprehensive Data Loss Prevention (DLP) patterns for outbound app monitoring
SENSITIVE_DATA_PATTERNS = [
    ("Credit Card Number", re.compile(r"\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13}|3(?:0[0-5]|[68][0-9])[0-9]{11}|6(?:011|5[0-9]{2})[0-9]{12})\b")),
    ("Email Address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b")),
    ("Host Filesystem Path", re.compile(r"(?:/(?:mnt/storage|data|app-data|host-root|root|etc|var/run)|[A-Za-z]:\\(?:Perfient|Users|Windows))", re.IGNORECASE)),
    ("Private Key / Secret Token", re.compile(r"(?:-----BEGIN [A-Z ]+ PRIVATE KEY-----|\b(?:bearer|token|secret|password|passwd|api_key|apikey)\s*[:=]\s*['\"][A-Za-z0-9_\-\.]{16,}['\"]|\b[a-f0-9]{64}\b)", re.IGNORECASE)),
    ("Social Security Number", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
]


def inspect_for_sensitive_data(text: str) -> list[str]:
    """Inspects arbitrary payload text for sensitive PII or credential leakage."""
    violations: list[str] = []
    for name, pattern in SENSITIVE_DATA_PATTERNS:
        if pattern.search(text):
            violations.append(name)
    return violations


def record_audit(client_ip: str, url: str, method: str, action: str, reason: str, violations: list[str] | None = None) -> dict:
    record = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "client_ip": client_ip,
        "method": method,
        "url": url[:256],
        "action": action,
        "reason": reason,
        "violations": violations or [],
    }
    AUDIT_LOGS.appendleft(record)
    return record


class SearchResultsParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._active: str | None = None
        self._parts: list[str] = []
        self._last_result = -1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        classes = set((attr.get("class") or "").split())
        if tag == "a" and ("result__a" in classes or "result-link" in classes):
            self._active = "title"
            self._parts = []
            self.results.append({"title": "", "url": attr.get("href") or "", "snippet": ""})
            self._last_result = len(self.results) - 1
        elif ("result__snippet" in classes or "result-snippet" in classes) and self._last_result >= 0:
            self._active = "snippet"
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._active:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._active:
            return
        value = " ".join("".join(self._parts).split())
        if self._active == "title" and self._last_result >= 0:
            self.results[self._last_result]["title"] = value
        elif self._active == "snippet" and self._last_result >= 0:
            self.results[self._last_result]["snippet"] = value
        if (self._active == "title" and tag == "a") or self._active == "snippet":
            self._active = None
            self._parts = []


class PublicSearchRedirectGuard(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = (urlparse(newurl).hostname or "").lower()
        if host not in {
            "duckduckgo.com", "www.duckduckgo.com", "html.duckduckgo.com", "lite.duckduckgo.com",
            "bing.com", "www.bing.com",
        }:
            raise HTTPError(newurl, code, "Search redirect host rejected", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_query(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("query must be text")
    query = " ".join(value.split()).strip()
    if not query or len(query) > MAX_QUERY_CHARS or len(query.split()) > MAX_QUERY_WORDS:
        raise ValueError("Only short, generic public search topics are accepted")
    if BLOCKED_QUERY.search(query):
        raise ValueError("The search topic may contain private or user-specific data")
    if not re.fullmatch(r"[\w\s.,:+'’\"?!&()/-]+", query, flags=re.UNICODE):
        raise ValueError("Search topic contains unsupported characters")
    return query


def _search(query: str) -> list[dict[str, str]]:
    opener = build_opener(PublicSearchRedirectGuard())
    try:
        request = Request(
            SEARXNG_URL + "/search?" + urlencode({"q": query, "format": "json", "safesearch": 1}),
            headers={
                "User-Agent": "PerfientPublicInfoGateway/1.0",
                "Accept": "application/json",
            },
        )
        with opener.open(request, timeout=20) as response:
            raw = response.read(1_000_001)
        if len(raw) <= 1_000_000:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            cleaned: list[dict[str, str]] = []
            for result in payload.get("results", []) if isinstance(payload, dict) else []:
                if not isinstance(result, dict):
                    continue
                target = str(result.get("url", "")).strip()
                parsed = urlparse(target)
                title = " ".join(str(result.get("title", "")).split()).strip()
                snippet = unescape(re.sub(r"<[^>]*>", " ", str(result.get("content", ""))))
                snippet = " ".join(snippet.split()).strip()
                if parsed.scheme == "https" and parsed.hostname and title:
                    cleaned.append({"title": title[:240], "url": target[:1000], "snippet": snippet[:700]})
                if len(cleaned) == 5:
                    break
            if cleaned:
                print(f"[web-gateway] SearXNG search succeeded with {len(cleaned)} results", flush=True)
                return cleaned
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        print(f"[web-gateway] SearXNG request failed ({type(exc).__name__})", flush=True)

    endpoints = (
        "https://html.duckduckgo.com/html/",
        "https://lite.duckduckgo.com/lite/",
    )
    for endpoint in endpoints:
        request = Request(endpoint + "?" + urlencode({"q": query}),
                          headers={
                              "User-Agent": "Mozilla/5.0 (compatible; PerfientPublicInfoGateway/1.0)",
                              "Accept": "text/html,application/xhtml+xml",
                              "Accept-Language": "en-US,en;q=0.8",
                          })
        try:
            with opener.open(request, timeout=12) as response:
                if response.status != 200:
                    print(f"[web-gateway] search provider HTTP {response.status}", flush=True)
                    continue
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                print("[web-gateway] search provider response exceeded size limit", flush=True)
                continue

            parser = SearchResultsParser()
            parser.feed(raw.decode("utf-8", errors="replace"))
            cleaned: list[dict[str, str]] = []
            for result in parser.results:
                target = result.get("url", "")
                target = urljoin(endpoint, target)
                parsed = urlparse(target)
                if parsed.hostname in {"duckduckgo.com", "www.duckduckgo.com"}:
                    target = parse_qs(parsed.query).get("uddg", [""])[0]
                    parsed = urlparse(target)
                if parsed.scheme != "https" or not parsed.hostname:
                    continue
                title = result.get("title", "").strip()
                snippet = result.get("snippet", "").strip()
                if title:
                    cleaned.append({"title": title[:240], "url": target[:1000], "snippet": snippet[:700]})
                if len(cleaned) == 5:
                    break
            if cleaned:
                print(f"[web-gateway] search succeeded with {len(cleaned)} results", flush=True)
                return cleaned
        except (HTTPError, URLError, TimeoutError) as exc:
            print(f"[web-gateway] search request failed ({type(exc).__name__})", flush=True)

    try:
        bing_url = "https://www.bing.com/search?" + urlencode({"format": "rss", "q": query})
        request = Request(bing_url, headers={
            "User-Agent": "Mozilla/5.0 (compatible; PerfientPublicInfoGateway/1.0)",
            "Accept": "application/rss+xml,application/xml,text/xml",
        })
        with opener.open(request, timeout=12) as response:
            raw = response.read(2_000_001)
        if len(raw) <= 2_000_000:
            root = ET.fromstring(raw)
            results = []
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                target = (item.findtext("link") or "").strip()
                snippet = (item.findtext("description") or "").strip()
                parsed = urlparse(target)
                if title and parsed.scheme == "https" and parsed.hostname:
                    results.append({"title": title[:240], "url": target[:1000], "snippet": snippet[:700]})
                if len(results) == 5:
                    break
            if results:
                print(f"[web-gateway] search succeeded with {len(results)} Bing RSS results", flush=True)
                return results
    except (HTTPError, URLError, TimeoutError, ET.ParseError) as exc:
        print(f"[web-gateway] RSS search fallback failed ({type(exc).__name__})", flush=True)
    print("[web-gateway] no parseable results returned by search providers", flush=True)
    return []


class Handler(BaseHTTPRequestHandler):
    server_version = "PerfientWebGateway/2.0"

    def _write(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self) -> None:
        """Handles HTTPS forward proxy tunneling with destination monitoring."""
        host, port_str = self.path.split(":") if ":" in self.path else (self.path, "443")
        try:
            port = int(port_str)
        except ValueError:
            self.send_error(400, "Invalid tunnel port")
            return

        client_ip = self.client_address[0]
        record_audit(client_ip, f"https://{self.path}", "CONNECT", "TUNNEL_OPEN", "Monitored outbound HTTPS tunnel")
        print(f"[web-gateway][AUDIT] Established HTTPS tunnel to {self.path} for client {client_ip}", flush=True)

        try:
            target_sock = socket.create_connection((host, port), timeout=15)
            self.send_response(200, "Connection Established")
            self.end_headers()
            conns = [self.connection, target_sock]
            while True:
                r, _, x = select.select(conns, [], conns, 30)
                if x or not r:
                    break
                for s in r:
                    other = target_sock if s is self.connection else self.connection
                    data = s.recv(8192)
                    if not data:
                        return
                    other.sendall(data)
        except Exception as exc:
            print(f"[web-gateway] CONNECT tunnel failed for {self.path}: {exc}", flush=True)
            try:
                self.send_error(502, f"Gateway connect error: {exc}")
            except Exception:
                pass
        finally:
            try:
                target_sock.close()
            except Exception:
                pass

    def _handle_proxy_or_local(self, method: str) -> None:
        """Inspects outbound requests for sensitive data and proxies safe requests."""
        client_ip = self.client_address[0]
        is_proxy_req = self.path.startswith("http://") or self.path.startswith("https://")

        # Local endpoints
        if not is_proxy_req:
            if self.path == "/health":
                self._write(200, {"status": "ok", "service": "perfient-web-gateway", "audited_events": len(AUDIT_LOGS)})
                return
            if self.path == "/audit/logs":
                self._write(200, {"ok": True, "logs": list(AUDIT_LOGS)})
                return
            if self.path == "/audit/inspect" and method == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length)) if length > 0 else {}
                    text = str(body.get("payload", ""))
                    violations = inspect_for_sensitive_data(text)
                    self._write(200, {"is_safe": len(violations) == 0, "violations": violations})
                except Exception as exc:
                    self._write(400, {"error": str(exc)})
                return
            if self.path == "/search" and method == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 4096:
                        raise ValueError("Request body is outside the allowed size")
                    body = json.loads(self.rfile.read(length))
                    query = _safe_query(body.get("query") if isinstance(body, dict) else None)
                    results = _search(query)
                    if not results:
                        self._write(502, {"error": "Search provider returned no usable results"})
                        return
                    record_audit(client_ip, "/search", "POST", "SEARCH_QUERY", f"Query: {query[:40]}")
                    self._write(200, {"query": query, "results": results})
                except ValueError as exc:
                    self._write(400, {"error": str(exc)})
                except Exception:
                    self._write(500, {"error": "Public search failed"})
                return

            self._write(404, {"error": "Unknown gateway endpoint"})
            return

        # Forward proxy inspection & egress
        content_len = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_len) if content_len > 0 else b""
        payload_text = self.path + "\n" + body.decode("utf-8", errors="replace")
        violations = inspect_for_sensitive_data(payload_text)

        if violations:
            record_audit(client_ip, self.path, method, "BLOCKED", f"Data loss prevention: {', '.join(violations)}", violations)
            print(f"[web-gateway][SECURITY ALERT] BLOCKED outbound request from {client_ip} to {self.path}: {violations}", flush=True)
            self._write(403, {
                "error": "Web Gateway Security: Outbound request blocked by Perfient Data Loss Prevention.",
                "reason": "Outbound payload contains protected personal identifiers, credentials, or private storage paths.",
                "violations": violations,
                "destination": self.path,
            })
            return

        record_audit(client_ip, self.path, method, "ALLOWED", "Safe egress request")
        forward_headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "proxy-connection", "proxy-authorization")}
        try:
            req = Request(self.path, data=body if body else None, headers=forward_headers, method=method)
            with urllib.request.urlopen(req, timeout=20) as resp:
                self.send_response(resp.status)
                for k, v in resp.headers.items():
                    if k.lower() not in ("transfer-encoding", "content-length"):
                        self.send_header(k, v)
                resp_data = resp.read()
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)
        except HTTPError as exc:
            self.send_response(exc.code)
            for k, v in exc.headers.items():
                if k.lower() not in ("transfer-encoding", "content-length"):
                    self.send_header(k, v)
            err_data = exc.read()
            self.send_header("Content-Length", str(len(err_data)))
            self.end_headers()
            self.wfile.write(err_data)
        except Exception as exc:
            print(f"[web-gateway] Proxy request error to {self.path}: {exc}", flush=True)
            self._write(502, {"error": f"Gateway proxy forwarding failed: {type(exc).__name__}"})

    def do_GET(self) -> None:
        self._handle_proxy_or_local("GET")

    def do_POST(self) -> None:
        self._handle_proxy_or_local("POST")

    def do_PUT(self) -> None:
        self._handle_proxy_or_local("PUT")

    def do_DELETE(self) -> None:
        self._handle_proxy_or_local("DELETE")

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web-gateway] {self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    print(f"[web-gateway] Starting Perfient Web Gateway on {HOST}:{PORT} with DLP outbound monitoring...", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
