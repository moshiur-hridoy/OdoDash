"""Reminders raised by maintenance schedules (#72).

"Automatically create reminder when due" was stored but nothing acted on it.
Each service cycle, identified by the schedule's next-due point, gets at most
one reminder. When the cycle moves on, because the work was recorded or the
schedule changed, the old reminder is closed.
"""
import logging
from datetime import date, timedelta

from app import db
from app.models import MaintenanceSchedule, Reminder
from app.utils import utcnow

logger = logging.getLogger(__name__)


def close_open_reminders(schedule):
    """Complete whatever the schedule raised that is still open."""
    for reminder in schedule.reminders.filter(Reminder.is_completed.is_(False)):
        reminder.is_completed = True
        reminder.completed_at = utcnow()


def sync_schedule(schedule, today=None):
    """Bring a schedule's reminder up to date. The caller commits.

    Returns the reminder created, if any.
    """
    today = today or date.today()
    key = schedule.due_key()
    if schedule.reminded_key == key:
        return None
    close_open_reminders(schedule)

    vehicle = schedule._resolve_vehicle()
    if not (schedule.is_active and schedule.auto_remind) or vehicle is None:
        return None
    if vehicle.is_active is False:  # archived
        return None

    on, at = schedule.next_due_date, schedule.next_due_odometer
    days_lead = 14 if schedule.remind_days_before is None else schedule.remind_days_before
    date_is_near = on is not None and today >= on - timedelta(days=days_lead)
    current = vehicle.get_last_odometer()
    reading_is_near = bool(at and current and current >= at - schedule.reading_lead())
    if not (date_is_near or reading_is_near):
        return None

    schedule.reminded_key = key
    title = schedule.name[:100]
    # One the user already made by hand covers this cycle.
    if Reminder.query.filter_by(vehicle_id=vehicle.id, title=title, is_completed=False).first():
        return None

    due = on or today
    reminder = Reminder(
        vehicle_id=vehicle.id,
        user_id=schedule.user_id,
        title=title,
        description=schedule.description,
        reminder_type='oil_change' if schedule.maintenance_type == 'oil_change' else 'service',
        due_date=due,
        due_by_date=on is not None,
        due_odometer=at,
        # The schedule's own lead has passed, so notify on the next run.
        notify_days_before=max((due - today).days, 1),
        maintenance_schedule=schedule,
    )
    db.session.add(reminder)
    return reminder


def sync_all(today=None):
    """Run :func:`sync_schedule` over every schedule. Returns the number created."""
    created = 0
    for schedule in MaintenanceSchedule.query.all():
        try:
            if sync_schedule(schedule, today) is not None:
                created += 1
            db.session.commit()
        except Exception as e:  # one bad schedule must not stop the rest
            db.session.rollback()
            logger.error(f"Error creating reminder for schedule #{schedule.id}: {e}")
    return created
