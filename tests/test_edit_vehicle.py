"""Changing the vehicle on an edit form moves the record (dannymcc/may#460)."""
import re
from datetime import date

import pytest

from app.models import ChargingSession, Expense, Trip, Vehicle


@pytest.fixture
def two_evs(_db, test_user):
    vehicles = [Vehicle(owner_id=test_user.id, name=name, vehicle_type='car',
                        fuel_type='electric') for name in ('First', 'Second')]
    _db.session.add_all(vehicles)
    _db.session.commit()
    return vehicles


def _expense(**kwargs):
    record = Expense(category='other', description='Wash', cost=5, **kwargs)
    form = {'category': 'other', 'description': 'Wash', 'cost': '5'}
    return record, '/expenses/{}/edit', form


def _trip(**kwargs):
    record = Trip(start_odometer=100, end_odometer=120, purpose='business', **kwargs)
    form = {'start_odometer': '100', 'end_odometer': '120', 'purpose': 'business'}
    return record, '/trips/{}/edit', form


def _charging(**kwargs):
    return ChargingSession(**kwargs), '/charging/{}/edit', {}


def _saved(_db, test_user, build, vehicle):
    record, url, form = build(vehicle_id=vehicle.id, user_id=test_user.id,
                              date=date(2026, 3, 2))
    _db.session.add(record)
    _db.session.commit()
    return record, url.format(record.id), dict(form, date='2026-03-02')


@pytest.mark.parametrize('build', [_expense, _trip, _charging])
def test_edit_moves_record_to_picked_vehicle(_db, auth_client, test_user, two_evs, build):
    first, second = two_evs
    record, url, form = _saved(_db, test_user, build, first)

    response = auth_client.post(url, data=dict(form, vehicle_id=second.id))

    assert response.status_code == 302
    _db.session.refresh(record)
    assert record.vehicle_id == second.id


@pytest.mark.parametrize('build', [_expense, _trip, _charging])
def test_edit_cannot_move_record_to_someone_elses_vehicle(
        _db, auth_client, test_user, admin_user, two_evs, build):
    first, _second = two_evs
    private = Vehicle(owner_id=admin_user.id, name='Private', vehicle_type='car',
                      fuel_type='electric')
    _db.session.add(private)
    _db.session.commit()
    record, url, form = _saved(_db, test_user, build, first)

    auth_client.post(url, data=dict(form, vehicle_id=private.id))

    _db.session.refresh(record)
    assert record.vehicle_id == first.id


def test_charging_edit_keeps_a_vehicle_that_is_no_longer_electric(
        _db, auth_client, test_user, two_evs):
    first, _second = two_evs
    record, url, _form = _saved(_db, test_user, _charging, first)
    first.fuel_type = 'petrol'
    _db.session.commit()

    page = auth_client.get(url).get_data(as_text=True)

    assert re.search(
        rf'<input type="radio" name="vehicle_id" value="{first.id}"[^>]*checked', page)


@pytest.mark.parametrize('editing', [True, False])
def test_charging_form_tells_the_script_whether_it_is_editing(
        _db, auth_client, test_user, two_evs, editing):
    """The Tessie autofill must only run on a new session."""
    _record, url, _form = _saved(_db, test_user, _charging, two_evs[0])

    page = auth_client.get(url if editing else '/charging/new').get_data(as_text=True)

    assert f"var isEditing = {'true' if editing else 'false'};" in page
    assert 'var tessie = !isEditing &&' in page
