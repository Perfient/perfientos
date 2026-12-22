"""Append-only GoBD raw object vault with per-Mandant AES-256-GCM encryption & SHA-256 verification."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from book_keeper.crypto import compute_sha256, decrypt_payload, encrypt_payload
from book_keeper.models import GoBDIntegrityError, VaultObject


class GoBDVault:
    """Stores untouched raw bytes encrypted per Mandant with immediate SHA-256 hashing."""

    def __init__(self, vault_root: Path):
        self.vault_root = Path(vault_root)
        self.vault_root.mkdir(parents=True, exist_ok=True)

    def _object_path(self, mandant_id: str, raw_sha256: str) -> Path:
        return self.vault_root / "mandanten" / mandant_id / "objects" / raw_sha256[:2] / f"{raw_sha256}.enc"

    def store_raw(
        self,
        *,
        ledger_store,
        mandant_id: str,
        dek: bytes,
        dek_version: int,
        raw_bytes: bytes,
        source_channel: str,
        filename: str,
        mime_type: str = "application/octet-stream",
        actor: str = "system",
        actor_role: str = "mcp_agent",
    ) -> VaultObject:
        """Hash untouched raw bytes FIRST, deduplicate per Mandant, encrypt with DEK, and store append-only."""
        raw_sha256 = compute_sha256(raw_bytes)
        existing = ledger_store.get_vault_object_by_sha256(mandant_id, raw_sha256)
        if existing is not None:
            return existing.model_copy(update={"deduplicated": True})

        object_id = f"obj_{uuid.uuid4().hex[:16]}"
        ciphertext, nonce_b64 = encrypt_payload(dek, mandant_id, object_id, raw_sha256, raw_bytes)
        target = self._object_path(mandant_id, raw_sha256)
        target.parent.mkdir(parents=True, exist_ok=True)

        tmp = target.with_suffix(".enc.tmp")
        tmp.write_bytes(ciphertext)
        try:
            os.chmod(tmp, 0o400)
        except OSError:
            pass
        tmp.replace(target)

        rel_path = target.relative_to(self.vault_root).as_posix()
        now = datetime.now(timezone.utc).isoformat()
        obj = VaultObject(
            object_id=object_id,
            raw_sha256=raw_sha256,
            source_channel=source_channel,
            original_filename=Path(filename).name or "unnamed.bin",
            mime_type=mime_type,
            byte_size=len(raw_bytes),
            encrypted_path=rel_path,
            nonce_b64=nonce_b64,
            dek_version=dek_version,
            ingested_by=actor,
            ingested_at=now,
            deduplicated=False,
        )
        ledger_store.insert_vault_object(mandant_id, obj)
        ledger_store.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="VAULT_OBJECT_INGESTED",
            entity_type="vault_object",
            entity_id=object_id,
            payload={
                "raw_sha256": raw_sha256,
                "source_channel": source_channel,
                "filename": obj.original_filename,
                "byte_size": len(raw_bytes),
                "dek_version": dek_version,
            },
        )
        return obj

    def read_raw(self, *, ledger_store, mandant_id: str, dek: bytes, object_id: str) -> tuple[VaultObject, bytes]:
        """Decrypt and verify a stored vault object against its original SHA-256 and Mandant DEK."""
        obj = ledger_store.get_vault_object(mandant_id, object_id)
        if obj is None:
            raise FileNotFoundError(f"Vault object '{object_id}' not found for Mandant '{mandant_id}'.")
        enc_path = (self.vault_root / obj.encrypted_path).resolve()
        try:
            enc_path.relative_to(self.vault_root.resolve())
        except ValueError as exc:
            raise GoBDIntegrityError(f"Vault path escape detected for object '{object_id}'.") from exc
        if not enc_path.is_file():
            raise GoBDIntegrityError(f"Encrypted vault payload missing for object '{object_id}'.")

        ciphertext = enc_path.read_bytes()
        plaintext = decrypt_payload(dek, mandant_id, obj.object_id, obj.raw_sha256, ciphertext, obj.nonce_b64)
        return obj, plaintext

    def verify_object(self, *, ledger_store, mandant_id: str, dek: bytes, object_id: str) -> dict:
        """Verify decryption tag and raw SHA-256 hash integrity for a vault object."""
        try:
            obj, plaintext = self.read_raw(
                ledger_store=ledger_store,
                mandant_id=mandant_id,
                dek=dek,
                object_id=object_id,
            )
            return {
                "valid": True,
                "object_id": obj.object_id,
                "raw_sha256": obj.raw_sha256,
                "byte_size": len(plaintext),
                "error": None,
            }
        except Exception as exc:
            return {
                "valid": False,
                "object_id": object_id,
                "raw_sha256": None,
                "byte_size": 0,
                "error": str(exc),
            }
