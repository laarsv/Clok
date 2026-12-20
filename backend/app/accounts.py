"""Konto zu einer Mail-Adresse. Die Adresse ist der Login, deshalb vergleicht
jede Stelle ohne Groß-/Kleinschreibung: sonst entstünde neben „Anna@x.de" ein
zweites Konto „anna@x.de"."""
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.login_codes import normalize_email
from app.models import User


def account_for(db: Session, email: str) -> Optional[User]:
    return (
        db.query(User)
        .filter(func.lower(User.email) == email.strip().lower())
        .order_by(User.id)
        .first()
    )


def free_email(db: Session, raw: str, own_id: Optional[int] = None) -> str:
    """Vereinheitlichte Adresse für ein neues oder geändertes Konto. 422 bei
    einer Adresse, an die kein Code ginge, 409 wenn sie vergeben ist."""
    email = normalize_email(raw)
    if email is None:
        raise HTTPException(status_code=422, detail="Diese E-Mail-Adresse geht hier nicht.")
    other = account_for(db, email)
    if other is not None and other.id != own_id:
        raise HTTPException(status_code=409, detail="E-Mail bereits vergeben.")
    return email
