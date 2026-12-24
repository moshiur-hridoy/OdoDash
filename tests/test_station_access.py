"""Only a station's owner or an admin may change it (GHSA-qcrh-rhw2-ppf4)."""
from datetime import date

import pytest

from app import db
from app.models import FuelLog, FuelStation, User, Vehicle


def _user(name):
    user = User(username=name, email=f'{name}@example.com')
    user.set_password('TestPass123!')
    db.session.add(user)
    db.session.commit()
    return user


def _login(client, username, password='TestPass123!'):
    client.post('/auth/login', data={'username': username, 'password': password})


@pytest.fixture
def station(app):
    owner = _user('alice')
    station = FuelStation(user_id=owner.id, name='Alice Fuel', is_favorite=False)
    db.session.add(station)
    db.session.commit()
    return station


def test_other_user_cannot_change_station(client, station):
    _user('mallory')
    _login(client, 'mallory')
    base = f'/stations/{station.id}'

    assert client.get(f'{base}/edit').status_code == 403
    assert client.post(f'{base}/edit', data={'name': 'Changed'}).status_code == 403
    assert client.post(f'{base}/favorite').status_code == 403
    assert client.post(f'{base}/delete').status_code == 403

    db.session.expire_all()
    kept = db.session.get(FuelStation, station.id)
    assert kept.name == 'Alice Fuel'
    assert not kept.is_favorite


def test_other_user_sees_station_without_controls(client, station):
    _user('mallory')
    _login(client, 'mallory')

    page = client.get('/stations/').get_data(as_text=True)

    assert 'Alice Fuel' in page
    assert f'/stations/{station.id}/edit' not in page
    assert client.get(f'/stations/{station.id}/prices').status_code == 200


def test_owner_can_change_station(client, station):
    _login(client, 'alice')
    base = f'/stations/{station.id}'

    assert f'{base}/edit' in client.get('/stations/').get_data(as_text=True)
    assert client.post(f'{base}/favorite').status_code == 200
    assert client.post(f'{base}/delete').status_code == 302
    assert db.session.get(FuelStation, station.id) is None


def test_admin_rename_updates_owners_fuel_logs(client, station, admin_user):
    vehicle = Vehicle(owner_id=station.user_id, name='Alice car',
                      vehicle_type='car', fuel_type='petrol')
    db.session.add(vehicle)
    db.session.commit()
    log = FuelLog(vehicle_id=vehicle.id, user_id=station.user_id,
                  date=date(2026, 12, 1), odometer=100,
                  station=station.display_name)
    db.session.add(log)
    db.session.commit()
    _login(client, 'admin', 'AdminPass123!')

    response = client.post(f'/stations/{station.id}/edit', data={'name': 'New Name'})

    assert response.status_code == 302
    db.session.expire_all()
    assert db.session.get(FuelLog, log.id).station == 'New Name'
