"""Anmeldung per Mail-Code über die API: wer eine Mail bekommt, Sitzung, Einladungen."""
import re
from datetime import datetime, timedelta

import pytest
from jose import jwt

from app.auth import SESSION_COOKIE
from app.config import get_settings
from app.models import BillingMode, EmployerInvite, OnboardingStatus, Role, User
from app.notifications import brevo
from app.onboarding_tokens import hash_invite_token
from app.routers import auth, google_auth


def add_user(make_session, name, **fields):
    with make_session() as db:
        user = User(**{"username": name, "email": f"{name}@clok-test.de", "role": Role.EMPLOYEE,
                       "billing_mode": BillingMode.SALARY, **fields})
        db.add(user)
        db.commit()
        return user.id


def request_code(client, email):
    return client.post("/api/auth/code/request", json={"email": email})


def code_from(mail):
    return re.search(r"\b\d{6}\b", mail["text"]).group()


def sign_in(client, mails, email):
    r = request_code(client, email)
    r = client.post("/api/auth/code/redeem", json={"id": r.json()["id"], "code": code_from(mails[-1])})
    assert r.status_code == 200, r.text
    return r


def test_gleiche_antwort_aber_mail_nur_an_aktive_konten(client, make_session, mails):
    add_user(make_session, "anna")
    add_user(make_session, "weg", is_active=False, offboarded_at=datetime.utcnow())
    add_user(make_session, "eingeladen", is_active=False, onboarding_token="t")
    antworten = [request_code(client, f"{n}@clok-test.de") for n in ("anna", "weg", "eingeladen", "fremd")]
    assert {r.status_code for r in antworten} == {200}
    assert len({tuple(r.json()) for r in antworten}) == 1
    assert [m["to"] for m in mails] == ["anna@clok-test.de"]
    assert code_from(mails[0]) in mails[0]["html"] and code_from(mails[0]) not in mails[0]["subject"]


def test_bestandskonto_mit_grossbuchstaben_behaelt_hash(client, make_session, mails):
    uid = add_user(make_session, "anna", email="Anna@Clok-Test.de", password_hash="$2b$12$alt")
    r = sign_in(client, mails, " anna@clok-test.de ")
    assert r.json()["id"] == uid
    with make_session() as db:
        assert db.query(User).one().password_hash == "$2b$12$alt"


def test_wer_waehrenddessen_ausscheidet_kommt_nicht_hinein(client, make_session, mails):
    add_user(make_session, "anna")
    code_id = request_code(client, "anna@clok-test.de").json()["id"]
    with make_session() as db:
        db.query(User).one().is_active = False
        db.commit()
    r = client.post("/api/auth/code/redeem", json={"id": code_id, "code": code_from(mails[-1])})
    assert r.status_code == 400 and "set-cookie" not in r.headers


def test_sitzung_ist_ein_httponly_cookie(client, make_session, mails, monkeypatch):
    add_user(make_session, "anna")
    monkeypatch.setattr(get_settings(), "app_base_url", "https://clok.example.com")
    monkeypatch.setattr(get_settings(), "brevo_api_key", "test")
    r = sign_in(client, mails, "anna@clok-test.de")
    cookie = r.headers["set-cookie"].lower()
    for teil in ("httponly", "secure", "samesite=lax", "path=/"):
        assert teil in cookie
    r = client.post("/api/auth/logout")
    assert r.status_code == 204 and f'{SESSION_COOKIE}=""' in r.headers["set-cookie"]


def test_altes_token_im_header_gilt_nicht_mehr(client, make_session):
    add_user(make_session, "anna")
    token = jwt.encode({"sub": "anna"}, get_settings().secret_key, algorithm="HS256")
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert client.get("/api/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={token}"}).status_code == 401


def test_schreiben_nur_von_der_eigenen_adresse(client, make_session, mails):
    add_user(make_session, "anna")
    sign_in(client, mails, "anna@clok-test.de")
    for origin, status in ((get_settings().app_base_url, 200), ("https://andere.example.com", 403), ("null", 403)):
        r = client.patch("/api/auth/me", headers={"Origin": origin}, json={"full_name": "Anna"})
        assert r.status_code == status, origin
    r = client.get("/api/auth/me", headers={"Origin": "https://andere.example.com"})
    assert "access-control-allow-origin" not in r.headers


def test_mailausfall_ist_sichtbar_und_kostet_die_adresse_nichts(client, make_session, monkeypatch):
    add_user(make_session, "anna")
    monkeypatch.setattr(brevo, "send", lambda **_: brevo.SendResult(ok=False, error_name="down"))
    for _ in range(6):
        assert request_code(client, "anna@clok-test.de").status_code == 502


def test_ohne_mailversand_landet_live_kein_code_im_log(client, make_session, mails, monkeypatch):
    add_user(make_session, "anna")
    monkeypatch.setattr(get_settings(), "app_base_url", "https://clok.example.com")
    assert get_settings().email_dev_mode
    with pytest.raises(RuntimeError):
        auth._send_code("anna@clok-test.de", "123456")
    assert mails == []


def test_grenze_kommt_als_429(client, make_session):
    add_user(make_session, "anna")
    for _ in range(5):
        assert request_code(client, "anna@clok-test.de").status_code == 200
    assert request_code(client, "anna@clok-test.de").status_code == 429


def test_adresse_bleibt_eindeutig(client, make_session, mails):
    """Die Adresse ist der Login: kein zweites Konto in anderer Schreibweise."""
    add_user(make_session, "anna")
    add_user(make_session, "chef", role=Role.EMPLOYER)
    sign_in(client, mails, "chef@clok-test.de")
    assert client.patch("/api/auth/me", json={"email": "ANNA@clok-test.de"}).status_code == 409
    assert client.patch("/api/auth/me", json={"email": "Neu@clok-test.de"}).json()["email"] == "neu@clok-test.de"
    r = client.post("/api/employees", json={"username": "a2", "email": "Anna@clok-test.de"})
    assert r.status_code == 409


# ---------- Einladungen ----------

def test_mitarbeiter_einladung_ohne_passwort(client, make_session, mails):
    add_user(make_session, "chef", role=Role.EMPLOYER)
    sign_in(client, mails, "chef@clok-test.de")
    r = client.post("/api/employees", json={"username": "neu", "email": "neu@clok-test.de"})
    assert r.status_code == 201, r.text
    assert "setz dein Passwort" not in mails[-1]["text"] + mails[-1]["html"]
    token = re.search(r"/onboarding/([\w-]+)", mails[-1]["text"]).group(1)
    client.cookies.clear()
    r = client.post(f"/api/onboarding/{token}/complete", json={"full_name": "Neu", "role": "admin"})
    assert r.status_code == 200 and r.json()["role"] == "employee"
    assert client.get("/api/auth/me").json()["username"] == "neu"
    assert client.post(f"/api/onboarding/{token}/complete", json={}).status_code == 404
    client.cookies.clear()
    sign_in(client, mails, "neu@clok-test.de")


def test_arbeitgeber_einladung_ohne_passwort(client, make_session, mails):
    with make_session() as db:
        db.add(EmployerInvite(email="Firma@clok-test.de", token_hash=hash_invite_token("geheim"),
                              expires_at=datetime.utcnow() + timedelta(days=1)))
        db.commit()
    body = {"username": "firma", "full_name": "Firma", "accept_terms": True}
    ohne = client.post("/api/onboarding/invite/geheim/accept", json={**body, "accept_terms": False})
    assert ohne.status_code == 422
    r = client.post("/api/onboarding/invite/geheim/accept", json=body)
    assert r.status_code == 201, r.text
    assert (r.json()["role"], r.json()["email"]) == ("employer", "firma@clok-test.de")
    assert client.get("/api/auth/me").json()["onboarding_status"] == OnboardingStatus.STEP_2.value
    assert client.post("/api/onboarding/invite/geheim/accept", json=body).status_code == 409


# ---------- Google bleibt ----------

def test_google_setzt_dasselbe_cookie(client, make_session, monkeypatch):
    add_user(make_session, "anna", email="Anna@koenigswege.com")
    monkeypatch.setattr(get_settings(), "google_client_id", "x")
    monkeypatch.setattr(get_settings(), "google_client_secret", "x")
    monkeypatch.setattr(google_auth, "_exchange_code", lambda *_: {
        "email": "anna@koenigswege.com", "sub": "g", "email_verified": True, "hd": "koenigswege.com"})
    r = client.get("/api/auth/google/callback?code=c&state=s", headers={"Cookie": "g_oauth_state=s"},
                   follow_redirects=False)
    assert r.headers["location"].endswith("/auth/google")
    assert client.get("/api/auth/me").json()["username"] == "anna"


def test_nach_sperren_und_freischalten_gilt_die_alte_sitzung_nicht(client, make_session, mails):
    add_user(make_session, "chefin", role=Role.ADMIN)
    uid = add_user(make_session, "anna")

    def als(cookie):
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, cookie)
        return client

    sign_in(client, mails, "anna@clok-test.de")
    verloren = client.cookies[SESSION_COOKIE]
    client.cookies.clear()
    sign_in(client, mails, "chefin@clok-test.de")
    chefin = client.cookies[SESSION_COOKIE]
    assert als(verloren).get("/api/auth/me").status_code == 200

    assert als(chefin).post(f"/api/employees/{uid}/offboard").status_code == 200
    assert als(verloren).get("/api/auth/me").status_code == 401
    assert als(chefin).post(f"/api/employees/{uid}/reactivate").status_code == 200
    assert als(verloren).get("/api/auth/me").status_code == 401
    assert als(chefin).get("/api/auth/me").status_code == 200  # andere bleiben angemeldet

    client.cookies.clear()
    sign_in(client, mails, "anna@clok-test.de")
    assert client.get("/api/auth/me").status_code == 200


def test_sitzung_ohne_zeitpunkt_der_anmeldung_gilt_nicht(client, make_session):
    uid, s = add_user(make_session, "anna"), get_settings()
    token = jwt.encode({"sub": str(uid), "exp": datetime.utcnow() + timedelta(hours=1)},
                       s.secret_key, algorithm=s.jwt_algorithm)
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/api/auth/me").status_code == 401
