"""
Append-only prepaid credit ledger, atomic concurrency holds, and GDPR metadata logging.

Security guarantees:
- Prepaid credits never expire (no expiration column).
- Credit balance checks and post-inference deductions use per-user locking + SQLite BEGIN IMMEDIATE
  with in-flight credit holds so concurrent requests cannot race into a negative balance.
- Webhook purchase and refund entries are idempotent via UNIQUE(order_id, reason).
- Refunds claw back at most the user's remaining balance (floored at 0).
"""
from __future__ import annotations

import math
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from ai.model_registry import model_registry
from core.database import connect_billing_db


class InsufficientCreditsError(Exception):
    """Raised when a user has zero or insufficient available credits for a paid model."""


class RateLimitExceededError(Exception):
    """Raised when a user exceeds the per-model RPM rate limit."""

    def __init__(self, message: str, retry_after: int = 60):
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


_HOLD_TTL_SECONDS = 300.0
_USER_LOCKS_GUARD = threading.Lock()
_USER_LOCKS: dict[str, threading.Lock] = {}


def _get_user_lock(user_id: str) -> threading.Lock:
    key = (user_id or "admin").strip() or "admin"
    with _USER_LOCKS_GUARD:
        lock = _USER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _USER_LOCKS[key] = lock
        return lock


class CreditLedgerService:
    """Manages append-only credit balances, atomic holds, settlements, and refunds."""

    @staticmethod
    def _ensure_ready() -> None:
        model_registry.ensure_initialized()

    @staticmethod
    def calculate_credits(
        prompt_tokens: int,
        completion_tokens: int,
        input_credit_rate: float,
        output_credit_rate: float,
        *,
        is_free: bool = False,
    ) -> int:
        """Compute ceiling credit cost from exact token counts and server-side rates."""
        if is_free:
            return 0
        raw_cost = (
            (max(0, int(prompt_tokens)) / 1000.0) * max(0.0, float(input_credit_rate))
            + (max(0, int(completion_tokens)) / 1000.0) * max(0.0, float(output_credit_rate))
        )
        return int(math.ceil(raw_cost)) if raw_cost > 0 else 0

    @staticmethod
    def _sum_balance(conn: sqlite3.Connection, user_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(SUM(delta_credits), 0) AS bal FROM credit_ledger WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return int(row["bal"]) if row else 0

    @staticmethod
    def _sum_active_holds(conn: sqlite3.Connection, user_id: str, now_ts: float) -> int:
        conn.execute("DELETE FROM credit_holds WHERE expires_at <= ?", (now_ts,))
        row = conn.execute(
            "SELECT COALESCE(SUM(reserved_credits), 0) AS held FROM credit_holds WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return int(row["held"]) if row else 0

    def get_balance(self, user_id: str) -> int:
        self._ensure_ready()
        with connect_billing_db() as conn:
            return max(0, self._sum_balance(conn, user_id))

    def get_available_balance(self, user_id: str) -> int:
        self._ensure_ready()
        now_ts = time.time()
        conn = connect_billing_db(isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            bal = self._sum_balance(conn, user_id)
            held = self._sum_active_holds(conn, user_id, now_ts)
            conn.execute("COMMIT")
            return max(0, bal - held)
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def get_history(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        self._ensure_ready()
        safe_limit = max(1, min(int(limit), 200))
        with connect_billing_db() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, order_id, request_id, delta_credits, reason, created_at
                FROM credit_ledger
                WHERE user_id = ?
                ORDER BY rowid DESC
                LIMIT ?
                """,
                (user_id, safe_limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "user_id": r["user_id"],
                "order_id": r["order_id"],
                "request_id": r["request_id"],
                "delta_credits": int(r["delta_credits"]),
                "reason": r["reason"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def acquire_credit_hold(self, user_id: str, request_id: str, estimated_credits: int = 1) -> int:
        """
        Atomically check user_balance > 0 (net of active holds) and reserve a hold
        so concurrent paid requests cannot race into a negative balance.
        """
        self._ensure_ready()
        reserve_target = max(1, int(estimated_credits))
        lock = _get_user_lock(user_id)
        with lock:
            conn = connect_billing_db(isolation_level=None)
            try:
                now_ts = time.time()
                conn.execute("BEGIN IMMEDIATE")
                balance = self._sum_balance(conn, user_id)
                held = self._sum_active_holds(conn, user_id, now_ts)
                available = balance - held
                if available <= 0:
                    conn.execute("ROLLBACK")
                    raise InsufficientCreditsError(
                        "Insufficient Perfient credits. Please purchase credits or select a free/BYOK model."
                    )
                reserved = min(available, reserve_target)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO credit_holds (request_id, user_id, reserved_credits, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (request_id, user_id, reserved, now_ts, now_ts + _HOLD_TTL_SECONDS),
                )
                conn.execute("COMMIT")
                return available
            except InsufficientCreditsError:
                raise
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def settle_credit_hold(self, user_id: str, request_id: str, credits_used: int) -> tuple[int, int]:
        """
        Atomically release any hold for request_id and insert a single idempotent
        negative usage row clamped at available balance so balance never goes below 0.
        """
        self._ensure_ready()
        requested = max(0, int(credits_used))
        lock = _get_user_lock(user_id)
        with lock:
            conn = connect_billing_db(isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM credit_holds WHERE request_id = ?", (request_id,))
                existing = conn.execute(
                    "SELECT delta_credits FROM credit_ledger WHERE request_id = ? AND reason = 'usage'",
                    (request_id,),
                ).fetchone()
                if existing is not None:
                    bal = max(0, self._sum_balance(conn, user_id))
                    conn.execute("COMMIT")
                    return abs(int(existing["delta_credits"])), bal

                current_balance = max(0, self._sum_balance(conn, user_id))
                actual_debit = min(current_balance, requested)
                if actual_debit > 0:
                    conn.execute(
                        """
                        INSERT INTO credit_ledger (id, user_id, order_id, request_id, delta_credits, reason, created_at)
                        VALUES (?, ?, NULL, ?, ?, 'usage', ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            user_id,
                            request_id,
                            -actual_debit,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                new_balance = max(0, self._sum_balance(conn, user_id))
                conn.execute("COMMIT")
                return actual_debit, new_balance
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def release_credit_hold(self, request_id: str) -> None:
        """Clean up an unsettled hold after a failed or aborted inference call."""
        self._ensure_ready()
        conn = connect_billing_db(isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM credit_holds WHERE request_id = ?", (request_id,))
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
        finally:
            conn.close()

    def record_purchase(self, user_id: str, order_id: str, credits: int) -> dict[str, Any]:
        """Idempotently credit a user for a paid Polar order."""
        self._ensure_ready()
        clean_user = (user_id or "").strip()
        clean_order = (order_id or "").strip()
        if not clean_user or not clean_order:
            raise ValueError("user_id and order_id are required for purchase credit.")
        credit_amount = int(credits)
        if credit_amount <= 0:
            raise ValueError("Purchase credits must be positive.")

        lock = _get_user_lock(clean_user)
        with lock:
            conn = connect_billing_db(isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT id, delta_credits FROM credit_ledger WHERE order_id = ? AND reason = 'purchase'",
                    (clean_order,),
                ).fetchone()
                if existing is not None:
                    bal = max(0, self._sum_balance(conn, clean_user))
                    conn.execute("COMMIT")
                    return {
                        "status": "already_processed",
                        "order_id": clean_order,
                        "user_id": clean_user,
                        "credits": int(existing["delta_credits"]),
                        "balance": bal,
                    }
                conn.execute(
                    """
                    INSERT INTO credit_ledger (id, user_id, order_id, request_id, delta_credits, reason, created_at)
                    VALUES (?, ?, ?, NULL, ?, 'purchase', ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        clean_user,
                        clean_order,
                        credit_amount,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                bal = max(0, self._sum_balance(conn, clean_user))
                conn.execute("COMMIT")
                return {
                    "status": "credited",
                    "order_id": clean_order,
                    "user_id": clean_user,
                    "credits": credit_amount,
                    "balance": bal,
                }
            except sqlite3.IntegrityError:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                bal = self.get_balance(clean_user)
                return {
                    "status": "already_processed",
                    "order_id": clean_order,
                    "user_id": clean_user,
                    "credits": credit_amount,
                    "balance": bal,
                }
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def record_refund(self, order_id: str) -> dict[str, Any]:
        """
        Idempotently process order_refunded:
        Claw back min(current_user_balance, original_order_credits) down to a floor of 0.
        """
        self._ensure_ready()
        clean_order = (order_id or "").strip()
        if not clean_order:
            raise ValueError("order_id is required for refund.")

        conn = connect_billing_db(isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            purchase_row = conn.execute(
                "SELECT user_id, delta_credits FROM credit_ledger WHERE order_id = ? AND reason = 'purchase'",
                (clean_order,),
            ).fetchone()
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

        if purchase_row is None:
            return {"status": "ignored_unknown_order", "order_id": clean_order, "clawback": 0}

        user_id = str(purchase_row["user_id"])
        original_credits = max(0, int(purchase_row["delta_credits"]))
        lock = _get_user_lock(user_id)
        with lock:
            conn = connect_billing_db(isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing_refund = conn.execute(
                    "SELECT delta_credits FROM credit_ledger WHERE order_id = ? AND reason = 'refund'",
                    (clean_order,),
                ).fetchone()
                if existing_refund is not None:
                    bal = max(0, self._sum_balance(conn, user_id))
                    conn.execute("COMMIT")
                    return {
                        "status": "already_processed",
                        "order_id": clean_order,
                        "user_id": user_id,
                        "clawback": abs(int(existing_refund["delta_credits"])),
                        "balance": bal,
                    }

                current_balance = max(0, self._sum_balance(conn, user_id))
                clawback = min(current_balance, original_credits)
                conn.execute(
                    """
                    INSERT INTO credit_ledger (id, user_id, order_id, request_id, delta_credits, reason, created_at)
                    VALUES (?, ?, ?, NULL, ?, 'refund', ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        user_id,
                        clean_order,
                        -clawback,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                new_balance = max(0, self._sum_balance(conn, user_id))
                conn.execute("COMMIT")
                return {
                    "status": "refunded",
                    "order_id": clean_order,
                    "user_id": user_id,
                    "clawback": clawback,
                    "balance": new_balance,
                }
            except sqlite3.IntegrityError:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                bal = self.get_balance(user_id)
                return {
                    "status": "already_processed",
                    "order_id": clean_order,
                    "user_id": user_id,
                    "clawback": 0,
                    "balance": bal,
                }
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def record_adjustment(self, user_id: str, delta_credits: int, request_id: str | None = None) -> int:
        self._ensure_ready()
        clean_user = (user_id or "").strip()
        if not clean_user:
            raise ValueError("user_id is required.")
        lock = _get_user_lock(clean_user)
        with lock:
            conn = connect_billing_db(isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO credit_ledger (id, user_id, order_id, request_id, delta_credits, reason, created_at)
                    VALUES (?, ?, NULL, ?, ?, 'adjustment', ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        clean_user,
                        request_id,
                        int(delta_credits),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                bal = max(0, self._sum_balance(conn, clean_user))
                conn.execute("COMMIT")
                return bal
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def record_usage_metadata(
        self,
        *,
        request_id: str,
        user_id: str,
        model_id: str,
        provider: str,
        region_tag: str,
        billing_mode: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        credit_delta: int,
        status: str,
    ) -> None:
        """Persist strictly metadata-only audit record (never stores prompt/completion text)."""
        self._ensure_ready()
        with connect_billing_db() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO router_usage_metadata (
                    request_id, user_id, model_id, provider, region_tag, billing_mode,
                    prompt_tokens, completion_tokens, latency_ms, credit_delta, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    user_id,
                    model_id,
                    provider,
                    region_tag,
                    billing_mode,
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(latency_ms)),
                    int(credit_delta),
                    status,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )


credit_ledger = CreditLedgerService()
