"""app/login_codes.py: Codes anlegen, begrenzen, einlösen."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import login_codes as lc
from app.models import LoginCode

A = "a@clok-test.de"


@pytest.fixture()
def nur_postgres(engine):
    if engine.dialect.name != "postgresql":
        pytest.skip("braucht TEST_DATABASE_URL (PostgreSQL)")


@pytest.fixture()
def spaeter(monkeypatch):
    """Stellt die Uhr des Moduls vor."""
    def vor(delta):
        class Uhr(datetime):
            @classmethod
            def utcnow(cls):
                return datetime.utcnow() + delta
        monkeypatch.setattr(lc, "datetime", Uhr)
    return vor


def anlegen(engine, email=A, ip="1.1.1.1"):
    return lc.create(engine, email, ip)


def falsch(code):
    return "000000" if code != "000000" else "111111"


def parallel(anzahl, aktion):
    start = threading.Barrier(anzahl)

    def lauf(_):
        start.wait()
        return aktion()

    with ThreadPoolExecutor(anzahl) as pool:
        return list(pool.map(lauf, range(anzahl)))


def test_code_gilt_einmal_und_mit_leerzeichen(engine):
    kennung, code = anlegen(engine)
    assert re.fullmatch(r"\d{6}", code)
    assert lc.redeem(engine, kennung, f" {code[:3]} {code[3:]} ") == A
    assert lc.redeem(engine, kennung, code) is None


def test_gespeichert_werden_nur_hmacs(engine):
    kennung, code = anlegen(engine, ip="203.0.113.9")
    with engine.connect() as conn:
        zeile = " ".join(str(w) for w in conn.execute(select(LoginCode.__table__)).one())
    assert "203.0.113.9" not in zeile and not re.search(rf"\b{code}\b", zeile)


def test_code_gilt_nur_mit_seiner_kennung(engine):
    _, code = anlegen(engine)
    andere, _ = anlegen(engine, "b@clok-test.de")
    assert lc.redeem(engine, andere, code) != A
    assert lc.redeem(engine, "unbekannt", code) is None


def test_nach_zehn_minuten_abgelaufen(engine, spaeter):
    kennung, code = anlegen(engine)
    spaeter(timedelta(minutes=10, seconds=1))
    assert lc.redeem(engine, kennung, code) is None


@pytest.mark.parametrize(("fehler", "erwartet"), [(4, A), (5, None)])
def test_hoechstens_fuenf_versuche(engine, fehler, erwartet):
    kennung, code = anlegen(engine)
    for _ in range(fehler):
        assert lc.redeem(engine, kennung, falsch(code)) is None
    assert lc.redeem(engine, kennung, code) == erwartet


def test_gleichzeitig_nur_eine_anmeldung(engine, nur_postgres):
    kennung, code = anlegen(engine)
    assert parallel(8, lambda: lc.redeem(engine, kennung, code)).count(A) == 1


def test_gleichzeitige_falsche_versuche_zaehlen_alle(engine, nur_postgres):
    kennung, code = anlegen(engine)
    parallel(8, lambda: lc.redeem(engine, kennung, falsch(code)))
    with engine.connect() as conn:
        assert conn.execute(select(LoginCode.attempts)).scalar() == 5
    assert lc.redeem(engine, kennung, code) is None


def test_gleichzeitige_anforderungen_halten_die_grenze(engine, nur_postgres):
    def versuch():
        try:
            return bool(anlegen(engine))
        except lc.TooManyCodes:
            return False

    assert parallel(10, versuch).count(True) == 5


def test_grenze_je_adresse_und_nach_einer_stunde_frei(engine, spaeter):
    for i in range(5):
        anlegen(engine, ip=f"1.1.1.{i}")
    with pytest.raises(lc.TooManyCodes):
        anlegen(engine, ip="2.2.2.2")
    anlegen(engine, "b@clok-test.de", "2.2.2.2")
    spaeter(timedelta(hours=1, seconds=1))
    anlegen(engine)


@pytest.mark.parametrize(("ips", "gleich", "frei"), [
    (lambda i: "1.1.1.1", "1.1.1.1", "2.2.2.2"),
    # ein Anschluss hat ein ganzes /64
    (lambda i: f"2001:db8:1:2::{i:x}", "2001:db8:1:2:ffff::1", "2001:db8:1:3::1"),
    (lambda i: "::ffff:1.1.1.1", "1.1.1.1", "::ffff:1.1.1.2"),
])
def test_grenze_je_anschluss(engine, ips, gleich, frei):
    for i in range(20):
        anlegen(engine, f"n{i}@clok-test.de", ips(i))
    with pytest.raises(lc.TooManyCodes):
        anlegen(engine, "neu@clok-test.de", gleich)
    anlegen(engine, "neu@clok-test.de", frei)


def test_grenze_gesamt_steht_im_log(engine, caplog):
    for i in range(100):
        anlegen(engine, f"n{i}@clok-test.de", f"1.1.1.{i}")
    assert "insgesamt" not in caplog.text
    with pytest.raises(lc.TooManyCodes):
        anlegen(engine, "neu@clok-test.de", "2.2.2.2")
    assert "insgesamt" in caplog.text and "neu@clok-test.de" not in caplog.text


def test_unzustellbarer_code_zaehlt_nur_fuer_anschluss_und_gesamt(engine):
    kennung, code = anlegen(engine)
    lc.discard(engine, kennung)
    assert lc.redeem(engine, kennung, code) is None
    for _ in range(5):  # die Adresse hat noch alle fuenf
        anlegen(engine)
    for i in range(14):
        lc.discard(engine, anlegen(engine, f"n{i}@clok-test.de")[0])
    with pytest.raises(lc.TooManyCodes):
        anlegen(engine, "neu@clok-test.de")


def test_alte_zeilen_werden_geloescht(engine, spaeter):
    anlegen(engine)
    spaeter(timedelta(hours=24, seconds=1))
    lc.cleanup(engine)
    anlegen(engine, "b@clok-test.de")
    with engine.connect() as conn:
        assert conn.execute(select(LoginCode.email)).scalars().all() == ["b@clok-test.de"]


def test_nur_der_letzte_eintrag_der_proxykette_zaehlt():
    class Anfrage:
        headers = {"x-forwarded-for": "9.9.9.9, 1.1.1.1"}
        client = None

    assert lc.client_ip(Anfrage()) == "1.1.1.1"


@pytest.mark.parametrize("roh", [
    "", "a", "a@b", "a b@clok-test.de",
    "fremd@evil.de,x@clok-test.de",
    "<a@clok-test.de>",
    "=?utf-8?q?fremd=40evil.de=2c?=x@clok-test.de",
    "fremd%evil.de@clok-test.de",
    "a@clok_test.de",
    "a@clok-test.de\nBcc: x@evil.de",
    "a@@clok-test.de", "ä@clok-test.de", "a" * 250 + "@clok-test.de",
])
def test_ungueltige_adressen(client, mails, roh):
    assert lc.normalize_email(roh) is None
    assert client.post("/api/auth/code/request", json={"email": roh}).status_code == 422
    assert mails == []


def test_adresse_wird_vereinheitlicht():
    assert lc.normalize_email("  Lars.Test+clok@Example.COM\n") == "lars.test+clok@example.com"
