"""Sitzung: JWT in einem HttpOnly-Cookie. Ein Token im localStorage könnte jedes
eingeschleuste Skript mitnehmen, dieses Cookie nicht."""
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import User

settings = get_settings()

SESSION_COOKIE = "clok_session"


def start_session(response: Response, user: User) -> None:
    lifetime = timedelta(minutes=settings.access_token_expire_minutes)
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        # iat mit Bruchteilen: sonst gälte eine Anmeldung in derselben Sekunde als älter.
        {"sub": str(user.id), "iat": now.timestamp(), "exp": now + lifetime},
        settings.secret_key, algorithm=settings.jwt_algorithm,
    )
    response.set_cookie(
        SESSION_COOKIE, token, max_age=int(lifetime.total_seconds()),
        httponly=True, secure=settings.secure_cookies, samesite="lax", path="/",
    )


def end_session(response: Response) -> None:
    response.delete_cookie(
        SESSION_COOKIE, httponly=True, secure=settings.secure_cookies, samesite="lax", path="/",
    )


async def check_origin(request: Request, call_next):
    """Das Cookie schickt der Browser von selbst mit. SameSite=Lax hält fremde
    Seiten ab, aber nicht die Nachbarn unter derselben Hauptdomain – deshalb
    dürfen schreibende Anfragen nur von der eigenen Adresse kommen."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None:
        if origin != settings.app_base_url.rstrip("/"):
            return JSONResponse(
                {"detail": "Anfrage von einer fremden Seite (APP_BASE_URL prüfen)."},
                status_code=403,
            )
    return await call_next(request)


def may_sign_in(user: User) -> bool:
    return user.is_active and user.offboarded_at is None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    not_signed_in = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Nicht angemeldet.")
    try:
        payload = jwt.decode(
            request.cookies.get(SESSION_COOKIE, ""),
            settings.secret_key, algorithms=[settings.jwt_algorithm],
        )
        user = db.get(User, int(payload["sub"]))
        signed_in_at = float(payload["iat"])
    except (JWTError, KeyError, TypeError, ValueError):
        raise not_signed_in
    if user is None or not user.is_active:
        raise not_signed_in
    since = user.sessions_valid_from  # naive UTC
    if since is not None and signed_in_at < since.replace(tzinfo=timezone.utc).timestamp():
        raise not_signed_in
    return user
