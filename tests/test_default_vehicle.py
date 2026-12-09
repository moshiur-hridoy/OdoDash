"""The user's default vehicle pre-selects every "add" form (#77).

Vehicles are listed by make, so the fallback is the alphabetically first one.
The default is deliberately *not* that one, so a form that ignores the setting
fails here instead of passing by coincidence.
"""
import re

import pytest

from app import db
from app.models import Vehicle

NEW_FORMS = [
    '/charging/new',
    '/maintenance/new',
    '/documents/new',
    '/reminders/new',
    '/recurring/new',
]


def _vehicle(owner, name, make):
    # Electric so the charging form, which only lists EVs, offers both.
    vehicle = Vehicle(owner_id=owner.id, name=name, vehicle_type='car', make=make,
                      model='X', fuel_type='electric', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _checked_vehicle(html):
    """Id of the pre-selected vehicle in a vehicle_id radio or <select>."""
    for tag in re.findall(r'<input[^>]*name="vehicle_id"[^>]*>', html):
        if ' checked' in tag:
            return int(re.search(r'value="(\d+)"', tag).group(1))
    for match in re.finditer(r'<option value="(\d+)"([^>]*)>', html):
        if 'selected' in match.group(2):
            return int(match.group(1))
    return None


@pytest.fixture
def two_vehicles(test_user):
    first = _vehicle(test_user, 'Alpha EV', 'Alpha')   # sorts first: the fallback
    later = _vehicle(test_user, 'Zeta EV', 'Zeta')     # what the user picks
    return first, later


@pytest.mark.parametrize('path', NEW_FORMS)
def test_form_falls_back_to_first_vehicle_without_default(auth_client, two_vehicles, path):
    first, _later = two_vehicles
    resp = auth_client.get(path)
    assert _checked_vehicle(resp.get_data(as_text=True)) == first.id


@pytest.mark.parametrize('path', NEW_FORMS)
def test_form_preselects_default_vehicle(auth_client, test_user, two_vehicles, path):
    _first, later = two_vehicles
    test_user.default_vehicle_id = later.id
    db.session.commit()
    resp = auth_client.get(path)
    assert _checked_vehicle(resp.get_data(as_text=True)) == later.id


@pytest.mark.parametrize('path', [p for p in NEW_FORMS if p != '/reminders/new'])
def test_explicit_vehicle_beats_default(auth_client, test_user, two_vehicles, path):
    first, later = two_vehicles
    test_user.default_vehicle_id = later.id
    db.session.commit()
    param = 'vehicle' if path == '/recurring/new' else 'vehicle_id'
    resp = auth_client.get(f'{path}?{param}={first.id}')
    assert _checked_vehicle(resp.get_data(as_text=True)) == first.id


def test_reminder_path_vehicle_beats_default(auth_client, test_user, two_vehicles):
    first, later = two_vehicles
    test_user.default_vehicle_id = later.id
    db.session.commit()
    resp = auth_client.get(f'/reminders/new/{first.id}')
    assert _checked_vehicle(resp.get_data(as_text=True)) == first.id


def test_reminder_ignores_default_the_user_cannot_access(auth_client, test_user,
                                                         admin_user, two_vehicles):
    first, _later = two_vehicles
    foreign = _vehicle(admin_user, 'Admin EV', 'Aaa')
    test_user.default_vehicle_id = foreign.id
    db.session.commit()
    resp = auth_client.get('/reminders/new')
    assert resp.status_code == 200
    assert _checked_vehicle(resp.get_data(as_text=True)) == first.id
