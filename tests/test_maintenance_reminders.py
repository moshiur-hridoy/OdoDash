"""Maintenance schedules raise reminders by date or odometer (#72)."""
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from app import db
from app.models import FuelLog, MaintenanceSchedule, Reminder, Vehicle
from app.services.maintenance_reminders import sync_all
from app.services.reminder_processor import process_due_reminders


@pytest.fixture
def ute(_db, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Ute', vehicle_type='car',
                      fuel_type='diesel', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _drive_to(vehicle, odometer):
    db.session.add(FuelLog(vehicle_id=vehicle.id, user_id=vehicle.owner_id,
                           date=date.today(), odometer=odometer))
    db.session.commit()


def _ruc(vehicle, **kwargs):
    """A Road Use Charge paid from 60,000 to 65,000 km, warned 1,000 ahead."""
    fields = dict(name='RUC', maintenance_type='other', interval_km=5000,
                  last_performed_odometer=60000, remind_miles_before=1000, auto_remind=True)
    fields.update(kwargs)
    schedule = MaintenanceSchedule(vehicle_id=vehicle.id, user_id=vehicle.owner_id, **fields)
    schedule.calculate_next_due()
    db.session.add(schedule)
    db.session.commit()
    return schedule


def test_reminder_appears_at_the_lead_distance_and_only_once(ute):
    _ruc(ute)
    _drive_to(ute, 63900)
    assert sync_all() == 0

    _drive_to(ute, 64000)
    assert sync_all() == 1
    assert sync_all() == 0

    reminder = Reminder.query.one()
    assert reminder.due_odometer == 65000
    assert not reminder.has_date()
    assert reminder.is_upcoming() and not reminder.is_overdue()
    assert reminder.to_dict()['due_date'] is None


def test_overdue_by_reading_not_by_the_calendar(ute):
    _ruc(ute)
    _drive_to(ute, 64200)
    sync_all()
    reminder = Reminder.query.one()
    reminder.due_date = date.today() - timedelta(days=30)
    db.session.commit()
    assert not reminder.is_overdue()

    _drive_to(ute, 65100)
    assert reminder.is_overdue()
    assert reminder.urgency_days() < 0


def test_completing_or_deleting_the_reminder_does_not_bring_it_back(ute):
    _ruc(ute)
    _drive_to(ute, 64200)
    sync_all()
    db.session.delete(Reminder.query.one())
    db.session.commit()
    assert sync_all() == 0


def test_recording_the_work_closes_it_and_starts_the_next_cycle(auth_client, ute):
    schedule = _ruc(ute)
    _drive_to(ute, 64200)
    sync_all()
    old = Reminder.query.one()

    auth_client.post(f'/maintenance/{schedule.id}/complete', data={'odometer': '65000'})
    db.session.refresh(old)
    assert old.is_completed

    _drive_to(ute, 69100)
    assert sync_all() == 1
    assert Reminder.query.filter_by(is_completed=False).one().due_odometer == 70000


def test_date_schedule_raises_a_dated_reminder(ute):
    due = date.today() + timedelta(days=5)
    _ruc(ute, interval_km=None, last_performed_odometer=None,
         next_due_date=due, remind_days_before=7)
    assert sync_all() == 1
    reminder = Reminder.query.one()
    assert reminder.has_date() and reminder.due_date == due


def test_switched_off_schedule_raises_nothing(ute):
    _ruc(ute, auto_remind=False)
    _drive_to(ute, 64500)
    assert sync_all() == 0


def test_deleting_the_schedule_closes_its_reminder(auth_client, ute):
    schedule = _ruc(ute)
    _drive_to(ute, 64200)
    sync_all()

    auth_client.post(f'/maintenance/{schedule.id}/delete')

    reminder = Reminder.query.one()
    assert reminder.is_completed
    assert reminder.maintenance_schedule_id is None


def test_form_saves_the_distance_and_raises_at_once(auth_client, ute):
    _drive_to(ute, 64200)
    auth_client.post('/maintenance/new', data={
        'vehicle_id': ute.id, 'name': 'RUC', 'maintenance_type': 'other',
        'interval_km': '5000', 'last_performed_odometer': '60000',
        'remind_miles_before': '1000', 'auto_remind': 'on'})

    assert MaintenanceSchedule.query.one().remind_miles_before == 1000
    assert Reminder.query.one().due_odometer == 65000


def test_pages_show_the_reading_instead_of_a_date(auth_client, ute):
    _ruc(ute)
    _drive_to(ute, 64200)
    sync_all()

    for url in ('/reminders/', f'/vehicles/{ute.id}'):
        page = auth_client.get(url).get_data(as_text=True)
        assert 'Due at 65000 km' in page, url
        assert '800 km left' in page, url
    assert '800 km left' in auth_client.get('/dashboard').get_data(as_text=True)


def test_vehicle_page_marks_maintenance_overdue_by_odometer(auth_client, ute):
    _ruc(ute, auto_remind=False)
    _drive_to(ute, 65100)
    page = auth_client.get(f'/vehicles/{ute.id}').get_data(as_text=True)
    assert 'vp-alert--danger' in page


def test_notification_names_the_reading(ute, test_user):
    test_user.email_reminders = True
    test_user.notification_method = 'email'
    _ruc(ute)
    _drive_to(ute, 64200)

    with patch('app.services.reminder_processor.NotificationService.send_notification',
               return_value=(True, None)) as send:
        process_due_reminders()

    _user, title, message = send.call_args.args
    assert title == 'Reminder: RUC (due at 65,000 km)'
    assert 'Due: at 65,000 km' in message
