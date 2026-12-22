"""Master KEK (TPM 2.0 + advisor passphrase recovery) and per-Mandant AES-256-GCM DEK crypto."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from book_keeper.models import GoBDIntegrityError, VaultLockedError

KEK_FILE_NAME = "master_key.sealed.json"


def compute_sha256(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def _derive_key_from_passphrase(passphrase: str, salt: bytes, n: int = 2**14, r: int = 8, p: int = 1) -> bytes:
    if not passphrase or len(passphrase) < 8:
        raise ValueError("Advisor recovery passphrase must be at least 8 characters.")
    kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    return kdf.derive(passphrase.encode("utf-8"))


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def encrypt_payload(
    dek: bytes,
    mandant_id: str,
    object_id: str,
    raw_sha256: str,
    plaintext: bytes,
) -> tuple[bytes, str]:
    """Encrypt raw vault bytes with per-Mandant AES-256-GCM DEK and bound AAD."""
    if len(dek) != 32:
        raise ValueError("DEK must be 32 bytes (AES-256).")
    nonce = os.urandom(12)
    aad = f"mandant:{mandant_id}:obj:{object_id}:sha256:{raw_sha256}".encode("utf-8")
    ciphertext = AESGCM(dek).encrypt(nonce, plaintext, aad)
    return ciphertext, _b64e(nonce)


def decrypt_payload(
    dek: bytes,
    mandant_id: str,
    object_id: str,
    raw_sha256: str,
    ciphertext: bytes,
    nonce_b64: str,
) -> bytes:
    """Decrypt raw vault bytes and verify AES-GCM tag + SHA-256 digest."""
    if len(dek) != 32:
        raise GoBDIntegrityError("Invalid DEK length.")
    nonce = _b64d(nonce_b64)
    aad = f"mandant:{mandant_id}:obj:{object_id}:sha256:{raw_sha256}".encode("utf-8")
    try:
        plaintext = AESGCM(dek).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise GoBDIntegrityError(
            f"AES-256-GCM authentication failed for object '{object_id}' (wrong Mandant DEK or tampered ciphertext)."
        ) from exc
    actual_hash = compute_sha256(plaintext)
    if actual_hash != raw_sha256:
        raise GoBDIntegrityError(
            f"SHA-256 mismatch for object '{object_id}': expected {raw_sha256}, got {actual_hash}."
        )
    return plaintext


class MasterKeyManager:
    """Manages the Kanzlei Master KEK unlocked via TPM 2.0 or advisor passphrase recovery."""

    def __init__(self, vault_root: Path):
        self.vault_root = Path(vault_root)
        self.vault_root.mkdir(parents=True, exist_ok=True)
        self.key_file = self.vault_root / KEK_FILE_NAME
        self._kek: bytes | None = None
        self._kek_version: int = 1
        self._unlock_method: str | None = None

    def is_initialized(self) -> bool:
        return self.key_file.is_file()

    def is_unlocked(self) -> bool:
        return self._kek is not None

    def status(self) -> dict:
        tpm_available = self.tpm_hardware_present()
        meta: dict = {}
        if self.key_file.is_file():
            try:
                meta = json.loads(self.key_file.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        return {
            "initialized": self.is_initialized(),
            "unlocked": self.is_unlocked(),
            "unlock_method": self._unlock_method,
            "kek_version": meta.get("kek_version", self._kek_version),
            "tpm_hardware_present": tpm_available,
            "tpm_sealed": bool(meta.get("tpm_sealed_blob")),
        }

    @staticmethod
    def tpm_hardware_present() -> bool:
        return Path("/dev/tpmrm0").exists() and bool(shutil.which("tpm2_unseal"))

    def initialize(self, passphrase: str, *, seal_with_tpm: bool = False) -> dict:
        """Generate a random 256-bit Master KEK and seal it with advisor passphrase (+ optional TPM 2.0)."""
        if self.is_initialized():
            raise ValueError("Master KEK is already initialized. Use unlock or rotate_passphrase.")
        kek = os.urandom(32)
        salt = os.urandom(16)
        n, r, p = 2**14, 8, 1
        wrapping_key = _derive_key_from_passphrase(passphrase, salt, n=n, r=r, p=p)
        nonce = os.urandom(12)
        aad = b"perfient-bookkeeper:master-kek:v1"
        wrapped_kek = AESGCM(wrapping_key).encrypt(nonce, kek, aad)

        doc = {
            "kek_version": 1,
            "algorithm": "AES-256-GCM",
            "kdf": {"name": "scrypt", "n": n, "r": r, "p": p, "salt_b64": _b64e(salt)},
            "wrapped_kek_b64": _b64e(wrapped_kek),
            "nonce_b64": _b64e(nonce),
            "tpm_sealed_blob": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if seal_with_tpm and self.tpm_hardware_present():
            doc["tpm_sealed_handle"] = os.environ.get("BOOKKEEPER_TPM_HANDLE", "0x81000001")

        self._write_atomic(doc)
        self._kek = kek
        self._kek_version = 1
        self._unlock_method = "passphrase_init"
        return self.status()

    def unlock_with_passphrase(self, passphrase: str) -> dict:
        if not self.is_initialized():
            raise ValueError("Master KEK is not initialized yet.")
        doc = json.loads(self.key_file.read_text(encoding="utf-8"))
        kdf_cfg = doc["kdf"]
        salt = _b64d(kdf_cfg["salt_b64"])
        wrapping_key = _derive_key_from_passphrase(
            passphrase,
            salt,
            n=int(kdf_cfg.get("n", 2**14)),
            r=int(kdf_cfg.get("r", 8)),
            p=int(kdf_cfg.get("p", 1)),
        )
        version = int(doc.get("kek_version", 1))
        aad = f"perfient-bookkeeper:master-kek:v{version}".encode("utf-8")
        try:
            kek = AESGCM(wrapping_key).decrypt(
                _b64d(doc["nonce_b64"]),
                _b64d(doc["wrapped_kek_b64"]),
                aad,
            )
        except InvalidTag as exc:
            raise ValueError("Invalid advisor recovery passphrase.") from exc

        self._kek = kek
        self._kek_version = version
        self._unlock_method = "passphrase"
        return self.status()

    def unlock_with_tpm(self) -> dict:
        """Probe Perfient Box TPM 2.0 to unseal the Master KEK without passphrase."""
        if not self.is_initialized():
            raise ValueError("Master KEK is not initialized yet.")
        if not self.tpm_hardware_present():
            raise RuntimeError(
                "TPM 2.0 hardware or tpm2_unseal utility not available on this host; unlock with advisor passphrase."
            )
        handle = os.environ.get("BOOKKEEPER_TPM_HANDLE", "0x81000001")
        proc = subprocess.run(
            ["tpm2_unseal", "-c", handle],
            capture_output=True,
            timeout=15,
            shell=False,
        )
        if proc.returncode != 0 or len(proc.stdout) != 32:
            raise RuntimeError("TPM 2.0 unseal failed; use advisor recovery passphrase.")
        self._kek = proc.stdout
        self._unlock_method = "tpm2"
        return self.status()

    def rotate_passphrase(self, old_passphrase: str, new_passphrase: str) -> dict:
        """Re-wrap the existing Master KEK under a new advisor recovery passphrase."""
        self.unlock_with_passphrase(old_passphrase)
        assert self._kek is not None
        salt = os.urandom(16)
        n, r, p = 2**14, 8, 1
        wrapping_key = _derive_key_from_passphrase(new_passphrase, salt, n=n, r=r, p=p)
        nonce = os.urandom(12)
        aad = f"perfient-bookkeeper:master-kek:v{self._kek_version}".encode("utf-8")
        wrapped_kek = AESGCM(wrapping_key).encrypt(nonce, self._kek, aad)

        doc = json.loads(self.key_file.read_text(encoding="utf-8"))
        doc["kdf"] = {"name": "scrypt", "n": n, "r": r, "p": p, "salt_b64": _b64e(salt)}
        doc["wrapped_kek_b64"] = _b64e(wrapped_kek)
        doc["nonce_b64"] = _b64e(nonce)
        doc["rotated_at"] = datetime.now(timezone.utc).isoformat()
        self._write_atomic(doc)
        return self.status()

    def lock(self) -> dict:
        self._kek = None
        self._unlock_method = None
        return self.status()

    def _require_kek(self) -> bytes:
        if self._kek is None:
            raise VaultLockedError("GoBD vault Master KEK is locked. Unlock with TPM 2.0 or advisor passphrase.")
        return self._kek

    def generate_mandant_dek(self, mandant_id: str, version: int = 1) -> tuple[bytes, str, str]:
        """Generate a fresh 256-bit DEK for a Mandant and return (dek_raw, wrapped_b64, nonce_b64)."""
        dek = os.urandom(32)
        wrapped_b64, nonce_b64 = self.wrap_mandant_dek(mandant_id, dek, version=version)
        return dek, wrapped_b64, nonce_b64

    def wrap_mandant_dek(self, mandant_id: str, dek: bytes, version: int = 1) -> tuple[str, str]:
        kek = self._require_kek()
        nonce = os.urandom(12)
        aad = f"mandant:{mandant_id}:dek:v{version}".encode("utf-8")
        wrapped = AESGCM(kek).encrypt(nonce, dek, aad)
        return _b64e(wrapped), _b64e(nonce)

    def unwrap_mandant_dek(self, mandant_id: str, wrapped_b64: str, nonce_b64: str, version: int = 1) -> bytes:
        kek = self._require_kek()
        aad = f"mandant:{mandant_id}:dek:v{version}".encode("utf-8")
        try:
            return AESGCM(kek).decrypt(_b64d(nonce_b64), _b64d(wrapped_b64), aad)
        except InvalidTag as exc:
            raise GoBDIntegrityError(f"Failed to unwrap DEK for Mandant '{mandant_id}'.") from exc

    def _write_atomic(self, doc: dict) -> None:
        tmp = self.key_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.key_file)
