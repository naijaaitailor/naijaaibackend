"""Same-origin browser shell and cookie-backed refresh session for admins."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, SecretStr, Field
from sqlalchemy.orm import Session

from app.core.admin_permissions import admin_role, has_admin_permission
from app.core.config import settings
from app.core.database import get_db
from app.core.security import hash_token
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.services.auth_service import login_user, logout, normalize_phone, refresh_session
from app.services.platform_service import audit_admin_action


router = APIRouter(include_in_schema=False)
ASSET_DIR = Path(__file__).parent / "static" / "admin"
REFRESH_COOKIE = "naija_admin_session"
CSRF_COOKIE = "naija_admin_csrf"


class AdminLoginInput(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    password: SecretStr


def _secure_cookie() -> bool:
    return settings.ENVIRONMENT == "production" or (settings.RAILWAY_ENVIRONMENT or "").lower() == "production" or not settings.DEBUG


def _csrf_signature(nonce: str) -> str:
    return hmac.new(
        settings.JWT_SECRET_KEY.encode(),
        ("naija-admin-csrf-v1:" + nonce).encode(),
        hashlib.sha256,
    ).hexdigest()


def _new_csrf_token() -> str:
    nonce = secrets.token_urlsafe(32)
    return nonce + "." + _csrf_signature(nonce)


def _valid_csrf_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    nonce, signature = token.rsplit(".", 1)
    if not nonce or not signature:
        return False
    return hmac.compare_digest(signature, _csrf_signature(nonce))


def _require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    if not origin or not host:
        raise HTTPException(403, "Same-origin admin request required.")
    parsed = urlsplit(origin)
    allowed_schemes = {"https"} if _secure_cookie() else {"http", "https"}
    if (
        parsed.scheme not in allowed_schemes
        or parsed.netloc.lower() != host.lower()
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise HTTPException(403, "Same-origin admin request required.")


def _require_csrf(request: Request) -> None:
    cookie_value = request.cookies.get(CSRF_COOKIE)
    header_value = request.headers.get("x-csrf-token")
    if (
        not cookie_value
        or not header_value
        or not hmac.compare_digest(cookie_value, header_value)
        or not _valid_csrf_token(cookie_value)
    ):
        raise HTTPException(403, "Admin session security check failed. Reload and try again.")


def _set_session_cookies(response: Response, refresh_token: str, csrf_token: str) -> None:
    secure = _secure_cookie()
    max_age = settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60
    response.set_cookie(
        REFRESH_COOKIE, refresh_token, max_age=max_age, path="/admin",
        secure=secure, httponly=True, samesite="strict",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf_token, max_age=max_age, path="/admin",
        secure=secure, httponly=True, samesite="strict",
    )


def _clear_session_cookies(response: Response) -> None:
    secure = _secure_cookie()
    for name in (REFRESH_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/admin", secure=secure, httponly=True, samesite="strict")


def _session_user(request: Request, db: Session) -> User | None:
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        return None
    row = db.query(RefreshToken).filter(
        RefreshToken.token_hash == hash_token(raw),
        RefreshToken.revoked_at.is_(None),
    ).first()
    if row is None:
        return None
    expiry = row.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= datetime.now(timezone.utc):
        return None
    user = db.query(User).filter_by(id=row.user_id, is_active=True).first()
    if user is None or not has_admin_permission(user, "dashboard:read"):
        return None
    return user


def _private_html(filename: str) -> FileResponse:
    path = ASSET_DIR / filename
    return FileResponse(
        path,
        media_type="text/html",
        headers={
            "Cache-Control": "no-store, max-age=0",
            "Pragma": "no-cache",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
        },
    )


@router.get("/admin")
def admin_root(request: Request, db: Session = Depends(get_db)):
    destination = "/admin/dashboard" if _session_user(request, db) else "/admin/login"
    return RedirectResponse(destination, status_code=303, headers={"Cache-Control": "no-store"})


@router.get("/admin/login")
def admin_login_page(request: Request, db: Session = Depends(get_db)):
    if _session_user(request, db):
        return RedirectResponse("/admin/dashboard", status_code=303, headers={"Cache-Control": "no-store"})
    return _private_html("login.html")


@router.get("/admin/dashboard")
def admin_dashboard_page(request: Request, db: Session = Depends(get_db)):
    if _session_user(request, db) is None:
        return RedirectResponse("/admin/login?reason=session", status_code=303, headers={"Cache-Control": "no-store"})
    return _private_html("dashboard.html")


@router.get("/admin/session/csrf")
def admin_csrf(request: Request):
    token = request.cookies.get(CSRF_COOKIE)
    if not _valid_csrf_token(token):
        token = _new_csrf_token()
    response = JSONResponse({"csrf_token": token}, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        CSRF_COOKIE, token, max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path="/admin", secure=_secure_cookie(), httponly=True, samesite="strict",
    )
    return response


@router.post("/admin/session/login")
def admin_session_login(payload: AdminLoginInput, request: Request, db: Session = Depends(get_db)):
    _require_same_origin(request)
    phone = normalize_phone(payload.phone_number)
    from app.core.rate_limit import enforce_subject_limit
    from app.core.config import settings as app_settings

    client_ip = request.client.host if request.client else "unknown"
    if app_settings.RATE_LIMIT_TRUST_PROXY_HEADERS:
        client_ip = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip() or client_ip
    enforce_subject_limit("admin-login-ip", client_ip, limit=5, window_seconds=900)
    enforce_subject_limit(
        "admin-login-phone", phone,
        limit=app_settings.RATE_LIMIT_LOGIN_PHONE_PER_15_MINUTES,
        window_seconds=900,
    )

    user, access_token, raw_refresh = login_user(db, phone, payload.password.get_secret_value())
    if not has_admin_permission(user, "dashboard:read"):
        logout(db, raw_refresh)
        raise HTTPException(403, "This account does not have administrator access.")

    audit_admin_action(db, user.id, "admin.login.succeeded", "admin_session", details={"portal": "browser"})
    db.commit()
    csrf = _new_csrf_token()
    response = JSONResponse({
        "access_token": access_token,
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "admin": {"id": user.id, "phone_number": user.phone_number, "role": admin_role(user)},
        "csrf_token": csrf,
    }, headers={"Cache-Control": "no-store"})
    _set_session_cookies(response, raw_refresh, csrf)
    return response


@router.post("/admin/session/refresh")
def admin_session_refresh(request: Request, db: Session = Depends(get_db)):
    try:
        _require_same_origin(request)
        _require_csrf(request)
        raw_refresh = request.cookies.get(REFRESH_COOKIE)
        if not raw_refresh:
            raise HTTPException(401, "Administrator session has expired.")
        user, access_token, next_refresh = refresh_session(db, raw_refresh)
        if not has_admin_permission(user, "dashboard:read"):
            logout(db, next_refresh)
            raise HTTPException(401, "Administrator session is unavailable.")
        csrf = _new_csrf_token()
        response = JSONResponse({
            "access_token": access_token,
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "admin": {"id": user.id, "phone_number": user.phone_number, "role": admin_role(user)},
            "csrf_token": csrf,
        }, headers={"Cache-Control": "no-store"})
        _set_session_cookies(response, next_refresh, csrf)
        return response
    except HTTPException as exc:
        response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers={"Cache-Control": "no-store"})
        _clear_session_cookies(response)
        return response


@router.post("/admin/session/logout")
def admin_session_logout(request: Request, db: Session = Depends(get_db)):
    _require_same_origin(request)
    _require_csrf(request)
    raw_refresh = request.cookies.get(REFRESH_COOKIE)
    if raw_refresh:
        active = db.query(RefreshToken).filter(
            RefreshToken.token_hash == hash_token(raw_refresh),
            RefreshToken.revoked_at.is_(None),
        ).first()
        actor_id = active.user_id if active else None
        logout(db, raw_refresh)
        if actor_id:
            actor = db.query(User).filter(User.id == actor_id, User.is_admin.is_(True)).first()
            if actor:
                audit_admin_action(db, actor.id, "admin.logout", "admin_session", details={"portal": "browser"})
                db.commit()
    response = JSONResponse({"message": "Logged out."}, headers={"Cache-Control": "no-store"})
    _clear_session_cookies(response)
    return response
