"""
Unit tests for Communication Hub package:
- Security scan (100/100)
- Multi-account email (SMTP/IMAP CRUD, defaults, password masking, send/queue/filter)
- WhatsApp integration (WAHA, Evolution, Meta Cloud API, webhooks, queue/approval, mocked send)
- Connectors discovery and direct agent tool entrypoints
"""
from __future__ import annotations
import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.apps.manager import app_manager
from core.apps.scanner import AppSecurityScanner, SecurityStatus


@pytest.fixture()
def isolated_comm_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite DB and bypassed user auth for Communication Hub API tests."""
    app = FastAPI()
    app_manager.mount_installed_apps(app)
    mod = app_manager.get_app_module("communication-hub")
    assert mod is not None

    db_file = tmp_path / "comm_hub_test.sqlite3"

    def _test_conn(name: str | None = None) -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_file), timeout=20)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(mod.sdk.database, "get_connection", _test_conn)
    monkeypatch.setattr(mod.sdk.auth, "require_user", lambda request: "admin")
    mod._init_db()

    client = TestClient(app)
    return client, mod


def test_communication_hub_security_scan():
    """Verify that Communication Hub passes PerfientOS AppSecurityScanner with 100/100 score."""
    app_dir = Path(__file__).resolve().parent.parent
    report = AppSecurityScanner.scan_package(app_dir)
    assert report.status == SecurityStatus.VERIFIED, f"Security scan failed: {report.hazards}"
    assert report.score == 100, f"Expected 100 score, got {report.score}"
    assert len(report.hazards) == 0, f"Found hazards: {report.hazards}"


def test_inbox_and_outbox_endpoints(isolated_comm_hub):
    """Verify inbox, frontend mount, and backward-compatible settings endpoints."""
    client, _ = isolated_comm_hub

    res_page = client.get("/apps/communication-hub/")
    assert res_page.status_code == 200
    assert "Inbox" in res_page.text
    assert "Sync Inbox (IMAP)" in res_page.text
    assert "WhatsApp" in res_page.text

    res_inbox = client.get("/api/communication-hub/inbox")
    assert res_inbox.status_code == 200
    data = res_inbox.json()
    assert "emails" in data
    assert "unread_count" in data
    assert "total_count" in data

    res_settings = client.get("/api/communication-hub/settings")
    assert res_settings.status_code == 200
    cfg = res_settings.json()
    assert "imap_port" in cfg
    assert "imap_folder" in cfg


def test_multiple_email_accounts_lifecycle(isolated_comm_hub):
    """Verify multi-account creation, masking, password preservation, queuing, filtering, and deletion."""
    client, _ = isolated_comm_hub

    # Initial migrated default account exists
    r0 = client.get("/api/communication-hub/accounts")
    assert r0.status_code == 200
    assert len(r0.json()["accounts"]) == 1

    # Create two additional email accounts
    work_payload = {
        "label": "Work Gmail",
        "provider": "gmail",
        "sender_email": "work@company.com",
        "hostname": "smtp.gmail.com",
        "port": 587,
        "start_tls": True,
        "use_tls": False,
        "username": "work@company.com",
        "password": "MY_EXAMPLE_WORK_PASS",
        "imap_hostname": "imap.gmail.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "require_approval_external": True,
        "allowed_internal_domain": "company.com",
        "is_default": True,
    }
    r_work = client.post("/api/communication-hub/accounts", json=work_payload)
    assert r_work.status_code == 200
    work_acct = r_work.json()["account"]
    assert work_acct["password"] == "******"
    assert work_acct["is_default"] is True
    work_id = work_acct["id"]

    personal_payload = {
        "label": "Personal Outlook",
        "provider": "outlook",
        "sender_email": "personal@outlook.com",
        "hostname": "smtp.office365.com",
        "port": 587,
        "start_tls": True,
        "username": "personal@outlook.com",
        "password": "MY_EXAMPLE_OUTLOOK_PASS",
        "require_approval_external": True,
        "allowed_internal_domain": "perfient.local",
        "is_default": False,
    }
    r_pers = client.post("/api/communication-hub/accounts", json=personal_payload)
    assert r_pers.status_code == 200
    pers_id = r_pers.json()["account"]["id"]

    # Update account sending masked password should keep stored password intact
    work_payload["label"] = "Work Gmail Primary"
    work_payload["password"] = "******"
    r_upd = client.put(f"/api/communication-hub/accounts/{work_id}", json=work_payload)
    assert r_upd.status_code == 200
    assert r_upd.json()["account"]["password"] == "******"

    # Send external emails from each account -> both queue for approval with right account_id
    s1 = client.post("/api/communication-hub/send", json={
        "account_id": work_id,
        "recipient": "client@external.org",
        "subject": "From Work",
        "body": "Hello from work account",
    })
    assert s1.status_code == 200
    assert s1.json()["status"] == "pending_approval"
    assert s1.json()["account_id"] == work_id

    s2 = client.post("/api/communication-hub/send", json={
        "account_id": pers_id,
        "recipient": "friend@external.org",
        "subject": "From Personal",
        "body": "Hello from personal account",
    })
    assert s2.status_code == 200
    assert s2.json()["status"] == "pending_approval"

    # Filter queue by account
    q_work = client.get(f"/api/communication-hub/queue?account_id={work_id}")
    assert len(q_work.json()["queue"]) == 1
    assert q_work.json()["queue"][0]["subject"] == "From Work"

    # Set personal as default and delete work -> default stays valid
    assert client.post(f"/api/communication-hub/accounts/{pers_id}/set-default").status_code == 200
    assert client.delete(f"/api/communication-hub/accounts/{work_id}").status_code == 200

    # Delete personal (non-default failover test when deleting default)
    r_del_pers = client.delete(f"/api/communication-hub/accounts/{pers_id}")
    assert r_del_pers.status_code == 200
    rem = client.get("/api/communication-hub/accounts").json()["accounts"]
    assert len(rem) == 1
    assert rem[0]["is_default"] is True


def test_whatsapp_accounts_webhooks_and_approval_queue(isolated_comm_hub):
    """Verify WhatsApp multi-account CRUD, webhooks (Meta & WAHA), approval queue, and mocked send."""
    client, _ = isolated_comm_hub

    # 1. Create WAHA local bridge account
    r_waha = client.post("/api/communication-hub/whatsapp/accounts", json={
        "label": "Support WAHA",
        "mode": "waha",
        "phone_number": "+14155550100",
        "api_base_url": "http://localhost:3000",
        "session_name": "support-sess",
        "api_key": "MY_EXAMPLE_BRIDGE_KEY",
        "require_approval": True,
        "trusted_numbers": "+14155550999",
        "is_default": True,
    })
    assert r_waha.status_code == 200
    waha_acct = r_waha.json()["account"]
    assert waha_acct["api_key"] == "******"
    waha_id = waha_acct["id"]

    # 2. Create Meta Cloud API account
    r_meta = client.post("/api/communication-hub/whatsapp/accounts", json={
        "label": "Sales Cloud WA",
        "mode": "meta_cloud",
        "phone_number": "+14155550200",
        "phone_number_id": "9988776655",
        "access_token": "MY_EXAMPLE_META_TOKEN",
        "webhook_verify_token": "verify_me_123",
        "require_approval": True,
        "is_default": False,
    })
    assert r_meta.status_code == 200
    meta_acct = r_meta.json()["account"]
    assert meta_acct["access_token"] == "******"
    meta_id = meta_acct["id"]

    # 3. Verify Meta GET webhook challenge
    bad_v = client.get("/api/communication-hub/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=abc")
    assert bad_v.status_code == 403
    good_v = client.get("/api/communication-hub/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=verify_me_123&hub.challenge=challenge_ok")
    assert good_v.status_code == 200
    assert good_v.text == "challenge_ok"

    # 4. Ingest Meta Cloud API webhook payload
    meta_event = {
        "object": "whatsapp_business_account",
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": "9988776655"},
                    "contacts": [{"wa_id": "14155550111", "profile": {"name": "Alice Customer"}}],
                    "messages": [{
                        "id": "wamid.meta.1",
                        "from": "14155550111",
                        "timestamp": "1760000000",
                        "type": "text",
                        "text": {"body": "Hi, checking order status!"},
                    }],
                }
            }]
        }],
    }
    wh1 = client.post("/api/communication-hub/whatsapp/webhook", json=meta_event)
    assert wh1.status_code == 200
    assert wh1.json()["recorded"] == 1
    # Duplicate external_id ignored
    wh_dup = client.post("/api/communication-hub/whatsapp/webhook", json=meta_event)
    assert wh_dup.json()["recorded"] == 0

    # 5. Ingest WAHA webhook payload
    waha_event = {
        "event": "message",
        "session": "support-sess",
        "payload": {
            "id": {"_serialized": "waha.msg.1"},
            "from": "491701112233@c.us",
            "fromMe": False,
            "body": "Need support on PerfientOS",
            "timestamp": 1760000100,
            "_data": {"notifyName": "Bob User"},
        },
    }
    wh2 = client.post("/api/communication-hub/whatsapp/webhook", json=waha_event)
    assert wh2.status_code == 200
    assert wh2.json()["recorded"] == 1

    # Verify unread messages list & read toggle
    msgs_res = client.get(f"/api/communication-hub/whatsapp/messages?account_id={meta_id}&unread_only=true")
    assert msgs_res.status_code == 200
    msgs = msgs_res.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["peer_name"] == "Alice Customer"
    assert client.patch(f"/api/communication-hub/whatsapp/messages/{msgs[0]['id']}/read?is_read=true").status_code == 200

    # 6. Send WhatsApp to untrusted number -> queued for human approval
    send_q = client.post("/api/communication-hub/whatsapp/send", json={
        "account_id": waha_id,
        "recipient": "+14155550777",
        "body": "Hello untrusted contact",
    })
    assert send_q.status_code == 200
    assert send_q.json()["status"] == "pending_approval"
    q_msg_id = send_q.json()["message_id"]

    # Reject queued WhatsApp message
    assert client.post(f"/api/communication-hub/whatsapp/queue/{q_msg_id}/reject").status_code == 200
    assert len(client.get("/api/communication-hub/whatsapp/queue").json()["queue"]) == 0

    # 7. Send WhatsApp to trusted number -> dispatches immediately (mocked transport)
    with patch("perfient_app_communication_hub.WhatsAppClient.send_text", new=AsyncMock(return_value=(True, "ext-wa-99", "Sent"))):
        send_ok = client.post("/api/communication-hub/whatsapp/send", json={
            "account_id": waha_id,
            "recipient": "+14155550999",
            "body": "Approved trusted contact update",
        })
        assert send_ok.status_code == 200
        assert send_ok.json()["status"] == "sent"
        assert send_ok.json()["external_id"] == "ext-wa-99"


def test_connectors_and_direct_tools(isolated_comm_hub):
    """Verify bundled connectors (email + WhatsApp) and all direct agent tool entrypoints."""
    _, mod = isolated_comm_hub
    pkg = app_manager.get_app("communication-hub")
    assert pkg is not None
    conn_ids = [c.get("id") for c in pkg.connectors]
    assert "imap-engine" in conn_ids
    assert "postfix-smtp" in conn_ids
    assert "whatsapp-gateway" in conn_ids

    for fn in (
        "list_email_accounts_direct",
        "sync_inbox_direct",
        "list_inbox_emails_direct",
        "get_inbox_email_direct",
        "send_email_direct",
        "list_email_messages_direct",
        "list_whatsapp_accounts_direct",
        "send_whatsapp_direct",
        "read_whatsapp_messages_direct",
        "sync_whatsapp_direct",
    ):
        assert hasattr(mod, fn), f"Missing direct tool function: {fn}"

    assert "accounts" in mod.list_email_accounts_direct()
    assert "messages" in mod.list_email_messages_direct()
    assert "emails" in mod.list_inbox_emails_direct()
    assert "accounts" in mod.list_whatsapp_accounts_direct()
    assert "messages" in mod.read_whatsapp_messages_direct()


def test_waha_qr_polling_and_auto_provision_fallback(isolated_comm_hub, monkeypatch):
    """Verify WAHA QR image polling (?format=image) and auto-start bridge fallback on ConnectError."""
    client, mod = isolated_comm_hub

    # 1. Test WAHA QR polling (STARTING -> PNG bytes)
    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self.qr_calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            r = MagicMock(status_code=200, text="{}", headers={})
            r.json.return_value = {"status": "STARTING"}
            return r

        async def get(self, url, **kwargs):
            if url.endswith("/auth/qr"):
                assert kwargs.get("params") == {"format": "image"}
                self.qr_calls += 1
                if self.qr_calls == 1:
                    r = MagicMock(status_code=422, text="STARTING", headers={})
                    return r
                return MagicMock(
                    status_code=200,
                    content=b"\x89PNG\r\n\x1a\nfakeqr",
                    headers={"content-type": "image/png"},
                )
            sess_r = MagicMock(status_code=200, text="{}")
            sess_r.json.return_value = {"status": "STARTING" if self.qr_calls <= 1 else "SCAN_QR_CODE"}
            return sess_r

    monkeypatch.setattr(mod.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(mod.asyncio, "sleep", AsyncMock())
    wa_client = mod.WhatsAppClient({"mode": "waha", "api_base_url": "http://perfient_whatsapp_bridge:3000", "session_name": "default"})
    ok, qr_payload, _ = asyncio.run(wa_client.get_qr_code())
    assert ok is True
    assert qr_payload["qr_image"].startswith("data:image/png;base64,")

    # 2. Test auto-provision fallback when host.docker.internal:3000 fails with ConnectError
    r_acct = client.post("/api/communication-hub/whatsapp/accounts", json={
        "label": "Local WAHA",
        "mode": "waha",
        "api_base_url": "http://host.docker.internal:3000",
        "session_name": "default",
    })
    assert r_acct.status_code == 200
    acct_id = r_acct.json()["account"]["id"]

    class _FallbackClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            if "host.docker.internal" in url:
                raise httpx.ConnectError("[Errno -2] Name or service not known")
            return MagicMock(status_code=200, text="{}", headers={})

        async def get(self, url, **kwargs):
            if "host.docker.internal" in url:
                raise httpx.ConnectError("[Errno -2] Name or service not known")
            if url.endswith("/auth/qr"):
                return MagicMock(
                    status_code=200,
                    content=b"\x89PNG\r\n\x1a\nrebound",
                    headers={"content-type": "image/png"},
                )
            r = MagicMock(status_code=200, text="{}")
            r.json.return_value = {"status": "SCAN_QR_CODE"}
            return r

    monkeypatch.setattr(mod.httpx, "AsyncClient", _FallbackClient)
    monkeypatch.setattr(
        mod,
        "_ensure_managed_waha_bridge",
        lambda: {
            "ok": True,
            "status": "running",
            "url": "http://perfient_whatsapp_bridge:3000",
            "api_key": "MY_EXAMPLE_MANAGED_KEY",
        },
    )

    qr_res = client.post(f"/api/communication-hub/whatsapp/accounts/{acct_id}/qr")
    assert qr_res.status_code == 200
    assert qr_res.json()["qr_image"].startswith("data:image/png;base64,")

    # Account URL was automatically rebound to perfient_whatsapp_bridge
    updated_acct = next(
        a for a in client.get("/api/communication-hub/whatsapp/accounts").json()["accounts"] if a["id"] == acct_id
    )
    assert updated_acct["api_base_url"] == "http://perfient_whatsapp_bridge:3000"
    assert updated_acct["api_key"] == "******"

    # Private Docker IP URLs also qualify for local bridge auto-heal
    assert mod._is_local_bridge_url("http://172.24.0.9:3000") is True
    assert mod._is_local_bridge_url("https://waha.example.com") is False


def test_managed_waha_bridge_provisioner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify ensure_waha_bridge env vars, stale container cleanup, IP fallback, and ANSI-stripped failure logs."""
    import hashlib
    import sys
    import types
    import core.apps.whatsapp_bridge as wb

    monkeypatch.setattr(wb, "_bridge_state_path", lambda: tmp_path / "waha_bridge.json")

    class _FakeNotFound(Exception):
        pass

    class _FakeImageNotFound(Exception):
        pass

    fake_errors = types.SimpleNamespace(NotFound=_FakeNotFound, ImageNotFound=_FakeImageNotFound)
    created_kwargs = {}
    removed_flags = {"stale_removed": False}

    class _FakeContainer:
        def __init__(self, status="running", ip="172.24.0.8", logs=b"boot failed", env=None):
            self.status = status
            self._logs = logs
            self.attrs = {
                "NetworkSettings": {"Networks": {"perfient_default": {"IPAddress": ip}}},
                "HostConfig": {"PortBindings": {}},
                "Config": {"Env": env or []},
            }

        def reload(self):
            pass

        def start(self):
            pass

        def remove(self, force=True):
            removed_flags["stale_removed"] = True

        def logs(self, tail=30):
            return self._logs

    core_ctr = _FakeContainer(status="running", ip="172.24.0.2")
    core_ctr.attrs["NetworkSettings"]["Networks"] = {"perfientos_perfient-apps": {"IPAddress": "172.24.0.2"}}

    bridge_ctr_box = {"ctr": _FakeContainer(status="running", ip="172.24.0.8")}
    bridge_ctr_box["ctr"].attrs["NetworkSettings"]["Networks"] = {"perfientos_perfient-apps": {"IPAddress": "172.24.0.8"}}

    class _FakeContainers:
        def get(self, name):
            if name in {"core_os_backend"} or name == wb.socket.gethostname():
                return core_ctr
            if name == wb.BRIDGE_CONTAINER_NAME:
                if existing_bridge_box["ctr"] is not None:
                    return existing_bridge_box["ctr"]
                raise _FakeNotFound(name)
            raise _FakeNotFound(name)

        def run(self, image, **kwargs):
            created_kwargs["image"] = image
            created_kwargs.update(kwargs)
            return bridge_ctr_box["ctr"]

    existing_bridge_box = {"ctr": None}
    fake_client = types.SimpleNamespace(
        containers=_FakeContainers(),
        images=types.SimpleNamespace(get=lambda img: True, pull=lambda img: True),
        networks=types.SimpleNamespace(list=lambda: []),
        close=lambda: None,
    )
    fake_docker = types.SimpleNamespace(from_env=lambda timeout=180: fake_client, errors=fake_errors)
    monkeypatch.setitem(sys.modules, "docker", fake_docker)
    monkeypatch.setitem(sys.modules, "docker.errors", fake_errors)

    # Case 1: DNS fails, direct container IP succeeds -> returns ok=True with IP URL + sha512 WAHA_API_KEY
    def _probe_ip_only(url, api_key, timeout=2.5):
        if "perfient_whatsapp_bridge" in url:
            return False, "ConnectError: Temporary failure in name resolution"
        return True, "HTTP 200"

    monkeypatch.setattr(wb, "_probe_url", _probe_ip_only)
    res = wb.ensure_waha_bridge(wait_seconds=5)
    assert res["ok"] is True
    assert res["url"] == "http://172.24.0.8:3000"
    assert "ports" not in created_kwargs
    expected_hash = hashlib.sha512(res["api_key"].encode("utf-8")).hexdigest()
    assert created_kwargs["environment"]["WAHA_API_KEY"] == f"sha512:{expected_hash}"
    assert "WHATSAPP_DEFAULT_ENGINE" not in created_kwargs["environment"]
    assert "WHATSAPP_RESTART_ALL_SESSIONS" not in created_kwargs["environment"]
    assert "WHATSAPP_API_KEY" not in created_kwargs["environment"]
    assert "WHATSAPP_HOOK_URL" not in created_kwargs["environment"]
    assert created_kwargs["network"] == "perfientos_perfient-apps"

    # Case 2: Existing restarting stale container is removed & recreated cleanly
    existing_bridge_box["ctr"] = _FakeContainer(
        status="restarting",
        env=["WHATSAPP_DEFAULT_ENGINE=NOWEB", "WHATSAPP_RESTART_ALL_SESSIONS=true"],
    )
    res_recreated = wb.ensure_waha_bridge(wait_seconds=5)
    assert removed_flags["stale_removed"] is True
    assert res_recreated["ok"] is True

    # Case 3: Newly created container exits immediately -> returns ok=False with ANSI-stripped logs
    existing_bridge_box["ctr"] = None
    bridge_ctr_box["ctr"] = _FakeContainer(status="exited", logs=b"\x1b[31mFATAL: engine crashed\x1b[39m")
    res_fail = wb.ensure_waha_bridge(wait_seconds=5)
    assert res_fail["ok"] is False
    assert res_fail["status"] == "exited"
    assert "FATAL: engine crashed" in res_fail["detail"]
    assert "\x1b[" not in res_fail["detail"]


def test_multi_whatsapp_dedicated_bridges(isolated_comm_hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify multiple WAHA accounts auto-provision separate containers, volumes, and persistent API keys."""
    import json
    import core.apps.whatsapp_bridge as wb

    client, mod = isolated_comm_hub

    # 1. Verify backward-compatible multi-key storage in waha_bridge.json
    state_file = tmp_path / "waha_bridge.json"
    state_file.write_text(json.dumps({"api_key": "legacy-primary-key"}), encoding="utf-8")
    monkeypatch.setattr(wb, "_bridge_state_path", lambda: state_file)
    assert wb._load_or_create_bridge_key("perfient_whatsapp_bridge") == "legacy-primary-key"
    key2 = wb._load_or_create_bridge_key("perfient-waha-second")
    assert key2 and key2 != "legacy-primary-key"
    assert wb._load_or_create_bridge_key("perfient-waha-second") == key2

    # 2. Creating 1st WAHA account keeps primary perfient_whatsapp_bridge URL
    r1 = client.post("/api/communication-hub/whatsapp/accounts", json={
        "label": "Primary WhatsApp",
        "mode": "waha",
        "api_base_url": "http://perfient_whatsapp_bridge:3000",
        "session_name": "default",
    })
    assert r1.status_code == 200
    a1 = r1.json()["account"]
    assert a1["api_base_url"] == "http://perfient_whatsapp_bridge:3000"

    # 3. Creating 2nd WAHA account (default URL / custom session) automatically assigns dedicated bridge container
    r2 = client.post("/api/communication-hub/whatsapp/accounts", json={
        "label": "Second WhatsApp",
        "mode": "waha",
        "api_base_url": "http://perfient_whatsapp_bridge:3000",
        "session_name": "second-attempt",
    })
    assert r2.status_code == 200
    a2 = r2.json()["account"]
    assert a2["api_base_url"].startswith("http://perfient-waha-")
    assert a2["api_base_url"].endswith(":3000")
    assert a2["session_name"] == "default"
    expected_cname = a2["api_base_url"].removeprefix("http://").removesuffix(":3000")

    # 4. Fetching QR when bridge returns 401 (blank key) auto-provisions & binds dedicated container key
    seen_targets = []

    class _SecondBridgeClient:
        def __init__(self, *args, **kwargs):
            self.headers = kwargs.get("headers") or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            return MagicMock(status_code=201, text="{}", headers={})

        async def get(self, url, **kwargs):
            hdrs = kwargs.get("headers") or {}
            if url.endswith("/auth/qr"):
                if hdrs.get("X-Api-Key") != key2:
                    return MagicMock(status_code=401, text="Unauthorized", headers={})
                return MagicMock(
                    status_code=200,
                    content=b"\x89PNG\r\n\x1a\nsecondqr",
                    headers={"content-type": "image/png"},
                )
            r = MagicMock(status_code=200, text="{}")
            r.json.return_value = {"status": "SCAN_QR_CODE"}
            return r

    def _fake_ensure(container_name=None, volume_name=None):
        seen_targets.append((container_name, volume_name))
        return {
            "ok": True,
            "status": "running",
            "container_name": container_name,
            "url": f"http://{container_name}:3000",
            "api_key": key2,
        }

    monkeypatch.setattr(mod.httpx, "AsyncClient", _SecondBridgeClient)
    monkeypatch.setattr(mod, "_ensure_managed_waha_bridge", _fake_ensure)

    qr2 = client.post(f"/api/communication-hub/whatsapp/accounts/{a2['id']}/qr")
    assert qr2.status_code == 200
    assert qr2.json()["qr_image"].startswith("data:image/png;base64,")
    assert seen_targets == [(expected_cname, f"{expected_cname}-sessions")]

    # Confirm key is now bound & masked
    a2_after = next(
        a for a in client.get("/api/communication-hub/whatsapp/accounts").json()["accounts"] if a["id"] == a2["id"]
    )
    assert a2_after["api_key"] == "******"



