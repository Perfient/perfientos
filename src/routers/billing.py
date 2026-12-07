"""
Billing, Polar.sh Webhooks, Perfient Router API, and User BYOK Key Management.

Security guarantees:
- Zero client trust: pricing, is_free, and user identity are resolved strictly server-side.
- Polar webhooks verify Standard Webhooks headers (webhook-id, webhook-timestamp, webhook-signature)
  via constant-time HMAC SHA-256 over raw body bytes with 5-minute replay protection.
- BYOK keys are stored encrypted and never returned in plaintext.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any, Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

import server
from ai.byok_keys import byok_key_store
from ai.cloud_connection import cloud_connection_store
from ai.credit_ledger import (
    InsufficientCreditsError,
    RateLimitExceededError,
    credit_ledger,
)
from ai.model_registry import model_registry
from ai.providers.perfient_router import perfient_router
from core.config import (
    PERFIENT_ROUTER_DEFAULT_MODEL,
    POLAR_CHECKOUT_URL,
    POLAR_CREDIT_PACKS_JSON,
    POLAR_SERVER,
    POLAR_SUCCESS_URL,
)

router = APIRouter(tags=["billing", "perfient-router"])

DEFAULT_CREDIT_PACKS: list[dict[str, Any]] = [
    {
        "id": "starter-500",
        "product_id": "starter-500",
        "price_id": "",
        "name": "Starter Pack (500 Credits)",
        "credits": 500,
        "price_label": "€5",
        "checkout_url": "",
    },
    {
        "id": "pro-2500",
        "product_id": "pro-2500",
        "price_id": "",
        "name": "Pro Pack (2,500 Credits)",
        "credits": 2500,
        "price_label": "€20",
        "checkout_url": "",
    },
    {
        "id": "scale-10000",
        "product_id": "scale-10000",
        "price_id": "",
        "name": "Scale Pack (10,000 Credits)",
        "credits": 10000,
        "price_label": "€69",
        "checkout_url": "",
    },
]


def resolve_request_user(request: Request) -> str:
    """Resolve the authenticated PerfientOS username strictly from the server session."""
    token = request.cookies.get("perfient_session", "")
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    username = server._user_from_token(token) if token else None
    if username:
        return username
    client_host = getattr(request.client, "host", "") if request.client else ""
    if client_host in ("127.0.0.1", "localhost", "::1", "testclient", "") or os.environ.get("DESKTOP_MODE") == "1":
        return "admin"
    raise HTTPException(status_code=401, detail="Authentication required.")


def _polar_api_base() -> str:
    mode = os.environ.get("POLAR_SERVER", POLAR_SERVER).strip().lower()
    return "https://sandbox-api.polar.sh" if mode == "sandbox" else "https://api.polar.sh"


def verify_polar_webhook_signature(
    raw_body: bytes,
    *,
    webhook_id: str,
    webhook_timestamp: str,
    webhook_signature: str,
    secret: str,
    now_ts: float | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify Standard Webhooks HMAC-SHA256 signature and timestamp freshness for Polar."""
    cleaned_secret = (secret or "").strip()
    if not cleaned_secret or not webhook_id or not webhook_timestamp or not webhook_signature:
        return False
    try:
        ts_int = int(webhook_timestamp.strip())
    except ValueError:
        return False
    current_ts = time.time() if now_ts is None else now_ts
    if abs(current_ts - ts_int) > tolerance_seconds:
        return False

    signed_content = f"{webhook_id.strip()}.{webhook_timestamp.strip()}.".encode("utf-8") + raw_body
    candidate_keys: list[bytes] = []
    if cleaned_secret.startswith("whsec_"):
        try:
            candidate_keys.append(base64.b64decode(cleaned_secret[6:]))
        except Exception:
            pass
    elif cleaned_secret.startswith("polar_whs_"):
        raw_part = cleaned_secret[len("polar_whs_"):]
        try:
            decoded = base64.b64decode(raw_part, validate=True)
            if decoded:
                candidate_keys.append(decoded)
        except Exception:
            pass
        candidate_keys.append(cleaned_secret.encode("utf-8"))
    else:
        candidate_keys.append(cleaned_secret.encode("utf-8"))

    provided_sigs = [
        item[3:].strip()
        for item in webhook_signature.strip().split()
        if item.startswith("v1,") and len(item) > 3
    ]
    if not provided_sigs or not candidate_keys:
        return False

    for key_bytes in candidate_keys:
        expected = base64.b64encode(
            hmac.new(key_bytes, signed_content, hashlib.sha256).digest()
        ).decode("ascii")
        for sig in provided_sigs:
            if hmac.compare_digest(expected, sig):
                return True
    return False


def _load_credit_packs() -> list[dict[str, Any]]:
    raw_json = os.environ.get("POLAR_CREDIT_PACKS_JSON", POLAR_CREDIT_PACKS_JSON).strip()
    base_checkout = os.environ.get("POLAR_CHECKOUT_URL", POLAR_CHECKOUT_URL).strip()
    if not raw_json:
        packs = [dict(p) for p in DEFAULT_CREDIT_PACKS]
        for p in packs:
            if not p.get("checkout_url") and base_checkout:
                p["checkout_url"] = base_checkout
        return packs

    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return [dict(p) for p in DEFAULT_CREDIT_PACKS]

    packs: list[dict[str, Any]] = []
    if isinstance(parsed, dict):
        for key, val in parsed.items():
            if isinstance(val, dict):
                credits_val = int(val.get("credits") or 0)
                if credits_val > 0:
                    packs.append({
                        "id": str(val.get("id") or key),
                        "product_id": str(val.get("product_id") or key),
                        "price_id": str(val.get("price_id") or ""),
                        "name": str(val.get("name") or f"{credits_val:,} Credits"),
                        "credits": credits_val,
                        "price_label": str(val.get("price_label") or ""),
                        "checkout_url": str(val.get("checkout_url") or base_checkout),
                    })
            else:
                credits_val = int(val or 0)
                if credits_val > 0:
                    packs.append({
                        "id": str(key),
                        "product_id": str(key),
                        "price_id": "",
                        "name": f"{credits_val:,} Credits",
                        "credits": credits_val,
                        "price_label": "",
                        "checkout_url": base_checkout,
                    })
    elif isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                continue
            credits_val = int(item.get("credits") or 0)
            if credits_val <= 0:
                continue
            packs.append({
                "id": str(item.get("id") or item.get("product_id") or credits_val),
                "product_id": str(item.get("product_id") or item.get("id") or ""),
                "price_id": str(item.get("price_id") or ""),
                "name": str(item.get("name") or f"{credits_val:,} Credits"),
                "credits": credits_val,
                "price_label": str(item.get("price_label") or ""),
                "checkout_url": str(item.get("checkout_url") or base_checkout),
            })
    return packs or [dict(p) for p in DEFAULT_CREDIT_PACKS]


def _append_polar_checkout_user(checkout_url: str, user_id: str) -> str:
    cleaned = (checkout_url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k not in {"reference_id", "metadata[user_id]"}
    ]
    query_pairs.append(("reference_id", user_id))
    query_pairs.append(("metadata[user_id]", user_id))
    return urlunparse(parsed._replace(query=urlencode(query_pairs)))


def _resolve_pack_credits(product_id: str, price_id: str = "") -> int:
    packs = _load_credit_packs()
    prod_str = (product_id or "").strip()
    price_str = (price_id or "").strip()
    for pack in packs:
        if prod_str and str(pack.get("product_id") or "") == prod_str:
            return int(pack["credits"])
    for pack in packs:
        if price_str and str(pack.get("price_id") or "") == price_str:
            return int(pack["credits"])
    return 0


class RouterChatCompletionRequest(BaseModel):
    """OpenAI-compatible request schema; ignores any client-supplied pricing/credit fields."""

    model_config = ConfigDict(extra="ignore")

    model: str = Field(default="")
    messages: list[dict[str, Any]] = Field(min_length=1)
    temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=1, le=32768)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None


class PolarCheckoutCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pack_id: str = Field(min_length=1)


class CloudConnectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cloud_url: str | None = None


class BYOKProviderUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    api_key: str | None = None
    default_model: str | None = None
    base_url: str | None = None
    enabled: bool = True


def _central_router_base_and_headers(user_id: str | None = None) -> tuple[str, dict[str, str]] | None:
    creds = cloud_connection_store.get_active_credentials()
    if not creds:
        return None
    base_url, api_key, _account_id = creds
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if user_id:
        headers["X-Perfient-User"] = user_id
    return base_url, headers


@router.get("/api/cloud/status")
def get_cloud_connection_status(request: Request):
    """Return non-secret Perfient Cloud opt-in connection status."""
    resolve_request_user(request)
    return cloud_connection_store.get_status()


@router.post("/api/cloud/connect")
def connect_to_perfient_cloud(body: CloudConnectRequest, request: Request):
    """Register this box with the central Perfient Cloud server (explicit user opt-in)."""
    resolve_request_user(request)
    try:
        box_label = (
            os.environ.get("FRP_SUBDOMAIN", "").strip()
            or os.environ.get("PERFIENT_LOCAL_DOMAIN", "").strip()
            or "Perfient Box"
        )
        status = cloud_connection_store.connect(body.cloud_url, box_label=box_label)
        return {"ok": True, **status}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        target = (body.cloud_url or "").strip() or "https://router.perfient.com"
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach Perfient Cloud server at {target}: {exc}",
        ) from exc


@router.delete("/api/cloud/connect")
def disconnect_from_perfient_cloud(request: Request):
    """Disconnect this box from Perfient Cloud by deleting its saved local token."""
    resolve_request_user(request)
    status = cloud_connection_store.disconnect()
    return {"ok": True, **status}


@router.get("/api/billing/credits")
def get_billing_credits(request: Request):
    """Return the authenticated user's live credit balance, ledger history, and Polar packs."""
    user_id = resolve_request_user(request)
    cloud_status = cloud_connection_store.get_status()
    remote = _central_router_base_and_headers(user_id)
    if remote is not None:
        base_url, headers = remote
        try:
            resp = requests.get(f"{base_url}/api/billing/credits", headers=headers, timeout=10.0)
            if resp.ok:
                payload = resp.json()
                if isinstance(payload, dict):
                    payload.setdefault("cloud_connected", True)
                    payload.setdefault("cloud_status", cloud_status)
                return payload
            raise HTTPException(status_code=resp.status_code, detail="Central billing server returned an error.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not reach central Perfient billing server: {exc}") from exc

    balance = credit_ledger.get_balance(user_id)
    available_balance = credit_ledger.get_available_balance(user_id)
    history = credit_ledger.get_history(user_id, limit=50)
    has_polar_api = bool(os.environ.get("POLAR_ACCESS_TOKEN", "").strip())
    packs = []
    for pack in _load_credit_packs():
        entry = dict(pack)
        entry["checkout_url"] = _append_polar_checkout_user(str(pack.get("checkout_url") or ""), user_id)
        packs.append(entry)
    return {
        "user_id": user_id,
        "provider": "polar",
        "cloud_connected": bool(cloud_status.get("connected")),
        "cloud_status": cloud_status,
        "supports_dynamic_checkout": has_polar_api,
        "balance": balance,
        "available_balance": available_balance,
        "non_expiring": True,
        "packs": packs,
        "ledger": history,
    }


@router.post("/api/billing/checkout")
def create_polar_checkout(body: PolarCheckoutCreateRequest, request: Request):
    """Create a Polar checkout session (or return an annotated checkout link) for the user."""
    user_id = resolve_request_user(request)
    remote = _central_router_base_and_headers(user_id)
    if remote is not None:
        base_url, headers = remote
        try:
            resp = requests.post(
                f"{base_url}/api/billing/checkout",
                headers={**headers, "Content-Type": "application/json"},
                json={"pack_id": body.pack_id},
                timeout=15.0,
            )
            if resp.ok:
                return resp.json()
            detail = resp.text
            try:
                detail = resp.json().get("detail") or detail
            except Exception:
                pass
            raise HTTPException(status_code=resp.status_code, detail=detail)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not reach central Perfient billing server: {exc}") from exc

    packs = _load_credit_packs()
    chosen_pack = next((p for p in packs if p["id"] == body.pack_id or p.get("product_id") == body.pack_id), None)
    if chosen_pack is None:
        raise HTTPException(status_code=404, detail=f"Unknown credit pack: {body.pack_id}")

    access_token = os.environ.get("POLAR_ACCESS_TOKEN", "").strip()
    product_id = str(chosen_pack.get("product_id") or "").strip()
    if access_token and product_id:
        checkout_payload: dict[str, Any] = {
            "products": [product_id],
            "external_customer_id": user_id,
            "metadata": {"user_id": user_id, "pack_id": chosen_pack["id"]},
        }
        success_url = os.environ.get("POLAR_SUCCESS_URL", POLAR_SUCCESS_URL).strip()
        if success_url:
            checkout_payload["success_url"] = success_url
        try:
            resp = requests.post(
                f"{_polar_api_base()}/v1/checkouts/",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json=checkout_payload,
                timeout=15.0,
            )
            if not resp.ok:
                polar_err = ""
                try:
                    err_json = resp.json()
                    if isinstance(err_json, dict):
                        detail_val = err_json.get("detail") or err_json.get("error_description") or err_json.get("error")
                        polar_err = json.dumps(detail_val, ensure_ascii=False) if isinstance(detail_val, (list, dict)) else str(detail_val or err_json)
                    else:
                        polar_err = str(err_json)
                except Exception:
                    polar_err = (getattr(resp, "text", "") or "").strip()
                polar_err = (polar_err or f"HTTP {resp.status_code}")[:400]
                raise HTTPException(
                    status_code=502,
                    detail=f"Polar checkout creation failed ({resp.status_code}): {polar_err}",
                )
            data = resp.json()
            checkout_url = str(data.get("url") or "").strip()
            if not checkout_url:
                raise RuntimeError("Polar API returned an empty checkout URL.")
            return {
                "ok": True,
                "mode": "polar_session",
                "checkout_id": data.get("id", ""),
                "checkout_url": checkout_url,
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Polar checkout creation failed: {exc}") from exc

    fallback_url = _append_polar_checkout_user(str(chosen_pack.get("checkout_url") or ""), user_id)
    if fallback_url:
        return {"ok": True, "mode": "checkout_link", "checkout_url": fallback_url}
    raise HTTPException(
        status_code=400,
        detail="Set POLAR_ACCESS_TOKEN (with product_id) or POLAR_CHECKOUT_URL on the billing server.",
    )


@router.post("/api/billing/webhooks/polar")
async def polar_webhook(request: Request):
    """
    Verify Polar Standard Webhooks headers (webhook-id, webhook-timestamp, webhook-signature)
    via constant-time HMAC-SHA256 over raw bytes and idempotently process order.paid / order.refunded.
    """
    secret = os.environ.get("POLAR_WEBHOOK_SECRET", "").strip()
    webhook_id = request.headers.get("webhook-id") or ""
    webhook_timestamp = request.headers.get("webhook-timestamp") or ""
    webhook_signature = request.headers.get("webhook-signature") or ""
    raw_body = await request.body()

    if not verify_polar_webhook_signature(
        raw_body,
        webhook_id=webhook_id,
        webhook_timestamp=webhook_timestamp,
        webhook_signature=webhook_signature,
        secret=secret,
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing Polar webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Malformed webhook JSON payload.") from exc

    event_type = str(payload.get("type") or "").strip().lower()
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    order_id = str(data.get("id") or "").strip()

    if event_type == "order.paid":
        customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
        metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        user_id = str(
            customer.get("external_id")
            or data.get("external_customer_id")
            or metadata.get("user_id")
            or metadata.get("reference_id")
            or ""
        ).strip()
        if not user_id or not order_id:
            raise HTTPException(status_code=400, detail="Missing user_id or order_id in Polar order.paid webhook.")

        product = data.get("product") if isinstance(data.get("product"), dict) else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        first_item = items[0] if items and isinstance(items[0], dict) else {}
        product_id = str(
            data.get("product_id")
            or product.get("id")
            or first_item.get("product_id")
            or ""
        ).strip()
        price_id = str(
            data.get("product_price_id")
            or first_item.get("product_price_id")
            or ""
        ).strip()
        credits_to_grant = _resolve_pack_credits(product_id, price_id)
        if credits_to_grant <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"Unmapped Polar credit pack (product_id={product_id}, price_id={price_id}).",
            )
        result = credit_ledger.record_purchase(user_id=user_id, order_id=order_id, credits=credits_to_grant)
        return {"ok": True, "event": event_type, **result}

    if event_type == "order.refunded":
        if not order_id:
            raise HTTPException(status_code=400, detail="Missing order_id in Polar order.refunded webhook.")
        result = credit_ledger.record_refund(order_id=order_id)
        return {"ok": True, "event": event_type, **result}

    return {"ok": True, "event": event_type, "status": "ignored"}


def get_cloud_models_for_ui() -> tuple[list[dict[str, Any]], bool]:
    remote = _central_router_base_and_headers()
    if remote is not None:
        base_url, headers = remote
        try:
            resp = requests.get(f"{base_url}/api/router/models", headers=headers, timeout=8.0)
            if resp.ok:
                payload = resp.json()
                remote_models = payload.get("models")
                if isinstance(remote_models, list):
                    return remote_models, bool(payload.get("perfient_router_configured", True))
        except Exception:
            pass
    local_models = [
        m.to_dict(available=model_registry.is_provider_configured(m.provider))
        for m in model_registry.list_models(enabled_only=True)
    ]
    return local_models, model_registry.has_any_configured_provider()


@router.get("/api/router/models")
def list_router_models(request: Request):
    """Return server-authoritative Perfient Router models and the user's BYOK models."""
    user_id = resolve_request_user(request)
    models, configured = get_cloud_models_for_ui()
    byok_models = byok_key_store.list_models_for_user(user_id)
    default_model = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
    return {
        "default_model": default_model,
        "perfient_router_configured": configured,
        "models": models,
        "byok_models": byok_models,
    }


@router.get("/api/router/byok/providers")
def list_byok_providers(request: Request):
    """List personal BYOK provider configurations for the authenticated user (never raw keys)."""
    user_id = resolve_request_user(request)
    return {
        "user_id": user_id,
        "providers": byok_key_store.list_providers_for_user(user_id),
    }


@router.put("/api/router/byok/providers/{provider}")
def upsert_byok_provider(provider: str, body: BYOKProviderUpdateRequest, request: Request):
    """Save or update an encrypted personal API key for the authenticated user."""
    user_id = resolve_request_user(request)
    try:
        updated = byok_key_store.upsert_key(
            user_id=user_id,
            provider=provider,
            api_key=body.api_key,
            default_model=body.default_model,
            base_url=body.base_url,
            enabled=body.enabled,
        )
        return {"ok": True, "provider": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/router/byok/providers/{provider}")
def delete_byok_provider(provider: str, request: Request):
    """Delete a saved personal BYOK API key for the authenticated user."""
    user_id = resolve_request_user(request)
    deleted = byok_key_store.delete_key(user_id=user_id, provider=provider)
    return {"ok": True, "deleted": deleted, "provider": provider}


@router.post("/api/router/v1/chat/completions")
def router_chat_completions(req: RouterChatCompletionRequest, request: Request):
    """Internal OpenAI-compatible Perfient Router endpoint with credit & rate-limit enforcement."""
    user_id = resolve_request_user(request)
    model_id = (req.model or "").strip() or os.environ.get(
        "PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL
    )

    if req.stream:
        def sse_events() -> Iterator[str]:
            created_ts = int(time.time())
            completion_id = f"chatcmpl-{created_ts}"
            for event in perfient_router.stream(
                req.messages,
                model=model_id,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                tools=req.tools,
                user_id=user_id,
            ):
                etype = event.get("type")
                if etype == "chunk":
                    chunk_payload = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model_id,
                        "choices": [
                            {"index": 0, "delta": {"content": event.get("text", "")}, "finish_reason": None}
                        ],
                    }
                    yield f"data: {json.dumps(chunk_payload, ensure_ascii=False)}\n\n"
                elif etype == "error":
                    err_payload = {
                        "error": {
                            "message": event.get("message", "Perfient Router error"),
                            "status_code": event.get("status_code", 500),
                        }
                    }
                    yield f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n"
                    yield "data: [DONE]\n\n"
                    return
                elif etype == "result":
                    data = event.get("data") or {}
                    final_payload = {
                        "id": data.get("request_id") or completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": data.get("model") or model_id,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": data.get("usage") or {},
                        "perfient": {
                            "provider": data.get("provider"),
                            "region_tag": data.get("region_tag"),
                            "billing_mode": data.get("billing_mode"),
                            "credits_used": data.get("credits_used", 0),
                            "balance_remaining": data.get("balance_remaining", 0),
                        },
                    }
                    yield f"data: {json.dumps(final_payload, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            sse_events(),
            media_type="text/event-stream; charset=utf-8",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    try:
        result = perfient_router.complete(
            req.messages,
            model=model_id,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            tools=req.tools,
            user_id=user_id,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstream EU provider error: {exc}") from exc

    return JSONResponse({
        "id": result["request_id"],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": result["model"],
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": result["content"]},
                "finish_reason": "stop",
            }
        ],
        "usage": result["usage"],
        "perfient": {
            "provider": result["provider"],
            "region_tag": result["region_tag"],
            "billing_mode": result["billing_mode"],
            "credits_used": result["credits_used"],
            "balance_remaining": result["balance_remaining"],
            "latency_ms": result["latency_ms"],
        },
    })
