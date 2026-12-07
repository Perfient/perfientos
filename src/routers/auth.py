"""
Authentication and session management router for Perfient Core.
"""
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import server

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str
    tfa_code: str | None = None


class TfaLoginRequest(BaseModel):
    tfa_ticket: str
    code: str


class SetupRequest(BaseModel):
    username: str
    password: str


@router.get('/status')
def auth_status(request: Request, response: Response):
    """Whether the box needs first-run setup, and whether the caller is logged in."""
    response.headers["Cache-Control"] = "no-store, private"
    token = request.cookies.get("perfient_session", "")
    return {
        "needs_setup": not server._has_box_user(),
        "allow_creation": server.ALLOW_USER_CREATION,
        "authenticated": bool(server._user_from_token(token)),
    }


@router.post('/setup')
def auth_setup(req: SetupRequest, request: Request):
    """First-run: create the first Ubuntu user and log them in."""
    if server._has_box_user() or not server.ALLOW_USER_CREATION:
        raise HTTPException(status_code=403, detail="Setup is already complete.")
    ok, error = server._create_os_user(req.username, req.password)
    if not ok:
        raise HTTPException(status_code=400, detail=error or "Could not create user.")
    with server._connect_auth_db() as connection:
        connection.execute("INSERT INTO box_users (username, created_at) VALUES (?, ?)",
                           (req.username, server.time.time()))
    token, expires = server._create_session(req.username)
    result = JSONResponse({"ok": True, "username": req.username})
    result.headers.append("Set-Cookie", server._cookie_header(token, expires, request=request))
    return result


@router.post('/login')
def auth_login(req: LoginRequest, request: Request):
    if not server._has_box_user():
        raise HTTPException(status_code=428, detail="Box setup required.")
    if server.AUTH_ALLOWED_USERS and req.username not in server.AUTH_ALLOWED_USERS:
        raise HTTPException(status_code=403, detail="This account is not allowed on this box.")

    username = req.username.strip()

    # Verify that the user is an active registered box user or administrative account
    is_registered = False
    try:
        with server._connect_auth_db() as connection:
            row = connection.execute(
                "SELECT 1 FROM box_users WHERE LOWER(username) = LOWER(?)", (username,)
            ).fetchone()
            if row:
                is_registered = True
    except Exception as exc:
        server.logger.warning(f"Error querying box_users for login verification: {exc}")

    admins = {"root", "admin"}
    if not is_registered and username.lower() not in admins:
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    if not server._pam_authenticate(username, req.password):
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    # Check if Two-Factor Authentication (2FA) is enabled for this account
    try:
        with server._connect_auth_db() as connection:
            user_row = connection.execute(
                "SELECT tfa_enabled, tfa_secret FROM box_users WHERE LOWER(username) = LOWER(?)", (username,)
            ).fetchone()
            if user_row and user_row["tfa_enabled"] and user_row["tfa_secret"]:
                tfa_secret = user_row["tfa_secret"]
                if req.tfa_code:
                    from routers.tfa import verify_totp_token
                    if not verify_totp_token(tfa_secret, req.tfa_code):
                        raise HTTPException(status_code=401, detail="Invalid 2FA verification code.")
                else:
                    import secrets
                    tfa_ticket = secrets.token_urlsafe(32)
                    now = server.time.time()
                    connection.execute(
                        "INSERT INTO tfa_pending_logins (ticket, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                        (tfa_ticket, username, now, now + 300)
                    )
                    return JSONResponse({
                        "ok": True,
                        "tfa_required": True,
                        "tfa_ticket": tfa_ticket,
                        "username": username
                    })
    except HTTPException:
        raise
    except Exception as exc:
        server.logger.warning(f"Error checking 2FA state: {exc}")

    token, expires = server._create_session(username)
    result = JSONResponse({"ok": True, "username": username})
    result.headers.append("Set-Cookie", server._cookie_header(token, expires, request=request))
    return result


@router.post('/tfa/login')
def auth_tfa_login(req: TfaLoginRequest, request: Request):
    """Complete 2FA login verification using single-use challenge ticket."""
    from routers.tfa import execute_tfa_login
    return execute_tfa_login(req.tfa_ticket, req.code, request)


@router.post('/logout')
def auth_logout(request: Request):
    token = request.cookies.get("perfient_session")
    if token:
        server._delete_session(token)
    result = JSONResponse({"ok": True})
    secure = "; Secure" if server._is_cookie_secure(request) else ""
    result.headers.append("Set-Cookie",
        f"perfient_session=; Path=/; HttpOnly; SameSite=Lax; Expires=Thu, 01 Jan 1970 00:00:00 GMT{secure}")
    return result


@router.get('/verify')
def auth_verify(request: Request):
    """nginx auth_request hook: 200 when the session is valid, 401 otherwise."""
    token = request.cookies.get("perfient_session")
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if server._user_from_token(token):
        return Response(status_code=200)
    raise HTTPException(status_code=401, detail="Authentication required.")


def get_current_session_user(request: Request) -> str:
    """Dependency for endpoints requiring an authenticated dashboard session."""
    return server._require_app_hub_session(request)
