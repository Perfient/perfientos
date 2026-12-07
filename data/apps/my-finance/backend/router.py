"""Authenticated personal finance APIs for PerfientOS."""
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Iterator, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.sdk import get_sdk

sdk = get_sdk("my-finance")
router = APIRouter(prefix="/api/my-finance", tags=["my-finance"])


class TransactionCreate(BaseModel):
    kind: Literal["income", "expense"]
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    category: str = Field(min_length=1, max_length=48)
    description: str = Field(default="", max_length=160)
    occurred_on: date


class BudgetUpdate(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


@contextmanager
def database_connection() -> Iterator:
    connection = sdk.database.get_connection()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    with database_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                category TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                occurred_on TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS transactions_user_date
                ON transactions (user_id, occurred_on DESC, id DESC);
            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                month TEXT NOT NULL,
                category TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                UNIQUE (user_id, month, category)
            );
            """
        )


initialize_database()


def current_user(request: Request) -> str:
    return sdk.auth.require_user(request)


def month_bounds(month: str | None) -> tuple[str, str, str]:
    selected = month or date.today().strftime("%Y-%m")
    try:
        if len(selected) != 7 or selected[4] != "-":
            raise ValueError
        first_day = date.fromisoformat(f"{selected}-01")
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Month must use the YYYY-MM format."
        ) from exc

    if first_day.month == 12:
        next_month = date(first_day.year + 1, 1, 1)
    else:
        next_month = date(first_day.year, first_day.month + 1, 1)
    return selected, first_day.isoformat(), next_month.isoformat()


def validated_category(category: str) -> str:
    normalized = category.strip()
    if not normalized or len(normalized) > 48:
        raise HTTPException(
            status_code=422, detail="Category must contain 1 to 48 characters."
        )
    return normalized


def to_cents(amount: Decimal) -> int:
    return int(amount * 100)


@router.get("/summary")
async def get_summary(request: Request, month: str | None = None):
    user_id = current_user(request)
    selected_month, start_date, end_date = month_bounds(month)

    with database_connection() as connection:
        totals = connection.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN kind = 'income' THEN amount_cents ELSE 0 END), 0)
                    AS income_cents,
                COALESCE(SUM(CASE WHEN kind = 'expense' THEN amount_cents ELSE 0 END), 0)
                    AS expense_cents
            FROM transactions
            WHERE user_id = ? AND occurred_on >= ? AND occurred_on < ?
            """,
            (user_id, start_date, end_date),
        ).fetchone()
        categories = connection.execute(
            """
            SELECT category, SUM(amount_cents) AS amount_cents
            FROM transactions
            WHERE user_id = ? AND kind = 'expense'
                AND occurred_on >= ? AND occurred_on < ?
            GROUP BY category
            ORDER BY amount_cents DESC, category COLLATE NOCASE
            """,
            (user_id, start_date, end_date),
        ).fetchall()
        budget_total = connection.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM budgets WHERE user_id = ? AND month = ?",
            (user_id, selected_month),
        ).fetchone()[0]

    income_cents = totals["income_cents"]
    expense_cents = totals["expense_cents"]
    return {
        "month": selected_month,
        "income_cents": income_cents,
        "expense_cents": expense_cents,
        "net_cents": income_cents - expense_cents,
        "budget_cents": budget_total,
        "remaining_budget_cents": budget_total - expense_cents,
        "expenses_by_category": [dict(row) for row in categories],
    }


@router.get("/transactions")
async def list_transactions(
    request: Request,
    month: str | None = None,
    kind: Literal["income", "expense"] | None = None,
    limit: int = Query(default=100, ge=1, le=200),
):
    user_id = current_user(request)
    _, start_date, end_date = month_bounds(month)
    query = """
        SELECT id, kind, amount_cents, category, description, occurred_on
        FROM transactions
        WHERE user_id = ? AND occurred_on >= ? AND occurred_on < ?
    """
    parameters: list[object] = [user_id, start_date, end_date]
    if kind:
        query += " AND kind = ?"
        parameters.append(kind)
    query += " ORDER BY occurred_on DESC, id DESC LIMIT ?"
    parameters.append(limit)

    with database_connection() as connection:
        rows = connection.execute(query, parameters).fetchall()
    return {"transactions": [dict(row) for row in rows]}


@router.post("/transactions", status_code=201)
async def create_transaction(payload: TransactionCreate, request: Request):
    user_id = current_user(request)
    category = validated_category(payload.category)
    with database_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO transactions
                (user_id, kind, amount_cents, category, description, occurred_on)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                payload.kind,
                to_cents(payload.amount),
                category,
                payload.description.strip(),
                payload.occurred_on.isoformat(),
            ),
        )
    return {"id": cursor.lastrowid, "status": "created"}


@router.delete("/transactions/{transaction_id}")
async def delete_transaction(transaction_id: int, request: Request):
    user_id = current_user(request)
    with database_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM transactions WHERE id = ? AND user_id = ?",
            (transaction_id, user_id),
        )
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    return {"status": "deleted"}


@router.get("/budgets")
async def list_budgets(request: Request, month: str | None = None):
    user_id = current_user(request)
    selected_month, start_date, end_date = month_bounds(month)
    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT b.category, b.amount_cents,
                COALESCE(SUM(t.amount_cents), 0) AS spent_cents
            FROM budgets AS b
            LEFT JOIN transactions AS t
                ON t.user_id = b.user_id
                AND t.category = b.category
                AND t.kind = 'expense'
                AND t.occurred_on >= ?
                AND t.occurred_on < ?
            WHERE b.user_id = ? AND b.month = ?
            GROUP BY b.id, b.category, b.amount_cents
            ORDER BY b.category COLLATE NOCASE
            """,
            (start_date, end_date, user_id, selected_month),
        ).fetchall()
    return {"month": selected_month, "budgets": [dict(row) for row in rows]}


@router.put("/budgets/{category}")
async def set_budget(
    category: str,
    payload: BudgetUpdate,
    request: Request,
    month: str | None = None,
):
    user_id = current_user(request)
    selected_month, _, _ = month_bounds(month)
    normalized_category = validated_category(category)
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO budgets (user_id, month, category, amount_cents)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (user_id, month, category)
            DO UPDATE SET amount_cents = excluded.amount_cents
            """,
            (user_id, selected_month, normalized_category, to_cents(payload.amount)),
        )
    return {"status": "saved", "month": selected_month, "category": normalized_category}


@router.delete("/budgets/{category}")
async def delete_budget(
    category: str, request: Request, month: str | None = None
):
    user_id = current_user(request)
    selected_month, _, _ = month_bounds(month)
    normalized_category = validated_category(category)
    with database_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM budgets WHERE user_id = ? AND month = ? AND category = ?",
            (user_id, selected_month, normalized_category),
        )
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Budget not found.")
    return {"status": "deleted"}
