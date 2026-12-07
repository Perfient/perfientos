"""
Cryptographic integrity and tamper-evident hash chaining for Watchdog audit logs.
"""
from __future__ import annotations
import hashlib
import hmac
import json
from typing import Any
from core.watchdog.config import WATCHDOG_HMAC_SECRET

GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"


def canonical_representation(event_dict: dict[str, Any]) -> bytes:
    """Produce a deterministic, sorted JSON byte representation of an event excluding the hash fields."""
    copied = {k: v for k, v in event_dict.items() if k not in {"event_hash"}}
    return json.dumps(copied, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compute_event_hash(event_dict: dict[str, Any], prev_hash: str, secret_key: str = WATCHDOG_HMAC_SECRET) -> str:
    """Compute HMAC-SHA256 of the event content bound to the previous event hash."""
    canonical = canonical_representation(event_dict)
    hasher = hmac.new(secret_key.encode("utf-8"), prev_hash.encode("utf-8") + canonical, hashlib.sha256)
    return hasher.hexdigest()


def verify_chain(events: list[dict[str, Any]], secret_key: str = WATCHDOG_HMAC_SECRET) -> tuple[bool, str | None]:
    """
    Verify the cryptographic continuity of an audit event chain.
    Returns (True, None) if unbroken, or (False, failure_reason) if tampered with.
    """
    if not events:
        return True, None

    expected_prev = GENESIS_HASH
    for idx, evt in enumerate(events):
        recorded_prev = evt.get("prev_event_hash", "")
        recorded_hash = evt.get("event_hash", "")

        if recorded_prev != expected_prev:
            return False, f"Event {evt.get('event_id', idx)} prev_hash mismatch: expected {expected_prev}, got {recorded_prev}"

        computed = compute_event_hash(evt, expected_prev, secret_key)
        if computed != recorded_hash:
            return False, f"Event {evt.get('event_id', idx)} hash tampering: computed {computed}, recorded {recorded_hash}"

        expected_prev = recorded_hash

    return True, None
