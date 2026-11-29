"""Erinnerungs-Jobs dürfen nur aktive Mitarbeiter mit aktivem Arbeitgeber erreichen."""
from datetime import datetime

from app.models import Role, User
from app.scheduler import _active_employees


def _user(db, name, role, **kw):
    u = User(username=name, email=f"{name}@example.com", role=role, **kw)
    db.add(u)
    db.flush()
    return u


def test_only_active_employees_with_active_employer(db_session):
    db = db_session
    boss = _user(db, "boss", Role.EMPLOYER)
    gone_boss = _user(db, "gone", Role.EMPLOYER, is_active=False, offboarded_at=datetime.utcnow())

    ok = _user(db, "ok", Role.EMPLOYEE, supervisor_id=boss.id)
    _user(db, "orphan", Role.EMPLOYEE)  # kein Arbeitgeber
    _user(db, "pending", Role.EMPLOYEE, supervisor_id=boss.id, is_active=False)  # Einladung offen
    _user(db, "offb", Role.EMPLOYEE, supervisor_id=boss.id, offboarded_at=datetime.utcnow())
    _user(db, "boss_gone", Role.EMPLOYEE, supervisor_id=gone_boss.id)
    db.commit()

    assert [u.username for u in _active_employees(db)] == [ok.username]
