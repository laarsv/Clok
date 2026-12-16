"""APScheduler-Bootstrap und zeitbasierte Notification-Jobs.

Läuft im FastAPI-Prozess. Jobs (Auszug):

- month_complete_check (täglich 23:55):
    Wenn der heutige Tag der letzte Werktag des Monats für einen MA ist
    UND er heute einen Eintrag hat → Mail an Vorgesetzten.

- reminder_no_entry (täglich 18:00):
    Wenn die zwei letzten Werktage vor heute (BL-spezifisch, ohne
    Urlaub/Krankheit) keinen Eintrag haben → Mail an MA.
    Heutiger Tag wird ausgespart.

- remaining_vacation_check (1. des Monats, ab Oktober):
    Wenn ein MA noch >50% seines Jahresanspruchs übrig hat → Mail.

Bewusst kein Persistent-Job-Store: Idempotenz wird über
notification_log (UNIQUE user+kind+period_key) erreicht. Wenn der
Container 5× am Tag neu startet, wird die Mail trotzdem nur einmal
verschickt.
"""
from __future__ import annotations

import logging
from calendar import monthrange
from datetime import date, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import aliased

from app.absences import remaining_vacation_days, working_days_in_range
from app import login_codes
from app.database import SessionLocal, engine
from app.holidays_de import is_holiday
from app.models import EmployerInvite, Role, TimeEntry, User
from app.feedback_delivery import job_feedback_delivery
from app.notifications.service import NotificationKind, notify

log = logging.getLogger(__name__)


def _last_workday_of_month(today: date, state: str | None) -> date:
    days_in_month = monthrange(today.year, today.month)[1]
    cur = date(today.year, today.month, days_in_month)
    while cur.weekday() >= 5 or is_holiday(cur, state):
        cur -= timedelta(days=1)
    return cur


def _previous_workdays(today: date, state: str | None, count: int) -> list[date]:
    out: list[date] = []
    cur = today - timedelta(days=1)
    while len(out) < count:
        if cur.weekday() < 5 and not is_holiday(cur, state):
            out.append(cur)
        cur -= timedelta(days=1)
        if cur.year < today.year - 1:  # safety
            break
    return out


def _active_employees(db) -> list[User]:
    """Mitarbeiter, die Erinnerungen bekommen dürfen: aktiv, nicht
    offboarded und mit einem aktiven Arbeitgeber. Waisen ohne Arbeitgeber
    und nie freigeschaltete Einladungen (is_active=False) fallen raus."""
    sup = aliased(User)
    return db.query(User).join(sup, User.supervisor_id == sup.id).filter(
        User.role == Role.EMPLOYEE,
        User.is_active.is_(True),
        User.offboarded_at.is_(None),
        sup.is_active.is_(True),
        sup.offboarded_at.is_(None),
    ).all()


def _has_entry_on(db, user_id: int, day: date) -> bool:
    start = datetime.combine(day, datetime.min.time())
    end = start + timedelta(days=1)
    return db.query(
        db.query(TimeEntry).filter(
            TimeEntry.user_id == user_id,
            TimeEntry.start_at >= start,
            TimeEntry.start_at < end,
        ).exists()
    ).scalar()


def _is_absent_on(db, user, day: date) -> bool:
    """True, wenn approved Urlaub/Krankheit den Tag abdeckt."""
    return working_days_in_range(db, user, day, day, include_absences=True) == 0 \
        and (day.weekday() < 5 and not is_holiday(
            day, user.federal_state.value if user.federal_state else None,
        ))


def job_month_complete():
    """Sendet Mail an Vorgesetzte, wenn MA letzten Werktag des Monats getrackt hat."""
    today = date.today()
    db = SessionLocal()
    try:
        employees = _active_employees(db)
        for emp in employees:
            state = emp.federal_state.value if emp.federal_state else None
            last = _last_workday_of_month(today, state)
            if last != today:
                continue
            if not _has_entry_on(db, emp.id, today):
                continue
            supervisor = (
                db.query(User).filter(User.id == emp.supervisor_id).first()
                if emp.supervisor_id else None
            )
            if not supervisor:
                continue
            ctx = {
                "requester": {
                    "first_name": (emp.full_name or emp.username).split()[0],
                    "full_name": emp.full_name or emp.username,
                },
                "approver": {
                    "first_name": (supervisor.full_name or supervisor.username).split()[0],
                },
                "month": today.strftime("%m/%Y"),
                "link": "",
            }
            notify(
                db,
                kind=NotificationKind.MONTH_COMPLETE,
                recipient=supervisor,
                ctx=ctx,
                period_key=f"{emp.id}:{today.strftime('%Y-%m')}",
            )
    finally:
        db.close()


def job_reminder_no_entry():
    today = date.today()
    db = SessionLocal()
    try:
        employees = _active_employees(db)
        for emp in employees:
            state = emp.federal_state.value if emp.federal_state else None
            two = _previous_workdays(today, state, 2)
            if len(two) < 2:
                continue
            # Nur wenn beide Tage NICHT durch Urlaub/Krankheit abgedeckt sind.
            if any(_is_absent_on(db, emp, d) for d in two):
                continue
            if any(_has_entry_on(db, emp.id, d) for d in two):
                continue
            ctx = {
                "requester": {
                    "first_name": (emp.full_name or emp.username).split()[0],
                    "full_name": emp.full_name or emp.username,
                },
                "approver": {"first_name": ""},
                "link": "",
            }
            notify(
                db,
                kind=NotificationKind.REMINDER_NO_ENTRY,
                recipient=emp,
                ctx=ctx,
                period_key=f"{two[0].isoformat()}",
            )
    finally:
        db.close()


def job_remaining_vacation():
    today = date.today()
    if today.month < 10:
        return
    db = SessionLocal()
    try:
        employees = _active_employees(db)
        for emp in employees:
            anspruch = float(emp.annual_vacation_days or 0)
            if anspruch <= 0:
                continue
            remaining = remaining_vacation_days(db, emp, today.year)
            if remaining / anspruch <= 0.5:
                continue
            ctx = {
                "requester": {
                    "first_name": (emp.full_name or emp.username).split()[0],
                    "full_name": emp.full_name or emp.username,
                },
                "approver": {"first_name": ""},
                "remaining": remaining,
                "link": "",
            }
            notify(
                db,
                kind=NotificationKind.REMINDER_REMAINING_VACATION,
                recipient=emp,
                ctx=ctx,
                period_key=f"{today.strftime('%Y-%m')}",
            )
    finally:
        db.close()


def job_employer_invite_expired_digest():
    """Tägliche Sammel-Mail an alle Admins über Arbeitgeber-Einladungen,
    die in den letzten 24 h abgelaufen sind, ohne eingelöst zu werden.

    Idempotenz auf zwei Ebenen:
    - `expired_digest_sent_at` pro Invite verhindert, dass derselbe
      Eintrag morgen erneut digested wird (Spam-Schutz).
    - `notification_log` pro Admin pro Tag verhindert, dass derselbe
      Admin bei Container-Restart eine zweite Mail kriegt.
    """
    today = date.today()
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        invites = db.query(EmployerInvite).filter(
            EmployerInvite.accepted_at.is_(None),
            EmployerInvite.revoked_at.is_(None),
            EmployerInvite.expires_at < now,
            EmployerInvite.expired_digest_sent_at.is_(None),
        ).order_by(EmployerInvite.expires_at).all()

        if not invites:
            return

        # Markieren VOR Versand – wenn Resend crasht, wird zumindest nicht
        # täglich neu gespammt; der Admin sieht die Einträge sowieso im
        # /admin/invites-Listing.
        for inv in invites:
            inv.expired_digest_sent_at = now
        db.commit()

        admins = db.query(User).filter(
            User.role == Role.ADMIN,
            User.is_active.is_(True),
        ).all()
        if not admins:
            return

        invite_summaries = [
            {
                "email": inv.email,
                "full_name": inv.full_name or "—",
                "company_name": inv.company_name or "—",
                "expired_at": inv.expires_at.strftime("%d.%m.%Y"),
            }
            for inv in invites
        ]

        for admin in admins:
            admin_first = (admin.full_name or admin.username).split()[0]
            ctx = {
                "admin_first_name": admin_first,
                "count": len(invites),
                "invites": invite_summaries,
                # notify() formatiert das Subject-Template mit full_ctx;
                # die requester/approver-Stubs verhindern KeyError.
                "requester": {"first_name": "", "full_name": ""},
                "approver": {"first_name": admin_first},
            }
            notify(
                db,
                kind=NotificationKind.EMPLOYER_INVITE_EXPIRED_DIGEST,
                recipient=admin,
                ctx=ctx,
                period_key=today.isoformat(),
            )
    finally:
        db.close()


_scheduler: BackgroundScheduler | None = None


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        log.info("Scheduler bereits aktiv – skip")
        return
    sched = BackgroundScheduler(timezone="Europe/Berlin", daemon=True)
    sched.add_job(job_month_complete, CronTrigger(hour=23, minute=55), id="month_complete")
    sched.add_job(job_reminder_no_entry, CronTrigger(hour=18, minute=0), id="reminder_no_entry")
    sched.add_job(job_remaining_vacation, CronTrigger(day=1, hour=8, minute=0),
                  id="remaining_vacation")
    sched.add_job(job_employer_invite_expired_digest,
                  CronTrigger(hour=8, minute=0),
                  id="employer_invite_expired_digest")
    sched.add_job(job_feedback_delivery, "interval", minutes=1,
                  id="central_feedback_delivery", max_instances=1, coalesce=True)
    sched.add_job(login_codes.cleanup, "interval", hours=1, args=[engine],
                  id="login_code_cleanup")
    sched.start()
    _scheduler = sched
    job_ids = [j.id for j in sched.get_jobs()]
    log.info("APScheduler gestartet mit %d Jobs: %s", len(job_ids), ", ".join(job_ids))


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log.info("APScheduler gestoppt")
