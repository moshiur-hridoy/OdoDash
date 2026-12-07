"""Importer for aCar (Android) data.

aCar can export two things:

* a full backup, ``aCar-<date>.abp`` -- a zip of XML files (``vehicles.xml``
  holds every vehicle with its fill-up, service and expense records, plus the
  lookup tables ``services.xml``, ``expenses.xml`` and ``fuel-types.xml``);
* CSV exports (``aCar-records-*.csv``) -- one file with a titled section per
  record type (Vehicles, Fill-Up Records, Service Records, Expense Records,
  Trip Records).

Both are parsed into the same plain-dict structure by ``parse_abp`` /
``parse_csv`` and then written to the database by ``import_acar``, so the two
formats behave identically.
"""
import csv
import io
import re
import threading
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zipfile
from datetime import datetime

from flask_babel import gettext as _

from app import db
from app.models import (Expense, FuelLog, MaintenanceSchedule, Vehicle, VehiclePart,
                        VehicleSpec, _to_litres)

# aCar volume/distance units -> OdoDash unit codes.
_VOLUME_UNITS = {
    'l': 'L', 'litre': 'L', 'liter': 'L', 'litres': 'L', 'liters': 'L',
    # The CSV export writes a bare "gal" for US gallons too (only the .abp
    # preferences say "gal (US)"), so a bare "gal" is read as US gallons.
    'gal': 'us_gal', 'gal (us)': 'us_gal', 'us gal': 'us_gal',
    'gal (uk)': 'gal', 'uk gal': 'gal',
}

# aCar expense names -> OdoDash expense categories. Anything unknown is "other".
_EXPENSE_CATEGORIES = {
    'accident': 'repairs',
    'car wash': 'cleaning',
    'emissions test': 'inspection',
    'fine': 'other',
    'fuel system cleaner': 'maintenance',
    'insurance': 'insurance',
    'mot': 'inspection',
    'other': 'other',
    'paint': 'repairs',
    'parking': 'parking',
    'parts': 'maintenance',
    'payment': 'loan_payment',
    'registration': 'registration',
    'tax': 'tax',
    'tolls': 'tolls',
}

# Substring of an aCar part name -> OdoDash part type (first match wins).
_PART_TYPES = (
    ('oil filter', 'oil_filter'), ('air filter', 'air_filter'),
    ('fuel filter', 'fuel_filter'), ('cabin filter', 'cabin_filter'),
    ('spark', 'spark_plug'), ('brake fluid', 'brake_fluid'),
    ('brake pad', 'brake_pad'), ('coolant', 'coolant'), ('antifreeze', 'coolant'),
    ('transmission', 'transmission_fluid'), ('battery', 'battery'),
    ('tire', 'tire'), ('tyre', 'tire'), ('belt', 'belt'), ('wiper', 'wiper'),
    ('bulb', 'bulb'), ('headlight', 'bulb'), ('light', 'bulb'),
    ('oil', 'oil'),
)


def _part_type(name):
    lowered = name.lower()
    return next((t for key, t in _PART_TYPES if key in lowered), 'other')


# Substring of an aCar service name -> OdoDash maintenance type (else "custom").
_MAINTENANCE_TYPES = (
    ('oil filter', 'oil_filter'), ('engine oil', 'oil_change'),
    ('air filter', 'air_filter'), ('cabin', 'cabin_filter'),
    ('fuel filter', 'fuel_filter'), ('spark', 'spark_plugs'),
    ('brake fluid', 'brake_fluid'), ('brakes', 'brake_pads'),
    ('antifreeze', 'coolant'), ('coolant', 'coolant'),
    ('transmission', 'transmission'), ('timing', 'timing_belt'),
    ('belts', 'serpentine_belt'), ('rotate', 'tire_rotation'),
    ('alignment', 'wheel_alignment'), ('battery', 'battery'), ('wiper', 'wiper_blades'),
)


def _maintenance_type(name):
    lowered = name.lower()
    return next((t for key, t in _MAINTENANCE_TYPES if key in lowered), 'custom')


# aCar fuel-type category -> OdoDash vehicle fuel type.
_FUEL_CATEGORIES = {
    'gasoline': 'petrol',
    'diesel': 'diesel',
    'biodiesel': 'diesel',
    'bioalcohol': 'e85',
    'gas': 'lpg',
}

_TIME_SUFFIXES = (' - %H:%M', ' %I:%M %p', ' %H:%M', '')
_DATE_PREFIX = re.compile(r'^\s*(\d{1,2})/(\d{1,2})/\d{2,4}')


def _date_order(samples, declared=None):
    """Work out once per file whether dates are month-first ('mdy') or day-first.

    A first number over 12 can only be a day, a second number over 12 only a
    day too (so month-first); a file showing both is inconsistent and refused.
    When every date is ambiguous the format aCar declares breaks the tie, and
    failing that month-first, aCar's own default.
    """
    day_first = month_first = False
    for text in samples:
        m = _DATE_PREFIX.match(text or '')
        if m:
            day_first |= int(m.group(1)) > 12
            month_first |= int(m.group(2)) > 12
    if day_first and month_first:
        raise AcarImportError(_('The dates in this aCar file are not in one consistent order'))
    if day_first:
        return 'dmy'
    if month_first:
        return 'mdy'
    return 'dmy' if (declared or '').lower().startswith('dd') else 'mdy'


class AcarImportError(Exception):
    """The uploaded file is not a usable aCar export."""


# -- small parsing helpers ---------------------------------------------------

_POINT_DECIMAL = re.compile(r'^-?(\d{1,3}(,\d{3})+|\d*)(\.\d*)?$')


def _num(value, default=None):
    """'$1,240.00' / '175,369' / '6.299' -> float. Blank or junk -> default."""
    if value is None:
        return default
    text = re.sub(r'[^0-9.,\-]', '', str(value))
    if text in ('', '-', '.', ','):
        return default
    # aCar writes a point for decimals and, at most, commas between groups of
    # three digits ("1,240.00"). Anything else with a comma ("45,5", "1.240,00")
    # is a decimal-comma locale, which would silently import as a number a
    # hundred times too big, so refuse it rather than guess.
    if not _POINT_DECIMAL.match(text):
        if ',' in text:
            raise AcarImportError(_('This aCar file writes decimals with a comma, which is not supported'))
        return default
    try:
        return float(text.replace(',', ''))
    except ValueError:
        return default


def _bool(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'y')


def _date(value, time_part=None, order='mdy'):
    """Parse an aCar date (optionally with a separate time column) to a date."""
    text = (value or '').strip()
    if not text:
        return None
    if time_part:
        text = f'{text} {time_part.strip()}'
    day_month = '%d/%m/%Y' if order == 'dmy' else '%m/%d/%Y'
    for base in (day_month, '%Y-%m-%d'):
        for suffix in _TIME_SUFFIXES:
            try:
                return datetime.strptime(text, base + suffix).date()
            except ValueError:
                continue
    return None


def _volume_unit(text):
    return _VOLUME_UNITS.get((text or '').strip().lower())


def _distance_unit(text):
    text = (text or '').strip().lower()
    if text in ('km', 'kilometers', 'kilometres'):
        return 'km'
    if text in ('mi', 'mile', 'miles'):
        return 'mi'
    return None


def _clean(value):
    value = (value or '').strip()
    return value or None


def _extras(*pairs):
    """[(label, value), ...] -> ['label: value', ...] for the values that are set."""
    return [f'{label}: {value}' for label, value in pairs
            if value not in (None, '', 0, 0.0, '0', '0.0')]


def _vehicle_specs(row):
    """Vehicle details OdoDash has no column for become custom spec rows."""
    sold = [('Selling price', row.get('selling_price')),
            ('Selling date', row.get('selling_date')),
            ('Selling odometer', row.get('selling_odometer'))]
    return [(label, str(value)) for label, value in (
        ('Body style', row.get('body_style')), ('Colour', row.get('color')),
        ('Engine', row.get('engine')), ('Insurance policy', row.get('insurance')),
        ('Purchase price', row.get('purchase_price')),
    ) if value not in (None, '', 0, 0.0)] + [
        (label, str(value)) for label, value in sold if value not in (None, '', 0, 0.0)]


def _vehicle_dict(**kw):
    kw.setdefault('fillups', [])
    kw.setdefault('services', [])
    kw.setdefault('expenses', [])
    kw.setdefault('parts', [])
    kw.setdefault('reminders', [])
    kw['specs'] = _vehicle_specs(kw)
    return kw


# -- .abp (zip of XML) -------------------------------------------------------

def _xml_text(node, tag):
    child = node.find(tag)
    return (child.text or '').strip() if child is not None and child.text else ''


def _refuse_dtd(*_args):
    raise AcarImportError(_('Not a valid aCar backup (.abp) file'))


def _xml(zf, name):
    """Parse one XML member of the backup, refusing any DTD.

    A first pass with expat itself stops at a document type declaration (so
    entity-expansion tricks never start), whatever encoding the file is
    written in; a byte search for "<!DOCTYPE" would miss UTF-16, for one.
    """
    data = zf.read(name)
    guard = expat.ParserCreate()
    guard.StartDoctypeDeclHandler = _refuse_dtd
    try:
        guard.Parse(data, True)
        return ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise AcarImportError(_('Not a valid aCar backup (.abp) file')) from exc


def _read_prefs(zf):
    prefs = {}
    if 'preferences.xml' in zf.namelist():
        for p in _xml(zf, 'preferences.xml').iter('preference'):
            prefs[p.get('name')] = (p.text or '').strip()
    return prefs


def _lookup(zf, filename, item_tag, name_tag):
    """id -> name for services.xml / expenses.xml."""
    if filename not in zf.namelist():
        return {}
    return {n.get('id'): _xml_text(n, name_tag)
            for n in _xml(zf, filename).iter(item_tag)}


def parse_abp(fileobj):
    try:
        zf = zipfile.ZipFile(fileobj)
    except zipfile.BadZipFile as exc:
        raise AcarImportError(_('Not a valid aCar backup (.abp) file')) from exc
    if 'vehicles.xml' not in zf.namelist():
        raise AcarImportError(_('Not a valid aCar backup (.abp) file'))
    # Cap what we are willing to inflate; a real 2-vehicle, 16-year backup is <1 MB.
    if sum(i.file_size for i in zf.infolist()) > 200 * 1024 * 1024:
        raise AcarImportError(_('The aCar file is too large to import'))

    prefs = _read_prefs(zf)
    service_names = _lookup(zf, 'services.xml', 'service', 'name')
    expense_names = _lookup(zf, 'expenses.xml', 'expense', 'name')
    fuel_nodes = _xml(zf, 'fuel-types.xml').iter('fuel-type') \
        if 'fuel-types.xml' in zf.namelist() else []
    fuel_cats = {n.get('id'): _xml_text(n, 'category') for n in fuel_nodes}
    fuel_grades = {}
    if 'fuel-types.xml' in zf.namelist():
        for n in _xml(zf, 'fuel-types.xml').iter('fuel-type'):
            octane = _xml_text(n, 'octane')
            grade = _xml_text(n, 'grade') + (f' ({octane})' if octane not in ('', '0') else '')
            fuel_grades[n.get('id')] = f"{_xml_text(n, 'category')} {grade}".strip()

    distance_unit = _distance_unit(prefs.get('acar.distance-unit')) or 'mi'
    volume_unit = _volume_unit(prefs.get('acar.volume-unit')) or 'us_gal'

    vehicles = []
    root = _xml(zf, 'vehicles.xml')
    if root.tag != 'vehicles':
        raise AcarImportError(_('Not a valid aCar backup (.abp) file'))
    order = _date_order(
        [n.text for n in root.iter() if n.tag in ('date', 'purchase-date', 'selling-date')],
        prefs.get('acar.date-format.compact'))
    for vnode in root.findall('vehicle'):
        v = _vehicle_dict(
            name=_xml_text(vnode, 'name'),
            make=_clean(_xml_text(vnode, 'make')),
            model=_clean(_xml_text(vnode, 'model')),
            year=_num(_xml_text(vnode, 'year')),
            registration=_clean(_xml_text(vnode, 'license-plate')),
            vin=_clean(_xml_text(vnode, 'vin')),
            tank_capacity=_num(_xml_text(vnode, 'fuel-tank-capacity')),
            purchase_date=_date(_xml_text(vnode, 'purchase-date'), order=order),
            purchase_odometer=_num(_xml_text(vnode, 'purchase-odometer-reading')),
            body_style=_clean(_xml_text(vnode, 'body-style')),
            color=_clean(_xml_text(vnode, 'color')),
            engine=_clean(_xml_text(vnode, 'engine-displacement')),
            insurance=_clean(_xml_text(vnode, 'insurance-policy')),
            purchase_price=_num(_xml_text(vnode, 'purchase-price')),
            selling_price=_num(_xml_text(vnode, 'selling-price')),
            selling_date=_clean(_xml_text(vnode, 'selling-date')),
            selling_odometer=_num(_xml_text(vnode, 'selling-odometer-reading')),
            active=_bool(_xml_text(vnode, 'active')),
            notes=_clean(_xml_text(vnode, 'notes')),
            fuel_categories=[],
        )
        for r in vnode.findall('service-reminders/service-reminder'):
            name = service_names.get(r.get('service-id'))
            months, dist = _num(_xml_text(r, 'time'), 0), _num(_xml_text(r, 'distance'), 0)
            if name and (months or dist):
                v['reminders'].append(dict(name=name, months=int(months), distance=dist))
        for r in vnode.findall('fillup-records/fillup-record'):
            cat = fuel_cats.get(_xml_text(r, 'fuel-type-id'))
            if cat:
                v['fuel_categories'].append(cat)
            v['fillups'].append(dict(
                date=_date(_xml_text(r, 'date'), order=order),
                odometer=_num(_xml_text(r, 'odometer-reading')),
                volume=_num(_xml_text(r, 'volume')),
                price=_num(_xml_text(r, 'price-per-volume-unit')),
                total=_num(_xml_text(r, 'total-cost')),
                partial=_bool(_xml_text(r, 'partial')),
                missed=_bool(_xml_text(r, 'previous-missed-fillups')),
                station=_clean(_xml_text(r, 'fuel-brand')) or _clean(_xml_text(r, 'fueling-station-address')),
                notes=_clean(_xml_text(r, 'notes')),
                extras=_extras(
                    ('Fuel', fuel_grades.get(_xml_text(r, 'fuel-type-id'))),
                    ('Payment', _xml_text(r, 'payment-type')),
                    ('Location', _xml_text(r, 'fueling-station-address')),
                    ('Additive', _xml_text(r, 'fuel-additive-name') if _bool(_xml_text(r, 'has-fuel-additive')) else None),
                    ('Driving', _xml_text(r, 'driving-mode') if _xml_text(r, 'driving-mode') not in ('', 'normal') else None),
                    ('City %', _xml_text(r, 'city-driving-percentage') if _xml_text(r, 'driving-mode') not in ('', 'normal') else None),
                    ('Highway %', _xml_text(r, 'highway-driving-percentage') if _xml_text(r, 'driving-mode') not in ('', 'normal') else None),
                    ('Tags', _xml_text(r, 'tags')),
                ),
            ))
        for r in vnode.findall('service-records/service-record'):
            names = [service_names.get(s.get('id'), '') for s in r.findall('services/service')]
            v['services'].append(dict(
                date=_date(_xml_text(r, 'date'), order=order),
                odometer=_num(_xml_text(r, 'odometer-reading')),
                names=[n for n in names if n],
                total=_num(_xml_text(r, 'total-cost')),
                vendor=_clean(_xml_text(r, 'service-center-name')),
                notes=_clean(_xml_text(r, 'notes')),
                extras=_extras(('Location', _xml_text(r, 'service-center-address')),
                               ('Payment', _xml_text(r, 'payment-type')),
                               ('Tags', _xml_text(r, 'tags'))),
            ))
        for r in vnode.findall('expense-records/expense-record'):
            names = [expense_names.get(s.get('id'), '') for s in r.findall('expenses/expense')]
            v['expenses'].append(dict(
                date=_date(_xml_text(r, 'date'), order=order),
                odometer=_num(_xml_text(r, 'odometer-reading')),
                names=[n for n in names if n],
                total=_num(_xml_text(r, 'total-cost')),
                vendor=_clean(_xml_text(r, 'expense-center-name')),
                notes=_clean(_xml_text(r, 'notes')),
                extras=_extras(('Location', _xml_text(r, 'expense-center-address')),
                               ('Payment', _xml_text(r, 'payment-type')),
                               ('Tags', _xml_text(r, 'tags'))),
            ))
        for r in vnode.findall('vehicle-parts/vehicle-part'):
            v['parts'].append(dict(
                name=_xml_text(r, 'name'),
                part_number=_clean(_xml_text(r, 'part-number')),
                type=_clean(_xml_text(r, 'type')),
                brand=_clean(_xml_text(r, 'brand')),
                color=_clean(_xml_text(r, 'color')),
                size=_clean(_xml_text(r, 'size')),
                volume=_num(_xml_text(r, 'volume'), 0) or None,
                pressure=_num(_xml_text(r, 'pressure'), 0) or None,
                quantity=_num(_xml_text(r, 'quantity'), 0) or None,
                notes=_clean(_xml_text(r, 'notes')),
            ))
        vehicles.append(v)
    if not vehicles:
        raise AcarImportError(_('Not a valid aCar backup (.abp) file'))
    return dict(vehicles=vehicles, distance_unit=distance_unit, volume_unit=volume_unit)


# -- .csv (sectioned) --------------------------------------------------------

_SECTIONS = ('Metadata', 'Vehicles', 'Fill-Up Records', 'Service Records', 'Expense Records', 'Trip Records')


def _csv_sections(text):
    """Split the export into {section title: [row dicts]}."""
    sections, current, rows = {}, None, []
    for row in csv.reader(io.StringIO(text)):
        if len(row) == 1 and row[0].strip() in _SECTIONS:
            current, rows = row[0].strip(), []
            sections[current] = rows
            rows.append(None)  # header placeholder
            continue
        if current is None or not any(c.strip() for c in row):
            continue
        if rows[0] is None:
            rows[0] = row  # header row
        else:
            rows.append(row)
    out = {}
    for title, rows in sections.items():
        header = rows[0]
        if header is None:
            continue
        out[title] = [dict(zip(header, r)) for r in rows[1:]]
    return out


def _csv_vehicle_key(row):
    return (row.get('Vehicle') or '').strip()


def parse_csv(text):
    sections = _csv_sections(text.lstrip('﻿'))
    # Every section present must carry the columns we read, otherwise this is
    # some other CSV that merely reuses a section title.
    required = {
        'Vehicles': {'Name'},
        'Fill-Up Records': {'Vehicle', 'Date', 'Odometer Reading', 'Volume'},
        'Service Records': {'Vehicle', 'Date', 'Services', 'Total Cost'},
        'Expense Records': {'Vehicle', 'Date', 'Expenses', 'Total Cost'},
    }
    if 'Vehicles' not in sections and 'Fill-Up Records' not in sections:
        raise AcarImportError(_('Not a valid aCar CSV export'))
    for title, columns in required.items():
        rows = sections.get(title)
        if rows and not columns <= set(rows[0]):
            raise AcarImportError(_('Not a valid aCar CSV export'))

    for r in sections.get('Fill-Up Records', []):
        # Volumes and unit prices are always small, so a comma in one is a decimal
        # comma ("11,355" is not eleven thousand gallons), never a thousands mark.
        if ',' in (r.get('Volume') or '') + (r.get('Price per Unit') or ''):
            raise AcarImportError(_('This aCar file writes decimals with a comma, '
                                    'which is not supported'))
    samples = [r.get(col) for title in ('Vehicles', 'Fill-Up Records', 'Service Records',
                                        'Expense Records')
               for r in sections.get(title, []) for col in ('Date', 'Purchase Date')]
    declared = next((r.get('Date Format') for r in sections.get('Metadata', [])), None)
    order = _date_order(samples, declared)

    by_name = {}
    for r in sections.get('Vehicles', []):
        name = _csv_vehicle_key({'Vehicle': r.get('Name')})
        if name in by_name:
            # The records below name their vehicle only by name, so two cars
            # sharing one cannot be told apart. Refuse rather than merge them;
            # the .abp backup keeps them separate.
            raise AcarImportError(_('This CSV has two vehicles with the same name; '
                                    'import the .abp backup instead'))
        by_name[name] = _vehicle_dict(
            name=name,
            make=_clean(r.get('Make')), model=_clean(r.get('Model')),
            year=_num(r.get('Year')),
            registration=_clean(r.get('License Plate')), vin=_clean(r.get('VIN')),
            tank_capacity=_num(r.get('Fuel Tank Capacity')),
            purchase_date=_date(r.get('Purchase Date'), order=order),
            purchase_odometer=_num(r.get('Purchase Odometer Reading')),
            body_style=_clean(r.get('Body Style')), color=_clean(r.get('Color')),
            engine=_clean(r.get('Engine Displacement')),
            insurance=_clean(r.get('Insurance Policy')),
            purchase_price=_num(r.get('Purchase Price')),
            selling_price=_num(r.get('Selling Price')),
            selling_date=_clean(r.get('Selling Date')),
            selling_odometer=_num(r.get('Selling Odometer Reading')),
            active=_bool(r.get('Active')), notes=_clean(r.get('Notes')),
            fuel_categories=[],
        )

    def vehicle(row):
        name = _csv_vehicle_key(row) or 'Imported Vehicle'
        return by_name.setdefault(name, _vehicle_dict(name=name, active=True, fuel_categories=[]))

    distance_unit = volume_unit = None
    for r in sections.get('Fill-Up Records', []):
        v = vehicle(r)
        distance_unit = distance_unit or _distance_unit(r.get('Distance Unit'))
        volume_unit = volume_unit or _volume_unit(r.get('Volume Unit'))
        fuel_type = (r.get('Fuel Type') or '').split(' - ')[0].strip().lower()
        if fuel_type:
            v['fuel_categories'].append(fuel_type)
        v['fillups'].append(dict(
            date=_date(r.get('Date'), r.get('Time'), order=order),
            du=_distance_unit(r.get('Distance Unit')), vu=_volume_unit(r.get('Volume Unit')),
            odometer=_num(r.get('Odometer Reading')),
            volume=_num(r.get('Volume')), price=_num(r.get('Price per Unit')),
            total=_num(r.get('Total Cost')),
            partial=_bool(r.get('Partial Fill-Up?')),
            missed=_bool(r.get('Previously Missed Fill-Ups?')),
            station=_clean(r.get('Fuel Brand')) or _clean(r.get('Fueling Station Address')),
            notes=_clean(r.get('Notes')),
            extras=_extras(('Fuel', r.get('Fuel Type')), ('Payment', r.get('Payment')),
                           ('Location', r.get('Fueling Station Address')),
                           ('Additive', r.get('Fuel Additive Name')
                            if _bool(r.get('Has Fuel Additive?')) else None),
                           ('Tags', r.get('Tags'))),
        ))
    for title, key, center in (('Service Records', 'services', 'Service Center Name'),
                               ('Expense Records', 'expenses', 'Expense Center Name')):
        for r in sections.get(title, []):
            distance_unit = distance_unit or _distance_unit(r.get('Distance Unit'))
            names = [n.strip() for n in (r.get('Services' if key == 'services' else 'Expenses') or '').split(',')]
            vehicle(r)[key].append(dict(
                date=_date(r.get('Date'), r.get('Time'), order=order),
                du=_distance_unit(r.get('Distance Unit')),
                odometer=_num(r.get('Odometer Reading')),
                names=[n for n in names if n],
                total=_num(r.get('Total Cost')),
                vendor=_clean(r.get(center)), notes=_clean(r.get('Notes')),
                extras=_extras(('Location', r.get(center.replace('Name', 'Address'))),
                               ('Payment', r.get('Payment')), ('Tags', r.get('Tags'))),
            ))
    if not by_name:
        raise AcarImportError(_('Not a valid aCar CSV export'))
    return dict(vehicles=list(by_name.values()),
                distance_unit=distance_unit or 'mi', volume_unit=volume_unit or 'us_gal')


def parse_upload(filename, data):
    """Pick the parser from the file (zip magic wins over the extension)."""
    if data[:2] == b'PK':
        return parse_abp(io.BytesIO(data))
    if (filename or '').lower().endswith('.abp'):
        raise AcarImportError(_('Not a valid aCar backup (.abp) file'))
    return parse_csv(data.decode('utf-8-sig', errors='replace'))


# -- database write ----------------------------------------------------------

def _vehicle_fuel_type(categories):
    if not categories:
        return 'petrol'
    top = max(set(categories), key=categories.count)
    return _FUEL_CATEGORIES.get(top, 'petrol')


def _litres_per_unit(unit):
    return {'L': 1.0, 'gal': 4.54609, 'us_gal': 3.78541}.get(unit, 1.0)


def _to_user_volume(volume, from_unit, to_unit):
    """Convert ``volume`` between OdoDash volume units (stored as entered)."""
    if volume is None or from_unit == to_unit:
        return volume
    return volume * _litres_per_unit(from_unit) / _litres_per_unit(to_unit)


def _to_user_distance(dist, from_unit, to_unit):
    if dist is None or from_unit == to_unit:
        return dist
    return dist * (1.609344 if from_unit == 'mi' else 0.621371)


def _with_extras(notes, extras):
    """Fold the record details OdoDash has no field for into the notes."""
    line = ' · '.join(extras or [])
    return '\n'.join(x for x in (notes, line) if x) or None


# One import at a time per process, so a double-submitted upload cannot both
# decide a vehicle or record is missing and then create it twice. (Across
# several workers SQLite's single-writer lock still orders the commits.)
_IMPORT_LOCK = threading.Lock()


def _find_vehicle(user, v):
    """The user's existing vehicle for an aCar vehicle, or None.

    A VIN match wins (so a renamed car is still found). Otherwise the name
    matches, unless both sides carry a VIN and they differ: that is a
    different car that happens to share a name.
    """
    vin = (v.get('vin') or '').strip().upper()
    mine = Vehicle.query.filter_by(owner_id=user.id)
    if vin:
        for hit in mine:
            if (hit.vin or '').strip().upper() == vin:
                return hit
    for hit in mine.filter_by(name=v['name']):
        if vin and hit.vin and hit.vin.strip().upper() != vin:
            continue
        return hit
    return None


def import_acar(parsed, user):
    """Write a parsed export for ``user``. Re-importing skips what already exists."""
    with _IMPORT_LOCK:
        return _import_acar(parsed, user)


def _import_acar(parsed, user):
    stats = dict(vehicles=0, fuel_logs=0, services=0, expenses=0, parts=0,
                 reminders=0, skipped=0)
    user_vol = user.volume_unit or 'L'
    src_vol, src_dist = parsed['volume_unit'], parsed['distance_unit']

    for v in parsed['vehicles']:
        if not v['name']:
            continue
        vehicle = _find_vehicle(user, v)
        if vehicle is None:
            notes = v.get('notes') or ''
            name = v['name']
            if Vehicle.query.filter_by(owner_id=user.id, name=name).first():
                # Same name, different VIN: keep the two cars apart.
                suffix = f" ({(v.get('vin') or '')[-6:]})"
                name = name[:100 - len(suffix)] + suffix
            vehicle = Vehicle(
                owner_id=user.id, name=name, vehicle_type='car',
                make=v.get('make'), model=v.get('model'),
                year=int(v['year']) if v.get('year') else None,
                registration=v.get('registration'), vin=v.get('vin'),
                purchase_date=v.get('purchase_date'),
                # aCar stores tank capacity in its volume unit; OdoDash wants litres.
                tank_capacity=(_to_litres(v['tank_capacity'], src_vol)
                               if v.get('tank_capacity') else None),
                fuel_type=_vehicle_fuel_type(v.get('fuel_categories')),
                is_active=v.get('active', True),
                notes=(notes + '\n' if notes else '') + 'Imported from aCar',
            )
            db.session.add(vehicle)
            db.session.flush()
            if v.get('purchase_odometer') and v['purchase_odometer'] > 1:
                # aCar's reading is in its own distance unit; the vehicle's may differ.
                vehicle.starting_odometer = _to_user_distance(
                    v['purchase_odometer'], src_dist, vehicle.get_effective_odometer_unit())
            stats['vehicles'] += 1

        if vehicle.tracks_hours():
            # Readings and service intervals would be read as engine hours.
            raise AcarImportError(_(
                'A vehicle with the same name tracks engine hours, so its '
                'distance records cannot be imported into it'))

        odo_unit = vehicle.get_effective_odometer_unit()

        def odo(value, unit=None):
            # ``unit`` is the record's own distance unit (a CSV can mix them).
            return (_to_user_distance(value, unit or src_dist, odo_unit)
                    if value is not None else None)

        seen_fuel = {(f.date, round(f.odometer or 0)) for f in
                     FuelLog.query.filter_by(vehicle_id=vehicle.id)}
        for f in v['fillups']:
            if not f['date'] or (f['odometer'] is None and f['volume'] is None):
                stats['skipped'] += 1
                continue
            reading = odo(f['odometer'], f.get('du'))
            if (f['date'], round(reading or 0)) in seen_fuel:
                stats['skipped'] += 1
                continue
            row_vol = f.get('vu') or src_vol
            volume = _to_user_volume(f['volume'], row_vol, user_vol)
            price = f['price']
            if price is not None and row_vol != user_vol:
                # Price per unit follows the unit the volume is stored in: a
                # larger unit costs proportionally more per unit.
                price = round(price * _litres_per_unit(user_vol) / _litres_per_unit(row_vol), 3)
            db.session.add(FuelLog(
                vehicle_id=vehicle.id, user_id=user.id, date=f['date'],
                odometer=reading or 0, odometer_confirmed=reading is not None,
                volume=round(volume, 3) if volume is not None else None,
                price_per_unit=price, total_cost=f['total'],
                is_full_tank=not f['partial'], is_missed=f['missed'],
                station=f['station'], notes=_with_extras(f['notes'], f.get('extras')),
            ))
            stats['fuel_logs'] += 1

        seen_exp = {(e.date, round(e.cost or 0, 2), (e.description or '')[:60])
                    for e in Expense.query.filter_by(vehicle_id=vehicle.id)}
        for kind, records in (('services', v['services']), ('expenses', v['expenses'])):
            for r in records:
                if not r['date'] or r['total'] is None:
                    stats['skipped'] += 1
                    continue
                names = r['names'] or [('Service' if kind == 'services' else 'Expense')]
                if kind == 'services':
                    category, group = 'maintenance', 'servicing'
                else:
                    category = _EXPENSE_CATEGORIES.get(names[0].lower(), 'other')
                    group = 'servicing' if category == 'maintenance' else None
                description = ', '.join(names)[:200]
                key = (r['date'], round(r['total'], 2), description[:60])
                if key in seen_exp:
                    stats['skipped'] += 1
                    continue
                db.session.add(Expense(
                    vehicle_id=vehicle.id, user_id=user.id, date=r['date'],
                    category=category, maintenance_group=group,
                    description=description, cost=r['total'],
                    odometer=odo(r['odometer'], r.get('du')), vendor=(r['vendor'] or '')[:100] or None,
                    notes=_with_extras(r['notes'], r.get('extras')),
                ))
                stats[kind] += 1
        have = {(p.name, p.part_number or '') for p in
                VehiclePart.query.filter_by(vehicle_id=vehicle.id)}
        for part in v['parts']:
            if not part['name'] or (part['name'], part['part_number'] or '') in have:
                stats['skipped'] += 1 if part['name'] else 0
                continue
            details = [f'{label}: {part[key]}' for label, key in
                       (('Brand', 'brand'), ('Type', 'type'), ('Colour', 'color'),
                        ('Size', 'size')) if part.get(key)]
            if part.get('pressure'):
                details.append(f"Pressure: {part['pressure']:g}")
            if part.get('volume'):
                details.append(f"Volume: {part['volume']:g}")
            db.session.add(VehiclePart(
                vehicle_id=vehicle.id, user_id=user.id, name=part['name'][:100],
                part_type=_part_type(part['name']),
                specification=' · '.join(details)[:200] or None,
                quantity=part['quantity'], part_number=(part['part_number'] or '')[:100] or None,
                notes=part['notes'],
            ))
            stats['parts'] += 1
        have_specs = {sp.label for sp in VehicleSpec.query.filter_by(vehicle_id=vehicle.id)}
        for label, value in v.get('specs', []):
            if label not in have_specs:
                db.session.add(VehicleSpec(vehicle_id=vehicle.id, spec_type='custom',
                                           label=label[:100], value=value[:255]))

        have_sched = {m.name for m in MaintenanceSchedule.query.filter_by(vehicle_id=vehicle.id)}
        for rem in v.get('reminders', []):
            if rem['name'] in have_sched:
                continue
            # When it was last done comes from the matching service records.
            done = [(sv['date'], sv['odometer']) for sv in v['services']
                    if sv['date'] and rem['name'] in sv['names']]
            last_date, last_odo = max(done, key=lambda d: d[0]) if done else (None, None)
            dist = rem['distance'] or None
            sched = MaintenanceSchedule(
                vehicle_id=vehicle.id, user_id=user.id, name=rem['name'][:100],
                maintenance_type=_maintenance_type(rem['name']),
                interval_months=rem['months'] or None,
                # State the interval in the vehicle's own unit only: the schedule
                # prefers km when both are set, which would round-trip miles.
                interval_miles=(int(round(_to_user_distance(dist, src_dist, 'mi')))
                                if dist and odo_unit != 'km' else None),
                interval_km=(int(round(_to_user_distance(dist, src_dist, 'km')))
                             if dist and odo_unit == 'km' else None),
                last_performed_date=last_date,
                last_performed_odometer=odo(last_odo),
            )
            sched.calculate_next_due()
            db.session.add(sched)
            stats['reminders'] += 1
    db.session.commit()
    return stats
