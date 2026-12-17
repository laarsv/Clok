"""Passkeys (WebAuthn): Anmelden mit Fingerabdruck, Gesicht oder Geräte-PIN, ohne
E-Mail-Eingabe.

Die Prüfung macht py_webauthn. Der Passkey ist der einzige Faktor, deshalb ist
die Nutzerprüfung Pflicht. Challenges liegen im Speicher (ein uvicorn-Prozess,
siehe Dockerfile), gelten 5 Minuten und genau einmal. Die RP-ID ist der Hostname
aus APP_BASE_URL: ein Wechsel der Domain macht alle Passkeys unbrauchbar.
"""

import hashlib
import json
import secrets
import threading
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.auth import get_current_user, may_sign_in, start_session
from app.config import get_settings
from app.database import get_db
from app.login_codes import client_ip, network
from app.models import Passkey, User
from app.schemas import UserOut

MAX_PASSKEYS = 10
VALID_FOR = timedelta(minutes=5)
MAX_OPEN_PER_NETWORK = 30
MAX_OPEN_LOGINS = 1000  # insgesamt: der Start ist öffentlich und belegt Speicher
TOO_MANY = "Zu viele Passkey-Versuche. Melde dich mit einem Code an oder warte ein paar Minuten."
FAILED = "Der Passkey passt zu keinem Konto. Melde dich mit einem Code an."

router = APIRouter(prefix="/api/passkeys", tags=["passkeys"])


class Challenges:
    def __init__(self) -> None:
        self._open: dict[str, tuple[bytes, Optional[int], str, datetime]] = {}
        self._lock = threading.Lock()

    def remember(self, challenge: bytes, user_id: Optional[int], ip: str) -> str:
        key, now, net = secrets.token_urlsafe(24), datetime.utcnow(), network(ip)
        with self._lock:
            self._open = {k: e for k, e in self._open.items() if e[3] > now}
            if sum(e[2] == net for e in self._open.values()) >= MAX_OPEN_PER_NETWORK:
                raise HTTPException(status_code=429, detail=TOO_MANY)
            # Nur Anmeldungen zählen: Einrichten verlangt eine Sitzung und bleibt
            # auch dann möglich.
            if user_id is None and sum(
                    e[1] is None for e in self._open.values()) >= MAX_OPEN_LOGINS:
                raise HTTPException(status_code=429, detail=TOO_MANY)
            self._open[key] = (challenge, user_id, net, now + VALID_FOR)
        return key

    def take(self, key: str, user_id: Optional[int]) -> bytes:
        """Genau einmal. Beim Einrichten gehört die Challenge zum angemeldeten
        Konto."""
        with self._lock:
            entry = self._open.pop(key, None)
        if entry is None or entry[3] < datetime.utcnow() or entry[1] != user_id:
            raise HTTPException(status_code=400, detail="Das hat zu lange gedauert. Versuch es noch einmal.")
        return entry[0]


challenges = Challenges()


def _origin() -> str:
    return get_settings().app_base_url.rstrip("/")


def _rp_id() -> str:
    return urlsplit(_origin()).hostname or "localhost"


class CredentialIn(BaseModel):
    challenge_id: str = Field(max_length=100)
    credential: dict


class PasskeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    created_at: datetime
    last_used_at: Optional[datetime] = None


# ---- Verwalten (angemeldet) -------------------------------------------------------

def _own(db: Session, user: User) -> list[Passkey]:
    return db.query(Passkey).filter(Passkey.user_id == user.id).order_by(Passkey.id).all()


@router.get("", response_model=list[PasskeyOut])
def list_own(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[PasskeyOut]:
    return [PasskeyOut.model_validate(p) for p in _own(db, user)]


@router.post("/register/options")
def register_options(
    request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> dict:
    known = _own(db, user)
    if len(known) >= MAX_PASSKEYS:
        raise HTTPException(status_code=409, detail="Mehr als zehn Passkeys gehen nicht. Entferne zuerst einen alten.")
    options = generate_registration_options(
        rp_id=_rp_id(),
        rp_name="vrwb_clok",
        user_id=hashlib.sha256(f"clok:{user.id}".encode()).digest(),
        user_name=user.email,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.credential_id)) for p in known
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,  # auffindbar: ohne E-Mail-Eingabe
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    return {
        "challenge_id": challenges.remember(options.challenge, user.id, client_ip(request)),
        "options": json.loads(options_to_json(options)),
    }


@router.post("/register", response_model=PasskeyOut, status_code=201)
def register(
    body: CredentialIn, user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> PasskeyOut:
    challenge = challenges.take(body.challenge_id, user.id)
    try:
        ok = verify_registration_response(
            credential=body.credential, expected_challenge=challenge,
            expected_rp_id=_rp_id(), expected_origin=_origin(), require_user_verification=True,
        )
    except Exception:  # auch kaputtes JSON oder Base64: dieselbe Antwort
        raise HTTPException(status_code=400, detail=FAILED)
    count = len(_own(db, user))
    if count >= MAX_PASSKEYS:
        raise HTTPException(status_code=409, detail="Mehr als zehn Passkeys gehen nicht. Entferne zuerst einen alten.")
    row = Passkey(
        user_id=user.id, name=f"Passkey {count + 1}",
        credential_id=bytes_to_base64url(ok.credential_id),
        public_key=ok.credential_public_key, sign_count=ok.sign_count,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Diesen Passkey gibt es schon.")
    return PasskeyOut.model_validate(row)


@router.delete("/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(
    passkey_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> None:
    row = db.get(Passkey, passkey_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Passkey nicht gefunden.")
    db.delete(row)  # keine Kind-Tabellen
    db.commit()
    return None


# ---- Anmelden (öffentlich) --------------------------------------------------------

@router.post("/login/options")
def login_options(request: Request) -> dict:
    options = generate_authentication_options(
        rp_id=_rp_id(), user_verification=UserVerificationRequirement.REQUIRED)
    return {
        "challenge_id": challenges.remember(options.challenge, None, client_ip(request)),
        "options": json.loads(options_to_json(options)),
    }


@router.post("/login", response_model=UserOut)
def login(body: CredentialIn, response: Response, db: Session = Depends(get_db)) -> UserOut:
    challenge = challenges.take(body.challenge_id, None)
    row = db.query(Passkey).filter(
        Passkey.credential_id == str(body.credential.get("id", ""))).first()
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None or not may_sign_in(user):
        raise HTTPException(status_code=400, detail=FAILED)
    try:
        ok = verify_authentication_response(
            credential=body.credential, expected_challenge=challenge,
            expected_rp_id=_rp_id(), expected_origin=_origin(),
            credential_public_key=row.public_key, credential_current_sign_count=row.sign_count,
            require_user_verification=True,
        )
    except Exception:
        raise HTTPException(status_code=400, detail=FAILED)
    row.sign_count = ok.new_sign_count
    row.last_used_at = datetime.utcnow()
    db.commit()
    start_session(response, user)
    return UserOut.model_validate(user)
