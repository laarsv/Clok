"""Pytest-Setup: SQLite-In-Memory-DB pro Testfunktion. Die Anmelde-Tests laufen auf
PostgreSQL, wenn TEST_DATABASE_URL gesetzt ist (Wegwerf-Datenbank, sie wird geleert!), sonst auf
einer SQLite-Datei. Tests mit gleichzeitigen Anfragen brauchen PostgreSQL."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("APP_BASE_URL", "http://localhost:8080")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def engine(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    engine = create_engine(url) if url else create_engine(
        f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False})
    if url:
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            conn.exec_driver_sql("CREATE SCHEMA public")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def make_session(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def mails(monkeypatch):
    """Fängt jede Mail ab: [{to, subject, html, text}]."""
    from app.notifications import brevo

    sent = []

    def send(to, subject, html, text, reply_to=None):
        sent.append({"to": to, "subject": subject, "html": html, "text": text})
        return brevo.SendResult(ok=True)

    monkeypatch.setattr(brevo, "send", send)
    return sent


@pytest.fixture
def client(make_session, mails, monkeypatch):
    """API ohne Lifespan, also ohne Migration und Scheduler."""
    from app.main import app
    from app.routers import auth

    def session():
        db = make_session()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(auth, "MIN_DURATION_SECONDS", 0)
    app.dependency_overrides[get_db] = session
    yield TestClient(app, base_url="http://localhost:8080")
    app.dependency_overrides.clear()
