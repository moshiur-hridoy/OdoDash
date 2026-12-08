import io
import zipfile
from datetime import date

from app import db
from app.models import Expense, FuelLog, MaintenanceSchedule, Vehicle, VehiclePart, VehicleSpec
from app.services.acar_import import AcarImportError, import_acar, parse_abp, parse_csv, parse_upload

VEHICLES = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<vehicles><vehicle id="1"><name>Lotus</name><make>Lotus</make><model>Esprit</model>
<year>2002</year><license-plate>DEV8</license-plate><vin>V1</vin><fuel-tank-capacity>16.0</fuel-tank-capacity>
<purchase-date>10/02/2012</purchase-date><purchase-odometer-reading>60288.0</purchase-odometer-reading>
<active>true</active><notes>n</notes>
<fillup-records><fillup-record id="1"><date>09/12/2026 - 11:14</date><odometer-reading>65300.0</odometer-reading>
<price-per-volume-unit>6.399</price-per-volume-unit><total-cost>38.0</total-cost><volume>5.939</volume>
<partial>true</partial><previous-missed-fillups>false</previous-missed-fillups><fuel-brand>76</fuel-brand>
<fuel-type-id>1</fuel-type-id><notes/></fillup-record></fillup-records>
<service-records><service-record id="1"><date>08/09/2025 - 15:30</date><service-center-name>Shop</service-center-name>
<notes/><odometer-reading>65040.0</odometer-reading><total-cost>554.17</total-cost>
<services><service id="5"/><service id="6"/></services></service-record></service-records>
<expense-records><expense-record id="1"><date>06/24/2023 - 13:36</date><expense-center-name>DOL</expense-center-name>
<odometer-reading>64969.0</odometer-reading><total-cost>225.83</total-cost>
<expenses><expense id="9"/></expenses></expense-record></expense-records>
<service-reminders><service-reminder id="1" service-id="5"><time>6</time><distance>5000</distance></service-reminder>
<service-reminder id="2" service-id="6"><time>0</time><distance>0</distance></service-reminder></service-reminders>
<body-style>Coupe</body-style><color>Silver</color><vehicle-parts><vehicle-part id="1"><name>Oil Filter</name><part-number>ERR3340</part-number><type/><brand>Mann</brand><color/><size/><volume>0.0</volume><pressure>0.0</pressure><quantity>0</quantity><notes>$19.35</notes></vehicle-part>
<vehicle-part id="2"><name>Tires</name><part-number/><type/><brand/><color/><size>235/35ZR19</size><volume>0.0</volume><pressure>35.0</pressure><quantity>4</quantity><notes/></vehicle-part></vehicle-parts>
</vehicle></vehicles>"""

FILES = {
    'vehicles.xml': VEHICLES,
    'services.xml': '<services><service id="5"><name>Engine Oil</name></service><service id="6"><name>Oil Filter</name></service></services>',
    'expenses.xml': '<expenses><expense id="9"><name>Registration</name></expense></expenses>',
    'fuel-types.xml': '<fuel-types><fuel-type id="1"><category>gasoline</category></fuel-type></fuel-types>',
    'preferences.xml': '<preferences><preference name="acar.distance-unit">mi</preference>'
                       '<preference name="acar.volume-unit">gal (US)</preference></preferences>',
}


def make_abp():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for k, v in FILES.items():
            z.writestr(k, v)
    return buf.getvalue()


CSV = '''﻿Metadata
"aCar Version","Date Format","Time Format"
"4.8.6","MM/dd/yyyy","hh:mm a"


Vehicles
"Name","Make","Model","Active","Year","License Plate","VIN","Fuel Tank Capacity","Purchase Odometer Reading","Purchase Date","Notes"
"Scion tC","Scion","xtC","Yes","2007","P","V2","14.5","1.0","","note"


Fill-Up Records
"Vehicle","Date","Time","Odometer Reading","Distance Unit","Volume","Volume Unit","Price per Unit","Total Cost","Partial Fill-Up?","Previously Missed Fill-Ups?","Fuel Type","Fuel Brand","Notes"
"Scion tC","11/07/2026","01:53 PM","175,369","mi","11.355","gal","$6.299","$71.53","No","No","Gasoline - Regular (87)","Shell",""


Service Records
"Vehicle","Date","Time","Odometer Reading","Distance Unit","Services","Total Cost","Service Center Name","Notes"
"Scion tC","09/24/2026","08:30 PM","174,887","mi","Oil Filter, Battery","$1,695.00","Midas",""


Expense Records
"Vehicle","Date","Time","Odometer Reading","Distance Unit","Expenses","Total Cost","Expense Center Name","Notes"
"Scion tC","08/27/2022","01:30 PM","165,068","mi","Car Wash","$43.00","Rosehill",""
'''


def test_parse_abp():
    p = parse_abp(io.BytesIO(make_abp()))
    assert p['volume_unit'] == 'us_gal' and p['distance_unit'] == 'mi'
    v = p['vehicles'][0]
    assert v['name'] == 'Lotus' and v['registration'] == 'DEV8'
    assert v['fillups'][0]['partial'] is True
    assert v['services'][0]['names'] == ['Engine Oil', 'Oil Filter']
    assert v['expenses'][0]['names'] == ['Registration']
    assert v['expenses'][0]['date'] == date(2023, 6, 24)
    assert [p['name'] for p in v['parts']] == ['Oil Filter', 'Tires']
    assert v['reminders'] == [dict(name='Engine Oil', months=6, distance=5000.0)]


def test_parse_csv_numbers_and_sections():
    p = parse_csv(CSV)
    v = p['vehicles'][0]
    assert v['fillups'][0]['odometer'] == 175369
    assert v['fillups'][0]['total'] == 71.53
    assert v['services'][0]['total'] == 1695.0
    assert v['services'][0]['names'] == ['Oil Filter', 'Battery']
    assert p['volume_unit'] == 'us_gal'  # bare "gal" in aCar CSVs is US


def test_rejects_garbage():
    import pytest
    with pytest.raises(AcarImportError):
        parse_upload('x.abp', b'not a zip')
    with pytest.raises(AcarImportError):
        parse_csv('hello\nworld\n')


def test_import_converts_units_and_is_idempotent(app, test_user):
    test_user.volume_unit = 'L'
    db.session.commit()
    parsed = parse_abp(io.BytesIO(make_abp()))
    stats = import_acar(parsed, test_user)
    assert stats['vehicles'] == 1 and stats['fuel_logs'] == 1
    assert stats['services'] == 1 and stats['expenses'] == 1 and stats['parts'] == 2
    assert stats['reminders'] == 1
    sched = MaintenanceSchedule.query.one()
    assert (sched.name, sched.maintenance_type, sched.interval_months) == ('Engine Oil', 'oil_change', 6)
    assert sched.last_performed_date == date(2025, 8, 9) and sched.last_performed_odometer == 65040
    assert {(sp.label, sp.value) for sp in VehicleSpec.query.all()} >= {('Colour', 'Silver')}
    assert 'Payment' not in (FuelLog.query.one().notes or '')
    parts = {p.name: p for p in VehiclePart.query.all()}
    assert parts['Oil Filter'].part_type == 'oil_filter' and parts['Oil Filter'].part_number == 'ERR3340'
    assert parts['Oil Filter'].specification == 'Brand: Mann'
    assert parts['Tires'].part_type == 'tire' and parts['Tires'].quantity == 4
    assert 'Pressure: 35' in parts['Tires'].specification
    veh = Vehicle.query.filter_by(name='Lotus').one()
    assert round(veh.tank_capacity, 1) == 60.6  # 16 US gal in litres
    log = FuelLog.query.filter_by(vehicle_id=veh.id).one()
    assert round(log.volume, 2) == 22.48  # 5.939 US gal in litres
    assert log.is_full_tank is False
    cats = {e.category for e in Expense.query.filter_by(vehicle_id=veh.id)}
    assert cats == {'maintenance', 'registration'}
    again = import_acar(parsed, test_user)
    assert again['vehicles'] == 0 and again['fuel_logs'] == 0
    assert again['services'] == 0 and again['expenses'] == 0 and again['parts'] == 0 and again['reminders'] == 0


def test_route_requires_login_and_imports(client, auth_client):
    assert client.post('/api/import/acar').status_code in (302, 401)
    resp = auth_client.post('/api/import/acar', data={
        'file': (io.BytesIO(make_abp()), 'a.abp')}, content_type='multipart/form-data',
        follow_redirects=True)
    assert resp.status_code == 200
    assert Vehicle.query.filter_by(name='Lotus').count() == 1


MIXED_CSV = CSV.replace(
    '"Scion tC","11/07/2026","01:53 PM","175,369","mi","11.355","gal","$6.299","$71.53"',
    '"Scion tC","11/07/2026","01:53 PM","175,369","mi","11.355","gal","$6.299","$71.53"\n'
    '"Scion tC","11/08/2026","01:53 PM","282,000","km","40.0","L","$1.500","$60.00"')


def test_csv_units_are_applied_per_row(app, test_user):
    test_user.volume_unit = 'us_gal'
    test_user.distance_unit = 'mi'
    db.session.commit()
    import_acar(parse_csv(MIXED_CSV), test_user)
    logs = {f.date: f for f in FuelLog.query.all()}
    mi_row, km_row = logs[date(2026, 11, 7)], logs[date(2026, 11, 8)]
    assert mi_row.odometer == 175369 and mi_row.volume == 11.355
    assert round(km_row.odometer) == round(282000 * 0.621371)
    assert round(km_row.volume, 2) == 10.57  # 40 L in US gallons
    assert round(km_row.price_per_unit, 3) == 5.678  # $1.50/L per US gallon


def test_price_is_scaled_even_without_a_total(app, test_user):
    test_user.volume_unit = 'L'
    db.session.commit()
    parsed = parse_csv(CSV.replace('"$71.53"', '""'))
    import_acar(parsed, test_user)
    log = FuelLog.query.one()
    assert log.total_cost is None
    assert round(log.price_per_unit, 3) == round(6.299 / 3.78541, 3)


def test_starting_odometer_follows_the_vehicle_unit(app, test_user):
    test_user.distance_unit = 'km'
    db.session.commit()
    import_acar(parse_abp(io.BytesIO(make_abp())), test_user)
    veh = Vehicle.query.filter_by(name='Lotus').one()
    assert round(veh.starting_odometer) == round(60288 * 1.609344)


def test_rejects_lookalike_files():
    import pytest
    with pytest.raises(AcarImportError):
        parse_csv('Vehicles\nhello\nworld\n')
    bad_root = io.BytesIO()
    with zipfile.ZipFile(bad_root, 'w') as z:
        z.writestr('vehicles.xml', '<something><vehicle/></something>')
    with pytest.raises(AcarImportError):
        parse_abp(io.BytesIO(bad_root.getvalue()))
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, 'w') as z:
        z.writestr('vehicles.xml', '<!DOCTYPE v [<!ENTITY a "x">]><vehicles/>')
    with pytest.raises(AcarImportError):
        parse_abp(io.BytesIO(bomb.getvalue()))
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, 'w') as z:
        z.writestr('vehicles.xml', '<vehicles/>')
    with pytest.raises(AcarImportError):
        parse_abp(io.BytesIO(empty.getvalue()))


def test_same_name_different_vin_is_a_different_vehicle(app, test_user):
    db.session.add(Vehicle(owner_id=test_user.id, name='Lotus', vehicle_type='car', vin='OTHERVIN'))
    db.session.commit()
    parsed = parse_abp(io.BytesIO(make_abp()))
    stats = import_acar(parsed, test_user)
    assert stats['vehicles'] == 1
    names = sorted(v.name for v in Vehicle.query.all())
    assert names == ['Lotus', 'Lotus (V1)']
    # Importing again finds the new car by VIN rather than adding a third.
    assert import_acar(parsed, test_user)['vehicles'] == 0
    assert Vehicle.query.count() == 2


def test_renamed_vehicle_is_found_by_vin(app, test_user):
    parsed = parse_abp(io.BytesIO(make_abp()))
    import_acar(parsed, test_user)
    Vehicle.query.filter_by(name='Lotus').one().name = 'My Esprit'
    db.session.commit()
    stats = import_acar(parsed, test_user)
    assert stats['vehicles'] == 0 and stats['fuel_logs'] == 0
    assert Vehicle.query.count() == 1


def test_long_names_keep_the_vin_suffix(app, test_user):
    long_name = 'L' * 100
    db.session.add(Vehicle(owner_id=test_user.id, name=long_name, vehicle_type='car', vin='OTHERVIN'))
    db.session.commit()
    xml = VEHICLES.replace('<name>Lotus</name>', f'<name>{long_name}</name>')
    files = dict(FILES, **{'vehicles.xml': xml})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for k, v in files.items():
            z.writestr(k, v)
    import_acar(parse_abp(io.BytesIO(buf.getvalue())), test_user)
    names = sorted(v.name for v in Vehicle.query.all())
    assert len(names) == 2 and names[0] != names[1]
    assert all(len(n) <= 100 for n in names) and any(n.endswith(' (V1)') for n in names)


def test_csv_with_same_named_vehicles_is_refused():
    import pytest
    dup = CSV.replace('"Scion tC","Scion","xtC","Yes","2007","P","V2","14.5","1.0","","note"',
                      '"Scion tC","Scion","xtC","Yes","2007","P","V2","14.5","1.0","","note"\n'
                      '"Scion tC","Scion","xtC","Yes","2008","Q","V3","14.5","1.0","","other"')
    assert dup != CSV
    with pytest.raises(AcarImportError):
        parse_csv(dup)


def test_import_is_blocked_in_the_demo():
    from app.demo import BLOCKED_ENDPOINTS
    assert 'api.import_acar_data' in BLOCKED_ENDPOINTS


def test_dtd_is_refused_in_any_encoding():
    import pytest
    doc = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE v [<!ENTITY a "x">]><vehicles><vehicle/></vehicles>'
    for payload in (doc.encode('utf-16'), doc.replace('UTF-16', 'UTF-8').encode()):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('vehicles.xml', payload)
        with pytest.raises(AcarImportError):
            parse_abp(io.BytesIO(buf.getvalue()))


def test_refuses_to_import_into_an_hours_tracked_vehicle(app, test_user):
    import pytest
    db.session.add(Vehicle(owner_id=test_user.id, name='Lotus', vehicle_type='car',
                           tracking_unit='hours', vin='V1'))
    db.session.commit()
    parsed = parse_abp(io.BytesIO(make_abp()))
    with app.test_request_context(), pytest.raises(AcarImportError):
        import_acar(parsed, test_user)
    db.session.rollback()
    assert FuelLog.query.count() == 0


def _csv_with_dates(*fill_dates, declared='MM/dd/yyyy'):
    rows = ''.join(
        f'"Scion tC","{d}","01:53 PM","{175000 + i}","mi","10.0","gal","$3.000","$30.00","No","No","Gasoline - Regular (87)","Shell",""\n'
        for i, d in enumerate(fill_dates))
    return (CSV.split('Fill-Up Records')[0].replace('"MM/dd/yyyy"', f'"{declared}"')
            + 'Fill-Up Records\n'
            + CSV.split('Fill-Up Records\n')[1].split('\n')[0] + '\n' + rows)


def test_day_first_file_is_read_day_first_throughout():
    # 25/03 proves the whole file is day-first, so 05/03 is 5 March, not 3 May.
    parsed = parse_csv(_csv_with_dates('05/03/2024', '25/03/2024'))
    dates = [f['date'] for f in parsed['vehicles'][0]['fillups']]
    assert dates == [date(2024, 3, 5), date(2024, 3, 25)]


def test_month_first_file_is_read_month_first_throughout():
    parsed = parse_csv(_csv_with_dates('05/03/2024', '03/25/2024'))
    dates = [f['date'] for f in parsed['vehicles'][0]['fillups']]
    assert dates == [date(2024, 5, 3), date(2024, 3, 25)]


def test_all_ambiguous_dates_follow_the_declared_format():
    parsed = parse_csv(_csv_with_dates('05/03/2024', declared='dd/MM/yyyy'))
    assert parsed['vehicles'][0]['fillups'][0]['date'] == date(2024, 3, 5)
    parsed = parse_csv(_csv_with_dates('05/03/2024'))
    assert parsed['vehicles'][0]['fillups'][0]['date'] == date(2024, 5, 3)


def test_mixed_date_orders_are_refused():
    import pytest
    with pytest.raises(AcarImportError):
        parse_csv(_csv_with_dates('25/03/2024', '03/25/2024'))


def test_decimal_comma_files_are_refused():
    import pytest
    for bad in (CSV.replace('"11.355"', '"11,355"'),
                CSV.replace('"$6.299"', '"6,299"'),
                CSV.replace('"$43.00"', '"43,50"'),
                CSV.replace('"$1,695.00"', '"1.695,00"')):
        assert bad != CSV
        with pytest.raises(AcarImportError):
            parse_csv(bad)


def test_thousands_commas_and_points_still_parse():
    from app.services.acar_import import _num
    assert _num('$1,240.00') == 1240.0 and _num('175,369') == 175369.0
    assert _num('6.299') == 6.299 and _num('-12.5') == -12.5 and _num('') is None
