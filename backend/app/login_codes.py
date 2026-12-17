"""Anmeldung ohne Passwort: 6-stellige Codes per Mail (Tabelle login_codes).

- Ein Code gilt nur zusammen mit der Kennung, die der anfordernde Browser
  bekommen hat: 10 Minuten, einmal, höchstens 5 Versuche. Gespeichert werden
  nur HMACs von Code und IP-Adresse.
- Grenzen je Stunde: je Adresse, je Anschluss und insgesamt, gezählt in der
  Datenbank. Zeilen älter als 24 Stunden löscht der Scheduler.

Alles läuft in eigenen Transaktionen auf der Engine, nicht in der Session des
Requests: ein gezählter Versuch darf nie mit einem Rollback verschwinden.
"""
import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Request
from sqlalchemy import case, delete, func, insert, select, text, update
from sqlalchemy.engine import Engine

from app.config import get_settings
from app.models import LoginCode

log = logging.getLogger(__name__)

VALID_FOR = timedelta(minutes=10)
MAX_ATTEMPTS = 5
WINDOW = timedelta(hours=1)
MAX_PER_EMAIL = 5
MAX_PER_NETWORK = 20
MAX_TOTAL = 100
KEEP_FOR = timedelta(hours=24)

# Sperre für Zählen + Einfügen. Beliebige, in dieser Datenbank einmalige Zahl.
_LOCK_KEY = 7_262_001

# Genau eine Adresse, nur erlaubte Zeichen. Ohne "=", "?", "%" und Komma: eine
# kodierte Adresse (=?utf-8?q?...?=) könnte beim Versand sonst zu zwei
# Empfängern werden.
_EMAIL = re.compile(r"[a-z0-9.!#$&'*+/^_`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")


class TooManyCodes(Exception):
    """Eine der Grenzen je Stunde ist erreicht."""


def normalize_email(raw: str) -> Optional[str]:
    """Getrimmt und kleingeschrieben, None bei einer ungültigen Adresse."""
    email = raw.strip().lower()
    if len(email) > 254 or not email.isascii() or not _EMAIL.fullmatch(email):
        return None
    return email


def client_ip(request: Request) -> str:
    """Der letzte Eintrag in X-Forwarded-For kommt vom eigenen Proxy, alles
    davor kann der Aufrufer erfunden haben."""
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    if hops:
        return hops[-1]
    return request.client.host if request.client else "unbekannt"


def network(ip: str) -> str:
    """IPv6 auf das /64 gekürzt: ein Anschluss hat das ganze Netz, also
    beliebig viele Adressen."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 4:
        return str(a)
    if a.ipv4_mapped:
        return str(a.ipv4_mapped)
    return str(ipaddress.ip_network((int(a), 64), strict=False))


def _hmac(purpose: str, value: str) -> str:
    return hmac.new(
        get_settings().secret_key.encode(), f"{purpose}:{value}".encode(), hashlib.sha256
    ).hexdigest()


def create(engine: Engine, email: str, ip: str) -> tuple[str, str]:
    """Neuer Code: (Kennung, Code). Wirft TooManyCodes."""
    now = datetime.utcnow()
    code_id = secrets.token_urlsafe(24)
    code = f"{secrets.randbelow(1_000_000):06d}"
    ip_hmac = _hmac("login-ip", network(ip))
    for_email = (LoginCode.email == email) & LoginCode.undeliverable.is_(False)
    with engine.begin() as conn:
        # Parallele Anfragen laufen nacheinander, zwischen Zählen und Einfügen
        # passt nichts. Die Sperre endet mit der Transaktion.
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
        total, per_email, per_network = conn.execute(
            select(
                func.count(),
                func.coalesce(func.sum(case((for_email, 1), else_=0)), 0),
                func.coalesce(func.sum(case((LoginCode.ip_hmac == ip_hmac, 1), else_=0)), 0),
            ).where(LoginCode.created_at > now - WINDOW)
        ).one()
        if total >= MAX_TOTAL:
            log.warning("Anmelde-Codes: Grenze von %s je Stunde insgesamt erreicht", MAX_TOTAL)
        if total >= MAX_TOTAL or per_email >= MAX_PER_EMAIL or per_network >= MAX_PER_NETWORK:
            raise TooManyCodes
        conn.execute(insert(LoginCode).values(
            id=code_id, email=email,
            code_hmac=_hmac("login-code", f"{code_id}:{code}"), ip_hmac=ip_hmac,
            attempts=0, undeliverable=False,
            expires_at=now + VALID_FOR, created_at=now,
        ))
    return code_id, code


def discard(engine: Engine, code_id: str) -> None:
    """Der Versand ist gescheitert: der Code gilt nicht und zählt nicht für die
    Adresse. Für Anschluss und gesamt zählt er weiter, sonst ließen sich
    beliebig viele Versandversuche auslösen."""
    with engine.begin() as conn:
        conn.execute(update(LoginCode).where(LoginCode.id == code_id)
                     .values(undeliverable=True, expires_at=datetime.utcnow()))


def redeem(engine: Engine, code_id: str, code: str) -> Optional[str]:
    """Adresse bei passendem Code, sonst None. Erst zählt der Versuch, dann wird
    verglichen: das UPDATE sperrt die Zeile bis zum Ende der Transaktion, so
    umgehen auch gleichzeitige Anfragen die Grenze nicht."""
    digits = re.sub(r"[^0-9]", "", code)
    now = datetime.utcnow()
    with engine.begin() as conn:
        row = conn.execute(
            update(LoginCode)
            .where(
                LoginCode.id == code_id,
                LoginCode.used_at.is_(None),
                LoginCode.attempts < MAX_ATTEMPTS,
                LoginCode.expires_at > now,
            )
            .values(attempts=LoginCode.attempts + 1)
            .returning(LoginCode.email, LoginCode.code_hmac)
        ).one_or_none()
        if row is None or not hmac.compare_digest(
            _hmac("login-code", f"{code_id}:{digits}"), row.code_hmac
        ):
            return None
        conn.execute(update(LoginCode).where(LoginCode.id == code_id).values(used_at=now))
    return row.email


def cleanup(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(delete(LoginCode).where(
            LoginCode.created_at < datetime.utcnow() - KEEP_FOR))
