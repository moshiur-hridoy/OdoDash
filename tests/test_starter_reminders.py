"""Starter paperwork reminders offered after a vehicle is added (#41)."""
from datetime import date

from app import db
from app.models import Reminder, User, Vehicle, ROLE_VIEWER

NEW_CAR = {'name': 'Starter Car', 'vehicle_type': 'car', 'fuel_type': 'petrol',
           'tracking_unit': 'mileage'}


def _url(vehicle):
    return f'/reminders/starter/{vehicle.id}'


def test_creating_a_vehicle_offers_the_starter_step(auth_client):
    response = auth_client.post('/vehicles/new', data=NEW_CAR)
    vehicle = Vehicle.query.filter_by(name='Starter Car').one()
    assert response.status_code == 302
    assert response.headers['Location'].endswith(_url(vehicle))


def test_step_lists_each_paper_with_a_date_field(auth_client, sample_vehicle):
    html = auth_client.get(_url(sample_vehicle)).get_data(as_text=True)
    for key in ('insurance', 'registration', 'tax', 'mot', 'tax_token', 'fitness_certificate'):
        assert f'name="due_{key}"' in html
    assert 'Skip for now' in html
    assert f'/vehicles/{sample_vehicle.id}' in html


def test_dates_create_yearly_reminders_and_empty_ones_are_skipped(auth_client, sample_vehicle, test_user):
    response = auth_client.post(_url(sample_vehicle), data={
        'due_insurance': '2027-03-01',
        'due_tax': '2027-04-15',
        'due_mot': '',
    }, follow_redirects=True)
    assert b'Reminders created: 2' in response.data

    reminders = {r.reminder_type: r for r in Reminder.query.filter_by(vehicle_id=sample_vehicle.id)}
    assert set(reminders) == {'insurance', 'tax'}
    insurance = reminders['insurance']
    assert insurance.due_date == date(2027, 3, 1)
    assert insurance.title == 'Insurance Renewal'
    assert insurance.recurrence == 'yearly' and insurance.recurrence_interval == 1
    assert insurance.user_id == test_user.id


def test_bangladesh_papers_can_be_chosen(auth_client, sample_vehicle):
    auth_client.post(_url(sample_vehicle), data={
        'due_tax_token': '2027-06-30', 'due_fitness_certificate': '2027-07-31'})
    types = {r.reminder_type for r in Reminder.query.filter_by(vehicle_id=sample_vehicle.id)}
    assert types == {'tax_token', 'fitness_certificate'}


def test_skipping_with_every_date_empty_creates_nothing(auth_client, sample_vehicle):
    response = auth_client.post(_url(sample_vehicle), data={'due_insurance': ''})
    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'/vehicles/{sample_vehicle.id}')
    assert Reminder.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0


def test_a_bad_date_creates_nothing_and_keeps_what_was_typed(auth_client, sample_vehicle):
    response = auth_client.post(_url(sample_vehicle), data={
        'due_insurance': '2027-03-01', 'due_tax': 'not-a-date'})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'Invalid date for: Road Tax' in html
    assert 'value="2027-03-01"' in html
    assert Reminder.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0


def test_step_is_not_offered_again_once_the_vehicle_has_reminders(auth_client, sample_vehicle, test_user):
    db.session.add(Reminder(vehicle_id=sample_vehicle.id, user_id=test_user.id, title='x',
                            reminder_type='custom', due_date=date(2027, 1, 1)))
    db.session.commit()
    for send in (auth_client.get, auth_client.post):
        response = send(_url(sample_vehicle))
        assert response.status_code == 302
        assert response.headers['Location'].endswith(f'/vehicles/{sample_vehicle.id}')
    assert Reminder.query.filter_by(vehicle_id=sample_vehicle.id).count() == 1


def test_someone_elses_vehicle_is_refused(auth_client, admin_user):
    stranger = Vehicle(owner_id=admin_user.id, name='Not yours', vehicle_type='car', fuel_type='petrol')
    db.session.add(stranger)
    db.session.commit()
    response = auth_client.post(_url(stranger), data={'due_insurance': '2027-03-01'},
                                follow_redirects=True)
    assert b'Access denied' in response.data
    assert Reminder.query.filter_by(vehicle_id=stranger.id).count() == 0


def test_a_viewer_cannot_create_reminders(auth_client, sample_vehicle, test_user):
    test_user.role = ROLE_VIEWER
    db.session.commit()
    auth_client.post(_url(sample_vehicle), data={'due_insurance': '2027-03-01'})
    assert Reminder.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0


def test_login_required(client, sample_vehicle):
    response = client.get(_url(sample_vehicle))
    assert response.status_code == 302 and '/auth/login' in response.headers['Location']
