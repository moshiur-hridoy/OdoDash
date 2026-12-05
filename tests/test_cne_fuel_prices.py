"""Tests for the Chile CNE fuel price integration."""

from datetime import date, timedelta

import pytest
import requests

from app import db
from app.models import AppSettings, FuelPriceHistory, FuelStation
from app.services import cne_fuel_prices as cne
from app.services.cne_fuel_prices import (
    PRICE_SOURCE,
    SETTING_EMAIL,
    SETTING_ENABLED,
    SETTING_LAST_RUN,
    SETTING_PASSWORD,
    CNEFuelPriceService,
)
from app.utils import utcnow


def _price(price, unit='$/L', service='Asistido'):
    return {'unidad_cobro': unit, 'precio': price, 'fecha_actualizacion': '2026-12-03',
            'hora_actualizacion': '08:23:12', 'tipo_atencion': service}


def _station(code, lat, lng, precios, address='Alejandro Azolas 2693', comuna='Arica'):
    return {
        'codigo': code, 'en_mantenimiento': 0, 'horario_atencion': None,
        'distribuidor': {'marca': 'ABASTIBLE', 'logo': 'https://example.test/logo.jpg'},
        'ubicacion': {'nombre_region': 'Arica y Parinacota', 'codigo_region': '15',
                      'nombre_comuna': comuna, 'codigo_comuna': '15101',
                      'direccion': address, 'latitud': lat, 'longitud': lng},
        'punto_electrico': [],
        'precios': precios,
    }


# Shape of GET /api/v4/estaciones, taken from a live response (2026-12-05):
# a bare list, one record per station, prices keyed by CNE fuel code.
STATIONS_PAYLOAD = [
    _station('ab1510101', '-20.2133', '-70.1485', {
        '93': _price('1620.000'), '95': _price('1644.000'), '97': _price('1675.000'),
        'DI': _price('1505.000'), 'A93': _price('1612.000', service='Autoservicio'),
        'KE': _price('1300.000'), 'GLP': _price('625.000', '$/m3'),
    }),
    _station('co1310101', '-33.4489', '-70.6693', {'93': _price('1590.000')},
             address='Otra 1', comuna='Santiago'),
]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if self._payload is None:
            raise ValueError('no json')
        return self._payload


@pytest.fixture
def configured(app):
    AppSettings.set(SETTING_ENABLED, 'true')
    AppSettings.set(SETTING_EMAIL, 'me@example.test')
    AppSettings.set(SETTING_PASSWORD, 's3cret')


@pytest.fixture
def fake_api(monkeypatch):
    """Serve a token and STATIONS_PAYLOAD; record what was sent."""
    calls = {'post': [], 'get': []}

    def fake_post(url, data=None, **kwargs):
        calls['post'].append((url, data))
        return FakeResponse({'token': 'tok123'})

    def fake_get(url, headers=None, **kwargs):
        calls['get'].append((url, headers))
        return FakeResponse(STATIONS_PAYLOAD)

    monkeypatch.setattr(cne.requests, 'post', fake_post)
    monkeypatch.setattr(cne.requests, 'get', fake_get)
    return calls


@pytest.fixture
def cl_station(app, test_user):
    # ~100 m from CNE station 29
    station = FuelStation(user_id=test_user.id, name='Copec Vivar', brand='Copec',
                          latitude=-20.2140, longitude=-70.1480)
    db.session.add(station)
    db.session.commit()
    return station


class TestParsing:
    def test_maps_grades_and_skips_other_codes(self):
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert parsed[0]['site_id'] == 'ab1510101'
        assert parsed[0]['prices'] == {
            'petrol': 1620.0, 'petrol_mid': 1644.0,
            'petrol_premium': 1675.0, 'diesel': 1505.0,
        }
        assert parsed[0]['latitude'] == pytest.approx(-20.2133)

    def test_reads_address_and_comuna(self):
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert parsed[1]['address'] == 'Otra 1' and parsed[1]['comuna'] == 'Santiago'

    def test_station_with_only_m3_fuels_is_skipped(self):
        glp_only = _station('x1', '-18.46', '-70.29', {'GLP': _price('625.000', '$/m3')})
        assert CNEFuelPriceService.parse_stations([glp_only]) == []

    @pytest.mark.parametrize('payload', [None, {}, 'x', [None, {'codigo': None}], [{'codigo': 'a', 'precios': ['93']}]])
    def test_malformed_payloads_yield_nothing(self, payload):
        assert CNEFuelPriceService.parse_stations(payload) == []

    @pytest.mark.parametrize('price', ['0', '-1', 'nan', 'inf', 'n/a', None])
    def test_bad_prices_are_rejected(self, price):
        assert CNEFuelPriceService.normalise_price(price) is None

    def test_data_wrapper_is_not_the_api_format(self):
        assert CNEFuelPriceService.parse_stations({'data': STATIONS_PAYLOAD}) == []

    def test_bad_coordinates_become_none(self):
        raw = _station('x1', 'abc', '-70.6693', {'93': _price('1590.000')})
        assert CNEFuelPriceService.parse_stations([raw])[0]['latitude'] is None


class TestFetching:
    def test_logs_in_and_sends_bearer_token(self, configured, fake_api):
        stations, errors = CNEFuelPriceService.fetch_stations()
        assert errors == [] and len(stations) == 2
        assert fake_api['post'] == [(cne.LOGIN_URL, {'email': 'me@example.test', 'password': 's3cret'})]
        url, headers = fake_api['get'][0]
        assert url == cne.STATIONS_URL
        assert headers['Authorization'] == 'Bearer tok123'

    def test_without_credentials_nothing_is_requested(self, app, fake_api):
        stations, errors = CNEFuelPriceService.fetch_stations()
        assert stations == [] and errors == ['CNE: no API credentials configured']
        assert fake_api['post'] == []

    def test_failed_login_is_reported(self, configured, monkeypatch):
        monkeypatch.setattr(cne.requests, 'post', lambda *a, **k: FakeResponse({}, 401))
        assert CNEFuelPriceService.fetch_stations() == ([], ['CNE: login failed (HTTP 401)'])

    def test_network_error_does_not_leak_details(self, configured, monkeypatch):
        def boom(*a, **k):
            raise requests.exceptions.ConnectionError('password=s3cret')
        monkeypatch.setattr(cne.requests, 'post', boom)
        stations, errors = CNEFuelPriceService.fetch_stations()
        assert errors == ['CNE: ConnectionError']
        assert 's3cret' not in errors[0]


class TestMatching:
    def test_nearest_within_radius(self, cl_station):
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert CNEFuelPriceService.match_station(cl_station, parsed)['site_id'] == 'ab1510101'

    def test_too_far_is_unmatched(self, cl_station):
        cl_station.latitude, cl_station.longitude = -20.30, -70.20
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert CNEFuelPriceService.match_station(cl_station, parsed) is None

    def test_equally_close_stations_are_ambiguous(self, cl_station):
        twin = dict(STATIONS_PAYLOAD[0], codigo='twin')
        parsed = CNEFuelPriceService.parse_stations([STATIONS_PAYLOAD[0], twin])
        assert CNEFuelPriceService.match_station(cl_station, parsed) is None

    def test_numeric_cne_code_matches_the_stored_link(self, cl_station):
        cl_station.price_source, cl_station.external_id = PRICE_SOURCE, '30'
        parsed = CNEFuelPriceService.parse_stations([dict(STATIONS_PAYLOAD[1], codigo=30)])
        assert CNEFuelPriceService.match_station(cl_station, parsed)['site_id'] == '30'

    def test_nan_station_coordinates_do_not_match(self, cl_station):
        cl_station.latitude = float('nan')
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert CNEFuelPriceService.match_station(cl_station, parsed) is None

    def test_link_wins_over_distance(self, cl_station):
        cl_station.price_source, cl_station.external_id = PRICE_SOURCE, 'co1310101'
        parsed = CNEFuelPriceService.parse_stations(STATIONS_PAYLOAD)
        assert CNEFuelPriceService.match_station(cl_station, parsed)['site_id'] == 'co1310101'


class TestRefresh:
    def test_records_prices_and_link(self, configured, fake_api, cl_station):
        stats = CNEFuelPriceService.refresh_prices()
        assert stats['matched'] == 1 and stats['prices'] == 4
        assert cl_station.price_source == PRICE_SOURCE and cl_station.external_id == 'ab1510101'
        rows = {r.fuel_type: r.price_per_unit for r in
                FuelPriceHistory.query.filter_by(station_id=cl_station.id, date=date.today())}
        assert rows == {'petrol': 1620.0, 'petrol_mid': 1644.0, 'petrol_premium': 1675.0, 'diesel': 1505.0}
        assert AppSettings.get(SETTING_LAST_RUN)

    def test_idempotent_within_a_day(self, configured, fake_api, cl_station):
        CNEFuelPriceService.refresh_prices()
        assert CNEFuelPriceService.refresh_prices()['prices'] == 0
        assert FuelPriceHistory.query.filter_by(station_id=cl_station.id).count() == 4

    def test_skips_stations_without_coordinates(self, configured, fake_api, test_user):
        db.session.add(FuelStation(user_id=test_user.id, name='No coords'))
        db.session.commit()
        stats = CNEFuelPriceService.refresh_prices()
        assert stats['skipped'] == 1 and fake_api['post'] == []

    def test_dead_api_keeps_saved_prices(self, configured, cl_station, monkeypatch):
        monkeypatch.setattr(cne.requests, 'post', lambda *a, **k: FakeResponse({}, 500))
        stats = CNEFuelPriceService.refresh_prices()
        assert stats['source_available'] is False and stats['unmatched'] == 1
        assert FuelPriceHistory.query.count() == 0


class TestReviewHardening:
    @pytest.mark.parametrize('lat', [float('inf'), float('-inf'), 91.0])
    def test_bad_station_coordinates_do_not_break_the_refresh(
            self, configured, fake_api, cl_station, test_user, lat):
        bad = FuelStation(user_id=test_user.id, name='Typo', latitude=lat, longitude=-70.1480)
        db.session.add(bad)
        db.session.commit()
        stats = CNEFuelPriceService.refresh_prices()
        assert stats['matched'] == 1 and stats['unmatched'] == 1

    def test_single_station_refresh_keeps_the_schedule(self, configured, fake_api, cl_station):
        CNEFuelPriceService.refresh_prices([cl_station])
        assert AppSettings.get(SETTING_LAST_RUN) is None

    def test_failed_single_station_refresh_keeps_the_schedule(self, configured, cl_station, monkeypatch):
        monkeypatch.setattr(cne.requests, 'post', lambda *a, **k: FakeResponse({}, 401))
        CNEFuelPriceService.refresh_prices([cl_station])
        assert AppSettings.get(SETTING_LAST_RUN) is None

    def test_station_linked_to_another_provider_is_left_alone(self, configured, fake_api, cl_station):
        cl_station.price_source, cl_station.external_id = 'uk_fuel_prices', 'A1'
        db.session.commit()
        stats = CNEFuelPriceService.refresh_prices()
        assert stats == {**stats, 'skipped': 0, 'unmatched': 0, 'matched': 0}
        assert FuelPriceHistory.query.count() == 0

    def test_price_from_a_fill_up_is_not_overwritten(self, configured, fake_api, cl_station, test_user):
        logged = FuelPriceHistory(station_id=cl_station.id, user_id=test_user.id, fuel_log_id=None,
                                  date=date.today(), fuel_type='petrol', price_per_unit=1499.0)
        logged.fuel_log_id = 12345
        db.session.add(logged)
        db.session.commit()
        CNEFuelPriceService.refresh_prices()
        assert db.session.get(FuelPriceHistory, logged.id).price_per_unit == 1499.0
        assert FuelPriceHistory.query.filter_by(
            station_id=cl_station.id, fuel_type='petrol', fuel_log_id=None).one().price_per_unit == 1620.0

    def test_saving_settings_lets_the_scheduler_retry(self, admin_client):
        AppSettings.set(SETTING_LAST_RUN, utcnow().isoformat())
        admin_client.post('/auth/cne-fuel-settings', data={
            'cne_fuel_prices_enabled': 'on', 'cne_api_email': 'me@example.test'})
        assert not AppSettings.get(SETTING_LAST_RUN)


class TestScheduler:
    def test_skipped_when_disabled(self, app, fake_api, cl_station):
        assert CNEFuelPriceService.refresh_if_due() is None

    def test_runs_when_due(self, configured, fake_api, cl_station):
        assert CNEFuelPriceService.refresh_if_due()['matched'] == 1

    def test_failed_run_still_waits_for_the_interval(self, configured, cl_station, monkeypatch):
        """Wrong credentials must not mean a login attempt on every tick."""
        logins = []

        def failing_post(*a, **k):
            logins.append(1)
            return FakeResponse({}, 401)

        monkeypatch.setattr(cne.requests, 'post', failing_post)
        assert CNEFuelPriceService.refresh_if_due()['errors'] == ['CNE: login failed (HTTP 401)']
        assert CNEFuelPriceService.refresh_if_due() is None
        assert len(logins) == 1

    def test_skipped_when_run_recently(self, configured, fake_api, cl_station):
        AppSettings.set(SETTING_LAST_RUN, (utcnow() - timedelta(hours=1)).isoformat())
        assert CNEFuelPriceService.refresh_if_due() is None


class TestRoutes:
    def test_refresh_rejected_when_disabled(self, auth_client, cl_station):
        auth_client.post('/stations/cne-prices/refresh', follow_redirects=True)
        assert FuelPriceHistory.query.count() == 0

    def test_refresh_all_stations(self, auth_client, configured, fake_api, cl_station):
        response = auth_client.post('/stations/cne-prices/refresh', follow_redirects=True)
        assert response.status_code == 200
        assert FuelPriceHistory.query.filter_by(station_id=cl_station.id).count() == 4

    def test_refresh_single_station(self, auth_client, configured, fake_api, cl_station):
        response = auth_client.post(f'/stations/{cl_station.id}/cne-prices/refresh')
        assert response.status_code == 302
        assert FuelPriceHistory.query.filter_by(station_id=cl_station.id).count() == 4

    def test_station_without_coordinates_says_so(self, auth_client, configured, fake_api, test_user):
        station = FuelStation(user_id=test_user.id, name='No coords')
        db.session.add(station)
        db.session.commit()
        html = auth_client.post(f'/stations/{station.id}/cne-prices/refresh',
                                follow_redirects=True).data.decode()
        assert 'Give each station its latitude and longitude so it can be matched' in html
        assert 'within 1 km' not in html
        assert fake_api['post'] == []

    def test_mixed_refresh_names_both_problems(self, auth_client, configured, fake_api, test_user):
        db.session.add_all([
            FuelStation(user_id=test_user.id, name='No coords'),
            FuelStation(user_id=test_user.id, name='Far away', latitude=-20.30, longitude=-70.20),
        ])
        db.session.commit()
        html = auth_client.post('/stations/cne-prices/refresh', follow_redirects=True).data.decode()
        assert 'No CNE station found within 1 km' in html
        assert 'Give each station its latitude and longitude so it can be matched' in html

    def test_partial_match_still_reports_the_unmatched(self, auth_client, configured, fake_api,
                                                       cl_station, test_user):
        db.session.add(FuelStation(user_id=test_user.id, name='Far away', latitude=-20.30, longitude=-70.20))
        db.session.commit()
        html = auth_client.post('/stations/cne-prices/refresh', follow_redirects=True).data.decode()
        assert 'Updated 4 live prices from 1 forecourts' in html
        assert 'No CNE station found within 1 km' in html

    def test_button_follows_the_switch(self, auth_client, cl_station):
        assert b'cne-prices/refresh' not in auth_client.get('/stations/').data
        AppSettings.set(SETTING_ENABLED, 'true')
        assert b'cne-prices/refresh' in auth_client.get('/stations/').data


class TestSettings:
    def test_requires_admin(self, auth_client):
        auth_client.post('/auth/cne-fuel-settings', data={'cne_fuel_prices_enabled': 'on'})
        assert CNEFuelPriceService.is_enabled() is False

    def test_admin_saves_credentials(self, admin_client):
        admin_client.post('/auth/cne-fuel-settings', data={
            'cne_fuel_prices_enabled': 'on', 'cne_api_email': ' me@example.test ',
            'cne_api_password': 's3cret'})
        assert CNEFuelPriceService.is_enabled() is True
        assert AppSettings.get(SETTING_EMAIL) == 'me@example.test'
        assert AppSettings.get(SETTING_PASSWORD) == 's3cret'

    def test_blank_password_keeps_the_saved_one(self, admin_client):
        AppSettings.set(SETTING_PASSWORD, 's3cret')
        admin_client.post('/auth/cne-fuel-settings', data={'cne_api_email': 'x@example.test'})
        assert AppSettings.get(SETTING_PASSWORD) == 's3cret'
        assert CNEFuelPriceService.is_enabled() is False

    def test_page_never_renders_the_password(self, admin_client):
        AppSettings.set(SETTING_PASSWORD, 's3cret')
        html = admin_client.get('/auth/settings').data
        assert b'integration-cne-fuel' in html
        assert b's3cret' not in html
