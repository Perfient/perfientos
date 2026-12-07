"""
Sovereign Two-Factor Authentication (2FA) Module for Perfient Core.
Provides offline, RFC 6238 TOTP verification (compatible with Google Authenticator,
Apple Passwords, 1Password, Bitwarden, and Authy) without any external dependencies.
"""
import base64
import hashlib
import hmac
import logging
import re
import secrets
import struct
import time
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import server
from routers.auth import get_current_session_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/tfa", tags=["tfa"])


class Setup2FAResponse(BaseModel):
    secret: str
    qr_uri: str
    qr_svg: str = ""
    formatted_secret: str
    username: str


class Verify2FARequest(BaseModel):
    token: str = Field(min_length=6, max_length=6)


class Disable2FARequest(BaseModel):
    token: str | None = None
    password: str | None = None


class TfaLoginRequest(BaseModel):
    tfa_ticket: str = Field(min_length=10)
    code: str = Field(min_length=6, max_length=6)


class SSHKeyAddRequest(BaseModel):
    public_key: str = Field(min_length=15)


def _pad_base32(secret: str) -> bytes:
    """Safely decodes a Base32 string by appending required '=' padding."""
    clean_secret = re.sub(r'[^A-Z2-7]', '', secret.strip().upper())
    missing_padding = len(clean_secret) % 8
    if missing_padding:
        clean_secret += "=" * (8 - missing_padding)
    return base64.b32decode(clean_secret)


def generate_totp_token(secret: str, time_step: int = 30, timestamp: float | None = None) -> str:
    """Computes standard RFC 6238 TOTP value entirely offline using internal system clock paths."""
    key = _pad_base32(secret)
    now = time.time() if timestamp is None else timestamp
    counter = int(now / time_step)
    bytes_buffer = struct.pack(">Q", counter)

    hmac_hash = hmac.new(key, bytes_buffer, hashlib.sha1).digest()
    offset = hmac_hash[-1] & 0x0F
    code = (struct.unpack(">I", hmac_hash[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
    return f"{code:06d}"


def verify_totp_token(secret: str, token: str, time_step: int = 30, window: int = 2) -> bool:
    """Verifies a 6-digit TOTP token against secret with ±window intervals to absorb client clock drift."""
    if not secret or not token:
        return False
    token_str = token.strip()
    if len(token_str) != 6 or not token_str.isdigit():
        return False

    try:
        key = _pad_base32(secret)
    except Exception:
        return False

    now = time.time()
    current_counter = int(now / time_step)

    # Check temporal intervals: current_counter - 1, current_counter, current_counter + 1
    for step_offset in range(-window, window + 1):
        c = current_counter + step_offset
        bytes_buffer = struct.pack(">Q", c)
        hmac_hash = hmac.new(key, bytes_buffer, hashlib.sha1).digest()
        offset = hmac_hash[-1] & 0x0F
        code = (struct.unpack(">I", hmac_hash[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
        expected = f"{code:06d}"
        if hmac.compare_digest(token_str, expected):
            return True

    return False


def execute_tfa_login(tfa_ticket: str, code: str, request: Request) -> Response:
    """Completes a two-factor challenge login, issuing a verified session cookie."""
    now = time.time()

    with server._connect_auth_db() as conn:
        # Clean up any expired pending tickets older than 10 minutes
        conn.execute("DELETE FROM tfa_pending_logins WHERE expires_at < ?", (now,))

        row = conn.execute(
            "SELECT username, expires_at FROM tfa_pending_logins WHERE ticket = ?",
            (tfa_ticket.strip(),)
        ).fetchone()

        if not row or now > row["expires_at"]:
            raise HTTPException(status_code=401, detail="2FA login session expired. Please sign in again.")

        username = row["username"]

        user_row = conn.execute(
            "SELECT tfa_enabled, tfa_secret FROM box_users WHERE LOWER(username) = LOWER(?)",
            (username,)
        ).fetchone()

        if not user_row or not user_row["tfa_enabled"] or not user_row["tfa_secret"]:
            raise HTTPException(status_code=400, detail="Two-Factor Authentication is not configured for this account.")

        if not verify_totp_token(user_row["tfa_secret"], code):
            raise HTTPException(
                status_code=401,
                detail="Invalid verification code. Please check your authenticator app and try again."
            )

        # Invalidate the one-time challenge ticket
        conn.execute("DELETE FROM tfa_pending_logins WHERE ticket = ?", (tfa_ticket.strip(),))

    token, expires = server._create_session(username)
    result = JSONResponse({"ok": True, "username": username})
    result.headers.append("Set-Cookie", server._cookie_header(token, expires, request=request))
    logger.info(f"User '{username}' successfully authenticated via 2FA.")
    return result


@router.get("/status")
def get_2fa_status(user: str = Depends(get_current_session_user)):
    """Returns whether 2FA is currently active for the logged-in user profile."""
    with server._connect_auth_db() as conn:
        row = conn.execute(
            "SELECT tfa_enabled FROM box_users WHERE LOWER(username) = LOWER(?)",
            (user,)
        ).fetchone()

    is_enabled = bool(row and row["tfa_enabled"])
    return {
        "username": user,
        "tfa_enabled": is_enabled,
    }


@router.post("/enroll", response_model=Setup2FAResponse)
def initiate_2fa_enrollment(user: str = Depends(get_current_session_user)):
    """Generates a secure 160-bit Base32 secret and otpauth URI for authenticator app enrollment."""
    raw_secret = secrets.token_bytes(20)
    b32_secret = base64.b32encode(raw_secret).decode("utf-8").replace("=", "")

    # Format in readable groups of 4 characters (e.g. JBSW Y3DP EHPK 3PXP)
    formatted = " ".join([b32_secret[i:i + 4] for i in range(0, len(b32_secret), 4)])

    issuer_name = "Perfient%20Box"
    qr_uri = f"otpauth://totp/{issuer_name}:{user}?secret={b32_secret}&issuer={issuer_name}"

    with server._connect_auth_db() as conn:
        conn.execute(
            "UPDATE box_users SET temp_2fa_secret = ? WHERE LOWER(username) = LOWER(?)",
            (b32_secret, user)
        )

    logger.info(f"Initiated 2FA enrollment for user '{user}'")
    qr_svg = ""
    try:
        from routers.qr_engine import generate_qr_svg
        qr_svg = generate_qr_svg(qr_uri, size=180)
    except Exception as exc:
        logger.warning(f"Could not generate QR SVG for {user}: {exc}")

    return {
        "secret": b32_secret,
        "qr_uri": qr_uri,
        "qr_svg": qr_svg,
        "formatted_secret": formatted,
        "username": user,
    }


@router.get("/qr.svg")
def get_2fa_qr_svg(secret: str | None = None, user: str = Depends(get_current_session_user)):
    """Directly returns SVG QR code for the current user's active/pending 2FA enrollment."""
    with server._connect_auth_db() as conn:
        row = conn.execute(
            "SELECT temp_2fa_secret, tfa_secret FROM box_users WHERE LOWER(username) = LOWER(?)",
            (user,)
        ).fetchone()

        target_secret = secret.strip().replace(" ", "").upper() if secret else ""
        if not target_secret:
            target_secret = (row["temp_2fa_secret"] or row["tfa_secret"]) if row else ""

        if not target_secret:
            # Auto-generate temporary 2FA secret on-demand so QR is immediately available
            raw_secret = secrets.token_bytes(20)
            target_secret = base64.b32encode(raw_secret).decode("utf-8").replace("=", "")
            conn.execute(
                "UPDATE box_users SET temp_2fa_secret = ? WHERE LOWER(username) = LOWER(?)",
                (target_secret, user)
            )

    issuer_name = "Perfient%20Box"
    qr_uri = f"otpauth://totp/{issuer_name}:{user}?secret={target_secret}&issuer={issuer_name}"

    from routers.qr_engine import generate_qr_svg
    svg_data = generate_qr_svg(qr_uri, size=180)
    return Response(
        content=svg_data,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"}
    )


def _sync_user_ssh_2fa(username: str, secret: str) -> bool:
    """Synchronizes sovereign 2FA secret to host OS user's ~/.google_authenticator for SSH PAM."""
    import os

    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    clean_secret = secret.strip().upper()
    if not clean_secret:
        return False

    content = (
        f"{clean_secret}\n"
        f'" RATE_LIMIT 3 30\n'
        f'" WINDOW_SIZE 17\n'
        f'" DISALLOW_REUSE\n'
        f'" TOTP_AUTH\n'
    )

    target_users = {username.strip().lower()}
    if username.strip().lower() in ("admin", "perfientadmin"):
        target_users.add("admin")
        target_users.add("perfientadmin")

    synced = False
    for u in target_users:
        for home_base in ["/home", os.path.join(host_root, "home")]:
            u_home = os.path.join(home_base, u)
            if os.path.isdir(u_home):
                auth_file = os.path.join(u_home, ".google_authenticator")
                try:
                    with open(auth_file, "w", encoding="utf-8") as f:
                        f.write(content)

                    st = os.stat(u_home)
                    uid = st.st_uid
                    gid = st.st_gid
                    try:
                        import pwd
                        pw = pwd.getpwnam(u)
                        uid, gid = pw.pw_uid, pw.pw_gid
                    except Exception:
                        pass

                    if hasattr(os, "chown"):
                        try:
                            os.chown(auth_file, uid, gid)
                        except Exception:
                            pass
                    os.chmod(auth_file, 0o600)
                    synced = True
                    logger.info(f"Synchronized SSH 2FA ~/.google_authenticator for '{u}' at {auth_file}")
                except Exception as exc:
                    logger.warning(f"Could not write {auth_file}: {exc}")

    return synced


def _remove_user_ssh_2fa(username: str):
    """Removes ~/.google_authenticator when 2FA is disabled."""
    import os

    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    target_users = {username.strip().lower()}
    if username.strip().lower() in ("admin", "perfientadmin"):
        target_users.add("admin")
        target_users.add("perfientadmin")

    for u in target_users:
        for home_base in ["/home", os.path.join(host_root, "home")]:
            u_home = os.path.join(home_base, u)
            auth_file = os.path.join(u_home, ".google_authenticator")
            if os.path.isfile(auth_file):
                try:
                    os.remove(auth_file)
                    logger.info(f"Removed SSH 2FA ~/.google_authenticator for '{u}' at {auth_file}")
                except Exception as exc:
                    logger.warning(f"Could not remove {auth_file}: {exc}")


def sync_all_active_2fa_users():
    """Sync all active 2FA secrets from DB to host ~/.google_authenticator files."""
    try:
        with server._connect_auth_db() as conn:
            rows = conn.execute("SELECT username, tfa_secret FROM box_users WHERE tfa_enabled = 1 AND tfa_secret != ''").fetchall()
            for r in rows:
                _sync_user_ssh_2fa(r["username"], r["tfa_secret"])
    except Exception as exc:
        logger.debug(f"Could not auto-sync active 2FA secrets: {exc}")


def _user_has_ssh_key(username: str) -> bool:
    """Check if the user has an authorized SSH public key on the host."""
    import os
    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    target_users = {username.strip().lower()}
    if username.strip().lower() in ("admin", "perfientadmin"):
        target_users.add("admin")
        target_users.add("perfientadmin")

    for u in target_users:
        for home_base in ["/home", os.path.join(host_root, "home")]:
            auth_file = os.path.join(home_base, u, ".ssh", "authorized_keys")
            if os.path.isfile(auth_file) and os.path.getsize(auth_file) > 10:
                return True
    return False


def _get_user_ssh_keys(username: str) -> list[str]:
    """Retrieve all authorized SSH public key lines for the user."""
    import os
    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    target_users = [username.strip().lower()]
    if username.strip().lower() in ("admin", "perfientadmin"):
        target_users.extend(["perfientadmin", "admin"])

    keys = []
    for u in target_users:
        for home_base in ["/home", os.path.join(host_root, "home")]:
            auth_file = os.path.join(home_base, u, ".ssh", "authorized_keys")
            if os.path.isfile(auth_file):
                try:
                    with open(auth_file, "r", encoding="utf-8") as f:
                        for line in f:
                            stripped = line.strip()
                            if stripped and not stripped.startswith("#") and stripped not in keys:
                                keys.append(stripped)
                except Exception:
                    pass
    return keys


def _add_user_ssh_key(username: str, pubkey: str) -> bool:
    """Appends an authorized SSH public key for the user on the host."""
    import os
    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    target_users = {username.strip().lower()}
    if username.strip().lower() in ("admin", "perfientadmin"):
        target_users.add("admin")
        target_users.add("perfientadmin")

    added = False
    clean_key = pubkey.strip()
    for u in target_users:
        for home_base in ["/home", os.path.join(host_root, "home")]:
            u_home = os.path.join(home_base, u)
            if os.path.isdir(u_home):
                ssh_dir = os.path.join(u_home, ".ssh")
                auth_file = os.path.join(ssh_dir, "authorized_keys")
                try:
                    os.makedirs(ssh_dir, exist_ok=True)
                    # Read existing keys to avoid duplicates
                    existing = []
                    if os.path.isfile(auth_file):
                        with open(auth_file, "r", encoding="utf-8") as f:
                            existing = [l.strip() for l in f.readlines()]

                    if clean_key not in existing:
                        with open(auth_file, "a", encoding="utf-8") as f:
                            f.write(f"\n{clean_key}\n")

                    # Correct user ownership and mode
                    uid, gid = 1000, 1000
                    try:
                        import pwd
                        pw = pwd.getpwnam(u)
                        uid, gid = pw.pw_uid, pw.pw_gid
                    except Exception:
                        st = os.stat(u_home)
                        uid, gid = st.st_uid, st.st_gid

                    if hasattr(os, "chown") and uid != 0:
                        try:
                            os.chown(ssh_dir, uid, gid)
                            os.chown(auth_file, uid, gid)
                        except Exception:
                            pass
                    os.chmod(ssh_dir, 0o700)
                    os.chmod(auth_file, 0o600)
                    added = True
                    logger.info(f"Added SSH public key for user '{u}' at {auth_file}")
                except Exception as exc:
                    logger.warning(f"Could not add SSH public key to {auth_file}: {exc}")
    return added


def _configure_host_ssh_mode(mandate_2fa: bool):
    """Configures host OpenSSH drop-in config:
    - If mandate_2fa is True: mandates 2FA (key+TOTP or password+TOTP)
    - If mandate_2fa is False: locks down SSH to PUBLIC KEY ONLY (no passwords allowed)
    """
    import os
    import subprocess

    host_root = getattr(server, "HOST_ROOT", "/host-root" if os.path.exists("/host-root") else "/")
    conf_dir = os.path.join(host_root, "etc", "ssh", "sshd_config.d")
    # Use 00-perfient.conf so it takes highest alphabetical precedence over any 50-cloud-init.conf
    conf_file = os.path.join(conf_dir, "00-perfient.conf")
    legacy_conf = os.path.join(conf_dir, "99-perfient-2fa.conf")

    if mandate_2fa:
        content = (
            "# Perfient Box - 2FA Mandated Mode\n"
            "UsePAM yes\n"
            "PubkeyAuthentication yes\n"
            "PasswordAuthentication no\n"
            "KbdInteractiveAuthentication yes\n"
            "ChallengeResponseAuthentication yes\n"
            "AuthenticationMethods publickey,keyboard-interactive keyboard-interactive\n"
        )
    else:
        content = (
            "# Perfient Box - 2FA Disabled: Public Key ONLY Mode\n"
            "# Passwords and interactive authentication are blocked; only SSH keys allowed.\n"
            "UsePAM yes\n"
            "PubkeyAuthentication yes\n"
            "PasswordAuthentication no\n"
            "KbdInteractiveAuthentication no\n"
            "ChallengeResponseAuthentication no\n"
            "AuthenticationMethods publickey\n"
        )

    try:
        os.makedirs(conf_dir, exist_ok=True)
        if os.path.isfile(legacy_conf):
            try:
                os.remove(legacy_conf)
            except Exception:
                pass

        with open(conf_file, "w", encoding="utf-8") as f:
            f.write(content)
        os.chmod(conf_file, 0o644)
        logger.info(f"Updated host SSH configuration ({'2FA' if mandate_2fa else 'PubKey-Only'}) at {conf_file}")

        # Check syntax and reload SSH daemon on host
        if os.path.isdir(host_root) and host_root != "/":
            res = subprocess.run(["chroot", host_root, "sshd", "-t"], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                subprocess.run(["chroot", host_root, "systemctl", "reload", "ssh"], capture_output=True, timeout=5)
                subprocess.run(["chroot", host_root, "systemctl", "reload", "sshd"], capture_output=True, timeout=5)
                logger.info("Reloaded host SSH daemon successfully.")
            else:
                logger.warning(f"sshd -t syntax check reported: {res.stderr}")
    except Exception as exc:
        logger.warning(f"Could not update host SSH configuration: {exc}")


@router.post("/verify")
def confirm_and_activate_2fa(req: Verify2FARequest, user: str = Depends(get_current_session_user)):
    """Validates the client's submitted 6-digit code to permanently activate 2FA on the account."""
    with server._connect_auth_db() as conn:
        row = conn.execute(
            "SELECT temp_2fa_secret FROM box_users WHERE LOWER(username) = LOWER(?)",
            (user,)
        ).fetchone()

    if not row or not row["temp_2fa_secret"]:
        raise HTTPException(status_code=400, detail="No active 2FA enrollment setup session found. Please start setup again.")

    target_secret = row["temp_2fa_secret"]

    if not verify_totp_token(target_secret, req.token):
        raise HTTPException(
            status_code=401,
            detail="Invalid 6-digit verification code. Please check that your device clock is accurate and try again."
        )

    with server._connect_auth_db() as conn:
        conn.execute(
            "UPDATE box_users SET tfa_secret = ?, temp_2fa_secret = '', tfa_enabled = 1 WHERE LOWER(username) = LOWER(?)",
            (target_secret, user)
        )

    # Automatically synchronize 2FA secret to host OS user account for SSH PAM
    _sync_user_ssh_2fa(user, target_secret)
    _configure_host_ssh_mode(mandate_2fa=True)

    logger.info(f"User '{user}' successfully activated Two-Factor Authentication.")
    return {
        "status": "success",
        "tfa_enabled": True,
        "message": "Two-Factor Authentication is now active on your account.",
    }


@router.post("/disable")
def disable_2fa(req: Disable2FARequest, request: Request, user: str = Depends(get_current_session_user)):
    """Disables 2FA after confirming the user's password or current authenticator code."""
    with server._connect_auth_db() as conn:
        row = conn.execute(
            "SELECT tfa_enabled, tfa_secret FROM box_users WHERE LOWER(username) = LOWER(?)",
            (user,)
        ).fetchone()

    if not row or not row["tfa_enabled"]:
        return {"status": "success", "tfa_enabled": False, "message": "Two-Factor Authentication is already disabled."}

    confirmed = False

    # 1. Check with TOTP token if supplied
    if req.token and verify_totp_token(row["tfa_secret"], req.token):
        confirmed = True

    # 2. Check with account password if supplied
    if not confirmed and req.password and server._pam_authenticate(user, req.password):
        confirmed = True

    if not confirmed:
        raise HTTPException(status_code=401, detail="Authentication required to disable 2FA. Provide your password or valid 2FA code.")

    with server._connect_auth_db() as conn:
        conn.execute(
            "UPDATE box_users SET tfa_enabled = 0, tfa_secret = '', temp_2fa_secret = '' WHERE LOWER(username) = LOWER(?)",
            (user,)
        )

    # Remove host OS user's ~/.google_authenticator
    _remove_user_ssh_2fa(user)
    # When 2FA is disabled, lock SSH strictly to Public Key ONLY
    _configure_host_ssh_mode(mandate_2fa=False)

    has_key = _user_has_ssh_key(user)
    logger.info(f"User '{user}' disabled Two-Factor Authentication. SSH locked to publickey only.")
    return {
        "status": "success",
        "tfa_enabled": False,
        "ssh_mode": "publickey_only",
        "has_ssh_key": has_key,
        "message": "Two-Factor Authentication has been disabled. SSH access is now restricted strictly to SSH keys.",
    }


@router.get("/ssh-keys")
def get_user_ssh_keys_endpoint(user: str = Depends(get_current_session_user)):
    """Returns active SSH public keys and current SSH auth mode."""
    keys = _get_user_ssh_keys(user)
    return {
        "username": user,
        "keys": keys,
        "has_keys": len(keys) > 0,
    }


@router.post("/ssh-keys")
def add_user_ssh_key_endpoint(req: SSHKeyAddRequest, user: str = Depends(get_current_session_user)):
    """Registers an authorized SSH public key for the user."""
    pub = req.public_key.strip()
    valid_prefixes = ("ssh-rsa", "ssh-ed25519", "ecdsa-sha2-", "sk-ssh-ed25519", "sk-ecdsa-sha2-")
    if not any(pub.startswith(prefix) for prefix in valid_prefixes):
        raise HTTPException(status_code=400, detail="Invalid SSH public key format. Must start with ssh-ed25519, ssh-rsa, or ecdsa-sha2-")

    success = _add_user_ssh_key(user, pub)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to save SSH public key.")
    return {"status": "success", "message": "SSH public key registered successfully."}


@router.post("/sync-ssh")
def sync_ssh_2fa_endpoint(user: str = Depends(get_current_session_user)):
    """Explicitly triggers synchronization of active 2FA secret to host SSH ~/.google_authenticator."""
    with server._connect_auth_db() as conn:
        row = conn.execute(
            "SELECT tfa_enabled, tfa_secret FROM box_users WHERE LOWER(username) = LOWER(?)",
            (user,)
        ).fetchone()

    if not row or not row["tfa_enabled"] or not row["tfa_secret"]:
        raise HTTPException(status_code=400, detail="2FA is not active on this account.")

    success = _sync_user_ssh_2fa(user, row["tfa_secret"])
    return {"status": "success", "synced": success, "message": "SSH 2FA configuration synchronized."}


@router.post("/login")
def tfa_login_endpoint(req: TfaLoginRequest, request: Request):
    """Public endpoint to verify second factor during sign-in using challenge ticket."""
    return execute_tfa_login(req.tfa_ticket, req.code, request)


# Sync any active 2FA credentials on module load
try:
    sync_all_active_2fa_users()
except Exception:
    pass
