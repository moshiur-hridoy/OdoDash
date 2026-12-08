"""A synced station price is not a fill-up's own price row.

Deleting or editing a fill-up with no linked ``FuelPriceHistory`` row falls
back to matching on (user, date, price). A row written by a live price sync is
unlinked and carries the station owner's id, so it can match that search.
Only a row saved together with the log counts as its own.
"""

from datetime import date, timedelta

import pytest

from app import db
from app.models import FuelLog, FuelPriceHistory, FuelStation
from app.services.uk_fuel_prices import UKFuelPriceService
from app.utils import utcnow


PRICE = 1.459


@pytest.fixture
def station(app, test_user):
    station = FuelStation(user_id=test_user.id, name='Shell Westminster', times_used=3)
    db.session.add(station)
    db.session.commit()
    return station


def _sync(station, day):
    UKFuelPriceService.record_prices(station, {'prices': {'petrol': PRICE}}, on_date=day)
    db.session.commit()


def _unlinked_log(vehicle, user, day, created_at):
    log = FuelLog(vehicle_id=vehicle.id, user_id=user.id, date=day,
                  odometer=40000, volume=40, price_per_unit=PRICE,
                  created_at=created_at)
    db.session.add(log)
    db.session.commit()
    return log


def _legacy_row(station, user, log):
    """The row an old version saved straight after the log, with no link."""
    row = FuelPriceHistory(
        station_id=station.id, user_id=user.id, date=log.date,
        fuel_type='petrol', price_per_unit=PRICE,
        created_at=log.created_at + timedelta(milliseconds=20))
    db.session.add(row)
    db.session.commit()
    return row


def _edit(client, log, price):
    client.post(f'/fuel/{log.id}/edit', data={
        'vehicle_id': str(log.vehicle_id),
        'date': log.date.isoformat(),
        'odometer': '40000',
        'volume': '40',
        'price_per_unit': price,
    })


# The sync row is written now; the log was entered hours before or after it.
ENTERED = pytest.mark.parametrize(
    'hours_from_sync', [-3, 3], ids=['log-before-sync', 'log-after-sync'])


@ENTERED
def test_delete_keeps_synced_price(
        auth_client, test_user, sample_vehicle, station, hours_from_sync):
    log = _unlinked_log(sample_vehicle, test_user, date.today(),
                        utcnow() + timedelta(hours=hours_from_sync))
    _sync(station, date.today())

    auth_client.post(f'/fuel/{log.id}/delete')

    assert db.session.get(FuelLog, log.id) is None
    assert FuelPriceHistory.query.filter_by(station_id=station.id).count() == 1
    db.session.refresh(station)
    assert station.times_used == 3


@ENTERED
def test_edit_does_not_adopt_synced_price(
        auth_client, test_user, sample_vehicle, station, hours_from_sync):
    log = _unlinked_log(sample_vehicle, test_user, date.today(),
                        utcnow() + timedelta(hours=hours_from_sync))
    _sync(station, date.today())

    _edit(auth_client, log, '1.999')

    row = FuelPriceHistory.query.filter_by(station_id=station.id).one()
    assert row.fuel_log_id is None
    assert row.price_per_unit == PRICE


def test_delete_removes_row_saved_with_the_log(
        auth_client, test_user, sample_vehicle, station):
    log = _unlinked_log(sample_vehicle, test_user, date.today(),
                        utcnow() - timedelta(hours=3))
    _legacy_row(station, test_user, log)
    synced = FuelStation(user_id=test_user.id, name='BP Piccadilly', times_used=3)
    db.session.add(synced)
    db.session.commit()
    _sync(synced, date.today())

    auth_client.post(f'/fuel/{log.id}/delete')

    assert [r.station_id for r in FuelPriceHistory.query.all()] == [synced.id]
    db.session.refresh(station)
    db.session.refresh(synced)
    assert (station.times_used, synced.times_used) == (2, 3)


def test_edit_adopts_row_saved_with_the_log(
        auth_client, test_user, sample_vehicle, station):
    log = _unlinked_log(sample_vehicle, test_user, date.today(),
                        utcnow() - timedelta(days=200))
    legacy = _legacy_row(station, test_user, log)

    _edit(auth_client, log, '1.999')

    row = FuelPriceHistory.query.filter_by(station_id=station.id).one()
    assert row.id == legacy.id
    assert row.fuel_log_id == log.id
    assert row.price_per_unit == 1.999
