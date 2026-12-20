"""Passkeys über die API, mit einem Gerät in Software (soft_passkey.py)."""

from datetime import datetime, timedelta

import pytest

from app.config import get_settings
from app.models import Passkey, Role, User
from app.routers import passkeys

from .soft_passkey import SoftPasskey
from .test_sign_in import add_user, sign_in

ORIGIN = get_settings().app_base_url


@pytest.fixture(autouse=True)
def leerer_speicher(monkeypatch):
    monkeypatch.setattr(passkeys, "challenges", passkeys.Challenges())


@pytest.fixture(autouse=True)
def angemeldet(client, make_session, mails):
    add_user(make_session, "chef", role=Role.EMPLOYER)
    sign_in(client, mails, "chef@clok-test.de")


@pytest.fixture()
def geraet():
    return SoftPasskey("localhost", ORIGIN)


def einrichten(client, geraet, **kw):
    angebot = client.post("/api/passkeys/register/options").json()
    return client.post("/api/passkeys/register", json={
        "challenge_id": angebot["challenge_id"],
        "credential": geraet.create(angebot["options"], **kw),
    })


def versuch(client, geraet, **kw):
    angebot = client.post("/api/passkeys/login/options").json()
    return {"challenge_id": angebot["challenge_id"],
            "credential": geraet.get(angebot["options"], **kw)}


def anmelden(client, body):
    return client.post("/api/passkeys/login", json=body)


def test_einrichten_und_ohne_adresse_anmelden(client, geraet):
    optionen = client.post("/api/passkeys/register/options").json()["options"]
    assert optionen["authenticatorSelection"]["residentKey"] == "required"
    assert optionen["authenticatorSelection"]["userVerification"] == "required"
    assert einrichten(client, geraet).status_code == 201
    assert client.get("/api/passkeys").json()[0]["last_used_at"] is None

    client.cookies.clear()
    r = anmelden(client, versuch(client, geraet))
    assert r.status_code == 200 and r.json()["username"] == "chef"
    assert client.get("/api/passkeys").json()[0]["last_used_at"] is not None


def test_challenge_gilt_einmal_und_kurz(client, geraet, monkeypatch):
    einrichten(client, geraet)
    body = versuch(client, geraet)
    assert anmelden(client, body).status_code == 200
    assert anmelden(client, body).json()["detail"] == "Das hat zu lange gedauert. Versuch es noch einmal."
    spaet = versuch(client, geraet)

    class Uhr(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.utcnow() + timedelta(minutes=6)

    monkeypatch.setattr(passkeys, "datetime", Uhr)
    assert anmelden(client, spaet).json()["detail"] == "Das hat zu lange gedauert. Versuch es noch einmal."


def test_ohne_nutzerpruefung_geht_nichts(client, geraet):
    assert einrichten(client, geraet, verified=False).status_code == 400
    assert einrichten(client, geraet).status_code == 201
    assert anmelden(client, versuch(client, geraet, verified=False)).status_code == 400


def test_fremde_seite_unbekannter_und_gefaelschter_passkey(client, geraet):
    boese = SoftPasskey("localhost", "https://boese.example")
    assert einrichten(client, boese).status_code == 400
    einrichten(client, geraet)
    fremd = SoftPasskey("localhost", ORIGIN)
    assert anmelden(client, versuch(client, fremd)).status_code == 400
    fremd.id = geraet.id  # richtige Kennung, falscher Schluessel
    assert anmelden(client, versuch(client, fremd)).status_code == 400


def test_fremde_passkeys_sind_unsichtbar_und_bleiben(client, make_session, mails, geraet):
    pid = einrichten(client, geraet).json()["id"]
    angebot = client.post("/api/passkeys/register/options").json()
    add_user(make_session, "berta")
    sign_in(client, mails, "berta@clok-test.de")
    assert client.get("/api/passkeys").json() == []
    assert client.delete(f"/api/passkeys/{pid}").status_code == 404
    assert einrichten(client, geraet).status_code == 409
    r = client.post("/api/passkeys/register", json={
        "challenge_id": angebot["challenge_id"],
        "credential": SoftPasskey("localhost", ORIGIN).create(angebot["options"])})
    assert r.status_code == 400  # die Challenge gehört zum anderen Konto
    sign_in(client, mails, "chef@clok-test.de")
    assert client.delete(f"/api/passkeys/{pid}").status_code == 204
    assert anmelden(client, versuch(client, geraet)).status_code == 400


def test_ausgeschiedene_kommen_mit_passkey_nicht_hinein(client, make_session, geraet):
    einrichten(client, geraet)
    with make_session() as db:
        db.query(User).one().is_active = False
        db.commit()
    assert anmelden(client, versuch(client, geraet)).status_code == 400


def test_mit_dem_konto_verschwinden_seine_passkeys(client, engine, make_session, geraet):
    if engine.dialect.name != "postgresql":
        pytest.skip("braucht TEST_DATABASE_URL (PostgreSQL)")
    einrichten(client, geraet)
    with make_session() as db:
        db.delete(db.query(User).one())
        db.commit()
        assert db.query(Passkey).count() == 0


def test_ohne_anmeldung_kein_einrichten(client):
    client.cookies.clear()
    assert client.get("/api/passkeys").status_code == 401
    assert client.post("/api/passkeys/register/options").status_code == 401


def test_hoechstzahl_je_konto(client):
    for _ in range(10):
        assert einrichten(client, SoftPasskey("localhost", ORIGIN)).status_code == 201
    assert client.post("/api/passkeys/register/options").status_code == 409


def test_offene_anfragen_je_anschluss_sind_begrenzt(client):
    for _ in range(30):
        assert client.post("/api/passkeys/login/options").status_code == 200
    assert client.post("/api/passkeys/login/options").status_code == 429
    assert client.post("/api/passkeys/login/options",
                       headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200


def test_offene_anmeldungen_sind_insgesamt_begrenzt(client, monkeypatch):
    monkeypatch.setattr(passkeys, "MAX_OPEN_LOGINS", 3)

    def start(n):
        return client.post("/api/passkeys/login/options", headers={"X-Forwarded-For": f"2.2.2.{n}"})

    assert [start(n).status_code for n in range(4)] == [200, 200, 200, 429]
    # Wer angemeldet ist, kann trotzdem einen Passkey einrichten.
    assert client.post("/api/passkeys/register/options").status_code == 200
    spaeter = datetime.utcnow() + passkeys.VALID_FOR + timedelta(seconds=1)

    class Uhr(datetime):
        @classmethod
        def utcnow(cls):
            return spaeter

    monkeypatch.setattr(passkeys, "datetime", Uhr)
    assert start(9).status_code == 200  # abgelaufene machen Platz
