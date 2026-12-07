"""
Perfient Customer Support Application Router.

Provides a white-labelled, multi-customer website customer support agent
with website crawling, document knowledge base (PDF, DOCX, TXT, MD), RAG,
Q&A management, conversation inbox, live human handoff, lead capture, analytics,
and embeddable client widget.
"""
import asyncio
import hashlib
import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Header, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from core.config import DATA_DIR, CHAT_MODEL_NAME, LEMONADE_API_KEY
from core.sdk import get_sdk

sdk = get_sdk("customer-support")

logger = logging.getLogger("perfient.customer_support")

router = APIRouter(prefix="/api/customer-support", tags=["customer-support"])

# Database file location
_CS_DB_DIR = os.path.join(DATA_DIR, ".perfient")
CS_DB_PATH = os.environ.get(
    "CUSTOMER_SUPPORT_DB_PATH",
    os.path.join(_CS_DB_DIR, "customer_support.sqlite3") if os.path.exists(DATA_DIR) else os.path.join(os.path.abspath("data"), "customer_support.sqlite3")
)


def _connect_cs_db():
    import sqlite3
    db_file = Path(CS_DB_PATH).resolve()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def _init_cs_db():
    with _connect_cs_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_sites (
                site_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                allowed_domains TEXT DEFAULT '',
                crawl_frequency TEXT DEFAULT 'manual',
                include_patterns TEXT DEFAULT '',
                exclude_patterns TEXT DEFAULT '',
                last_crawl_status TEXT DEFAULT 'not_started',
                last_crawl_at REAL DEFAULT NULL,
                pages_crawled INTEGER DEFAULT 0,
                pages_indexed INTEGER DEFAULT 0,
                config_json TEXT DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_documents (
                doc_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                chars INTEGER DEFAULT 0,
                status TEXT DEFAULT 'ready',
                error TEXT DEFAULT NULL,
                created_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_chunks (
                chunk_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_title TEXT NOT NULL,
                source_url TEXT DEFAULT '',
                content TEXT NOT NULL,
                chunk_index INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                embedding_json TEXT DEFAULT NULL
            )
        """)
        try:
            conn.execute("ALTER TABLE cs_chunks ADD COLUMN embedding_json TEXT DEFAULT NULL")
        except Exception:
            pass
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS cs_chunks_fts USING fts5(
                chunk_id UNINDEXED,
                site_id UNINDEXED,
                source_title,
                content
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_qa (
                qa_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                category TEXT DEFAULT 'General',
                is_active INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_conversations (
                session_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                visitor_name TEXT DEFAULT NULL,
                visitor_email TEXT DEFAULT NULL,
                status TEXT DEFAULT 'open',
                rating INTEGER DEFAULT NULL,
                sentiment REAL DEFAULT 0.0,
                message_count INTEGER DEFAULT 0,
                first_message TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_messages (
                message_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                site_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources_json TEXT DEFAULT '[]',
                feedback TEXT DEFAULT NULL,
                response_time_ms INTEGER DEFAULT 0,
                model_used TEXT DEFAULT NULL,
                created_at REAL NOT NULL
            )
        """)
        try:
            conn.execute("ALTER TABLE cs_messages ADD COLUMN model_used TEXT DEFAULT NULL")
        except Exception:
            pass
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_leads (
                lead_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                email TEXT DEFAULT NULL,
                name TEXT DEFAULT NULL,
                phone TEXT DEFAULT NULL,
                source TEXT DEFAULT 'widget',
                captured_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_handoff (
                handoff_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                visitor_name TEXT DEFAULT NULL,
                visitor_email TEXT DEFAULT NULL,
                status TEXT DEFAULT 'pending',
                reason TEXT DEFAULT 'visitor_request',
                assigned_agent TEXT DEFAULT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_handoff_messages (
                message_id TEXT PRIMARY KEY,
                handoff_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cs_global_settings (
                user_id TEXT PRIMARY KEY,
                settings_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
        """)


try:
    _init_cs_db()
except Exception as _e:
    logger.warning(f"Could not initialize Customer Support database at startup: {_e}")


# ---------------------------------------------------------------------------
# Default Configuration Builders
# ---------------------------------------------------------------------------

def _default_site_config(name: str = "My Website", url: str = "https://example.com") -> dict:
    return {
        "general": {
            "app_name": "Customer Support",
            "business_name": name,
            "welcome_message": "Hi there! How can we help you today?",
            "default_language": "en",
            "supported_languages": ["en", "es", "fr", "de"],
            "timezone": "UTC",
            "business_description": "AI-powered customer assistance",
            "enabled": True,
        },
        "ai": {
            "model_provider": "gaia",
            "model_name": "user.my-local-agent-router",
            "embedding_model": "nomic-embed-text-v1.5-GGUF",
            "temperature": 0.2,
            "max_tokens": 800,
            "system_prompt": (
                "You are an expert customer support agent for {business_name}. "
                "Answer visitor questions politely, helpfully, and concisely (2 to 4 natural sentences). "
                "Ground your answers directly in the provided knowledge excerpts, reasoning intelligently about technical domain terms (such as VPS, VPC, cloud VMs, and bare-metal servers). Complete your thoughts naturally. "
                "If the context does not contain the answer, politely let the customer know and offer to connect them with our human support team."
            ),
            "confidence_threshold": 0.35,
            "fallback_response": "I'm sorry, I couldn't find specific details regarding your inquiry. Would you like to connect with a support specialist?",
            "citation_behavior": "always",
        },
        "widget": {
            "title": f"{name} Support",
            "welcome_message": "Hi! Have any questions about our products or services? Ask me anything!",
            "primary_color": "#18181b",
            "background_color": "#ffffff",
            "position": "bottom-right",
            "launcher_icon": "chat",
            "size": "standard",
            "hide_branding": False,
            "custom_branding_text": "Powered by Perfient",
            "custom_branding_url": "https://perfient.com",
            "quick_prompts": [
                {"text": "What are your services?", "icon": "🚀"},
                {"text": "How do I contact support?", "icon": "💬"},
                {"text": "What are your business hours?", "icon": "🕒"},
            ],
        },
        "handoff": {
            "enabled": True,
            "low_confidence_threshold": 0.35,
            "escalation_phrases": [
                "talk to a human", "speak with agent", "customer service representative",
                "real person", "operator", "human support", "representative"
            ],
            "business_hours": "09:00 - 17:00",
            "timezone": "UTC",
            "offline_message": "Our human support team is currently offline. Please leave your email address and message, and we will follow up with you promptly.",
            "contact_email": "support@example.com",
            "contact_phone": "+1-800-555-0199",
            "notify_agent": True,
        },
        "security": {
            "allowed_domains": ["*"],
            "domain_validation": False,
            "rate_limit_per_min": 60,
            "session_ttl_hours": 24,
            "require_https": False,
            "enable_sri": True,
            "sri_hash": "",
        },
        "privacy": {
            "conversation_retention_days": 90,
            "lead_retention_days": 365,
            "export_enabled": True,
            "logging_level": "standard",
        },
        "integrations": {
            "webhook_url": "",
            "webhook_secret": "",
            "notify_on_lead": True,
            "notify_on_handoff": True,
        }
    }


def _merge_config_defaults(stored_cfg: dict, default_cfg: dict) -> dict:
    merged = dict(default_cfg)
    for section, vals in stored_cfg.items():
        if isinstance(vals, dict) and section in merged and isinstance(merged[section], dict):
            merged[section] = dict(merged[section])
            merged[section].update(vals)
        else:
            merged[section] = vals
    return merged


def _get_site_or_404(conn, site_id: str, user_id: Optional[str] = None) -> dict:
    if user_id:
        row = conn.execute("SELECT * FROM cs_sites WHERE site_id = ? AND user_id = ?", (site_id, user_id)).fetchone()
    else:
        row = conn.execute("SELECT * FROM cs_sites WHERE site_id = ?", (site_id,)).fetchone()
    if not row and site_id in {"default", "cs_demo_site"}:
        # Fallback to the first created site if available
        first = conn.execute("SELECT * FROM cs_sites ORDER BY created_at ASC LIMIT 1").fetchone()
        if first:
            row = first
    if not row:
        raise HTTPException(status_code=404, detail="Site not found.")
    d = dict(row)
    defaults = _default_site_config(d.get("name", "Site"), d.get("url", ""))
    try:
        stored = json.loads(d.get("config_json") or "{}")
        d["config"] = _merge_config_defaults(stored, defaults)
    except Exception:
        d["config"] = defaults
    return d


def _check_domain_allowed(site_dict: dict, request: Request):
    sec = site_dict.get("config", {}).get("security", {})
    # If domain validation is disabled, allow all
    if not sec.get("domain_validation"):
        return True

    # Collect allowed domains from config and table column
    raw_allowed = sec.get("allowed_domains", [])
    if isinstance(raw_allowed, str):
        raw_allowed = [d.strip() for d in raw_allowed.split(",") if d.strip()]
    elif not isinstance(raw_allowed, (list, tuple, set)):
        raw_allowed = []

    col_allowed = site_dict.get("allowed_domains", "")
    if isinstance(col_allowed, str) and col_allowed.strip():
        raw_allowed.extend([d.strip() for d in col_allowed.split(",") if d.strip()])

    # Automatically authorize the website's own registered host
    site_url = site_dict.get("url", "")
    if site_url:
        try:
            site_host = urlparse(site_url).hostname
            if site_host:
                raw_allowed.append(site_host)
        except Exception:
            pass

    allowed = [d.strip().lower() for d in raw_allowed if d and d.strip()]
    if not allowed or "*" in allowed:
        return True

    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not origin:
        return True

    try:
        parsed = urlparse(origin)
        req_host = (parsed.hostname or "").lower().split(":")[0]
    except Exception:
        req_host = ""

    if not req_host:
        return True

    for pattern in allowed:
        clean_p = pattern.strip().lower()
        if clean_p.startswith("http://") or clean_p.startswith("https://"):
            try:
                p = (urlparse(clean_p).hostname or clean_p).lower()
            except Exception:
                p = clean_p
        else:
            p = clean_p.split("/")[0]

        p = p.split(":")[0]
        if p == "*" or p == req_host:
            return True
        if p.startswith("*."):
            suffix = p[1:]
            if req_host.endswith(suffix):
                return True
        elif req_host.endswith(f".{p}"):
            return True

    logger.warning(f"[Customer Support] Domain validation rejected request from host '{req_host}'. Allowed: {allowed}")
    raise HTTPException(status_code=403, detail="Origin domain not authorized for this Customer Support widget.")


def _detect_instant_intent_reply(message: str, cfg: dict, site_name: str) -> Optional[str]:
    """
    Detect conversational pleasantries, greetings, thanks, and farewells.
    Returns an immediate natural response (sub-second 0ms latency, zero RAG overhead).
    """
    cleaned = re.sub(r'[^\w\s]', '', message.strip().lower())
    if not cleaned:
        return None

    biz_name = cfg.get("general", {}).get("business_name") or site_name or "Perfient"

    # Greetings
    greetings = {
        "hi", "hello", "hey", "hiya", "howdy", "greetings", "good morning", "good afternoon",
        "good evening", "hi there", "hello there", "hey there", "yo", "morning", "afternoon", "evening"
    }
    if cleaned in greetings:
        welcome = (cfg.get("general", {}) or {}).get("welcome_message") or (cfg.get("widget", {}) or {}).get("welcome_message")
        if welcome and welcome not in {"Hi there! How can we help you today?", "Hi! Have any questions about our products or services? Ask me anything!"}:
            return welcome
        return "Hello! How can I assist you today?"

    # Thanks
    thanks = {"thanks", "thank you", "thx", "ty", "thank you so much", "thanks a lot", "many thanks", "appreciate it"}
    if cleaned in thanks:
        return "You're very welcome! Please let me know if there is anything else I can help you with."

    # Farewells
    farewells = {"bye", "goodbye", "bye bye", "see you", "see ya", "cya", "have a good day", "have a great day"}
    if cleaned in farewells:
        return "Goodbye! Have a great day, and feel free to reach out if you have any further questions."

    # Identity / Who are you
    identity = {"who are you", "what are you", "what is your name", "who are u", "what can you do"}
    if cleaned in identity:
        return f"I am the Customer Support AI assistant for {biz_name}. I can help answer questions about our products, services, features, and documentation."

    return None


def _sanitize_public_sources(raw_chunks: list[dict], citation_behavior: str = "always") -> list[dict]:
    """
    Ensure internal document filenames (*.md, *.pdf, *.docx, etc.) and private file paths
    are NEVER exposed to public website visitors in widget source citations.
    Only return clean, strictly deduplicated public URLs or authorized external web documentation.
    """
    if citation_behavior == "never" or citation_behavior == "hide":
        return []

    clean_sources = []
    seen_urls = set()
    seen_titles = set()

    for c in raw_chunks:
        source_type = c.get("source_type", "")
        source_url = (c.get("source_url") or "").strip()
        source_title = (c.get("source_title") or "").strip()

        # If it is an internal document upload or lacks a valid public http(s) URL, NEVER expose to website visitor
        if source_type == "document" or not source_url.startswith(("http://", "https://")):
            continue

        # Check title doesn't leak file extensions
        if any(source_title.lower().endswith(ext) for ext in [".md", ".pdf", ".docx", ".txt", ".csv", ".json", ".html"]):
            continue

        # Deduplicate both normalized URL (strip hash/anchors) and title
        clean_url = source_url.split("#")[0].rstrip("/").lower()
        title_key = (source_title or "").strip().lower()

        if clean_url in seen_urls or (title_key and title_key in seen_titles):
            continue

        seen_urls.add(clean_url)
        if title_key:
            seen_titles.add(title_key)

        clean_sources.append({
            "title": source_title or "Documentation",
            "url": source_url,
            "snippet": (c.get("content") or "")[:200]
        })

    return clean_sources


# ---------------------------------------------------------------------------
# Pydantic Request/Response Models
# ---------------------------------------------------------------------------

class SiteCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=500)
    allowed_domains: Optional[str] = ""
    crawl_frequency: Optional[str] = "manual"
    include_patterns: Optional[str] = ""
    exclude_patterns: Optional[str] = ""


class SiteUpdateRequest(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    allowed_domains: Optional[str] = None
    crawl_frequency: Optional[str] = None
    include_patterns: Optional[str] = None
    exclude_patterns: Optional[str] = None
    config: Optional[Dict[str, Any]] = None


class QACreateRequest(BaseModel):
    question: str = Field(min_length=2)
    answer: str = Field(min_length=1)
    category: Optional[str] = "General"
    is_active: Optional[bool] = True


class QAUpdateRequest(BaseModel):
    question: Optional[str] = None
    answer: Optional[str] = None
    category: Optional[str] = None
    is_active: Optional[bool] = None


class LeadCreateRequest(BaseModel):
    site_id: str
    session_id: str
    email: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = None
    source: Optional[str] = "widget"
    website: Optional[str] = None  # honeypot


class ChatFeedbackRequest(BaseModel):
    session_id: str
    message_index: Optional[int] = 0
    feedback: str  # positive, negative
    site_id: Optional[str] = None


class HandoffCreateRequest(BaseModel):
    site_id: str
    session_id: str
    visitor_name: Optional[str] = None
    visitor_email: Optional[str] = None
    initial_message: Optional[str] = None
    reason: Optional[str] = "visitor_request"


class HandoffReplyRequest(BaseModel):
    content: str = Field(min_length=1)


class VisitorChatRequest(BaseModel):
    site_id: str
    session_id: str
    message: str
    visitor_name: Optional[str] = None
    visitor_email: Optional[str] = None
    stream: Optional[bool] = False


# ---------------------------------------------------------------------------
# Authentication Helper Dependency
# ---------------------------------------------------------------------------

def _get_auth_user(request: Request) -> str:
    user = sdk.auth.require_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user


# ---------------------------------------------------------------------------
# Sites Management Endpoints (Admin / Dashboard)
# ---------------------------------------------------------------------------

@router.get("/sites")
def list_sites(user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        rows = conn.execute(
            "SELECT * FROM cs_sites WHERE user_id = ? ORDER BY created_at DESC", (user,)
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            try:
                d["config"] = json.loads(d.get("config_json") or "{}")
            except Exception:
                d["config"] = {}
            result.append(d)
        return {"sites": result}


@router.post("/sites")
def create_site(payload: SiteCreateRequest, user: str = Depends(_get_auth_user)):
    site_id = f"cs_{uuid.uuid4().hex[:12]}"
    now = time.time()
    initial_config = _default_site_config(payload.name, payload.url)
    if payload.allowed_domains:
        initial_config["security"]["allowed_domains"] = [d.strip() for d in payload.allowed_domains.split(",") if d.strip()]

    with _connect_cs_db() as conn:
        conn.execute("""
            INSERT INTO cs_sites (
                site_id, user_id, name, url, allowed_domains,
                crawl_frequency, include_patterns, exclude_patterns,
                config_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            site_id, user, payload.name.strip(), payload.url.strip(),
            payload.allowed_domains or "", payload.crawl_frequency or "manual",
            payload.include_patterns or "", payload.exclude_patterns or "",
            json.dumps(initial_config), now, now
        ))
    return {"status": "ok", "site_id": site_id, "message": "Website added successfully"}


@router.get("/sites/{site_id}")
def get_site(site_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        return _get_site_or_404(conn, site_id, user)


@router.put("/sites/{site_id}")
def update_site(site_id: str, payload: SiteUpdateRequest, user: str = Depends(_get_auth_user)):
    now = time.time()
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, site_id, user)
        name = payload.name.strip() if payload.name is not None else site["name"]
        url = payload.url.strip() if payload.url is not None else site["url"]
        allowed = payload.allowed_domains if payload.allowed_domains is not None else site["allowed_domains"]
        freq = payload.crawl_frequency if payload.crawl_frequency is not None else site["crawl_frequency"]
        inc = payload.include_patterns if payload.include_patterns is not None else site["include_patterns"]
        exc = payload.exclude_patterns if payload.exclude_patterns is not None else site["exclude_patterns"]

        curr_cfg = site.get("config") or _default_site_config(name, url)
        if payload.config is not None:
            for section, values in payload.config.items():
                if section in curr_cfg and isinstance(values, dict):
                    curr_cfg[section].update(values)
                else:
                    curr_cfg[section] = values
            # If General welcome message was set, keep Widget welcome message in sync if not distinct
            gen_welcome = payload.config.get("general", {}).get("welcome_message")
            wid_welcome = payload.config.get("widget", {}).get("welcome_message")
            if gen_welcome and (not wid_welcome or wid_welcome in {"Hi! How can I help you today?", "Hi there! How can we help you today?"}):
                if "widget" not in curr_cfg:
                    curr_cfg["widget"] = {}
                curr_cfg["widget"]["welcome_message"] = gen_welcome

        conn.execute("""
            UPDATE cs_sites SET
                name = ?, url = ?, allowed_domains = ?,
                crawl_frequency = ?, include_patterns = ?, exclude_patterns = ?,
                config_json = ?, updated_at = ?
            WHERE site_id = ? AND user_id = ?
        """, (name, url, allowed, freq, inc, exc, json.dumps(curr_cfg), now, site_id, user))
        return {"status": "ok", "site_id": site_id, "message": "Website updated successfully"}


@router.delete("/sites/{site_id}")
def delete_site(site_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        conn.execute("DELETE FROM cs_sites WHERE site_id = ? AND user_id = ?", (site_id, user))
        conn.execute("DELETE FROM cs_documents WHERE site_id = ? AND user_id = ?", (site_id, user))
        conn.execute("DELETE FROM cs_chunks WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM cs_chunks_fts WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM cs_qa WHERE site_id = ? AND user_id = ?", (site_id, user))
        conn.execute("DELETE FROM cs_conversations WHERE site_id = ? AND user_id = ?", (site_id, user))
        conn.execute("DELETE FROM cs_messages WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM cs_leads WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM cs_handoff WHERE site_id = ?", (site_id,))
    return {"status": "ok", "message": f"Website {site_id} and all related records deleted"}


# ---------------------------------------------------------------------------
# Global App Settings (Settings Drawer)
# ---------------------------------------------------------------------------

@router.get("/settings")
def get_global_settings(user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        row = conn.execute("SELECT settings_json FROM cs_global_settings WHERE user_id = ?", (user,)).fetchone()
        if row:
            try:
                return json.loads(row["settings_json"])
            except Exception:
                pass
        defaults = _default_site_config("Default", "https://example.com")
        return defaults


@router.put("/settings")
def update_global_settings(payload: Dict[str, Any], user: str = Depends(_get_auth_user)):
    now = time.time()
    with _connect_cs_db() as conn:
        row = conn.execute("SELECT settings_json FROM cs_global_settings WHERE user_id = ?", (user,)).fetchone()
        current = json.loads(row["settings_json"]) if row else _default_site_config("Default", "https://example.com")
        for k, v in payload.items():
            if isinstance(v, dict) and k in current and isinstance(current[k], dict):
                current[k].update(v)
            else:
                current[k] = v

        # Keep widget welcome message in sync with general welcome message
        gen_w = current.get("general", {}).get("welcome_message")
        if gen_w:
            if "widget" not in current or not isinstance(current["widget"], dict):
                current["widget"] = {}
            current["widget"]["welcome_message"] = gen_w

        conn.execute("""
            INSERT INTO cs_global_settings (user_id, settings_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET settings_json = excluded.settings_json, updated_at = excluded.updated_at
        """, (user, json.dumps(current), now))

        # Propagate saved global settings to user's registered sites so widgets immediately reflect changes
        sites = conn.execute("SELECT site_id, config_json FROM cs_sites WHERE user_id = ?", (user,)).fetchall()
        for s in sites:
            try:
                s_cfg = json.loads(s["config_json"]) if s["config_json"] else {}
            except Exception:
                s_cfg = {}
            for sec, vals in current.items():
                if sec in s_cfg and isinstance(vals, dict):
                    s_cfg[sec].update(vals)
                else:
                    s_cfg[sec] = vals
            conn.execute("UPDATE cs_sites SET config_json = ?, updated_at = ? WHERE site_id = ?", (json.dumps(s_cfg), now, s["site_id"]))
    return {"status": "ok", "message": "Settings saved successfully"}


# ---------------------------------------------------------------------------
# Web Crawler Service
# ---------------------------------------------------------------------------

def _parse_html_page(html: str, fallback_title: str = "") -> tuple[str, str, list[str]]:
    """
    Extract title, readable text, and outbound links from HTML.
    Prefers BeautifulSoup if available; gracefully falls back to standard library HTMLParser.
    """
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for el in soup.find_all(["script", "style", "nav", "footer", "header", "aside", "svg", "noscript"]):
            el.decompose()

        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        elif soup.find("h1"):
            title = soup.find("h1").get_text(strip=True)
        title = title or fallback_title

        main_node = soup.find("main") or soup.find("article") or soup.find("body")
        text = main_node.get_text(separator="\n", strip=True) if main_node else soup.get_text(separator="\n", strip=True)
        text = re.sub(r'\n{3,}', '\n\n', text).strip()

        links = []
        for a in soup.find_all("a", href=True):
            h = a["href"]
            if h and not h.startswith(("#", "javascript:", "mailto:", "tel:")):
                links.append(h)
        return title, text, links
    except ImportError:
        pass

    # Zero-dependency standard library HTML parsing
    from html.parser import HTMLParser

    class SimpleHTMLParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.title = ""
            self.in_title = False
            self.text_parts = []
            self.links = []
            self.skip_depth = 0
            self.skip_tags = {"script", "style", "nav", "footer", "header", "aside", "svg", "noscript"}

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            if t in self.skip_tags:
                self.skip_depth += 1
            elif t == "title":
                self.in_title = True
            elif t == "a":
                for k, v in attrs:
                    if k.lower() == "href" and v and not v.startswith(("#", "javascript:", "mailto:", "tel:")):
                        self.links.append(v)
            elif t in {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"}:
                self.text_parts.append("\n")

        def handle_endtag(self, tag):
            t = tag.lower()
            if t in self.skip_tags and self.skip_depth > 0:
                self.skip_depth -= 1
            elif t == "title":
                self.in_title = False
            elif t in {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"}:
                self.text_parts.append("\n")

        def handle_data(self, data):
            if self.in_title:
                self.title += data
            elif self.skip_depth == 0:
                s = data.strip()
                if s:
                    self.text_parts.append(s + " ")

    parser = SimpleHTMLParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    title = parser.title.strip() or fallback_title
    text = re.sub(r'\n{3,}', '\n\n', "".join(parser.text_parts)).strip()
    return title, text, parser.links


async def _crawl_and_index_site(site_id: str, user_id: str, max_pages: int = 40):
    now = time.time()
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, site_id, user_id)
        start_url = site["url"]
        inc_patterns = [p.strip() for p in site.get("include_patterns", "").split(",") if p.strip()]
        exc_patterns = [p.strip() for p in site.get("exclude_patterns", "").split(",") if p.strip()]
        conn.execute(
            "UPDATE cs_sites SET last_crawl_status = 'in_progress', updated_at = ? WHERE site_id = ?",
            (now, site_id)
        )

    parsed_start = urlparse(start_url)
    base_domain = f"{parsed_start.scheme}://{parsed_start.netloc}"
    queue = [start_url]
    visited = set()
    pages_crawled = 0
    pages_indexed = 0
    errors = []

    inc_regex = [re.compile(p) for p in inc_patterns] if inc_patterns else None
    exc_regex = [re.compile(p) for p in exc_patterns] if exc_patterns else None

    # Clear previous website page chunks for this site
    with _connect_cs_db() as conn:
        conn.execute("DELETE FROM cs_chunks WHERE site_id = ? AND source_type = 'page'", (site_id,))
        conn.execute("DELETE FROM cs_chunks_fts WHERE site_id = ?", (site_id,))

    async with httpx.AsyncClient(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": "Perfient-Customer-Support-Crawler/1.0"}
    ) as client:
        while queue and pages_crawled < max_pages:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)

            # Pattern exclusion check
            if exc_regex and any(r.search(url) for r in exc_regex):
                continue
            if inc_regex and not any(r.search(url) for r in inc_regex):
                continue

            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    continue
                ctype = resp.headers.get("content-type", "")
                if "text/html" not in ctype:
                    continue
                html = resp.text

                # Parse HTML content and links safely without hard dependencies
                title, text, links = _parse_html_page(html, url)

                if len(text) > 80:
                    pages_crawled += 1
                    # Chunk text (~800 chars)
                    chunk_size = 800
                    overlap = 100
                    pos = 0
                    c_idx = 0
                    while pos < len(text):
                        chunk_text = text[pos : pos + chunk_size].strip()
                        if chunk_text:
                            chunk_id = f"chk_{uuid.uuid4().hex[:12]}"
                            emb = _get_embedding(chunk_text)
                            emb_json = json.dumps(emb) if emb else None
                            with _connect_cs_db() as conn:
                                conn.execute("""
                                    INSERT INTO cs_chunks (
                                        chunk_id, site_id, source_id, source_type,
                                        source_title, source_url, content, chunk_index, created_at, embedding_json
                                    ) VALUES (?, ?, ?, 'page', ?, ?, ?, ?, ?, ?)
                                """, (chunk_id, site_id, url, title, url, chunk_text, c_idx, time.time(), emb_json))
                                conn.execute("""
                                    INSERT INTO cs_chunks_fts (chunk_id, site_id, source_title, content)
                                    VALUES (?, ?, ?, ?)
                                """, (chunk_id, site_id, title, chunk_text))
                            pages_indexed += 1
                            c_idx += 1
                        pos += (chunk_size - overlap)

                # Extract and queue links within base domain
                for h in links:
                    full = urljoin(url, h)
                    parsed_full = urlparse(full)
                    if f"{parsed_full.scheme}://{parsed_full.netloc}" == base_domain:
                        clean = f"{parsed_full.scheme}://{parsed_full.netloc}{parsed_full.path}"
                        if clean not in visited and clean not in queue:
                            queue.append(clean)

                await asyncio.sleep(0.05)

            except Exception as e:
                errors.append(f"{url}: {e}")

    final_status = "completed" if pages_crawled > 0 else ("failed" if errors else "completed")
    with _connect_cs_db() as conn:
        conn.execute("""
            UPDATE cs_sites SET
                last_crawl_status = ?,
                last_crawl_at = ?,
                pages_crawled = ?,
                pages_indexed = ?,
                updated_at = ?
            WHERE site_id = ?
        """, (final_status, time.time(), pages_crawled, pages_indexed, time.time(), site_id))
    _invalidate_site_vector_cache(site_id)


@router.post("/sites/{site_id}/crawl")
async def trigger_crawl(site_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, site_id, user)
    asyncio.create_task(_crawl_and_index_site(site_id, user))
    return {
        "status": "ok",
        "message": f"Website crawl for '{site['url']}' started in the background",
        "site_id": site_id
    }


# ---------------------------------------------------------------------------
# Knowledge Base: Document Ingestion & Q&A
# ---------------------------------------------------------------------------

def _extract_document_text(filename: str, content: bytes) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext in {".txt", ".md", ".csv", ".json", ".markdown"}:
        return content.decode("utf-8", errors="replace")
    elif ext == ".pdf":
        import io
        try:
            import PyPDF2
            reader = PyPDF2.PdfReader(io.BytesIO(content))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception:
            try:
                import pypdf
                reader = pypdf.PdfReader(io.BytesIO(content))
                return "\n".join((page.extract_text() or "") for page in reader.pages)
            except Exception as e:
                raise ValueError(f"Could not extract PDF text: {e}")
    elif ext == ".docx":
        import io
        import zipfile
        import xml.etree.ElementTree as ET
        try:
            texts = []
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                xml_content = archive.read("word/document.xml")
                root = ET.fromstring(xml_content)
                for node in root.iter():
                    if node.tag.endswith("}t") and node.text:
                        texts.append(node.text)
            return "\n".join(texts)
        except Exception as e:
            raise ValueError(f"Could not extract DOCX text: {e}")
    else:
        raise ValueError(f"Unsupported file format '{ext}'. Allowed: .pdf, .docx, .txt, .md")


@router.get("/sites/{site_id}/documents")
def list_documents(site_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        rows = conn.execute(
            "SELECT * FROM cs_documents WHERE site_id = ? AND user_id = ? ORDER BY created_at DESC",
            (site_id, user)
        ).fetchall()
        return {"documents": [dict(r) for r in rows]}


@router.post("/sites/{site_id}/documents")
async def upload_document(
    site_id: str,
    file: UploadFile = File(...),
    user: str = Depends(_get_auth_user)
):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)

    file_bytes = await file.read()
    filename = file.filename or "uploaded_document"
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    now = time.time()

    try:
        text = _extract_document_text(filename, file_bytes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    chars = len(text)
    ext = os.path.splitext(filename)[1].lower()

    # Index chunks
    chunk_size = 800
    overlap = 100
    pos = 0
    c_idx = 0
    with _connect_cs_db() as conn:
        conn.execute("""
            INSERT INTO cs_documents (
                doc_id, site_id, user_id, filename, file_type, file_size, chars, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?)
        """, (doc_id, site_id, user, filename, ext, len(file_bytes), chars, now))

        while pos < len(text):
            chunk_text = text[pos : pos + chunk_size].strip()
            if chunk_text:
                chunk_id = f"chk_{uuid.uuid4().hex[:12]}"
                emb = _get_embedding(chunk_text)
                emb_json = json.dumps(emb) if emb else None
                conn.execute("""
                    INSERT INTO cs_chunks (
                        chunk_id, site_id, source_id, source_type,
                        source_title, source_url, content, chunk_index, created_at, embedding_json
                    ) VALUES (?, ?, ?, 'document', ?, '', ?, ?, ?, ?)
                """, (chunk_id, site_id, doc_id, filename, chunk_text, c_idx, now, emb_json))
                conn.execute("""
                    INSERT INTO cs_chunks_fts (chunk_id, site_id, source_title, content)
                    VALUES (?, ?, ?, ?)
                """, (chunk_id, site_id, filename, chunk_text))
                c_idx += 1
            pos += (chunk_size - overlap)

    _invalidate_site_vector_cache(site_id)
    return {
        "status": "ok",
        "doc_id": doc_id,
        "filename": filename,
        "chars_extracted": chars,
        "chunks_indexed": c_idx
    }


@router.delete("/sites/{site_id}/documents/{doc_id}")
def delete_document(site_id: str, doc_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        conn.execute("DELETE FROM cs_documents WHERE doc_id = ? AND site_id = ? AND user_id = ?", (doc_id, site_id, user))
        conn.execute("DELETE FROM cs_chunks WHERE source_id = ? AND site_id = ?", (doc_id, site_id))
    _invalidate_site_vector_cache(site_id)
    return {"status": "ok", "message": f"Document {doc_id} deleted"}


# Q&A Pair Management
@router.get("/sites/{site_id}/qa")
def list_qa(site_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        rows = conn.execute(
            "SELECT * FROM cs_qa WHERE site_id = ? AND user_id = ? ORDER BY created_at DESC",
            (site_id, user)
        ).fetchall()
        return {"qa_pairs": [dict(r) for r in rows]}


@router.post("/sites/{site_id}/qa")
def create_qa(site_id: str, payload: QACreateRequest, user: str = Depends(_get_auth_user)):
    qa_id = f"qa_{uuid.uuid4().hex[:12]}"
    now = time.time()
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        conn.execute("""
            INSERT INTO cs_qa (qa_id, site_id, user_id, question, answer, category, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (qa_id, site_id, user, payload.question.strip(), payload.answer.strip(), payload.category or "General", 1 if payload.is_active else 0, now, now))
    return {"status": "ok", "qa_id": qa_id, "message": "Q&A pair saved"}


@router.put("/sites/{site_id}/qa/{qa_id}")
def update_qa(site_id: str, qa_id: str, payload: QAUpdateRequest, user: str = Depends(_get_auth_user)):
    now = time.time()
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        row = conn.execute("SELECT * FROM cs_qa WHERE qa_id = ? AND site_id = ? AND user_id = ?", (qa_id, site_id, user)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Q&A pair not found")
        q = payload.question.strip() if payload.question is not None else row["question"]
        a = payload.answer.strip() if payload.answer is not None else row["answer"]
        c = payload.category if payload.category is not None else row["category"]
        act = (1 if payload.is_active else 0) if payload.is_active is not None else row["is_active"]
        conn.execute("""
            UPDATE cs_qa SET question = ?, answer = ?, category = ?, is_active = ?, updated_at = ?
            WHERE qa_id = ? AND site_id = ? AND user_id = ?
        """, (q, a, c, act, now, qa_id, site_id, user))
    return {"status": "ok", "qa_id": qa_id, "message": "Q&A pair updated"}


@router.delete("/sites/{site_id}/qa/{qa_id}")
def delete_qa(site_id: str, qa_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        _get_site_or_404(conn, site_id, user)
        conn.execute("DELETE FROM cs_qa WHERE qa_id = ? AND site_id = ? AND user_id = ?", (qa_id, site_id, user))
    return {"status": "ok", "message": f"Q&A {qa_id} deleted"}


# ---------------------------------------------------------------------------
# RAG Search & LLM Response Generation
# ---------------------------------------------------------------------------

def _find_qa_match(conn, site_id: str, query: str) -> Optional[dict]:
    rows = conn.execute(
        "SELECT * FROM cs_qa WHERE site_id = ? AND is_active = 1", (site_id,)
    ).fetchall()
    if not rows:
        return None
    q_norm = re.sub(r'[^a-z0-9 ]', '', query.lower()).strip()
    if not q_norm:
        return None

    # Filter stopwords to capture core intent keywords
    stopwords = {
        "what", "is", "are", "the", "a", "an", "do", "does", "did", "you", "your",
        "we", "our", "to", "for", "in", "on", "at", "how", "can", "i", "of", "please",
        "tell", "me", "about", "there", "any", "some"
    }
    q_words = set(q_norm.split())
    q_keywords = q_words - stopwords or q_words

    best = None
    best_score = 0.0
    for r in rows:
        q_target = re.sub(r'[^a-z0-9 ]', '', r["question"].lower()).strip()
        if q_norm == q_target:
            return {"answer": r["answer"], "question": r["question"], "score": 1.0}

        # Substring match for strong phrasing overlap
        if len(q_norm) >= 6 and (q_norm in q_target or q_target in q_norm):
            return {"answer": r["answer"], "question": r["question"], "score": 0.95}

        target_words = set(q_target.split())
        if not target_words:
            continue

        target_keywords = target_words - stopwords or target_words
        inter = len(q_keywords & target_keywords)
        score = inter / max(len(q_keywords), len(target_keywords))
        if score > best_score:
            best_score = score
            best = r

    if best and best_score >= 0.5:
        return {"answer": best["answer"], "question": best["question"], "score": round(best_score, 2)}
    return None


def _cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """Calculate cosine similarity between two numeric vectors."""
    if not vec1 or not vec2 or len(vec1) != len(vec2):
        return 0.0
    dot = 0.0
    norm1 = 0.0
    norm2 = 0.0
    for a, b in zip(vec1, vec2):
        dot += a * b
        norm1 += a * a
        norm2 += b * b
    if norm1 <= 0.0 or norm2 <= 0.0:
        return 0.0
    return float(dot / (math.sqrt(norm1) * math.sqrt(norm2)))


def _fallback_dense_vector(text: str, dim: int = 256) -> List[float]:
    """
    Deterministic semantic dense subword/n-gram vector.
    Serves as an offline/test fallback when the embedding neural model endpoint is unavailable.
    Preserves subword token geometry and character n-grams.
    """
    clean = re.sub(r'[^a-zA-Z0-9\s]', ' ', text.lower()).strip()
    words = clean.split()
    vec = [0.0] * dim
    if not words:
        return vec
    tokens = []
    for w in words:
        tokens.append(w)
        if len(w) >= 3:
            for i in range(len(w) - 2):
                tokens.append(w[i:i+3])
        if len(w) >= 4:
            for i in range(len(w) - 3):
                tokens.append(w[i:i+4])
    for tok in tokens:
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16) % dim
        vec[h] += 1.0
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0.0:
        vec = [x / norm for x in vec]
    return vec


_EMBEDDING_ENDPOINT_FAILURES: Dict[str, float] = {}

def _check_endpoint_available(url_prefix: str, cooldown: float = 60.0) -> bool:
    last_fail = _EMBEDDING_ENDPOINT_FAILURES.get(url_prefix, 0.0)
    return (time.time() - last_fail) > cooldown

def _mark_endpoint_failed(url_prefix: str):
    _EMBEDDING_ENDPOINT_FAILURES[url_prefix] = time.time()


def _get_embedding(text: str, model_name: str = "nomic-embed-text-v1.5-GGUF") -> List[float]:
    """
    Compute vector embeddings using the configured embedding model.
    Queries Lemonade / llama.cpp local endpoint, OpenRouter, or falls back to dense subword vectorizer.
    """
    if not text or not text.strip():
        return []

    clean_text = text.strip()[:1000]

    # 1. Attempt local OpenAI-compatible embedding endpoints with fast connection circuit-breaker
    timeout_cfg = httpx.Timeout(timeout=1.5, connect=0.25)
    candidates = []
    for env_key in (
        "INFERENCE_BASE_URL",
        "LLAMA_CPP_URL",
        "OLLAMA_URL",
        "VLLM_URL",
        "IMAGE_API_URL",
        "LEMONADE_CHAT_URL",
        "LEMONADE_IMAGE_URL",
    ):
        raw_val = os.environ.get(env_key, "").strip().rstrip("/")
        if raw_val:
            base = raw_val.split("/v1/")[0].rstrip("/")
            if base.endswith("/v1"):
                base = base[:-3].rstrip("/")
            if base and base not in candidates:
                candidates.append(base)
    for base in (
        "http://lemonade:13305",
        "http://127.0.0.1:13305",
        "http://llama-cpp:8080",
        "http://ollama:11434",
    ):
        if base not in candidates:
            candidates.append(base)

    for base_url in candidates:
        if not _check_endpoint_available(base_url):
            continue
        url = f"{base_url}/v1/embeddings"
        try:
            with httpx.Client(timeout=timeout_cfg) as client:
                headers = {"Content-Type": "application/json"}
                if bool(LEMONADE_API_KEY):
                    headers["Authorization"] = f"Bearer {LEMONADE_API_KEY}"
                resp = client.post(url, headers=headers, json={"model": model_name, "input": clean_text})
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("data", [])
                    if items and "embedding" in items[0]:
                        return [float(x) for x in items[0]["embedding"]]
                elif resp.status_code in {404, 502, 503}:
                    _mark_endpoint_failed(base_url)
        except Exception:
            _mark_endpoint_failed(base_url)

    # 2. Attempt OpenRouter if configured
    try:
        box_settings = sdk.settings.get_all()
        api_key = str(box_settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
        if api_key and api_key != "••••••••" and _check_endpoint_available("openrouter"):
            with httpx.Client(timeout=httpx.Timeout(timeout=3.0, connect=1.0)) as client:
                resp = client.post(
                    "https://openrouter.ai/api/v1/embeddings",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"model": "text-embedding-3-small", "input": clean_text}
                )
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("data", [])
                    if items and "embedding" in items[0]:
                        return [float(x) for x in items[0]["embedding"]]
                else:
                    _mark_endpoint_failed("openrouter")
    except Exception:
        _mark_endpoint_failed("openrouter")

    # 3. Fast deterministic semantic dense subword/n-gram vectorizer
    return _fallback_dense_vector(clean_text)


_SITE_VECTOR_CACHE: Dict[str, Dict[str, Any]] = {}


def _invalidate_site_vector_cache(site_id: str):
    """Invalidate in-memory cached vectors when documents are modified or indexed."""
    _SITE_VECTOR_CACHE.pop(site_id, None)


def _get_site_vectors(conn, site_id: str, embedding_model: str) -> List[tuple[dict, List[float]]]:
    """
    Retrieve pre-computed vector embeddings for a site's knowledge base.
    Keeps vectors in an ultra-fast in-memory cache (<0.2ms similarity evaluation),
    automatically backfilling and persisting any un-embedded chunks to SQLite.
    """
    now = time.time()
    cached = _SITE_VECTOR_CACHE.get(site_id)
    if cached and (now - cached.get("loaded_at", 0.0)) < 300.0:
        return cached.get("items", [])

    rows = conn.execute("SELECT * FROM cs_chunks WHERE site_id = ?", (site_id,)).fetchall()
    chunks = [dict(r) for r in rows]
    items: List[tuple[dict, List[float]]] = []
    dirty = False

    for c in chunks:
        emb_raw = c.get("embedding_json")
        c_vec = None
        if emb_raw:
            try:
                c_vec = json.loads(emb_raw)
            except Exception:
                c_vec = None
        if not c_vec:
            # Backfill embedding and store permanently in SQLite
            c_vec = _get_embedding(c.get("content", ""), model_name=embedding_model)
            if c_vec:
                try:
                    conn.execute(
                        "UPDATE cs_chunks SET embedding_json = ? WHERE chunk_id = ?",
                        (json.dumps(c_vec), c["chunk_id"])
                    )
                    dirty = True
                except Exception:
                    pass
        if c_vec:
            items.append((c, c_vec))

    if dirty:
        try:
            conn.commit()
        except Exception:
            pass

    _SITE_VECTOR_CACHE[site_id] = {"loaded_at": now, "items": items}
    return items


def _search_knowledge(conn, site_id: str, query: str, limit: int = 4, embedding_model: str = "nomic-embed-text-v1.5-GGUF") -> List[dict]:
    """
    Semantic vector similarity retrieval with hybrid FTS5 fallback.
    Matches documents using pre-computed dense vector embeddings in memory for microsecond latency.
    """
    clean_q = query.strip()
    if not clean_q:
        rows = conn.execute(
            "SELECT * FROM cs_chunks WHERE site_id = ? LIMIT ?", (site_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]

    # 1. In-Memory Vector Similarity Search (Lightning Fast <1ms)
    q_vec = _get_embedding(clean_q, model_name=embedding_model)
    if q_vec:
        items = _get_site_vectors(conn, site_id, embedding_model)
        if items:
            scored = []
            for c, c_vec in items:
                sim = _cosine_similarity(q_vec, c_vec)
                scored.append((sim, c))

            scored.sort(key=lambda x: x[0], reverse=True)
            if scored and scored[0][0] > 0.05:
                return [item[1] for item in scored[:limit]]

    # 2. Hybrid Fallback: SQLite FTS5 BM25 Lexical Search
    clean_words = re.sub(r'[^a-zA-Z0-9\s]', ' ', clean_q).strip()
    raw_tokens = [t.lower() for t in clean_words.split() if len(t) > 2]
    if not raw_tokens:
        rows = conn.execute(
            "SELECT * FROM cs_chunks WHERE site_id = ? LIMIT ?", (site_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]

    fts_query = " OR ".join(f'"{t}"*' for t in raw_tokens[:8])
    try:
        rows = conn.execute("""
            SELECT c.*, bm25(cs_chunks_fts) as rank
            FROM cs_chunks_fts f
            JOIN cs_chunks c ON c.chunk_id = f.chunk_id
            WHERE cs_chunks_fts MATCH ? AND c.site_id = ?
            ORDER BY rank
            LIMIT ?
        """, (fts_query, site_id, limit)).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.debug(f"FTS error: {e}, falling back to substring search")
        like_pattern = f"%{raw_tokens[0]}%"
        rows = conn.execute("""
            SELECT * FROM cs_chunks WHERE site_id = ? AND content LIKE ? LIMIT ?
        """, (site_id, like_pattern, limit)).fetchall()
        return [dict(r) for r in rows]


def _check_handoff_needed(config: dict, query: str, confidence: float) -> tuple[bool, str]:
    h_cfg = config.get("handoff", {})
    if not h_cfg.get("enabled", True):
        return False, ""
    thresh = float(h_cfg.get("low_confidence_threshold", 0.35))
    phrases = h_cfg.get("escalation_phrases", [])
    q_low = query.lower()
    for phrase in phrases:
        if phrase.lower() in q_low:
            return True, "escalation_phrase"
    if confidence < thresh:
        return True, "low_confidence"
    return False, ""


# ---------------------------------------------------------------------------
# Public Widget API Endpoints (Embeddable Widget)
# ---------------------------------------------------------------------------

_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization,X-Perfient-Session",
}


@router.options("/{full_path:path}")
def customer_support_options_preflight(full_path: str):
    return Response(
        status_code=204,
        headers={
            **_CORS_HEADERS,
            "Access-Control-Max-Age": "86400",
        }
    )


@router.get("/sites/{site_id}/config")
def get_public_site_config(site_id: str, request: Request):
    """Public endpoint called by the embeddable widget to load appearance & settings."""
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, site_id)
        _check_domain_allowed(site, request)
        cfg = site.get("config") or _default_site_config(site["name"], site["url"])
        # Ensure welcome_message reflects what user configured in either General or Widget tab
        widget_cfg = dict(cfg.get("widget", {}))
        gen_welcome = (cfg.get("general", {}) or {}).get("welcome_message")
        wid_welcome = widget_cfg.get("welcome_message")
        welcome = gen_welcome or wid_welcome or "Hi there! How can we help you today?"
        widget_cfg["welcome_message"] = welcome

        # Scrub sensitive or internal settings before returning to client browser
        client_cfg = {
            "site_id": site["site_id"],
            "name": site["name"],
            "url": site["url"],
            "appearance": widget_cfg,
            "behavior": {
                "show_sources": cfg.get("ai", {}).get("citation_behavior", "always") != "never",
                "default_language": cfg.get("general", {}).get("default_language", "en"),
                "quick_prompts": cfg.get("widget", {}).get("quick_prompts", []),
            },
            "handoff": {
                "enabled": cfg.get("handoff", {}).get("enabled", True),
                "offline_message": cfg.get("handoff", {}).get("offline_message", ""),
            }
        }
        return JSONResponse(
            client_cfg,
            headers={
                **_CORS_HEADERS,
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0"
            }
        )


@router.post("/chat")
async def chat_message(payload: VisitorChatRequest, request: Request):
    """Standard JSON chat completion for visitor widget."""
    start_t = time.time()
    now = time.time()
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, payload.site_id)
        _check_domain_allowed(site, request)
        cfg = site.get("config") or _default_site_config(site["name"], site["url"])

        # Check existing conversation session
        conv = conn.execute("SELECT * FROM cs_conversations WHERE session_id = ?", (payload.session_id,)).fetchone()
        if not conv:
            conn.execute("""
                INSERT INTO cs_conversations (
                    session_id, site_id, user_id, visitor_name, visitor_email,
                    status, message_count, first_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'open', 1, ?, ?, ?)
            """, (
                payload.session_id, payload.site_id, site["user_id"],
                payload.visitor_name, payload.visitor_email,
                payload.message[:100], now, now
            ))
        else:
            conn.execute("""
                UPDATE cs_conversations SET message_count = message_count + 1, updated_at = ? WHERE session_id = ?
            """, (now, payload.session_id))

        # Save user message
        u_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        conn.execute("""
            INSERT INTO cs_messages (message_id, session_id, site_id, role, content, created_at)
            VALUES (?, ?, ?, 'user', ?, ?)
        """, (u_msg_id, payload.session_id, payload.site_id, payload.message, now))

        # Check conversational fast-path (greetings, pleasantries, thanks) -> <5ms sub-second response
        instant_reply = _detect_instant_intent_reply(payload.message, cfg, site["name"])
        if instant_reply:
            answer = instant_reply
            confidence = 1.0
            sources = []
            suggest_handoff, reason = False, ""
            actual_model_used = "Conversational Fast-Path"
        # 1. Check for Q&A direct match
        elif (qa_match := _find_qa_match(conn, payload.site_id, payload.message)):
            answer = qa_match["answer"]
            confidence = 1.0
            sources = []
            suggest_handoff, reason = False, ""
            actual_model_used = "Verified FAQ"
        else:
            # 2. Semantic Vector RAG Excerpts (top 4 chunks, up to 600 chars for richer context and semantic recall)
            emb_model = cfg.get("ai", {}).get("embedding_model") or "nomic-embed-text-v1.5-GGUF"
            chunks = _search_knowledge(conn, payload.site_id, payload.message, limit=4, embedding_model=emb_model)
            sources = _sanitize_public_sources(chunks, cfg.get("ai", {}).get("citation_behavior", "always"))
            context_parts = []
            for idx, c in enumerate(chunks):
                context_parts.append(f"[Excerpt {idx+1}]\n{c.get('content', '')[:600]}")

            context_str = "\n\n".join(context_parts) if context_parts else "No specific documentation found."
            confidence = 0.85 if chunks else 0.2

            # Fetch recent conversation history (last 3 turns to keep prompt prefill fast)
            hist_rows = conn.execute("""
                SELECT role, content FROM cs_messages
                WHERE session_id = ? ORDER BY created_at DESC LIMIT 4
            """, (payload.session_id,)).fetchall()
            messages_history = [{"role": r["role"], "content": r["content"]} for r in reversed(hist_rows)]

            sys_tpl = cfg.get("ai", {}).get("system_prompt", "")
            business_name = cfg.get("general", {}).get("business_name", site["name"])
            sys_prompt = sys_tpl.replace("{business_name}", business_name)
            sys_prompt += (
                f"\n\nContext excerpts:\n{context_str}\n\n"
                f"CONVERSATIONAL & REASONING GUIDELINES:\n"
                f"- Understand equivalent computing & hosting terminology: VPS (Virtual Private Server), VPC (Virtual Private Cloud), and cloud VMs all refer to virtualized server hosting infrastructure. If documentation supports Private Cloud VPC, virtualized environments, or self-hosted software, explain that PerfientOS can run on customer-controlled private cloud VPCs, virtual servers/VPS, or on-premises hardware without hardware lock-in.\n"
                f"- Connect concepts intelligently: do not reject an inquiry merely because the user used a close synonym (e.g., VPS vs VPC, on-prem vs self-hosted, cloud server vs virtual machine).\n"
                f"- Be friendly, natural, and concise (2 to 4 sentences).\n"
                f"- Complete your thoughts naturally. Never cut off mid-sentence.\n"
                f"- Answer directly using the excerpts above. Do not repeat questions or recite corporate boilerplate.\n"
                f"- If unsure or details are missing, politely offer to connect the visitor with human support."
            )

            chosen_model = cfg.get("ai", {}).get("model_name") or "user.my-local-agent-router"
            provider = (cfg.get("ai", {}).get("model_provider") or "").lower()
            raw_max = cfg.get("ai", {}).get("max_tokens")
            try:
                max_toks = max(200, min(int(raw_max), 2048)) if raw_max else 800
            except Exception:
                max_toks = 800
            temp = float(cfg.get("ai", {}).get("temperature", 0.2))

            box_settings = sdk.settings.get_all()
            api_key = str(box_settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
            is_cloud = "/" in chosen_model or provider == "openrouter"
            actual_model_used = chosen_model

            try:
                if is_cloud and api_key and api_key != "••••••••":
                    # Cloud Frontier model via OpenRouter
                    chunks_acc = []
                    for event in sdk.ai.stream_openrouter(
                        prompt=payload.message,
                        model_target=chosen_model,
                        conversation_history=messages_history[:-1],
                        system_prompt=sys_prompt,
                        temperature=temp,
                        max_tokens=max_toks,
                        api_key=api_key,
                    ):
                        if event.get("type") == "chunk":
                            chunks_acc.append(event.get("text", ""))
                    answer = "".join(chunks_acc).strip() if chunks_acc else ""
                    if not answer:
                        raise RuntimeError("Frontier model returned empty response")
                    actual_model_used = f"OpenRouter/{chosen_model}"
                else:
                    # Local inference
                    local_model = chosen_model if ("/" not in chosen_model and chosen_model != "user.my-local-agent-router") else "Qwen2.5-Coder-7B-Instruct-GGUF"
                    actual_model_used = local_model
                    try:
                        answer = sdk.ai.complete(
                            sys_prompt,
                            messages_history,
                            max_tokens=max_toks,
                            temperature=temp,
                            model=local_model
                        )
                    except Exception as inner_e:
                        logger.warning(f"Local inference with {local_model} failed: {inner_e}. Falling back to default chat model.")
                        if local_model != CHAT_MODEL_NAME:
                            actual_model_used = f"{CHAT_MODEL_NAME} (fallback)"
                            answer = sdk.ai.complete(
                                sys_prompt,
                                messages_history,
                                max_tokens=max_toks,
                                temperature=temp,
                                model=CHAT_MODEL_NAME
                            )
                        else:
                            raise inner_e
            except Exception as exc:
                logger.warning(f"Model generation error, falling back: {exc}")
                answer = cfg.get("ai", {}).get(
                    "fallback_response",
                    "I apologize, but our AI assistant is momentarily unavailable. Please contact our support team."
                )
                confidence = 0.1
                actual_model_used = "system_fallback"

            suggest_handoff, reason = _check_handoff_needed(cfg, payload.message, confidence)

        # Save assistant message
        dur_ms = int((time.time() - start_t) * 1000)
        a_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        conn.execute("""
            INSERT INTO cs_messages (
                message_id, session_id, site_id, role, content, sources_json, response_time_ms, model_used, created_at
            ) VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?, ?)
        """, (a_msg_id, payload.session_id, payload.site_id, answer, json.dumps(sources), dur_ms, actual_model_used, time.time()))

    return JSONResponse({
        "answer": answer,
        "model": actual_model_used,
        "sources": sources,
        "confidence": confidence,
        "suggest_handoff": suggest_handoff,
        "handoff_reason": reason,
        "session_id": payload.session_id
    }, headers=_CORS_HEADERS)


@router.post("/chat/stream")
async def chat_message_stream(payload: VisitorChatRequest, request: Request):
    """Server-Sent Events (SSE) streaming chat endpoint for responsive widget typing."""
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, payload.site_id)
        _check_domain_allowed(site, request)
        cfg = site.get("config") or _default_site_config(site["name"], site["url"])

    async def sse_generator():
        # Flush initial handshake event immediately to establish 200 OK stream and prevent proxy timeout
        yield f"data: {json.dumps({'type': 'start'})}\n\n"

        # Record session & user message
        now = time.time()
        with _connect_cs_db() as conn:
            conn.execute("""
                INSERT INTO cs_conversations (
                    session_id, site_id, user_id, visitor_name, visitor_email,
                    status, message_count, first_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'open', 1, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET message_count = message_count + 1, updated_at = excluded.updated_at
            """, (payload.session_id, payload.site_id, site["user_id"], payload.visitor_name, payload.visitor_email, payload.message[:100], now, now))
            u_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
            conn.execute("""
                INSERT INTO cs_messages (message_id, session_id, site_id, role, content, created_at)
                VALUES (?, ?, ?, 'user', ?, ?)
            """, (u_msg_id, payload.session_id, payload.site_id, payload.message, now))

            # Check conversational fast-path (greetings, pleasantries, thanks) -> <5ms sub-second response
            instant_reply = _detect_instant_intent_reply(payload.message, cfg, site["name"])
            if instant_reply:
                yield f"data: {json.dumps({'type': 'chunk', 'content': instant_reply})}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'model': 'Conversational Fast-Path', 'sources': [], 'suggest_handoff': False, 'confidence': 1.0})}\n\n"
                a_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
                conn.execute("""
                    INSERT INTO cs_messages (message_id, session_id, site_id, role, content, sources_json, model_used, created_at)
                    VALUES (?, ?, ?, 'assistant', ?, '[]', 'Conversational Fast-Path', ?)
                """, (a_msg_id, payload.session_id, payload.site_id, instant_reply, time.time()))
                return

            qa = _find_qa_match(conn, payload.site_id, payload.message)
            if qa:
                full_answer = qa["answer"]
                yield f"data: {json.dumps({'type': 'chunk', 'content': full_answer})}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'model': 'Verified FAQ', 'sources': [], 'suggest_handoff': False, 'confidence': 1.0})}\n\n"
                a_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
                conn.execute("""
                    INSERT INTO cs_messages (message_id, session_id, site_id, role, content, sources_json, model_used, created_at)
                    VALUES (?, ?, ?, 'assistant', ?, '[]', 'Verified FAQ', ?)
                """, (a_msg_id, payload.session_id, payload.site_id, full_answer, time.time()))
                return

            # Background action: searching knowledge base
            yield f"data: {json.dumps({'type': 'status', 'status': 'searching', 'message': 'Searching knowledge base…'})}\n\n"

            emb_model = cfg.get("ai", {}).get("embedding_model") or "nomic-embed-text-v1.5-GGUF"
            chunks = _search_knowledge(conn, payload.site_id, payload.message, limit=4, embedding_model=emb_model)
            sources = _sanitize_public_sources(chunks, cfg.get("ai", {}).get("citation_behavior", "always"))
            context_parts = []
            for idx, c in enumerate(chunks):
                context_parts.append(f"[Excerpt {idx+1}]\n{c.get('content', '')[:600]}")

            if chunks:
                yield f"data: {json.dumps({'type': 'status', 'status': 'thinking', 'message': 'Analyzing relevant documentation…'})}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'status', 'status': 'thinking', 'message': 'Synthesizing context…'})}\n\n"

            confidence = 0.85 if chunks else 0.2
            suggest_handoff, reason = _check_handoff_needed(cfg, payload.message, confidence)

            sys_tpl = cfg.get("ai", {}).get("system_prompt", "")
            business_name = cfg.get("general", {}).get("business_name", site["name"])
            sys_prompt = sys_tpl.replace("{business_name}", business_name)
            sys_prompt += (
                f"\n\nContext:\n" + ("\n\n".join(context_parts) if context_parts else "No specific context.")
                + "\n\nCONVERSATIONAL & REASONING GUIDELINES:\n"
                "- Understand equivalent computing & hosting terminology: VPS (Virtual Private Server), VPC (Virtual Private Cloud), and cloud VMs all refer to virtualized server hosting infrastructure. If documentation supports Private Cloud VPC, virtualized environments, or self-hosted software, explain that PerfientOS can run on customer-controlled private cloud VPCs, virtual servers/VPS, or on-premises hardware without hardware lock-in.\n"
                "- Connect concepts intelligently: do not reject an inquiry merely because the user used a close synonym (e.g., VPS vs VPC, on-prem vs self-hosted, cloud server vs virtual machine).\n"
                "- Speak naturally and concisely (2 to 4 sentences).\n"
                "- Complete your thoughts naturally. Never cut off mid-sentence.\n"
                "- Answer directly using the context excerpts above. Avoid unnecessary repetition or disclaimers.\n"
                "- If the context does not answer the question, politely offer to connect with human support."
            )

            hist_rows = conn.execute("""
                SELECT role, content FROM cs_messages
                WHERE session_id = ? ORDER BY created_at DESC LIMIT 4
            """, (payload.session_id,)).fetchall()
            messages_history = [{"role": r["role"], "content": r["content"]} for r in reversed(hist_rows)]

        # Stream from Model (OpenRouter if cloud, Lemonade if local)
        assembled_chunks = []
        chosen_model = cfg.get("ai", {}).get("model_name") or "user.my-local-agent-router"
        provider = (cfg.get("ai", {}).get("model_provider") or "").lower()
        raw_max = cfg.get("ai", {}).get("max_tokens")
        try:
            max_toks = max(200, min(int(raw_max), 2048)) if raw_max else 800
        except Exception:
            max_toks = 800
        temp = float(cfg.get("ai", {}).get("temperature", 0.2))

        # Background action: formulating response
        yield f"data: {json.dumps({'type': 'status', 'status': 'processing', 'message': 'Formulating response…'})}\n\n"

        box_settings = sdk.settings.get_all()
        api_key = str(box_settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
        is_cloud = "/" in chosen_model or provider == "openrouter"
        actual_model_used = chosen_model

        try:
            if is_cloud and api_key and api_key != "••••••••":
                for event in sdk.ai.stream_openrouter(
                    prompt=payload.message,
                    model_target=chosen_model,
                    conversation_history=messages_history[:-1],
                    system_prompt=sys_prompt,
                    temperature=temp,
                    max_tokens=max_toks,
                    api_key=api_key,
                ):
                    if event.get("type") == "chunk":
                        token = event.get("text", "")
                        if token:
                            assembled_chunks.append(token)
                            yield f"data: {json.dumps({'type': 'chunk', 'content': token})}\n\n"
                    elif event.get("type") == "error":
                        logger.warning(f"OpenRouter stream error: {event.get('message')}")
                if assembled_chunks:
                    actual_model_used = f"OpenRouter/{chosen_model}"

            if not assembled_chunks:
                # Local fallback or primary local model
                local_model = chosen_model if ("/" not in chosen_model and chosen_model != "user.my-local-agent-router") else "Qwen2.5-Coder-7B-Instruct-GGUF"
                actual_model_used = local_model
                payload_data = {
                    "model": local_model,
                    "messages": [{"role": "system", "content": sys_prompt}] + messages_history,
                    "stream": True,
                    "max_tokens": max_toks,
                    "temperature": temp
                }
                try:
                    resp = sdk.ai.post_lemonade(payload_data, stream=True, timeout=60)
                    for line in resp.iter_lines(decode_unicode=True):
                        if not line or not line.startswith("data:"):
                            continue
                        d_str = line[5:].strip()
                        if d_str == "[DONE]":
                            break
                        try:
                            event = json.loads(d_str)
                            token = (event.get("choices") or [{}])[0].get("delta", {}).get("content", "")
                            if token:
                                assembled_chunks.append(token)
                                yield f"data: {json.dumps({'type': 'chunk', 'content': token})}\n\n"
                        except Exception:
                            continue
                except Exception as inner_e:
                    logger.warning(f"Failed local call with {local_model}: {inner_e}. Retrying with default chat model...")
                    if local_model != CHAT_MODEL_NAME:
                        fallback_payload = dict(payload_data)
                        fallback_payload["model"] = CHAT_MODEL_NAME
                        actual_model_used = f"{CHAT_MODEL_NAME} (fallback)"
                        resp = sdk.ai.post_lemonade(fallback_payload, stream=True, timeout=60)
                        for line in resp.iter_lines(decode_unicode=True):
                            if not line or not line.startswith("data:"):
                                continue
                            d_str = line[5:].strip()
                            if d_str == "[DONE]":
                                break
                            try:
                                event = json.loads(d_str)
                                token = (event.get("choices") or [{}])[0].get("delta", {}).get("content", "")
                                if token:
                                    assembled_chunks.append(token)
                                    yield f"data: {json.dumps({'type': 'chunk', 'content': token})}\n\n"
                            except Exception:
                                continue
        except Exception as e:
            logger.warning(f"Chat stream exception: {e}")
            if not assembled_chunks:
                fallback = cfg.get("ai", {}).get("fallback_response", "I'm sorry, I am experiencing technical difficulties. Let me connect you with support.")
                assembled_chunks = [fallback]
                actual_model_used = "system_fallback"
                yield f"data: {json.dumps({'type': 'chunk', 'content': fallback})}\n\n"

        full_ans = "".join(assembled_chunks)
        yield f"data: {json.dumps({'type': 'done', 'model': actual_model_used, 'sources': sources, 'suggest_handoff': suggest_handoff, 'confidence': confidence})}\n\n"

        # Record assistant reply
        with _connect_cs_db() as conn:
            a_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
            conn.execute("""
                INSERT INTO cs_messages (message_id, session_id, site_id, role, content, sources_json, model_used, created_at)
                VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?)
            """, (a_msg_id, payload.session_id, payload.site_id, full_ans, json.dumps(sources), actual_model_used, time.time()))

    return StreamingResponse(sse_generator(), media_type="text/event-stream", headers=_CORS_HEADERS)


@router.post("/chat/feedback")
def record_feedback(payload: ChatFeedbackRequest):
    with _connect_cs_db() as conn:
        conn.execute("""
            UPDATE cs_messages SET feedback = ?
            WHERE session_id = ? AND role = 'assistant'
            ORDER BY created_at DESC LIMIT 1
        """, (payload.feedback, payload.session_id))
    return JSONResponse({"status": "ok"}, headers=_CORS_HEADERS)


@router.post("/leads")
def capture_lead(payload: LeadCreateRequest, request: Request):
    """Capture a contact lead from visitor chat widget."""
    # Honeypot verification
    if payload.website:
        return JSONResponse({"status": "ok", "message": "Received"}, headers=_CORS_HEADERS)

    lead_id = f"lead_{uuid.uuid4().hex[:12]}"
    now = time.time()
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, payload.site_id)
        _check_domain_allowed(site, request)
        conn.execute("""
            INSERT INTO cs_leads (lead_id, site_id, session_id, email, name, phone, source, captured_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (lead_id, payload.site_id, payload.session_id, payload.email, payload.name, payload.phone, payload.source or "widget", now))
        conn.execute("""
            UPDATE cs_conversations SET visitor_name = COALESCE(?, visitor_name), visitor_email = COALESCE(?, visitor_email)
            WHERE session_id = ?
        """, (payload.name, payload.email, payload.session_id))
    return JSONResponse({"status": "ok", "lead_id": lead_id, "message": "Lead captured successfully"}, headers=_CORS_HEADERS)


@router.get("/sites/{site_id}/handoff/availability")
def check_handoff_availability(site_id: str):
    """Check if human agents are currently online or available."""
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, site_id)
        cfg = site.get("config", {}).get("handoff", {})
        return JSONResponse({
            "available": cfg.get("enabled", True),
            "business_hours": cfg.get("business_hours", "09:00 - 17:00"),
            "offline_message": cfg.get("offline_message", "Our support agents are currently away.")
        }, headers=_CORS_HEADERS)


@router.post("/handoff")
def create_handoff(payload: HandoffCreateRequest, request: Request):
    """Initiate a live human agent handoff ticket."""
    handoff_id = f"ho_{uuid.uuid4().hex[:12]}"
    now = time.time()
    with _connect_cs_db() as conn:
        site = _get_site_or_404(conn, payload.site_id)
        _check_domain_allowed(site, request)
        conn.execute("""
            INSERT INTO cs_handoff (handoff_id, site_id, session_id, visitor_name, visitor_email, status, reason, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)
        """, (handoff_id, payload.site_id, payload.session_id, payload.visitor_name, payload.visitor_email, payload.reason or "visitor_request", now, now))
        if payload.initial_message:
            msg_id = f"hmsg_{uuid.uuid4().hex[:12]}"
            conn.execute("""
                INSERT INTO cs_handoff_messages (message_id, handoff_id, sender, content, created_at)
                VALUES (?, ?, 'visitor', ?, ?)
            """, (msg_id, handoff_id, payload.initial_message, now))
        conn.execute("UPDATE cs_conversations SET status = 'handoff' WHERE session_id = ?", (payload.session_id,))
    return JSONResponse({
        "status": "ok",
        "handoff_id": handoff_id,
        "message": "Connected to human support queue"
    }, headers=_CORS_HEADERS)


@router.get("/handoff/{handoff_id}/messages")
def get_handoff_messages(handoff_id: str, since: Optional[float] = None):
    with _connect_cs_db() as conn:
        if since:
            rows = conn.execute(
                "SELECT * FROM cs_handoff_messages WHERE handoff_id = ? AND created_at > ? ORDER BY created_at ASC",
                (handoff_id, since)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM cs_handoff_messages WHERE handoff_id = ? ORDER BY created_at ASC",
                (handoff_id,)
            ).fetchall()
        ticket = conn.execute("SELECT status, assigned_agent FROM cs_handoff WHERE handoff_id = ?", (handoff_id,)).fetchone()
        return JSONResponse({
            "handoff_id": handoff_id,
            "status": ticket["status"] if ticket else "unknown",
            "assigned_agent": ticket["assigned_agent"] if ticket else None,
            "messages": [dict(r) for r in rows]
        }, headers=_CORS_HEADERS)


@router.post("/handoff/{handoff_id}/messages")
def post_handoff_message(handoff_id: str, payload: HandoffReplyRequest, sender: str = Query("visitor")):
    now = time.time()
    msg_id = f"hmsg_{uuid.uuid4().hex[:12]}"
    with _connect_cs_db() as conn:
        conn.execute("""
            INSERT INTO cs_handoff_messages (message_id, handoff_id, sender, content, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (msg_id, handoff_id, sender, payload.content.strip(), now))
        conn.execute("UPDATE cs_handoff SET updated_at = ? WHERE handoff_id = ?", (now, handoff_id))
    return JSONResponse({"status": "ok", "message_id": msg_id}, headers=_CORS_HEADERS)


@router.post("/handoff/{handoff_id}/abandon")
def abandon_handoff(handoff_id: str):
    with _connect_cs_db() as conn:
        conn.execute("UPDATE cs_handoff SET status = 'abandoned', updated_at = ? WHERE handoff_id = ?", (time.time(), handoff_id))
    return JSONResponse({"status": "ok"}, headers=_CORS_HEADERS)


# ---------------------------------------------------------------------------
# Dashboard Analytics, Conversation Inbox & Handoff Queue
# ---------------------------------------------------------------------------

@router.get("/conversations")
def list_conversations(
    site_id: Optional[str] = None,
    status: Optional[str] = None,
    user: str = Depends(_get_auth_user)
):
    with _connect_cs_db() as conn:
        query = "SELECT * FROM cs_conversations WHERE user_id = ?"
        params = [user]
        if site_id:
            query += " AND site_id = ?"
            params.append(site_id)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY updated_at DESC LIMIT 50"
        rows = conn.execute(query, params).fetchall()
        return {"conversations": [dict(r) for r in rows]}


@router.get("/conversations/{session_id}")
def get_conversation_detail(session_id: str, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        conv = conn.execute("SELECT * FROM cs_conversations WHERE session_id = ? AND user_id = ?", (session_id, user)).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        messages = conn.execute("SELECT * FROM cs_messages WHERE session_id = ? ORDER BY created_at ASC", (session_id,)).fetchall()
        msgs = []
        for m in messages:
            md = dict(m)
            try:
                md["sources"] = json.loads(md.get("sources_json") or "[]")
            except Exception:
                md["sources"] = []
            msgs.append(md)
        return {"conversation": dict(conv), "messages": msgs}


@router.get("/leads/list")
def list_leads(site_id: Optional[str] = None, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        if site_id:
            rows = conn.execute("""
                SELECT l.*, s.name as site_name FROM cs_leads l
                JOIN cs_sites s ON s.site_id = l.site_id
                WHERE s.user_id = ? AND l.site_id = ?
                ORDER BY l.captured_at DESC LIMIT 100
            """, (user, site_id)).fetchall()
        else:
            rows = conn.execute("""
                SELECT l.*, s.name as site_name FROM cs_leads l
                JOIN cs_sites s ON s.site_id = l.site_id
                WHERE s.user_id = ?
                ORDER BY l.captured_at DESC LIMIT 100
            """, (user,)).fetchall()
        return {"leads": [dict(r) for r in rows]}


@router.get("/handoff/queue")
def list_handoff_queue(site_id: Optional[str] = None, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        query = """
            SELECT h.*, s.name as site_name FROM cs_handoff h
            JOIN cs_sites s ON s.site_id = h.site_id
            WHERE s.user_id = ? AND h.status IN ('pending', 'active')
            ORDER BY h.created_at ASC
        """
        rows = conn.execute(query, (user,)).fetchall()
        return {"queue": [dict(r) for r in rows]}


@router.post("/handoff/{handoff_id}/reply")
def agent_reply_handoff(handoff_id: str, payload: HandoffReplyRequest, user: str = Depends(_get_auth_user)):
    now = time.time()
    msg_id = f"hmsg_{uuid.uuid4().hex[:12]}"
    with _connect_cs_db() as conn:
        conn.execute("""
            INSERT INTO cs_handoff_messages (message_id, handoff_id, sender, content, created_at)
            VALUES (?, ?, 'agent', ?, ?)
        """, (msg_id, handoff_id, payload.content.strip(), now))
        conn.execute("UPDATE cs_handoff SET status = 'active', assigned_agent = ?, updated_at = ? WHERE handoff_id = ?", (user, now, handoff_id))
    return {"status": "ok", "message_id": msg_id}


@router.post("/handoff/{handoff_id}/close")
def agent_close_handoff(handoff_id: str, user: str = Depends(_get_auth_user)):
    now = time.time()
    with _connect_cs_db() as conn:
        conn.execute("UPDATE cs_handoff SET status = 'resolved', updated_at = ? WHERE handoff_id = ?", (now, handoff_id))
    return {"status": "ok"}


@router.get("/analytics")
def get_analytics(site_id: Optional[str] = None, user: str = Depends(_get_auth_user)):
    with _connect_cs_db() as conn:
        site_filter = "AND site_id = ?" if site_id else ""
        params = [site_id] if site_id else []

        total_convs = conn.execute(f"SELECT COUNT(*) FROM cs_conversations WHERE user_id = '{user}' {site_filter}", params).fetchone()[0]
        total_leads = conn.execute(f"SELECT COUNT(*) FROM cs_leads WHERE 1=1 {site_filter}", params).fetchone()[0]
        total_handoffs = conn.execute(f"SELECT COUNT(*) FROM cs_handoff WHERE 1=1 {site_filter}", params).fetchone()[0]
        total_docs = conn.execute(f"SELECT COUNT(*) FROM cs_documents WHERE user_id = '{user}' {site_filter}", params).fetchone()[0]

        pos_feedback = conn.execute(f"SELECT COUNT(*) FROM cs_messages WHERE feedback = 'positive' {site_filter}", params).fetchone()[0]
        neg_feedback = conn.execute(f"SELECT COUNT(*) FROM cs_messages WHERE feedback = 'negative' {site_filter}", params).fetchone()[0]

        avg_resp = conn.execute(f"SELECT AVG(response_time_ms) FROM cs_messages WHERE role = 'assistant' AND response_time_ms > 0 {site_filter}", params).fetchone()[0] or 0

        return {
            "total_conversations": total_convs,
            "total_leads": total_leads,
            "total_handoffs": total_handoffs,
            "total_documents": total_docs,
            "positive_feedback": pos_feedback,
            "negative_feedback": neg_feedback,
            "satisfaction_rate": round(pos_feedback / max(1, pos_feedback + neg_feedback) * 100, 1),
            "avg_response_time_ms": round(avg_resp)
        }


# ---------------------------------------------------------------------------
# Embeddable Widget Static Serving (/api/customer-support/widget.js)
# ---------------------------------------------------------------------------

_WIDGET_JS_CODE = r"""/**
 * Perfient Customer Support Widget
 * Lightweight, fully white-labelled, responsive embeddable customer assistance agent.
 * Copyright (c) 2026 Perfient. All rights reserved.
 */
(function() {
    'use strict';
    if (window.__PerfientCustomerSupportLoaded) return;
    window.__PerfientCustomerSupportLoaded = true;

    var scriptEl = document.currentScript || (function() {
        var scripts = document.getElementsByTagName('script');
        for (var i = scripts.length - 1; i >= 0; i--) {
            if (/widget(\.min)?\.js/i.test(scripts[i].src)) return scripts[i];
        }
        return null;
    })();

    var siteId = scriptEl?.dataset?.siteId || 'default';
    var defaultOrigin = (function() {
        try {
            if (scriptEl && scriptEl.src) {
                var u = new URL(scriptEl.src);
                return u.origin;
            }
            if (window.location.origin) return window.location.origin;
        } catch (_) {}
        return '';
    })();
    var apiUrl = (scriptEl?.dataset?.apiUrl || defaultOrigin).replace(/\/+$/, '');

    var config = {
        title: 'Customer Support',
        welcomeMessage: 'Hi there! How can we help you today?',
        primaryColor: '#18181b',
        position: 'bottom-right',
        showSources: true,
        hideBranding: false,
        brandingText: 'Powered by Perfient',
        brandingUrl: 'https://perfient.com',
        quickPrompts: [
            { text: 'What services do you offer?', icon: '🚀' },
            { text: 'How do I contact support?', icon: '💬' }
        ]
    };

    var sessionId = 'cs_sess_' + Math.random().toString(36).substring(2, 11) + Date.now().toString(36);
    var isOpen = false;
    var isHandoffMode = false;
    var handoffId = null;
    var handoffPollInterval = null;

    // Fetch site config from Perfient server
    fetch(apiUrl + '/api/customer-support/sites/' + encodeURIComponent(siteId) + '/config')
        .then(function(res) { return res.json(); })
        .then(function(data) {
            if (data.appearance) {
                if (data.appearance.title) config.title = data.appearance.title;
                if (data.appearance.welcome_message) config.welcomeMessage = data.appearance.welcome_message;
                if (data.appearance.primary_color) config.primaryColor = data.appearance.primary_color;
                if (data.appearance.position) config.position = data.appearance.position;
                if (data.appearance.hide_branding !== undefined) config.hideBranding = data.appearance.hide_branding;
                if (data.appearance.custom_branding_text) config.brandingText = data.appearance.custom_branding_text;
                if (data.appearance.custom_branding_url) config.brandingUrl = data.appearance.custom_branding_url;
                if (data.behavior && Array.isArray(data.behavior.quick_prompts)) config.quickPrompts = data.behavior.quick_prompts;
            }
            applyConfig();
        })
        .catch(function(err) {
            console.warn('[Perfient CS Widget] Using local configuration defaults:', err);
            applyConfig();
        });

    function applyConfig() {
        var launcher = document.getElementById('perfient-cs-launcher');
        var windowEl = document.getElementById('perfient-cs-window');
        var titleEl = document.getElementById('perfient-cs-title');
        var brandEl = document.getElementById('perfient-cs-branding');

        if (launcher) launcher.style.backgroundColor = config.primaryColor;
        if (titleEl) titleEl.textContent = config.title;
        if (brandEl) {
            brandEl.style.display = config.hideBranding ? 'none' : 'block';
            brandEl.textContent = config.brandingText;
            if (config.brandingUrl) brandEl.href = config.brandingUrl;
        }

        if (windowEl) {
            if (config.position === 'bottom-left') {
                windowEl.style.left = '20px';
                windowEl.style.right = 'auto';
                if (launcher) { launcher.style.left = '20px'; launcher.style.right = 'auto'; }
            } else {
                windowEl.style.right = '20px';
                windowEl.style.left = 'auto';
                if (launcher) { launcher.style.right = '20px'; launcher.style.left = 'auto'; }
            }
        }
        // Update first welcome message if it was rendered with defaults
        var firstMsgBubble = document.querySelector('#perfient-cs-messages .perfient-cs-bubble.assistant .perfient-cs-text') ||
                             document.querySelector('#perfient-cs-messages .perfient-cs-bubble.assistant');
        if (firstMsgBubble && config.welcomeMessage) {
            firstMsgBubble.textContent = config.welcomeMessage;
        }
        renderQuickPrompts();
    }

    // Inject Styles
    var style = document.createElement('style');
    style.id = 'perfient-cs-styles';
    style.textContent = `
        #perfient-cs-container {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            font-size: 14px;
            color: #18181b;
            z-index: 2147483000;
            position: fixed;
            bottom: 24px;
            right: 24px;
        }
        .perfient-cs-launcher {
            width: 58px;
            height: 58px;
            border-radius: 50%;
            background-color: #18181b;
            color: #ffffff;
            box-shadow: 0 8px 24px rgba(0,0,0,0.18);
            border: 0;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: transform 0.2s cubic-bezier(0.34, 1.56, 0.64, 1), box-shadow 0.2s ease;
        }
        .perfient-cs-launcher:hover {
            transform: scale(1.06);
            box-shadow: 0 12px 32px rgba(0,0,0,0.24);
        }
        .perfient-cs-window {
            display: none;
            position: fixed;
            bottom: 96px;
            right: 24px;
            width: 380px;
            max-width: calc(100vw - 32px);
            height: 560px;
            max-height: calc(100vh - 120px);
            background: #ffffff;
            border-radius: 16px;
            box-shadow: 0 16px 40px rgba(0,0,0,0.15);
            border: 1px solid rgba(0,0,0,0.08);
            flex-direction: column;
            overflow: hidden;
            animation: perfientCsSlideUp 0.22s ease-out;
        }
        @keyframes perfientCsSlideUp {
            from { opacity: 0; transform: translateY(14px); }
            to { opacity: 1; transform: translateY(0); }
        }
        .perfient-cs-header {
            padding: 16px;
            background: #ffffff;
            border-bottom: 1px solid #f0f0f2;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .perfient-cs-header-info { display: flex; align-items: center; gap: 10px; }
        .perfient-cs-status-indicator { width: 9px; height: 9px; border-radius: 50%; background: #10b981; }
        .perfient-cs-title { font-weight: 600; font-size: 15px; margin: 0; }
        .perfient-cs-header-actions { display: flex; gap: 6px; }
        .perfient-cs-btn-icon { background: none; border: 0; cursor: pointer; padding: 6px; border-radius: 6px; color: #71717a; }
        .perfient-cs-btn-icon:hover { background: #f4f4f5; color: #18181b; }
        .perfient-cs-messages {
            flex: 1;
            padding: 16px;
            overflow-y: auto;
            display: flex;
            flex-direction: column;
            gap: 12px;
            background: #fafafa;
        }
        .perfient-cs-bubble {
            max-width: 84%;
            padding: 10px 14px;
            border-radius: 14px;
            line-height: 1.48;
            font-size: 13.5px;
            word-wrap: break-word;
            flex-shrink: 0;
            min-height: min-content;
        }
        .perfient-cs-status-bubble {
            background: #ffffff;
            border: 1px solid #e4e4e7;
            color: #71717a;
            font-size: 12.5px;
            display: inline-flex;
            align-items: center;
            gap: 8px;
            padding: 8px 12px;
            border-radius: 14px;
            border-bottom-left-radius: 3px;
            flex-shrink: 0;
        }
        .perfient-cs-status-dot {
            width: 7px;
            height: 7px;
            border-radius: 50%;
            background: #10b981;
            display: inline-block;
            animation: perfientCsPulse 1.4s ease-in-out infinite;
        }
        @keyframes perfientCsPulse {
            0%, 100% { opacity: 0.3; transform: scale(0.85); }
            50% { opacity: 1; transform: scale(1.15); }
        }
        .perfient-cs-bubble.assistant {
            align-self: flex-start;
            background: #ffffff;
            color: #18181b;
            border: 1px solid #e4e4e7;
            border-bottom-left-radius: 3px;
        }
        .perfient-cs-bubble.user {
            align-self: flex-end;
            background: #18181b;
            color: #ffffff;
            border-bottom-right-radius: 3px;
        }
        .perfient-cs-bubble.agent {
            align-self: flex-start;
            background: #eff6ff;
            color: #1e3a8a;
            border: 1px solid #bfdbfe;
            border-bottom-left-radius: 3px;
        }
        .perfient-cs-sources {
            margin-top: 8px;
            font-size: 11.5px;
            color: #71717a;
            border-top: 1px dashed #e4e4e7;
            padding-top: 6px;
        }
        .perfient-cs-source-item { color: #2563eb; text-decoration: none; display: inline-block; margin-right: 6px; }
        .perfient-cs-source-item:hover { text-decoration: underline; }
        .perfient-cs-feedback-row {
            display: flex;
            gap: 4px;
            margin-top: 6px;
            justify-content: flex-end;
        }
        .perfient-cs-fb-btn { background: none; border: 0; cursor: pointer; font-size: 12px; opacity: 0.6; padding: 2px 4px; }
        .perfient-cs-fb-btn:hover { opacity: 1; }
        .perfient-cs-quick-prompts {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            padding: 10px 16px;
            background: #ffffff;
            border-top: 1px solid #f4f4f5;
        }
        .perfient-cs-prompt-chip {
            background: #f4f4f5;
            border: 1px solid #e4e4e7;
            border-radius: 12px;
            padding: 5px 10px;
            font-size: 12px;
            cursor: pointer;
            color: #27272a;
            display: flex;
            align-items: center;
            gap: 4px;
        }
        .perfient-cs-prompt-chip:hover { background: #e4e4e7; }
        .perfient-cs-handoff-banner {
            padding: 8px 12px;
            background: #fef3c7;
            border: 1px solid #fde68a;
            border-radius: 8px;
            font-size: 12px;
            color: #92400e;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .perfient-cs-handoff-btn {
            background: #d97706;
            color: #fff;
            border: 0;
            padding: 4px 10px;
            border-radius: 6px;
            font-weight: 500;
            font-size: 11.5px;
            cursor: pointer;
        }
        .perfient-cs-footer {
            padding: 12px 16px;
            background: #ffffff;
            border-top: 1px solid #f0f0f2;
        }
        .perfient-cs-input-row { display: flex; gap: 8px; align-items: center; }
        .perfient-cs-input {
            flex: 1;
            border: 1px solid #e4e4e7;
            border-radius: 10px;
            padding: 10px 14px;
            font-size: 13.5px;
            outline: none;
            background: #ffffff;
            color: #18181b;
        }
        .perfient-cs-input:focus { border-color: #18181b; }
        .perfient-cs-send-btn {
            width: 38px;
            height: 38px;
            border-radius: 8px;
            background: #18181b;
            color: #ffffff;
            border: 0;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .perfient-cs-branding-link {
            display: block;
            text-align: center;
            font-size: 10.5px;
            color: #a1a1aa;
            text-decoration: none;
            margin-top: 6px;
        }
        .perfient-cs-branding-link:hover { text-decoration: underline; }
    `;
    document.head.appendChild(style);

    // Create Widget Container
    var container = document.createElement('div');
    container.id = 'perfient-cs-container';
    container.innerHTML = `
        <div class="perfient-cs-window" id="perfient-cs-window">
            <div class="perfient-cs-header">
                <div class="perfient-cs-header-info">
                    <span class="perfient-cs-status-indicator"></span>
                    <h3 class="perfient-cs-title" id="perfient-cs-title">Customer Support</h3>
                </div>
                <div class="perfient-cs-header-actions">
                    <button type="button" class="perfient-cs-btn-icon" id="perfient-cs-human-btn" title="Talk to a human">👤</button>
                    <button type="button" class="perfient-cs-btn-icon" id="perfient-cs-close-btn" title="Close chat">✕</button>
                </div>
            </div>
            <div class="perfient-cs-messages" id="perfient-cs-messages"></div>
            <div class="perfient-cs-quick-prompts" id="perfient-cs-quick-prompts"></div>
            <div class="perfient-cs-footer">
                <form class="perfient-cs-input-row" id="perfient-cs-form" autocomplete="off">
                    <input type="text" class="perfient-cs-input" id="perfient-cs-input" placeholder="Type your question…" required />
                    <button type="submit" class="perfient-cs-send-btn" id="perfient-cs-send-btn" title="Send">➤</button>
                </form>
                <a href="#" class="perfient-cs-branding-link" id="perfient-cs-branding" target="_blank" rel="noopener">Powered by Perfient</a>
            </div>
        </div>
        <button class="perfient-cs-launcher" id="perfient-cs-launcher" aria-label="Open Customer Support Chat">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path>
            </svg>
        </button>
    `;
    document.body.appendChild(container);

    // Append Initial Welcome Message
    var messagesEl = document.getElementById('perfient-cs-messages');
    addMessage(config.welcomeMessage, 'assistant', null, true);

    function toggleChat() {
        isOpen = !isOpen;
        var win = document.getElementById('perfient-cs-window');
        win.style.display = isOpen ? 'flex' : 'none';
        if (isOpen) {
            document.getElementById('perfient-cs-input').focus();
        }
    }

    document.getElementById('perfient-cs-launcher').addEventListener('click', toggleChat);
    document.getElementById('perfient-cs-close-btn').addEventListener('click', toggleChat);
    document.getElementById('perfient-cs-human-btn').addEventListener('click', requestHumanHandoff);

    var hasUserSentMessage = false;

    function renderQuickPrompts() {
        var qpEl = document.getElementById('perfient-cs-quick-prompts');
        if (!qpEl) return;
        qpEl.innerHTML = '';
        if (hasUserSentMessage || !config.quickPrompts || !config.quickPrompts.length) {
            qpEl.style.display = 'none';
            return;
        }
        qpEl.style.display = 'flex';
        config.quickPrompts.forEach(function(p) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'perfient-cs-prompt-chip';
            btn.innerHTML = (p.icon ? p.icon + ' ' : '') + p.text;
            btn.addEventListener('click', function() {
                sendUserMessage(p.text);
            });
            qpEl.appendChild(btn);
        });
    }

    function smartScrollBottom(force) {
        var isNearBottom = (messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight) < 120;
        if (force || isNearBottom) {
            messagesEl.scrollTop = messagesEl.scrollHeight;
        }
    }

    var currentStatusBubble = null;
    function setStatus(text) {
        if (!currentStatusBubble) {
            currentStatusBubble = document.createElement('div');
            currentStatusBubble.className = 'perfient-cs-bubble assistant perfient-cs-status-bubble';
            currentStatusBubble.innerHTML = '<span class="perfient-cs-status-dot"></span><span class="perfient-cs-status-text"></span>';
            messagesEl.appendChild(currentStatusBubble);
            smartScrollBottom(true);
        }
        var txtEl = currentStatusBubble.querySelector('.perfient-cs-status-text');
        if (txtEl) txtEl.textContent = text || 'Thinking…';
    }

    function removeStatus() {
        if (currentStatusBubble) {
            currentStatusBubble.remove();
            currentStatusBubble = null;
        }
    }

    function addMessage(text, role, sources, isComplete) {
        var bubble = document.createElement('div');
        bubble.className = 'perfient-cs-bubble ' + role;

        var textNode = document.createElement('div');
        textNode.className = 'perfient-cs-text';
        textNode.textContent = text;
        bubble.appendChild(textNode);

        if (role === 'assistant' && sources && sources.length) {
            renderSources(bubble, sources);
        }

        if (role === 'assistant' && isComplete) {
            renderFeedback(bubble);
        }

        messagesEl.appendChild(bubble);
        smartScrollBottom();
        return bubble;
    }

    function renderSources(bubble, sources) {
        if (!sources || !sources.length) return;
        var existing = bubble.querySelector('.perfient-cs-sources');
        if (existing) existing.remove();

        var validSources = [];
        var seenTitles = {};
        var seenUrls = {};
        sources.forEach(function(s) {
            if (!s || !s.url || (!s.url.startsWith('http://') && !s.url.startsWith('https://'))) return;
            var cleanUrl = s.url.split('#')[0].replace(/\/+$/, '').toLowerCase();
            var title = (s.title || 'Documentation').trim();
            var titleKey = title.toLowerCase();
            if (seenTitles[titleKey] || seenUrls[cleanUrl]) return;
            seenTitles[titleKey] = true;
            seenUrls[cleanUrl] = true;
            validSources.push({ title: title, url: s.url });
        });

        if (!validSources.length) return;

        var srcBox = document.createElement('div');
        srcBox.className = 'perfient-cs-sources';
        srcBox.innerHTML = '<strong>Sources:</strong> ';
        validSources.forEach(function(s) {
            var a = document.createElement('a');
            a.className = 'perfient-cs-source-item';
            a.textContent = s.title;
            a.href = s.url;
            a.target = '_blank';
            a.rel = 'noopener';
            srcBox.appendChild(a);
        });

        var fbRow = bubble.querySelector('.perfient-cs-feedback-row');
        if (fbRow) {
            bubble.insertBefore(srcBox, fbRow);
        } else {
            bubble.appendChild(srcBox);
        }
    }

    function renderFeedback(bubble) {
        if (bubble.querySelector('.perfient-cs-feedback-row')) return;
        var fbRow = document.createElement('div');
        fbRow.className = 'perfient-cs-feedback-row';
        fbRow.innerHTML = `
            <button type="button" class="perfient-cs-fb-btn" title="Helpful">👍</button>
            <button type="button" class="perfient-cs-fb-btn" title="Not helpful">👎</button>
        `;
        var btns = fbRow.querySelectorAll('button');
        btns[0].addEventListener('click', function() { submitFeedback('positive', fbRow); });
        btns[1].addEventListener('click', function() { submitFeedback('negative', fbRow); });
        bubble.appendChild(fbRow);
    }

    function submitFeedback(val, container) {
        fetch(apiUrl + '/api/customer-support/chat/feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sessionId, feedback: val, site_id: siteId })
        }).catch(function() {});
        container.innerHTML = '<span style="font-size:11px;color:#a1a1aa">Thank you for your feedback</span>';
    }

    function sendUserMessage(msgText) {
        if (!msgText.trim()) return;

        // Disappear pre-defined quick queries immediately after first message is sent
        hasUserSentMessage = true;
        var qpEl = document.getElementById('perfient-cs-quick-prompts');
        if (qpEl) {
            qpEl.style.display = 'none';
            qpEl.innerHTML = '';
        }

        addMessage(msgText, 'user');
        smartScrollBottom(true);
        document.getElementById('perfient-cs-input').value = '';

        if (isHandoffMode && handoffId) {
            // Send to human agent handoff message queue
            fetch(apiUrl + '/api/customer-support/handoff/' + encodeURIComponent(handoffId) + '/messages?sender=visitor', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ content: msgText })
            }).catch(function(err) { console.error('Handoff send error:', err); });
            return;
        }

        // Show animated background status
        setStatus('Searching knowledge base…');
        var payloadData = {
            site_id: siteId,
            session_id: sessionId,
            message: msgText
        };

        // Real-time SSE streaming for instantaneous response and zero gateway timeouts
        var useStreaming = Boolean(window.fetch && window.ReadableStream && window.TextDecoder);

        if (useStreaming) {
            var fullAnswer = '';
            var assistantMsg = null;
            var sources = [];
            var suggestHandoff = false;

            fetch(apiUrl + '/api/customer-support/chat/stream', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payloadData)
            })
            .then(function(res) {
                if (!res.ok) throw new Error('HTTP ' + res.status);
                var reader = res.body.getReader();
                var decoder = new TextDecoder();
                var buffer = '';

                function pump() {
                    return reader.read().then(function(result) {
                        if (result.done) {
                            removeStatus();
                            if (assistantMsg) {
                                if (sources.length && config.showSources) {
                                    renderSources(assistantMsg, sources);
                                }
                                renderFeedback(assistantMsg);
                            } else if (fullAnswer) {
                                assistantMsg = addMessage(fullAnswer, 'assistant', sources, true);
                            }
                            if (suggestHandoff) {
                                showHandoffSuggestion();
                            }
                            return;
                        }

                        buffer += decoder.decode(result.value, { stream: true });
                        var lines = buffer.split('\n');
                        buffer = lines.pop();

                        for (var i = 0; i < lines.length; i++) {
                            var line = lines[i].trim();
                            if (!line || !line.startsWith('data:')) continue;
                            var rawJson = line.substring(5).trim();
                            if (rawJson === '[DONE]') continue;
                            try {
                                var ev = JSON.parse(rawJson);
                                if (ev.type === 'start') {
                                    // Handshake confirmed
                                } else if (ev.type === 'status' && ev.message) {
                                    setStatus(ev.message);
                                } else if (ev.type === 'chunk' && ev.content) {
                                    removeStatus();
                                    if (!assistantMsg) {
                                        assistantMsg = addMessage('', 'assistant', null, false);
                                    }
                                    fullAnswer += ev.content;
                                    var textNode = assistantMsg.querySelector('.perfient-cs-text');
                                    if (textNode) textNode.textContent = fullAnswer;
                                    smartScrollBottom();
                                } else if (ev.type === 'done') {
                                    removeStatus();
                                    sources = ev.sources || [];
                                    suggestHandoff = Boolean(ev.suggest_handoff);
                                    if (ev.model) {
                                        console.log('[Perfient Support] Answer generated by model:', ev.model);
                                    }
                                    if (!assistantMsg && fullAnswer) {
                                        assistantMsg = addMessage(fullAnswer, 'assistant', sources, true);
                                    } else if (assistantMsg) {
                                        if (sources.length && config.showSources) {
                                            renderSources(assistantMsg, sources);
                                        }
                                        renderFeedback(assistantMsg);
                                    }
                                }
                            } catch (_) {}
                        }
                        return pump();
                    });
                }
                return pump();
            })
            .catch(function(err) {
                console.warn('[Perfient CS] Streaming interrupted, falling back to standard chat:', err);
                removeStatus();
                if (!assistantMsg && !fullAnswer) {
                    fallbackStandard(payloadData);
                }
            });
        } else {
            fallbackStandard(payloadData);
        }

        function fallbackStandard(dataObj) {
            setStatus('Thinking…');
            fetch(apiUrl + '/api/customer-support/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(dataObj)
            })
            .then(function(res) { return res.json(); })
            .then(function(data) {
                removeStatus();
                addMessage(data.answer || 'Thank you for contacting us.', 'assistant', data.sources, true);
                if (data.suggest_handoff) {
                    showHandoffSuggestion();
                }
            })
            .catch(function(err) {
                removeStatus();
                addMessage('We encountered a temporary network issue. Please try again.', 'assistant', null, false);
            });
        }
    }

    function showHandoffSuggestion() {
        var banner = document.createElement('div');
        banner.className = 'perfient-cs-handoff-banner';
        banner.innerHTML = `
            <span>Would you like to connect with our human support team?</span>
            <button type="button" class="perfient-cs-handoff-btn">Connect</button>
        `;
        banner.querySelector('button').addEventListener('click', function() {
            banner.remove();
            requestHumanHandoff();
        });
        messagesEl.appendChild(banner);
        messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function requestHumanHandoff() {
        var promptMsg = addMessage('Connecting you to an available support specialist…', 'assistant');
        fetch(apiUrl + '/api/customer-support/handoff', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                site_id: siteId,
                session_id: sessionId,
                reason: 'visitor_request'
            })
        })
        .then(function(res) { return res.json(); })
        .then(function(data) {
            handoffId = data.handoff_id;
            isHandoffMode = true;
            promptMsg.textContent = 'You are now connected to the human support queue. An agent will respond directly in this chat.';
            startHandoffPolling();
        })
        .catch(function() {
            promptMsg.textContent = 'Our human support team is currently offline. Please leave your contact details below.';
            renderLeadCaptureForm();
        });
    }

    function renderLeadCaptureForm() {
        var card = document.createElement('div');
        card.className = 'perfient-cs-bubble assistant';
        card.innerHTML = `
            <div style="font-weight:600;margin-bottom:6px;">Leave us a message</div>
            <p style="margin:0 0 8px;font-size:12px;color:#71717a">We will get back to you via email shortly.</p>
            <form id="perfient-cs-lead-form" style="display:flex;flex-direction:column;gap:6px;">
                <input type="text" name="name" placeholder="Your Name" style="padding:6px 8px;border:1px solid #e4e4e7;border-radius:6px;font-size:12px;" required />
                <input type="email" name="email" placeholder="Your Email" style="padding:6px 8px;border:1px solid #e4e4e7;border-radius:6px;font-size:12px;" required />
                <button type="submit" style="background:#18181b;color:#fff;border:0;padding:6px 10px;border-radius:6px;font-size:12px;cursor:pointer;">Send Contact Request</button>
            </form>
        `;
        card.querySelector('form').addEventListener('submit', function(e) {
            e.preventDefault();
            var form = e.target;
            fetch(apiUrl + '/api/customer-support/leads', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    site_id: siteId,
                    session_id: sessionId,
                    name: form.name.value,
                    email: form.email.value,
                    source: 'handoff_offline'
                })
            }).then(function() {
                card.innerHTML = '<span style="color:#10b981;font-weight:500;">✓ Thank you! We have received your message.</span>';
            });
        });
        messagesEl.appendChild(card);
        messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    var lastMsgTime = 0;
    function startHandoffPolling() {
        if (handoffPollInterval) clearInterval(handoffPollInterval);
        handoffPollInterval = setInterval(function() {
            if (!handoffId) return;
            fetch(apiUrl + '/api/customer-support/handoff/' + encodeURIComponent(handoffId) + '/messages?since=' + lastMsgTime)
                .then(function(res) { return res.json(); })
                .then(function(data) {
                    if (data.messages && data.messages.length) {
                        data.messages.forEach(function(m) {
                            if (m.sender === 'agent' && m.created_at > lastMsgTime) {
                                addMessage(m.content, 'agent');
                                lastMsgTime = Math.max(lastMsgTime, m.created_at);
                            }
                        });
                    }
                    if (data.status === 'resolved') {
                        isHandoffMode = false;
                        clearInterval(handoffPollInterval);
                        addMessage('Human support session resolved. AI assistant is back to assist you.', 'assistant');
                    }
                })
                .catch(function() {});
        }, 3000);
    }

    document.getElementById('perfient-cs-form').addEventListener('submit', function(e) {
        e.preventDefault();
        var input = document.getElementById('perfient-cs-input');
        sendUserMessage(input.value);
    });

    window.PerfientCustomerSupport = {
        open: function() { if (!isOpen) toggleChat(); },
        close: function() { if (isOpen) toggleChat(); },
        send: sendUserMessage
    };
})();
"""


@router.get("/widget.js", response_class=Response)
def serve_widget_script(request: Request):
    """
    Serves the fully white-labelled, lightweight standalone JavaScript embeddable widget.
    Zero third-party branding or external tracking.
    """
    return Response(
        content=_WIDGET_JS_CODE,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
            "Access-Control-Allow-Origin": "*",
        }
    )


@router.get("/sri-hash")
def get_widget_sri_hash():
    """Returns the Subresource Integrity (SRI) SHA-384 and SHA-256 hashes of the widget script."""
    sha384_digest = hashlib.sha384(_WIDGET_JS_CODE.encode("utf-8")).digest()
    import base64
    sri_384 = "sha384-" + base64.b64encode(sha384_digest).decode("ascii")
    sha256_digest = hashlib.sha256(_WIDGET_JS_CODE.encode("utf-8")).digest()
    sri_256 = "sha256-" + base64.b64encode(sha256_digest).decode("ascii")
    return {"sha384": sri_384, "sha256": sri_256}


@router.get("/models")
def get_available_ai_models():
    """List available Local and Frontier Cloud AI models for Customer Support."""
    box_settings = sdk.settings.get_all()
    raw_key = str(box_settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
    has_openrouter_key = bool(raw_key and raw_key != "••••••••")

    local_models = [
        {"id": "user.my-local-agent-router", "name": "⚡ Smart Local (Agent Router)", "badge": "Local Appliance", "provider": "gaia", "recommended": True},
        {"id": "Qwen2.5-Coder-7B-Instruct-GGUF", "name": "💻 Qwen 2.5 Coder 7B", "badge": "Local Appliance", "provider": "gaia"},
        {"id": "Qwen2.5-VL-7B-Instruct-GGUF", "name": "👁️ Qwen 2.5 VL 7B", "badge": "Local Appliance", "provider": "gaia"},
        {"id": "Gemma-4-E4B-it-GGUF", "name": "💎 Gemma 4 E4B", "badge": "Local Appliance", "provider": "gaia"},
    ]
    cloud_models = [
        {"id": "google/gemini-2.0-flash-001", "name": "⚡ Gemini 2.0 Flash (Fastest, Recommended)", "badge": "OpenRouter", "provider": "openrouter", "fast": True},
        {"id": "openai/gpt-4o-mini", "name": "🚀 GPT-4o Mini (Fast & Smart)", "badge": "OpenRouter", "provider": "openrouter", "fast": True},
        {"id": "anthropic/claude-3.5-sonnet", "name": "🧠 Claude 3.5 Sonnet", "badge": "OpenRouter", "provider": "openrouter"},
        {"id": "openai/gpt-4o", "name": "✨ GPT-4o", "badge": "OpenRouter", "provider": "openrouter"},
        {"id": "deepseek/deepseek-chat", "name": "⚡ DeepSeek V3", "badge": "OpenRouter", "provider": "openrouter"},
        {"id": "meta-llama/llama-3.3-70b-instruct", "name": "🦙 Llama 3.3 70B", "badge": "OpenRouter", "provider": "openrouter"},
        {"id": "qwen/qwen-2.5-coder-32b-instruct", "name": "💻 Qwen 2.5 Coder 32B", "badge": "OpenRouter", "provider": "openrouter"},
    ]
    return JSONResponse({
        "local_models": local_models,
        "cloud_models": cloud_models,
        "openrouter_configured": has_openrouter_key,
        "recommended_fast_model": "google/gemini-2.0-flash-001" if has_openrouter_key else "user.my-local-agent-router"
    }, headers=_CORS_HEADERS)
