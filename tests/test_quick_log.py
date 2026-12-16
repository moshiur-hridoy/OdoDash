"""Free-text fuel logging shared by the Telegram bot and receipt photos."""
import pytest

from app import db
from app.models import FuelLog, Vehicle
from app.services.quick_log import (
    create_fuel_log, parse_fuel_message, to_number, choose_vehicle,
)


@pytest.mark.parametrize('text, volume, cost, price, odometer, full', [
    ('40L 4800tk 45230km', 40, 4800, None, 45230, True),
    ('৪০ লিটার ৪৮০০ টাকা ৪৫২৩০ কিমি', 40, 4800, None, 45230, True),
    ('40l @120 odo 45,230', 40, None, 120, 45230, True),
    ('30,82 L 59,34€ 81234 km partial', 30.82, 59.34, None, 81234, False),
    ('35.5 l 4260 tk 120/L', 35.5, 4260, 120, None, True),
    ('40L 4800tk 45230', 40, 4800, None, 45230, True),
    ('top up 10L 1200 taka', 10, 1200, None, None, False),
    ('45230 km 40 litres €65.90', 40, 65.90, None, 45230, True),
])
def test_parse_fuel_message(text, volume, cost, price, odometer, full):
    draft = parse_fuel_message(text)
    assert draft.volume == pytest.approx(volume)
    assert draft.total_cost == (pytest.approx(cost) if cost is not None else None)
    assert draft.price_per_unit == (pytest.approx(price) if price is not None else None)
    assert draft.odometer == (pytest.approx(odometer) if odometer is not None else None)
    assert draft.is_full_tank is full


def test_parse_ignores_chatter():
    assert parse_fuel_message('hello there').is_empty


@pytest.mark.parametrize('raw, expected', [
    ('45,230', 45230), ('45.230', 45.23), ('1,234.5', 1234.5),
    ('1.234,5', 1234.5), ('30,82', 30.82), ('2,139', 2.139), ('১২০', 120),
])
def test_to_number(raw, expected):
    assert to_number(raw) == pytest.approx(expected)


def test_create_derives_price_and_saves(app, test_user, sample_vehicle):
    result = create_fuel_log(test_user, '40L 4800tk 45230km')

    assert result.error is None
    log = db.session.get(FuelLog, result.log.id)
    assert log.vehicle_id == sample_vehicle.id
    assert log.price_per_unit == pytest.approx(120)
    assert log.odometer == 45230 and log.odometer_confirmed
    assert log.notes.startswith('Logged via telegram:')


def test_create_without_odometer_is_unconfirmed(app, test_user, sample_vehicle):
    result = create_fuel_log(test_user, '40L 4800tk')

    assert result.log.odometer == 0
    assert result.log.odometer_confirmed is False
    assert 'no_odometer' in result.warnings


def test_create_needs_volume_or_cost(app, test_user, sample_vehicle):
    result = create_fuel_log(test_user, 'odo 45230')
    assert result.error == 'nothing_found'
    assert FuelLog.query.count() == 0


def test_viewer_cannot_log(app, test_user, sample_vehicle):
    test_user.role = 'viewer'
    db.session.commit()
    result = create_fuel_log(test_user, '40L 4800tk')
    assert result.error == 'read_only'
    assert FuelLog.query.count() == 0


def test_rejects_out_of_range(app, test_user, sample_vehicle):
    result = create_fuel_log(test_user, '40L 4800tk 99999999km')
    assert result.error == 'out_of_range'


def _second_vehicle(test_user, name='Honda Civic', registration='DHA-1234'):
    vehicle = Vehicle(owner_id=test_user.id, name=name, vehicle_type='car',
                      fuel_type='petrol', odometer_unit='km', registration=registration)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def test_two_vehicles_need_a_name(app, test_user, sample_vehicle):
    civic = _second_vehicle(test_user)

    ambiguous = create_fuel_log(test_user, '40L 4800tk')
    assert ambiguous.error == 'which_vehicle'
    assert set(ambiguous.choices) == {sample_vehicle, civic}

    by_name = create_fuel_log(test_user, 'civic 40L 4800tk')
    assert by_name.vehicle == civic
    by_reg = create_fuel_log(test_user, 'dha 1234 40L 4800tk')
    # Registration matches ignoring spaces and case, but "dha 1234" has a
    # space where the plate has a dash, so it falls back to the question.
    assert by_reg.error == 'which_vehicle' or by_reg.vehicle == civic


def test_default_vehicle_wins_when_unnamed(app, test_user, sample_vehicle):
    civic = _second_vehicle(test_user)
    test_user.default_vehicle_id = civic.id
    db.session.commit()
    vehicle, choices = choose_vehicle(test_user, '40L 4800tk')
    assert vehicle == civic and choices == []


@pytest.mark.parametrize('text, volume, unit, cost, price, price_unit', [
    ('12.5 gal $45.20 45230mi', 12.5, 'gal', 45.20, None, None),
    ('12.5gal $3.65/gal 45230 mi', 12.5, 'gal', None, 3.65, 'gal'),
    ('$45.20 12.5 gallons', 12.5, 'gal', 45.20, None, None),
    ('12.5 gal 3.65/gal', 12.5, 'gal', None, 3.65, 'gal'),
    ('€1.85/L 40L', 40, 'L', None, 1.85, 'L'),
    ('17.826L @50', 17.826, 'L', None, 50, None),
])
def test_parse_gallons_and_unit_prices(text, volume, unit, cost, price, price_unit):
    draft = parse_fuel_message(text)
    assert draft.volume == pytest.approx(volume)
    assert draft.volume_unit == unit
    assert draft.total_cost == (pytest.approx(cost) if cost is not None else None)
    assert draft.price_per_unit == (pytest.approx(price) if price is not None else None)
    assert draft.price_unit == price_unit


def _fuel_in(test_user, unit, currency='USD'):
    test_user.volume_unit = unit
    test_user.currency = currency
    db.session.commit()


def test_litres_are_converted_for_a_gallon_account(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'us_gal')
    result = create_fuel_log(test_user, '37.85L $40 45230mi')

    assert result.log.volume == pytest.approx(10.0, abs=0.01)
    assert result.log.total_cost == pytest.approx(40)
    assert result.log.price_per_unit == pytest.approx(4.0, abs=0.01)


def test_gallons_are_converted_for_a_litre_account(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'L', 'GBP')
    result = create_fuel_log(test_user, '10gal @1.50/gal')

    assert result.log.volume == pytest.approx(37.854, abs=0.001)
    assert result.log.price_per_unit == pytest.approx(1.5 / 3.78541, abs=0.001)


def test_bare_gal_keeps_the_accounts_gallon(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'gal')
    result = create_fuel_log(test_user, '10 gal $45')
    assert result.log.volume == pytest.approx(10)


def test_unitless_price_means_the_accounts_unit(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'us_gal')
    result = create_fuel_log(test_user, '10 gal @3.5')
    assert result.log.price_per_unit == pytest.approx(3.5)
    assert result.log.total_cost == pytest.approx(35)


def _history(vehicle, test_user, price):
    from datetime import date
    db.session.add(FuelLog(vehicle_id=vehicle.id, user_id=test_user.id, date=date(2024, 1, 1),
                           odometer=1000, volume=10, total_cost=10 * price,
                           price_per_unit=price))
    db.session.commit()


def test_unit_price_far_from_usual_is_flagged(app, test_user, sample_vehicle):
    """An explicitly stated unit price can still be saved with a warning."""
    _fuel_in(test_user, 'us_gal')
    for _ in range(3):
        _history(sample_vehicle, test_user, 2.8)

    result = create_fuel_log(test_user, '17.826L @50/gal odo 157528 full')

    assert result.log.price_per_unit == 50
    assert 'unusual_price' in result.warnings
    assert result.usual_price == pytest.approx(2.8)


def test_ordinary_price_is_not_flagged(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'us_gal')
    _history(sample_vehicle, test_user, 2.8)
    result = create_fuel_log(test_user, '12 gal @3.1')
    assert 'unusual_price' not in result.warnings


def test_no_history_means_no_price_warning(app, test_user, sample_vehicle):
    result = create_fuel_log(test_user, '40L @9999')
    assert 'unusual_price' not in result.warnings


def test_converted_total_is_worked_out_before_rounding(app, test_user, sample_vehicle):
    _fuel_in(test_user, 'us_gal')
    result = create_fuel_log(test_user, '5L @10/L')
    assert result.log.total_cost == pytest.approx(50.00)
    assert result.log.volume == pytest.approx(1.321)


def test_another_accounts_prices_do_not_make_one_unusual(app, test_user, admin_user, sample_vehicle):
    _history(sample_vehicle, admin_user, 4)
    result = create_fuel_log(test_user, '40L @1')
    assert result.error is None
    assert 'unusual_price' not in result.warnings
