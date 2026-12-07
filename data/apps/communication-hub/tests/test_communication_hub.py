"""
Unit tests for Communication Hub package, SMTP sender, and IMAP receiver.
"""
import pytest
from pathlib import Path
from core.apps.scanner import AppSecurityScanner, SecurityStatus
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core.apps.manager import app_manager


def test_communication_hub_security_scan():
    """Verify that the Communication Hub app passes the PerfientOS AppSecurityScanner with 100/100 score."""
    app_dir = Path(__file__).resolve().parent.parent
    report = AppSecurityScanner.scan_package(app_dir)
    assert report.status == SecurityStatus.VERIFIED, f"Security scan failed: {report.hazards}"
    assert report.score == 100, f"Expected 100 score, got {report.score}"
    assert len(report.hazards) == 0, f"Found hazards: {report.hazards}"


def test_inbox_and_outbox_endpoints():
    """Verify inbox and outbox endpoints on mounted FastAPI app."""
    app = FastAPI()
    app_manager.mount_installed_apps(app)
    client = TestClient(app)

    # 1. Verify frontend page mounted and loads
    res_page = client.get("/apps/communication-hub/")
    assert res_page.status_code == 200
    assert "Inbox" in res_page.text
    assert "Sync Inbox (IMAP)" in res_page.text

    # 2. Verify inbox endpoint
    res_inbox = client.get("/api/communication-hub/inbox")
    assert res_inbox.status_code == 200
    data = res_inbox.json()
    assert "emails" in data
    assert "unread_count" in data
    assert "total_count" in data

    # 3. Verify settings endpoint contains IMAP fields
    res_settings = client.get("/api/communication-hub/settings")
    assert res_settings.status_code == 200
    cfg = res_settings.json()
    assert "imap_port" in cfg
    assert "imap_folder" in cfg


def test_connectors_and_direct_tools():
    """Verify connectors are discovered and direct tool entrypoints execute cleanly."""
    pkg = app_manager.get_app("communication-hub")
    assert pkg is not None
    conn_ids = [c.get("id") for c in pkg.connectors]
    assert "imap-engine" in conn_ids
    assert "postfix-smtp" in conn_ids

    mod = app_manager.get_app_module("communication-hub")
    assert mod is not None
    assert hasattr(mod, "sync_inbox_direct")
    assert hasattr(mod, "list_inbox_emails_direct")
    assert hasattr(mod, "get_inbox_email_direct")
    assert hasattr(mod, "send_email_direct")
    assert hasattr(mod, "list_email_messages_direct")

    inbox = mod.list_inbox_emails_direct()
    assert "emails" in inbox
