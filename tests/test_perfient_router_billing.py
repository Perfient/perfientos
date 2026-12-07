"""
Tests for Perfient Router, EU Provider Adapters, Polar.sh Prepaid Credit Ledger,
Security Hardening Rules, and BYOK Provider Keys.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
import json
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi.testclient import TestClient  # noqa: E402


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data: dict | None = None, lines: list[str] | None = None):
        self.status_code = status_code
        self._json = json_data or {}
        self._lines = lines or []
        self.text = json.dumps(self._json)
        self.ok = 200 <= status_code < 300
        self.encoding = "utf-8"

    def raise_for_status(self) -> None:
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}: {self.text}")

    def json(self) -> dict:
        return self._json

    def iter_lines(self, decode_unicode: bool = False):
        for ln in self._lines:
            yield ln if decode_unicode else ln.encode("utf-8")

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _sign_polar(body_bytes: bytes, secret: str, *, msg_id: str = "msg_test_1", ts: int | None = None) -> dict[str, str]:
    stamp = str(int(time.time()) if ts is None else ts)
    signed = f"{msg_id}.{stamp}.".encode("utf-8") + body_bytes
    if secret.startswith("whsec_"):
        key_bytes = base64.b64decode(secret[6:])
    elif secret.startswith("polar_whs_"):
        key_bytes = base64.b64decode(secret[len("polar_whs_"):])
    else:
        key_bytes = secret.encode("utf-8")
    sig = base64.b64encode(hmac.new(key_bytes, signed, hashlib.sha256).digest()).decode("ascii")
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": stamp,
        "webhook-signature": f"v1,{sig}",
    }


class TestPerfientRouterAndBilling(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = str(Path(self._tmpdir.name) / "billing_test.sqlite3")
        self._orig_env = dict(os.environ)

        os.environ["BILLING_DB_PATH"] = self._db_path
        os.environ["MISTRAL_EU_API_KEY"] = "mistral-eu-secret-key"
        os.environ["SCALEWAY_EU_API_KEY"] = "scaleway-eu-secret-key"
        os.environ["AZURE_OPENAI_EU_API_KEY"] = "azure-eu-secret-key"
        os.environ["AZURE_OPENAI_EU_ENDPOINT"] = "https://eu-azure.openai.azure.com"
        os.environ["VERTEX_EU_API_KEY"] = "vertex-eu-secret-key"
        os.environ["VERTEX_EU_PROJECT"] = "perfient-eu-proj"
        os.environ["VERTEX_EU_LOCATION"] = "europe-west4"
        os.environ["PERFIENT_ROUTER_VLLM_URL"] = "http://vllm-eu.internal:8000/v1/chat/completions"
        os.environ["PERFIENT_ROUTER_VLLM_API_KEY"] = "vllm-internal-secret"
        os.environ["POLAR_ACCESS_TOKEN"] = "polar_oat_secret_xyz"
        os.environ["POLAR_WEBHOOK_SECRET"] = "polar_whs_" + base64.b64encode(b"polar-webhook-secret-32bytes!!").decode("ascii")
        os.environ["POLAR_SERVER"] = "sandbox"
        os.environ["POLAR_CHECKOUT_URL"] = "https://buy.polar.sh/polar_cl_pack"
        os.environ["POLAR_CREDIT_PACKS_JSON"] = json.dumps([
            {"id": "starter", "product_id": "prod_11", "price_id": "price_101", "name": "Starter 500", "credits": 500, "price_label": "€5"},
            {"id": "pro", "product_id": "prod_22", "price_id": "price_202", "name": "Pro 2500", "credits": 2500, "price_label": "€20"},
        ])

        from ai.model_registry import model_registry
        from ai.providers.perfient_router import perfient_router
        from core.database import init_billing_db

        model_registry._initialized_paths.clear()
        perfient_router.rate_limiter.reset()
        init_billing_db(self._db_path)

        import server
        self.client = TestClient(server.app)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        self._tmpdir.cleanup()

    def test_migration_idempotent_and_ledger_append_only(self):
        from core.database import connect_billing_db, init_billing_db
        from ai.credit_ledger import credit_ledger

        # Re-running migrations is safe
        init_billing_db(self._db_path)

        credit_ledger.record_purchase("alice", "ord-immutable-1", 100)
        with connect_billing_db(self._db_path) as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(credit_ledger)").fetchall()}
            self.assertEqual(
                cols,
                {"id", "user_id", "order_id", "request_id", "delta_credits", "reason", "created_at"},
            )
            self.assertNotIn("expires_at", cols)

            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE credit_ledger SET delta_credits = 9999 WHERE order_id = 'ord-immutable-1'")
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("DELETE FROM credit_ledger WHERE order_id = 'ord-immutable-1'")

    def test_zero_client_trust_ignores_client_pricing_and_user_id(self):
        from ai.credit_ledger import credit_ledger

        credit_ledger.record_purchase("admin", "ord-zct-1", 50)

        captured_payload = {}

        def fake_post(url, headers=None, json=None, stream=False, timeout=120.0):
            captured_payload["url"] = url
            captured_payload["headers"] = headers
            captured_payload["json"] = json
            return _FakeResponse(
                200,
                {
                    "choices": [{"message": {"content": "Bonjour from Mistral EU"}}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
                },
            )

        with patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
            res = self.client.post(
                "/api/router/v1/chat/completions",
                json={
                    "model": "perfient/mistral-large-eu",  # 2.0 in / 6.0 out per 1K
                    "messages": [{"role": "user", "content": "Hello EU"}],
                    "isFree": True,
                    "creditRate": 0,
                    "creditsUsed": 0,
                    "user_id": "victim_user",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        # 1000/1000 * 2.0 + 500/1000 * 6.0 = 5 credits (server pricing, NOT client 0)
        self.assertEqual(body["perfient"]["credits_used"], 5)
        self.assertEqual(body["perfient"]["balance_remaining"], 45)
        self.assertEqual(credit_ledger.get_balance("admin"), 45)
        self.assertEqual(credit_ledger.get_balance("victim_user"), 0)
        self.assertEqual(captured_payload["headers"].get("X-Zero-Data-Retention"), "true")

    def test_free_model_passthrough_rate_limited_and_gdpr_zero_payload_logging(self):
        from ai.credit_ledger import credit_ledger

        secret_prompt = "TOP_SECRET_USER_PROMPT_DO_NOT_LOG_98765"
        secret_reply = "TOP_SECRET_COMPLETION_DO_NOT_LOG_54321"

        def fake_post(url, headers=None, json=None, stream=False, timeout=120.0):
            return _FakeResponse(
                200,
                lines=[
                    'data: {"choices":[{"delta":{"content":"' + secret_reply + '"}}]}',
                    'data: {"choices":[],"usage":{"prompt_tokens":120,"completion_tokens":45}}',
                    'data: [DONE]',
                ],
            )

        log_records: list[str] = []

        class _MemHandler(logging.Handler):
            def emit(self, record):
                log_records.append(self.format(record))

        router_logger = logging.getLogger("perfient.router")
        handler = _MemHandler()
        router_logger.addHandler(handler)
        router_logger.setLevel(logging.INFO)
        try:
            with patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
                res = self.client.post(
                    "/api/router/v1/chat/completions",
                    json={
                        "model": "perfient/mistral-small-eu-free",
                        "messages": [{"role": "user", "content": secret_prompt}],
                        "stream": True,
                    },
                )
            self.assertEqual(res.status_code, 200)
            self.assertIn(secret_reply, res.text)
            self.assertIn('"credits_used": 0', res.text)
            self.assertEqual(credit_ledger.get_balance("admin"), 0)

            # Verify GDPR: zero prompt/completion text in logs or DB
            joined_logs = "\n".join(log_records)
            self.assertIn("perfient_router_request", joined_logs)
            self.assertNotIn(secret_prompt, joined_logs)
            self.assertNotIn(secret_reply, joined_logs)

            from core.database import connect_billing_db
            with connect_billing_db(self._db_path) as conn:
                rows = conn.execute("SELECT * FROM router_usage_metadata").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["prompt_tokens"], 120)
                self.assertEqual(rows[0]["completion_tokens"], 45)
                self.assertEqual(rows[0]["credit_delta"], 0)
                dump = json.dumps([dict(r) for r in rows])
                self.assertNotIn(secret_prompt, dump)
                self.assertNotIn(secret_reply, dump)

            # Verify per-user RPM rate limiting on free model
            os.environ["PERFIENT_ROUTER_FREE_RPM"] = "2"
            from ai.providers.perfient_router import perfient_router
            perfient_router.rate_limiter.reset()
            with patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
                r1 = self.client.post("/api/router/v1/chat/completions", json={"model": "perfient/mistral-small-eu-free", "messages": [{"role": "user", "content": "hi"}]})
                r2 = self.client.post("/api/router/v1/chat/completions", json={"model": "perfient/mistral-small-eu-free", "messages": [{"role": "user", "content": "hi"}]})
                r3 = self.client.post("/api/router/v1/chat/completions", json={"model": "perfient/mistral-small-eu-free", "messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertIn("Retry-After", r3.headers)
        finally:
            router_logger.removeHandler(handler)

    def test_eu_provider_adapters_dispatch(self):
        from ai.credit_ledger import credit_ledger

        credit_ledger.record_purchase("admin", "ord-adapters", 500)
        called_urls: list[str] = []

        def fake_post(url, headers=None, json=None, stream=False, timeout=120.0):
            called_urls.append(url)
            return _FakeResponse(
                200,
                {
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )

        with patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
            for slug in (
                "perfient/mistral-large-eu",
                "perfient/llama-3.3-70b-eu",
                "perfient/gpt-4o-eu",
                "perfient/gemini-2.5-flash-eu",
                "perfient/vllm-selfhosted",
            ):
                r = self.client.post(
                    "/api/router/v1/chat/completions",
                    json={"model": slug, "messages": [{"role": "user", "content": "ping"}]},
                )
                self.assertEqual(r.status_code, 200, f"{slug} failed: {r.text}")

        self.assertTrue(any("api.mistral.ai" in u for u in called_urls))
        self.assertTrue(any("api.scaleway.ai" in u for u in called_urls))
        self.assertTrue(any("eu-azure.openai.azure.com/openai/deployments/gpt-4o" in u for u in called_urls))
        self.assertTrue(any("europe-west4-aiplatform.googleapis.com" in u for u in called_urls))
        self.assertTrue(any("vllm-eu.internal:8000" in u for u in called_urls))

    def test_atomic_concurrency_guard_prevents_negative_balance(self):
        from ai.credit_ledger import credit_ledger

        credit_ledger.record_purchase("admin", "ord-race-1", 1)
        barrier = threading.Barrier(4)
        statuses: list[int] = []
        lock = threading.Lock()

        def fake_post(url, headers=None, json=None, stream=False, timeout=120.0):
            import time
            time.sleep(0.05)
            return _FakeResponse(
                200,
                {
                    "choices": [{"message": {"content": "done"}}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 500},
                },
            )

        def worker():
            barrier.wait()
            r = self.client.post(
                "/api/router/v1/chat/completions",
                json={"model": "perfient/mistral-large-eu", "messages": [{"role": "user", "content": "race"}]},
            )
            with lock:
                statuses.append(r.status_code)

        with patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(statuses.count(200), 1, f"Expected 1 success, got {statuses}")
        self.assertEqual(statuses.count(402), 3, f"Expected 3 credit rejections, got {statuses}")
        self.assertEqual(credit_ledger.get_balance("admin"), 0)

    def test_polar_webhook_standard_webhooks_idempotency_refund_and_checkout(self):
        from ai.credit_ledger import credit_ledger

        order_paid_payload = {
            "type": "order.paid",
            "data": {
                "id": "polar-ord-777",
                "product_id": "prod_11",
                "customer": {"external_id": "alice"},
                "metadata": {"user_id": "alice"},
            },
        }
        raw_paid = json.dumps(order_paid_payload).encode("utf-8")

        # 1. Missing, invalid, or stale timestamp (>5 min) signatures -> 401
        r_missing = self.client.post("/api/billing/webhooks/polar", content=raw_paid)
        self.assertEqual(r_missing.status_code, 401)
        r_bad = self.client.post(
            "/api/billing/webhooks/polar",
            content=raw_paid,
            headers={"webhook-id": "m1", "webhook-timestamp": str(int(time.time())), "webhook-signature": "v1,bad"},
        )
        self.assertEqual(r_bad.status_code, 401)
        stale_headers = _sign_polar(raw_paid, os.environ["POLAR_WEBHOOK_SECRET"], ts=int(time.time()) - 600)
        r_stale = self.client.post("/api/billing/webhooks/polar", content=raw_paid, headers=stale_headers)
        self.assertEqual(r_stale.status_code, 401)

        # 2. Valid Standard Webhooks order.paid -> credits 500
        headers_paid = _sign_polar(raw_paid, os.environ["POLAR_WEBHOOK_SECRET"])
        r_ok = self.client.post("/api/billing/webhooks/polar", content=raw_paid, headers=headers_paid)
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["status"], "credited")
        self.assertEqual(credit_ledger.get_balance("alice"), 500)

        # 3. Replay order.paid -> idempotent (no double credit)
        r_replay = self.client.post("/api/billing/webhooks/polar", content=raw_paid, headers=headers_paid)
        self.assertEqual(r_replay.status_code, 200)
        self.assertEqual(r_replay.json()["status"], "already_processed")
        self.assertEqual(credit_ledger.get_balance("alice"), 500)

        # 4. Simulate alice spending 350 credits (150 left), then order.refunded -> claws back 150 (floor 0)
        credit_ledger.acquire_credit_hold("alice", "req-spend-350", 1)
        debited, bal_after = credit_ledger.settle_credit_hold("alice", "req-spend-350", 350)
        self.assertEqual(debited, 350)
        self.assertEqual(bal_after, 150)

        refund_payload = {"type": "order.refunded", "data": {"id": "polar-ord-777"}}
        raw_refund = json.dumps(refund_payload).encode("utf-8")
        headers_refund = _sign_polar(raw_refund, os.environ["POLAR_WEBHOOK_SECRET"], msg_id="msg_ref_1")
        r_ref = self.client.post("/api/billing/webhooks/polar", content=raw_refund, headers=headers_refund)
        self.assertEqual(r_ref.status_code, 200)
        self.assertEqual(r_ref.json()["status"], "refunded")
        self.assertEqual(r_ref.json()["clawback"], 150)
        self.assertEqual(credit_ledger.get_balance("alice"), 0)

        # 5. Replay order.refunded -> idempotent
        r_ref_replay = self.client.post("/api/billing/webhooks/polar", content=raw_refund, headers=headers_refund)
        self.assertEqual(r_ref_replay.status_code, 200)
        self.assertEqual(r_ref_replay.json()["status"], "already_processed")
        self.assertEqual(credit_ledger.get_balance("alice"), 0)

        # 6. Dynamic Polar Checkout Session creation via POST /api/billing/checkout
        captured = {}

        def fake_polar_checkout(url, headers=None, json=None, timeout=15.0):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return _FakeResponse(200, {"id": "chk_123", "url": "https://sandbox.polar.sh/checkout/chk_123"})

        with patch("routers.billing.requests.post", side_effect=fake_polar_checkout):
            chk_res = self.client.post("/api/billing/checkout", json={"pack_id": "starter"})
        self.assertEqual(chk_res.status_code, 200)
        self.assertEqual(chk_res.json()["mode"], "polar_session")
        self.assertEqual(chk_res.json()["checkout_url"], "https://sandbox.polar.sh/checkout/chk_123")
        self.assertIn("sandbox-api.polar.sh/v1/checkouts/", captured["url"])
        self.assertEqual(captured["json"]["products"], ["prod_11"])
        self.assertEqual(captured["json"]["external_customer_id"], "admin")

    def test_byok_providers_encryption_routing_and_secret_hygiene(self):
        from core.database import connect_billing_db

        # 1. Save user's own OpenAI & Anthropic keys
        openai_secret = "sk-user-openai-99998888"
        anthropic_secret = "sk-ant-user-claude-77776666"
        r1 = self.client.put(
            "/api/router/byok/providers/openai",
            json={"api_key": openai_secret, "default_model": "gpt-4o"},
        )
        self.assertEqual(r1.status_code, 200)
        self.assertNotIn(openai_secret, r1.text)
        self.assertEqual(r1.json()["provider"]["key_hint"], "sk-...8888")

        r2 = self.client.put(
            "/api/router/byok/providers/anthropic",
            json={"api_key": anthropic_secret, "default_model": "claude-3-7-sonnet-latest"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertNotIn(anthropic_secret, r2.text)

        # Verify encrypted at rest
        with connect_billing_db(self._db_path) as conn:
            row = conn.execute(
                "SELECT encrypted_api_key FROM user_provider_keys WHERE user_id='admin' AND provider='openai'"
            ).fetchone()
            self.assertNotIn(openai_secret, row["encrypted_api_key"])

        # 2. Verify BYOK routing uses user's own key & charges 0 credits
        seen_headers = {}

        def fake_byok_post(url, headers=None, json=None, stream=False, timeout=120.0):
            seen_headers["url"] = url
            seen_headers["headers"] = headers
            if "anthropic.com" in url:
                return _FakeResponse(
                    200,
                    lines=[
                        'data: {"type":"message_start","message":{"usage":{"input_tokens":15}}}',
                        'data: {"type":"content_block_delta","delta":{"text":"Claude BYOK ok"}}',
                        'data: {"type":"message_delta","usage":{"output_tokens":7}}',
                    ],
                )
            return _FakeResponse(
                200,
                {
                    "choices": [{"message": {"content": "OpenAI BYOK ok"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        with patch("ai.providers.perfient_router.requests.post", side_effect=fake_byok_post):
            ro = self.client.post(
                "/api/router/v1/chat/completions",
                json={"model": "byok/openai/gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
            )
            self.assertEqual(ro.status_code, 200)
            self.assertEqual(seen_headers["headers"]["Authorization"], f"Bearer {openai_secret}")
            self.assertEqual(ro.json()["perfient"]["credits_used"], 0)
            self.assertEqual(ro.json()["perfient"]["billing_mode"], "byok")

            ra = self.client.post(
                "/api/router/v1/chat/completions",
                json={"model": "byok/anthropic/claude-3-7-sonnet-latest", "messages": [{"role": "user", "content": "hi"}], "stream": True},
            )
            self.assertEqual(ra.status_code, 200)
            self.assertEqual(seen_headers["headers"]["x-api-key"], anthropic_secret)
            self.assertIn("Claude BYOK ok", ra.text)

        # 3. Unconfigured BYOK provider (gemini) must fail (never fall back to platform keys)
        rg = self.client.post(
            "/api/router/v1/chat/completions",
            json={"model": "byok/gemini/gemini-2.5-flash", "messages": [{"role": "user", "content": "hi"}]},
        )
        self.assertEqual(rg.status_code, 400)

        # 4. Secret hygiene: /api/settings and /api/settings/environment?reveal=true never leak server secrets
        settings_res = self.client.get("/api/settings")
        self.assertEqual(settings_res.status_code, 200)
        for secret in (
            "mistral-eu-secret-key",
            "scaleway-eu-secret-key",
            "azure-eu-secret-key",
            "vertex-eu-secret-key",
            "vllm-internal-secret",
            "polar_oat_secret_xyz",
            os.environ["POLAR_WEBHOOK_SECRET"],
            openai_secret,
            anthropic_secret,
        ):
            self.assertNotIn(secret, settings_res.text)

        env_file = Path(self._tmpdir.name) / ".env"
        env_file.write_text(
            "POLAR_WEBHOOK_SECRET=polar_whs_secret_leak_test\nPOLAR_ACCESS_TOKEN=polar_oat_secret_leak_test\n"
            "MISTRAL_EU_API_KEY=mistral-eu-secret-key\n"
            "PERFIENT_ROUTER_DEFAULT_MODEL=perfient/mistral-small-eu-free\n",
            encoding="utf-8",
        )
        os.environ["PERFIENT_ENV_FILE"] = str(env_file)
        env_res = self.client.get("/api/settings/environment?reveal=true")
        self.assertEqual(env_res.status_code, 200)
        self.assertNotIn(os.environ["POLAR_WEBHOOK_SECRET"], env_res.text)
        self.assertNotIn("mistral-eu-secret-key", env_res.text)
        self.assertIn("perfient/mistral-small-eu-free", env_res.text)

        # 5. Credits endpoint embeds Polar reference_id=admin
        cred_res = self.client.get("/api/billing/credits")
        self.assertEqual(cred_res.status_code, 200)
        self.assertEqual(cred_res.json()["provider"], "polar")
        packs = cred_res.json()["packs"]
        self.assertTrue(any("reference_id=admin" in p["checkout_url"] for p in packs))

    def test_central_router_proxy_mode_keeps_byok_local(self):
        os.environ["PERFIENT_CLOUD_ROUTER_URL"] = "https://router.perfient.example"
        os.environ["PERFIENT_CLOUD_ROUTER_API_KEY"] = "central-box-token"

        # Save a personal BYOK OpenAI key locally on the box
        user_openai_key = "sk-local-box-byok-12345"
        self.client.put(
            "/api/router/byok/providers/openai",
            json={"api_key": user_openai_key, "default_model": "gpt-4o"},
        )

        called: list[dict] = []

        def fake_get(url, headers=None, timeout=10.0):
            called.append({"method": "GET", "url": url, "headers": headers})
            if url.endswith("/api/billing/credits"):
                return _FakeResponse(200, {"user_id": "admin", "balance": 777, "packs": [], "ledger": []})
            if url.endswith("/api/router/models"):
                return _FakeResponse(200, {
                    "perfient_router_configured": True,
                    "models": [{"id": "perfient/mistral-small-eu-free", "displayName": "Mistral Small (EU Free)", "provider": "mistral-eu", "regionTag": "EU-Hosted", "isFree": True, "inputCreditRate": 0, "outputCreditRate": 0, "available": True}],
                })
            return _FakeResponse(404, {})

        def fake_post(url, headers=None, json=None, stream=False, timeout=120.0):
            called.append({"method": "POST", "url": url, "headers": headers})
            if "api.openai.com" in url:
                return _FakeResponse(200, {"choices": [{"message": {"content": "Direct BYOK"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
            return _FakeResponse(200, {
                "id": "remote-req-1",
                "choices": [{"message": {"content": "Central EU Router"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "perfient": {"provider": "mistral-eu", "region_tag": "EU-Hosted", "billing_mode": "router", "credits_used": 0, "balance_remaining": 777},
            })

        with patch("routers.billing.requests.get", side_effect=fake_get), \
             patch("ai.providers.perfient_router.requests.post", side_effect=fake_post):
            cred = self.client.get("/api/billing/credits")
            self.assertEqual(cred.status_code, 200)
            self.assertEqual(cred.json()["balance"], 777)

            mods = self.client.get("/api/router/models")
            self.assertEqual(mods.status_code, 200)
            self.assertTrue(any(m["id"] == "byok/openai/gpt-4o" for m in mods.json()["byok_models"]))

            r_cloud = self.client.post(
                "/api/router/v1/chat/completions",
                json={"model": "perfient/mistral-small-eu-free", "messages": [{"role": "user", "content": "hi"}]},
            )
            self.assertEqual(r_cloud.status_code, 200)
            self.assertEqual(r_cloud.json()["choices"][0]["message"]["content"], "Central EU Router")

            r_byok = self.client.post(
                "/api/router/v1/chat/completions",
                json={"model": "byok/openai/gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
            )
            self.assertEqual(r_byok.status_code, 200)
            self.assertEqual(r_byok.json()["choices"][0]["message"]["content"], "Direct BYOK")

        # Verify central server got bearer token + X-Perfient-User, and BYOK never hit central server
        central_posts = [c for c in called if c["method"] == "POST" and "router.perfient.example" in c["url"]]
        byok_posts = [c for c in called if c["method"] == "POST" and "api.openai.com" in c["url"]]
        self.assertEqual(len(central_posts), 1)
        self.assertEqual(central_posts[0]["headers"]["Authorization"], "Bearer central-box-token")
        self.assertEqual(central_posts[0]["headers"]["X-Perfient-User"], "admin")
        self.assertEqual(len(byok_posts), 1)
        self.assertEqual(byok_posts[0]["headers"]["Authorization"], f"Bearer {user_openai_key}")

    def test_opt_in_cloud_connection_auto_registration_flow(self):
        from ai.model_registry import model_registry
        from core.database import connect_billing_db

        # Ensure env vars are unset — disconnected by default
        os.environ.pop("PERFIENT_CLOUD_ROUTER_URL", None)
        os.environ.pop("PERFIENT_CLOUD_ROUTER_API_KEY", None)

        status_before = self.client.get("/api/cloud/status")
        self.assertEqual(status_before.status_code, 200)
        self.assertFalse(status_before.json()["connected"])
        self.assertEqual(status_before.json()["mode"], "disconnected")

        # Credits endpoint must make zero outbound HTTP calls when disconnected
        with patch("routers.billing.requests.get", side_effect=AssertionError("Must not call remote when disconnected")):
            cred_disconn = self.client.get("/api/billing/credits")
        self.assertEqual(cred_disconn.status_code, 200)
        self.assertFalse(cred_disconn.json()["cloud_connected"])

        registered_token = "prf_box_generated_secret_token_987654"
        reg_calls: list[dict] = []

        def fake_register(url, json=None, timeout=15.0):
            reg_calls.append({"url": url, "json": json})
            return _FakeResponse(
                200,
                {
                    "ok": True,
                    "account_id": "box_abc123def456",
                    "api_key": registered_token,
                    "created_at": "2026-11-27T20:00:00+00:00",
                },
            )

        with patch("ai.cloud_connection.requests.post", side_effect=fake_register):
            conn_res = self.client.post("/api/cloud/connect", json={})
        self.assertEqual(conn_res.status_code, 200)
        self.assertTrue(conn_res.json()["connected"])
        self.assertEqual(conn_res.json()["mode"], "registered")
        self.assertEqual(conn_res.json()["account_id"], "box_abc123def456")
        self.assertEqual(conn_res.json()["cloud_url"], "https://router.perfient.com")
        self.assertNotIn(registered_token, conn_res.text)
        self.assertEqual(len(reg_calls), 1)
        self.assertEqual(reg_calls[0]["url"], "https://router.perfient.com/api/cloud/register")

        # Raw plaintext token must NOT exist in SQLite cloud_connection
        with connect_billing_db() as conn:
            row = conn.execute("SELECT encrypted_api_key FROM cloud_connection WHERE id = 1").fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn(registered_token, str(row["encrypted_api_key"]))

        self.assertTrue(model_registry.has_any_configured_provider())

        # GET /api/cloud/status never returns plaintext key
        status_after = self.client.get("/api/cloud/status")
        self.assertEqual(status_after.status_code, 200)
        self.assertTrue(status_after.json()["connected"])
        self.assertNotIn(registered_token, status_after.text)

        # Credits and checkout forward Bearer <registered_token> automatically
        forwarded: list[dict] = []

        def fake_remote_get(url, headers=None, timeout=10.0):
            forwarded.append({"method": "GET", "url": url, "headers": headers})
            return _FakeResponse(200, {"user_id": "box_abc123def456", "provider": "polar", "supports_dynamic_checkout": True, "balance": 250, "packs": [], "ledger": []})

        def fake_remote_post(url, headers=None, json=None, timeout=15.0):
            forwarded.append({"method": "POST", "url": url, "headers": headers})
            return _FakeResponse(200, {"ok": True, "mode": "polar_session", "checkout_url": "https://polar.sh/c/123"})

        with patch("routers.billing.requests.get", side_effect=fake_remote_get), \
             patch("routers.billing.requests.post", side_effect=fake_remote_post):
            c_res = self.client.get("/api/billing/credits")
            self.assertEqual(c_res.status_code, 200)
            self.assertEqual(c_res.json()["balance"], 250)
            self.assertTrue(c_res.json()["cloud_connected"])

            chk_res = self.client.post("/api/billing/checkout", json={"pack_id": "starter-500"})
            self.assertEqual(chk_res.status_code, 200)
            self.assertEqual(chk_res.json()["checkout_url"], "https://polar.sh/c/123")

        self.assertEqual(len(forwarded), 2)
        self.assertEqual(forwarded[0]["headers"]["Authorization"], f"Bearer {registered_token}")
        self.assertEqual(forwarded[1]["headers"]["Authorization"], f"Bearer {registered_token}")

        # Disconnect clears saved local credentials
        del_res = self.client.delete("/api/cloud/connect")
        self.assertEqual(del_res.status_code, 200)
        self.assertFalse(del_res.json()["connected"])
        self.assertEqual(self.client.get("/api/cloud/status").json()["connected"], False)


if __name__ == "__main__":
    unittest.main()
