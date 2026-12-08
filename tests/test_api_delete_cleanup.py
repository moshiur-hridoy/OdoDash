"""Deleting over the API cleans up the same things as deleting on the web."""
from datetime import date

import pytest

from app import db
from app.models import Attachment, FuelPriceHistory, FuelStation


@pytest.fixture
def uploads(app, tmp_path):
    folder = tmp_path / 'uploads'
    folder.mkdir()
    app.config['UPLOAD_FOLDER'] = str(folder)
    return folder


def _receipt(uploads, name, **owner):
    (uploads / name).write_bytes(b'receipt')
    db.session.add(Attachment(filename=name, original_filename='receipt.pdf', **owner))
    db.session.commit()
    return uploads / name


def _price_row(log, user, **fields):
    station = FuelStation(user_id=user.id, name='Corner', times_used=3)
    db.session.add(station)
    db.session.flush()
    db.session.add(FuelPriceHistory(
        station_id=station.id, user_id=user.id, date=log.date,
        fuel_type='petrol', price_per_unit=log.price_per_unit, **fields))
    db.session.commit()
    return station


def test_deleting_a_fuel_log_removes_its_receipt(
        client, api_headers, uploads, sample_fuel_log):
    path = _receipt(uploads, 'fuel.pdf', fuel_log_id=sample_fuel_log.id)

    resp = client.delete(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers)

    assert resp.status_code == 200
    assert not path.exists()
    assert Attachment.query.count() == 0


def test_deleting_an_expense_removes_its_receipt(
        client, api_headers, uploads, sample_expense):
    path = _receipt(uploads, 'expense.pdf', expense_id=sample_expense.id)

    resp = client.delete(f'/api/v1/expenses/{sample_expense.id}', headers=api_headers)

    assert resp.status_code == 200
    assert not path.exists()
    assert Attachment.query.count() == 0


def test_a_receipt_still_in_use_is_kept(
        client, api_headers, uploads, sample_fuel_log, sample_expense):
    path = _receipt(uploads, 'shared.pdf', fuel_log_id=sample_fuel_log.id)
    _receipt(uploads, 'shared.pdf', expense_id=sample_expense.id)

    client.delete(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers)

    assert path.exists()


@pytest.mark.parametrize('linked', [True, False], ids=['linked', 'legacy'])
def test_deleting_a_fuel_log_removes_its_price_row(
        client, api_headers, test_user, sample_fuel_log, linked):
    station = _price_row(sample_fuel_log, test_user,
                         fuel_log_id=sample_fuel_log.id if linked else None)

    resp = client.delete(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers)

    assert resp.status_code == 200
    assert FuelPriceHistory.query.count() == 0
    assert db.session.get(FuelStation, station.id).times_used == 2
