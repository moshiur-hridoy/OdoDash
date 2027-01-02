"""Only administrators, on their own vehicles, reach the shared Tessie token."""
import pytest

from app import db
from app.models import AppSettings, Vehicle
from app.services.tessie import TessieService

VIN = '5YJ3E1EA7KF000001'


@pytest.fixture(autouse=True)
def calls(app, monkeypatch):
    """Configure a token and record every request that would reach Tessie."""
    AppSettings.set('tessie_api_token', 'admin-token')
    made = []

    def fake(result):
        def call(*args, **kwargs):
            made.append(args)
            return True, result
        return call

    monkeypatch.setattr(TessieService, 'get_vehicles', fake([{'vin': VIN}]))
    monkeypatch.setattr(TessieService, 'get_vehicle_state', fake({'odometer_km': 1000}))
    monkeypatch.setattr(TessieService, 'get_charges', fake([]))
    return made


def _vehicle(owner, **fields):
    vehicle = Vehicle(owner_id=owner.id, name='Car', vehicle_type='car',
                      fuel_type='electric', **fields)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _login(client, user, password):
    client.post('/auth/login', data={'username': user.username, 'password': password})


def _edit(client, vehicle, vin):
    return client.post(f'/vehicles/{vehicle.id}/edit', data={
        'name': 'Car', 'vehicle_type': 'car', 'fuel_type': 'electric',
        'tessie_vin': vin, 'tessie_enabled': 'on'})


def test_user_cannot_list_or_link(client, test_user, calls):
    vehicle = _vehicle(test_user)
    _login(client, test_user, 'TestPass123!')

    assert client.get('/api/tessie/vehicles').status_code == 403
    assert _edit(client, vehicle, VIN).status_code == 302
    assert vehicle.tessie_vin is None
    assert not vehicle.tessie_enabled
    assert calls == []


@pytest.mark.parametrize('action', ['tessie-refresh', 'tessie-import-charges'])
def test_previously_linked_vin_is_inert(client, test_user, calls, action):
    vehicle = _vehicle(test_user, tessie_vin=VIN, tessie_enabled=True)
    _login(client, test_user, 'TestPass123!')

    assert client.post(f'/api/vehicles/{vehicle.id}/{action}').status_code == 403
    assert not vehicle.uses_tessie_odometer()
    assert calls == []


def test_admin_can_still_link_and_use(client, admin_user, calls):
    vehicle = _vehicle(admin_user)
    _login(client, admin_user, 'AdminPass123!')

    assert client.get('/api/tessie/vehicles').status_code == 200
    _edit(client, vehicle, VIN)
    assert vehicle.tessie_vin == VIN
    assert client.post(f'/api/vehicles/{vehicle.id}/tessie-refresh').status_code == 200
    assert client.post(f'/api/vehicles/{vehicle.id}/tessie-import-charges').status_code == 200


def test_shared_editor_cannot_change_the_admins_vin(client, admin_user, test_user):
    vehicle = _vehicle(admin_user, tessie_vin=VIN, tessie_enabled=True)
    vehicle.shared_users.append(test_user)
    db.session.commit()
    _login(client, test_user, 'TestPass123!')

    _edit(client, vehicle, 'OTHERVIN')

    assert vehicle.tessie_vin == VIN


@pytest.mark.parametrize('action', ['tessie-refresh', 'tessie-import-charges'])
def test_shared_editor_cannot_call_tessie(client, admin_user, test_user, calls, action):
    vehicle = _vehicle(admin_user, tessie_vin=VIN, tessie_enabled=True)
    vehicle.shared_users.append(test_user)
    db.session.commit()
    _login(client, test_user, 'TestPass123!')

    assert client.post(f'/api/vehicles/{vehicle.id}/{action}').status_code == 403
    page = client.get(f'/vehicles/{vehicle.id}').data
    assert b'onclick="refreshTessieStatus(' not in page
    assert b'onclick="importTessieCharges(' not in page
    assert calls == []
