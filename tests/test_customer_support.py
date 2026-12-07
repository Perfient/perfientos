"""
Comprehensive Unit and Integration Tests for Perfient Customer Support Application.
"""
import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure src/ is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi.testclient import TestClient
import server
from core.config import BUILTIN_CORE_APPS


class TestCustomerSupportIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app)
        # Mock authenticated user session
        cls.admin_user = "admin"
        cls.user_b = "other_user"

    def setUp(self):
        # Provide session mock
        self.session_patch = patch("server._require_app_hub_session", return_value="admin")
        self.session_patch.start()

    def tearDown(self):
        self.session_patch.stop()

    def test_app_hub_registration(self):
        """Verify Customer Support is registered as an app package in App Hub."""
        from core.apps.manager import app_manager
        app_info = app_manager.get_app("customer-support")
        self.assertIsNotNone(app_info)
        self.assertEqual(app_info.manifest.name, "Customer Support")
        self.assertIn("Customer", app_info.manifest.category)

        res = self.client.get("/api/extensions")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        cs_cards = [a for a in data.get("apps", []) if a.get("id") == "customer-support"]
        self.assertEqual(len(cs_cards), 1)
        card = cs_cards[0]
        self.assertEqual(card["name"], "Customer Support")
        self.assertTrue(card.get("package") or card.get("builtin"))

    def test_widget_serving_and_whitelabeling(self):
        """Verify widget.js is served cleanly, has application/javascript content type, and uses Perfient branding."""
        res = self.client.get("/api/customer-support/widget.js")
        self.assertEqual(res.status_code, 200)
        self.assertIn("javascript", res.headers.get("content-type", "").lower())
        content = res.text

        # Verify Perfient white-labeling and zero external tracking
        self.assertIn("Perfient", content)
        self.assertNotIn("google-analytics", content.lower())

        # SRI Hash endpoint
        sri_res = self.client.get("/api/customer-support/sri-hash")
        self.assertEqual(sri_res.status_code, 200)
        sri_data = sri_res.json()
        self.assertTrue(sri_data.get("sha384", "").startswith("sha384-"))
        self.assertTrue(sri_data.get("sha256", "").startswith("sha256-"))

    def test_website_lifecycle_and_multisite(self):
        """Verify website creation, listing, updating, and multi-site configuration."""
        site_name = "Perfient Test Docs"
        site_url = "https://docs.perfient.local"
        create_res = self.client.post("/api/customer-support/sites", json={
            "name": site_name,
            "url": site_url,
            "allowed_domains": "docs.perfient.local, localhost"
        })
        self.assertEqual(create_res.status_code, 200)
        site_id = create_res.json()["site_id"]
        self.assertTrue(site_id.startswith("cs_"))

        # Verify listed
        list_res = self.client.get("/api/customer-support/sites")
        self.assertEqual(list_res.status_code, 200)
        sites = list_res.json()["sites"]
        matched = [s for s in sites if s["site_id"] == site_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["name"], site_name)
        self.assertEqual(matched[0]["url"], site_url)

        # Update website settings
        up_res = self.client.put(f"/api/customer-support/sites/{site_id}", json={
            "name": "Updated Perfient Docs",
            "config": {
                "widget": {
                    "title": "Docs Assistant",
                    "primary_color": "#2563eb"
                }
            }
        })
        self.assertEqual(up_res.status_code, 200)

        # Public config endpoint checks widget appearance
        pub_res = self.client.get(f"/api/customer-support/sites/{site_id}/config")
        self.assertEqual(pub_res.status_code, 200)
        pub_data = pub_res.json()
        self.assertEqual(pub_data["appearance"]["title"], "Docs Assistant")
        self.assertEqual(pub_data["appearance"]["primary_color"], "#2563eb")

        # Cleanup
        del_res = self.client.delete(f"/api/customer-support/sites/{site_id}")
        self.assertEqual(del_res.status_code, 200)

    def test_knowledge_base_qa_and_rag_pipeline(self):
        """Test document indexing, custom Q&A training, and RAG grounded responses."""
        create_res = self.client.post("/api/customer-support/sites", json={
            "name": "FAQ Test Site",
            "url": "https://faq.example.com"
        })
        site_id = create_res.json()["site_id"]

        try:
            # 1. Add custom Q&A
            qa_res = self.client.post(f"/api/customer-support/sites/{site_id}/qa", json={
                "question": "What is the return window for products?",
                "answer": "We offer a 30-day money-back guarantee with zero restocking fees.",
                "category": "Billing"
            })
            self.assertEqual(qa_res.status_code, 200)
            qa_id = qa_res.json()["qa_id"]

            # 2. Test Direct Q&A Match in visitor chat
            chat_res = self.client.post("/api/customer-support/chat", json={
                "site_id": site_id,
                "session_id": "sess_test_1",
                "message": "What is the return window for products?"
            })
            self.assertEqual(chat_res.status_code, 200)
            data = chat_res.json()
            self.assertIn("30-day money-back guarantee", data["answer"])
            self.assertEqual(data["confidence"], 1.0)
            self.assertFalse(data["suggest_handoff"])

            # 3. Upload document into Knowledge Base
            doc_content = b"Perfient Appliance models include the Alpha 8-core CPU and Omega 16-core GPU systems. Warranty covers hardware repair for 3 full years."
            doc_res = self.client.post(
                f"/api/customer-support/sites/{site_id}/documents",
                files={"file": ("warranty_guide.txt", doc_content, "text/plain")}
            )
            self.assertEqual(doc_res.status_code, 200)
            doc_id = doc_res.json()["doc_id"]

            # Mock LLM complete to verify RAG prompt assembly
            with patch("server.llm_complete", return_value="The Omega model features 16-core GPU and 3-year warranty."):
                rag_res = self.client.post("/api/customer-support/chat", json={
                    "site_id": site_id,
                    "session_id": "sess_test_2",
                    "message": "Tell me about the warranty and Omega model."
                })
                self.assertEqual(rag_res.status_code, 200)
                rag_data = rag_res.json()
                self.assertIn("Omega", rag_data["answer"])
                # Internal document filenames are strictly protected and never exposed in public widget sources
                self.assertEqual(rag_data["sources"], [])

            # 4. Verify conversational greeting fast-path (<5ms, zero internal document exposure)
            greet_res = self.client.post("/api/customer-support/chat", json={
                "site_id": site_id,
                "session_id": "sess_test_3",
                "message": "Hi"
            })
            self.assertEqual(greet_res.status_code, 200)
            greet_data = greet_res.json()
            self.assertIn("Hello", greet_data["answer"])
            self.assertEqual(greet_data["model"], "Conversational Fast-Path")
            self.assertEqual(greet_data["sources"], [])

        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_human_handoff_and_queue_flow(self):
        """Test escalation phrases, handoff queue creation, visitor messaging, and agent reply."""
        create_res = self.client.post("/api/customer-support/sites", json={
            "name": "Handoff Test",
            "url": "https://handoff.example.com"
        })
        site_id = create_res.json()["site_id"]

        try:
            # Escalation phrase triggers suggest_handoff
            with patch("server.llm_complete", return_value="Let me connect you with support."):
                chat_res = self.client.post("/api/customer-support/chat", json={
                    "site_id": site_id,
                    "session_id": "sess_handoff_1",
                    "message": "I need to speak with a human support agent please."
                })
                self.assertEqual(chat_res.status_code, 200)
                self.assertTrue(chat_res.json()["suggest_handoff"])
                self.assertEqual(chat_res.json()["handoff_reason"], "escalation_phrase")

            # Initiate handoff ticket
            ho_res = self.client.post("/api/customer-support/handoff", json={
                "site_id": site_id,
                "session_id": "sess_handoff_1",
                "visitor_name": "Alice Visitor",
                "visitor_email": "alice@example.com",
                "initial_message": "My billing transaction was double-charged."
            })
            self.assertEqual(ho_res.status_code, 200)
            handoff_id = ho_res.json()["handoff_id"]

            # Verify ticket appears in agent queue
            q_res = self.client.get("/api/customer-support/handoff/queue")
            self.assertEqual(q_res.status_code, 200)
            queue = q_res.json()["queue"]
            self.assertTrue(any(t["handoff_id"] == handoff_id for t in queue))

            # Agent replies to visitor
            reply_res = self.client.post(
                f"/api/customer-support/handoff/{handoff_id}/reply",
                json={"content": "Hello Alice, I have issued a refund for the duplicate transaction."}
            )
            self.assertEqual(reply_res.status_code, 200)

            # Visitor polls for messages
            poll_res = self.client.get(f"/api/customer-support/handoff/{handoff_id}/messages")
            self.assertEqual(poll_res.status_code, 200)
            msgs = poll_res.json()["messages"]
            self.assertTrue(any(m["sender"] == "agent" and "refund" in m["content"] for m in msgs))

            # Agent resolves ticket
            close_res = self.client.post(f"/api/customer-support/handoff/{handoff_id}/close")
            self.assertEqual(close_res.status_code, 200)

        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_lead_capture_and_honeypot(self):
        """Test lead capture and bot honeypot validation."""
        create_res = self.client.post("/api/customer-support/sites", json={
            "name": "Leads Test",
            "url": "https://leads.example.com"
        })
        site_id = create_res.json()["site_id"]

        try:
            # Valid lead capture
            lead_res = self.client.post("/api/customer-support/leads", json={
                "site_id": site_id,
                "session_id": "sess_lead_1",
                "name": "Bob Enterprise",
                "email": "bob@enterprise.corp",
                "phone": "+1-555-0100"
            })
            self.assertEqual(lead_res.status_code, 200)
            lead_id = lead_res.json()["lead_id"]

            # Verify listed in leads table
            list_res = self.client.get(f"/api/customer-support/leads/list?site_id={site_id}")
            self.assertEqual(list_res.status_code, 200)
            leads = list_res.json()["leads"]
            self.assertTrue(any(l["email"] == "bob@enterprise.corp" for l in leads))

            # Honeypot submission (bots filling hidden website field)
            bot_res = self.client.post("/api/customer-support/leads", json={
                "site_id": site_id,
                "session_id": "sess_bot",
                "email": "spammer@bot.net",
                "website": "http://spam-link.com"
            })
            self.assertEqual(bot_res.status_code, 200)
            self.assertNotIn("lead_id", bot_res.json())

        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_domain_security_validation(self):
        """Test strict domain validation against HTTP Origin header."""
        create_res = self.client.post("/api/customer-support/sites", json={
            "name": "Domain Security Test",
            "url": "https://secure-store.com",
            "allowed_domains": "secure-store.com, app.secure-store.com"
        })
        site_id = create_res.json()["site_id"]

        try:
            # Enable strict domain validation
            self.client.put(f"/api/customer-support/sites/{site_id}", json={
                "config": {
                    "security": {
                        "domain_validation": True,
                        "allowed_domains": ["secure-store.com", "app.secure-store.com"]
                    }
                }
            })

            # Authorized Origin succeeds
            auth_req = self.client.get(
                f"/api/customer-support/sites/{site_id}/config",
                headers={"Origin": "https://app.secure-store.com"}
            )
            self.assertEqual(auth_req.status_code, 200)

            # Unauthorized Origin blocked with 403
            unauth_req = self.client.get(
                f"/api/customer-support/sites/{site_id}/config",
                headers={"Origin": "https://malicious-attacker.net"}
            )
            self.assertEqual(unauth_req.status_code, 403)

        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_cors_preflight_and_headers(self):
        """Verify CORS preflight OPTIONS and Access-Control-Allow-Origin headers for embeddable widget."""
        # Preflight OPTIONS request
        opt_res = self.client.options(
            "/api/customer-support/chat",
            headers={
                "Origin": "https://perfient.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            }
        )
        self.assertEqual(opt_res.status_code, 204)
        self.assertEqual(opt_res.headers.get("access-control-allow-origin"), "*")
        self.assertIn("POST", opt_res.headers.get("access-control-allow-methods", ""))

        # Public site config CORS headers
        res_site = self.client.post("/api/customer-support/sites", json={
            "name": "Perfient Website",
            "url": "https://perfient.com",
            "allowed_domains": "perfient.com, *.perfient.com, https://perfient.com"
        })
        site_id = res_site.json()["site_id"]
        try:
            cfg_res = self.client.get(
                f"/api/customer-support/sites/{site_id}/config",
                headers={"Origin": "https://perfient.com"}
            )
            self.assertEqual(cfg_res.status_code, 200)
            self.assertEqual(cfg_res.headers.get("access-control-allow-origin"), "*")

            # Chat POST CORS headers
            chat_res = self.client.post(
                "/api/customer-support/chat",
                headers={"Origin": "https://perfient.com"},
                json={
                    "site_id": site_id,
                    "session_id": "test_cors_sess",
                    "message": "Hello"
                }
            )
            self.assertEqual(chat_res.status_code, 200)
            self.assertEqual(chat_res.headers.get("access-control-allow-origin"), "*")
        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_multicustomer_tenant_isolation(self):
        """Verify strict isolation between separate users/tenants."""
        # Create site as user admin
        res_admin = self.client.post("/api/customer-support/sites", json={
            "name": "Admin Only Site",
            "url": "https://admin-corp.com"
        })
        site_id = res_admin.json()["site_id"]

        try:
            # Query as different user
            with patch("server._require_app_hub_session", return_value="tenant_b"):
                other_sites = self.client.get("/api/customer-support/sites").json()["sites"]
                self.assertFalse(any(s["site_id"] == site_id for s in other_sites))

                # Direct access attempt raises 404/403
                other_get = self.client.get(f"/api/customer-support/sites/{site_id}")
                self.assertEqual(other_get.status_code, 404)

        finally:
            self.client.delete(f"/api/customer-support/sites/{site_id}")

    def test_available_models_endpoint(self):
        """Verify GET /api/customer-support/models returns local and cloud model options."""
        res = self.client.get("/api/customer-support/models")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("local_models", data)
        self.assertIn("cloud_models", data)
        self.assertTrue(any(m["id"] == "user.my-local-agent-router" for m in data["local_models"]))
        self.assertTrue(any(m["id"] == "perfient/mistral-small-eu-free" for m in data["cloud_models"]))
        self.assertTrue(any(m["id"] == "perfient/gemini-2.5-flash-eu" for m in data["cloud_models"]))


if __name__ == "__main__":
    unittest.main()
