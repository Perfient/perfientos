"""PostgreSQL DDL loader and safe per-Mandant schema renderer."""
from __future__ import annotations

import re
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
PG_DIR = APP_ROOT / "db" / "postgres"
CONTROL_PLANE_SQL = PG_DIR / "001_control_plane.sql"
MANDANT_TEMPLATE_SQL = PG_DIR / "002_mandant_schema_template.sql"

VALID_SCHEMA_RE = re.compile(r"^mandant_[a-z0-9_]{2,48}$")
VALID_ROLE_RE = re.compile(r"^role_mandant_[a-z0-9_]{2,48}$")
VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,40}$")


def validate_mandant_identifiers(slug: str) -> tuple[str, str]:
    """Validate slug and return (schema_name, db_role) safe for PostgreSQL DDL substitution."""
    clean = slug.strip().lower().replace("-", "_")
    if not VALID_SLUG_RE.fullmatch(clean):
        raise ValueError(
            f"Invalid Mandant slug '{slug}'. Must match {VALID_SLUG_RE.pattern}."
        )
    schema_name = f"mandant_{clean}"
    db_role = f"role_mandant_{clean}"
    if not VALID_SCHEMA_RE.fullmatch(schema_name) or not VALID_ROLE_RE.fullmatch(db_role):
        raise ValueError(f"Derived identifiers out of bounds for slug '{slug}'.")
    return schema_name, db_role


def load_control_plane_ddl() -> str:
    """Return the PostgreSQL 16 control-plane DDL script."""
    return CONTROL_PLANE_SQL.read_text(encoding="utf-8")


def render_mandant_schema_ddl(schema_name: str) -> str:
    """Render the per-Mandant isolated schema DDL with validated identifier substitution."""
    if not VALID_SCHEMA_RE.fullmatch(schema_name):
        raise ValueError(
            f"Invalid schema name '{schema_name}'. Must match {VALID_SCHEMA_RE.pattern}."
        )
    template = MANDANT_TEMPLATE_SQL.read_text(encoding="utf-8")
    return template.replace("{{SCHEMA_NAME}}", schema_name)


def provision_postgres_mandant(conn, slug: str) -> tuple[str, str]:
    """Execute PostgreSQL control-plane provisioning and isolated Mandant schema creation."""
    schema_name, db_role = validate_mandant_identifiers(slug)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT bookkeeper_control.provision_mandant_schema(%s, %s)",
            (slug.strip().lower().replace("-", "_"), db_role),
        )
        cur.execute(render_mandant_schema_ddl(schema_name))
    conn.commit()
    return schema_name, db_role
