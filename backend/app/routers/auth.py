"""Auth router: Anmeldung per Mail-Code + self-service profile."""
import logging
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app import login_codes
from app.accounts import account_for, free_email
from app.auth import end_session, get_current_user, may_sign_in, start_session
from app.config import get_settings
from app.database import get_db
from app.models import Role, User
from app.notifications import brevo
from app.notifications.service import render_template
from app.permissions import require_active_user, require_role
from app.schemas import UserOut, UserUpdate

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# So lange dauert die Antwort mindestens. Nur bekannte Adressen bekommen eine
# Mail, und deren Versand braucht Zeit – ohne Mindestdauer verriete die Stoppuhr,
# wer ein Konto hat.
MIN_DURATION_SECONDS = 1.2


class CodeRequestIn(BaseModel):
    email: str = Field(max_length=320)


class CodeRequestOut(BaseModel):
    id: str
    expires_in: int


class CodeRedeemIn(BaseModel):
    id: str = Field(max_length=100)
    code: str = Field(max_length=20)


def _send_code(email: str, code: str) -> None:
    """Wirft, wenn die Mail nicht rausgeht: wer auf einen Code wartet, muss den
    Ausfall sehen."""
    settings = get_settings()
    if settings.email_dev_mode and settings.secure_cookies:
        raise RuntimeError("BREVO_API_KEY fehlt")  # nie einen Code ins Live-Log schreiben
    subject = "Dein Code für vrwb_clok"
    text, html = render_template("login_code", {
        "subject": subject, "code": code,
        "valid_minutes": int(login_codes.VALID_FOR.total_seconds() // 60),
    })
    result = brevo.send(to=email, subject=subject, html=html, text=text)
    if not result.ok:
        raise RuntimeError(result.error_name)


@router.post("/code/request", response_model=CodeRequestOut)
def request_code(payload: CodeRequestIn, request: Request, db: Session = Depends(get_db)):
    """Code für ein vorhandenes, aktives Konto. Jede andere Adresse bekommt
    dieselbe Antwort, aber keine Mail – sonst wäre der Endpoint ein Verzeichnis
    aller Nutzer. Der Versand läuft in der Anfrage, nicht im Hintergrund."""
    started = time.monotonic()
    email = login_codes.normalize_email(payload.email)
    if email is None:
        raise HTTPException(status_code=422, detail="Diese E-Mail-Adresse stimmt nicht.")
    engine = db.get_bind()
    try:
        code_id, code = login_codes.create(engine, email, login_codes.client_ip(request))
    except login_codes.TooManyCodes:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Codes in kurzer Zeit. Versuch es in einer Stunde noch einmal.",
        )
    user = account_for(db, email)
    if user is not None and may_sign_in(user):
        try:
            _send_code(email, code)
        except Exception as exc:  # noqa: BLE001
            login_codes.discard(engine, code_id)
            log.error("Anmelde-Code nicht gesendet: %s", exc)
            raise HTTPException(
                status_code=502,
                detail="Die Mail ließ sich gerade nicht verschicken. Versuch es gleich noch "
                       "einmal oder nimm deinen Passkey oder Google.",
            )
    time.sleep(max(0.0, MIN_DURATION_SECONDS - (time.monotonic() - started)))
    return CodeRequestOut(
        id=code_id, expires_in=int(login_codes.VALID_FOR.total_seconds()))


@router.post("/code/redeem", response_model=UserOut)
def redeem_code(payload: CodeRedeemIn, response: Response, db: Session = Depends(get_db)):
    email = login_codes.redeem(db.get_bind(), payload.id, payload.code)
    user = account_for(db, email) if email else None
    if user is None or not may_sign_in(user):
        raise HTTPException(
            status_code=400, detail="Der Code stimmt nicht oder ist abgelaufen.")
    start_session(response, user)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    end_session(response)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


# Whitelist je Rolle: was darf ein User an seinem eigenen Datensatz
# ändern? Beschäftigungs- und vertragliche Felder (hire_date,
# federal_state, weekly_hours, billing_mode, hourly_rate_eur, supervisor,
# work_days, …) sind absichtlich NICHT enthalten – die laufen über den
# Vertragsverlauf bzw. den Arbeitgeber.
_EMPLOYEE_SELF_EDITABLE = frozenset({
    # Identität & Kontakt
    "full_name", "email", "phone", "date_of_birth",
    # Privatanschrift
    "address_line1", "address_line2", "postal_code", "city", "country",
    # Lohn-relevante Stammdaten + Notfall
    "social_security_number", "iban",
    "emergency_contact_name", "emergency_contact_phone",
})
_EMPLOYER_SELF_EDITABLE = frozenset({
    # Identität & Kontakt
    "full_name", "email", "phone", "date_of_birth",
    # Firma + HR-Ansprechpartner
    "company_name", "company_address_line1", "company_address_line2",
    "company_postal_code", "company_city", "company_country",
    "hr_contact_name", "hr_contact_email", "hr_contact_phone",
})
_ADMIN_SELF_EDITABLE = frozenset({
    "full_name", "email", "phone", "date_of_birth",
})


def _self_edit_whitelist(role: Role) -> frozenset[str]:
    if role == Role.EMPLOYEE:
        return _EMPLOYEE_SELF_EDITABLE
    if role == Role.EMPLOYER:
        return _EMPLOYER_SELF_EDITABLE
    return _ADMIN_SELF_EDITABLE


@router.patch("/me", response_model=UserOut)
def update_me(
    payload: UserUpdate,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
):
    incoming = payload.model_dump(exclude_unset=True)
    allowed = _self_edit_whitelist(user.role)
    forbidden = sorted(f for f in incoming if f not in allowed)
    if forbidden:
        # Fail-loud: das Frontend zeigt diese Felder dem User gar nicht
        # erst zum Bearbeiten an. Wenn ein direkter API-Call sie doch
        # mitschickt, soll er klar abgewiesen werden – kein stilles
        # Verschlucken, sonst entstehen schwer auffindbare Bugs.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Diese Felder darfst du nicht selbst ändern, "
                "sondern nur über deinen Arbeitgeber bzw. den "
                f"Vertragsverlauf: {', '.join(forbidden)}."
            ),
        )

    if "email" in incoming:
        incoming["email"] = free_email(db, incoming["email"] or "", own_id=user.id)
    for field, value in incoming.items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return user


class TestEmailOut(BaseModel):
    dev_mode: bool
    success: bool
    sent_to: EmailStr
    from_address: str
    message_id: Optional[str] = None
    status_code: Optional[int] = None
    error_name: Optional[str] = None
    error_message: Optional[str] = None


@router.post("/test-email", response_model=TestEmailOut)
def send_test_email(
    user: User = Depends(require_role(Role.ADMIN, Role.EMPLOYER)),
):
    """Schickt eine Test-Mail an die eigene Adresse, durchläuft die echte
    Brevo-Pipeline. Verrät, ob das System gerade im Dev-Modus läuft
    oder live versendet."""
    settings = get_settings()
    first_name = (user.full_name or user.username).split()[0]
    text = (
        f"Hi {first_name},\n\n"
        f"das ist eine Test-Mail von deinem Clok-System.\n"
        f"Wenn du sie liest, ist der Mailversand richtig konfiguriert.\n\n"
        f"Absender: {settings.email_from}\n"
        f"App-URL: {settings.app_base_url}\n\n"
        f"– Clok\n"
    )
    html = (
        f"<p>Hi {first_name},</p>"
        f"<p>das ist eine Test-Mail von deinem Clok-System. "
        f"Wenn du sie liest, ist der Mailversand richtig konfiguriert.</p>"
        f"<p style='color:#888;font-size:14px;'>"
        f"Absender: <code>{settings.email_from}</code><br>"
        f"App-URL: <code>{settings.app_base_url}</code></p>"
        f"<p>– Clok</p>"
    )
    result = brevo.send(
        to=user.email,
        subject="Clok – Test-Mail",
        html=html,
        text=text,
    )
    return TestEmailOut(
        dev_mode=result.dev_mode,
        success=result.ok,
        sent_to=user.email,
        from_address=settings.email_from,
        message_id=result.message_id,
        status_code=result.status_code,
        error_name=result.error_name,
        error_message=result.error_message,
    )
