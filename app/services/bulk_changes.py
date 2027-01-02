"""Changing many fuel logs or expenses at once (#42).

Only fields that mean the same thing on every record can be set in bulk.
Dates, readings and amounts belong to one record each and are left to the
single edit form. Callers check access first; nothing here commits.
"""
from app import db
from app.models import (
    FuelPriceHistory, FuelStation, _distance_in, fuel_family, resolve_price_fuel_type,
)
from app.services.record_deletion import unlinked_price_rows
from app.services.tags import check_tag_count, tag_key, tags_for


def edit_expenses(expenses, changes):
    """Apply ``changes`` to ``expenses``; return how many actually changed.

    ``changes`` holds only the fields to set: category, vendor,
    maintenance_group, maintenance_part. The maintenance fields reach only
    expenses that are (or become) maintenance, and an expense moved out of
    that category loses them, as it does on the edit form.
    """
    changed = 0
    for expense in expenses:
        values = {key: changes[key] for key in ('category', 'vendor') if key in changes}
        if values.get('category', expense.category) == 'maintenance':
            values.update({key: changes[key]
                           for key in ('maintenance_group', 'maintenance_part') if key in changes})
        elif 'category' in values:
            values.update(maintenance_group=None, maintenance_part=None)
        changed += _assign(expense, values)
    return changed


def edit_fuel_logs(logs, changes, user_id):
    """Apply ``changes`` to ``logs``; return how many actually changed.

    ``changes`` may set station, fuel_type, is_full_tank and is_missed. It may
    also hold ``add_tag``, a list of tag names to put on every log, and
    ``remove_tag``, one name to take off; each log's other tags stay. Raises
    :class:`~app.services.tags.TagError`, before changing any log, if one would
    end up with too many tags.
    """
    changes = dict(changes)
    add = tags_for(changes.pop('add_tag', []))
    remove = tag_key(changes.pop('remove_tag', ''))
    tags = {}
    if add or remove:
        for log in logs:
            kept = [tag for tag in log.tags if tag.name_key != remove]
            tags[log] = kept + [tag for tag in add if tag not in kept]
            if len(tags[log]) > len(log.tags):
                check_tag_count(tags[log])
    station = _saved_station(changes['station'], user_id) if 'station' in changes else None
    changed = 0
    for log in logs:
        differs = _assign(log, changes)
        if differs and ('station' in changes or 'fuel_type' in changes):
            _sync_price_row(log, station, user_id)
        if log in tags and set(tags[log]) != set(log.tags):
            log.tags = tags[log]
            differs = True
        changed += differs
    return changed


def _assign(record, values):
    differs = False
    for name, value in values.items():
        if getattr(record, name) != value:
            setattr(record, name, value)
            differs = True
    return differs


def _saved_station(name, user_id):
    """The saved station called ``name``, preferring the user's own."""
    matches = FuelStation.query.filter_by(name=name).order_by(FuelStation.id).all()
    return next((s for s in matches if s.user_id == user_id), matches[0] if matches else None)


def _sync_price_row(log, station, user_id):
    """Keep the station price chart in step with an edited log (#170, #268).

    A typed name that matches no saved station leaves an existing price where
    it is, which is also what the single edit form does.
    """
    entry = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).first()
    if not entry and log.price_per_unit and log.date:
        # A row from before prices were linked to their log: adopt it, so the
        # old station does not keep it while the new one gets a second.
        legacy = unlinked_price_rows(log, user_id, log.date, log.price_per_unit)
        if legacy:
            entry = legacy[0]
            entry.fuel_log_id = log.id
    fuel_type = resolve_price_fuel_type(log.fuel_type, log.vehicle.fuel_type)
    if entry:
        entry.fuel_type = fuel_type
        if station and entry.station_id != station.id:
            old = entry.station
            if old and old.times_used:
                old.times_used = max(0, old.times_used - 1)
            entry.station = station
            station.increment_usage()
    elif station and log.price_per_unit:
        db.session.add(FuelPriceHistory(
            station_id=station.id, user_id=user_id, fuel_log_id=log.id, date=log.date,
            fuel_type=fuel_type, price_per_unit=log.price_per_unit))
        station.increment_usage()


# ---------------------------------------------------------------------------
# Moving to another vehicle
# ---------------------------------------------------------------------------

def reading_of(record):
    """The record's own odometer or hour reading, or None."""
    if hasattr(record, 'has_recorded_odometer'):
        return record.odometer if record.has_recorded_odometer else None
    return record.odometer


def _carries_reading(record):
    return reading_of(record) is not None or getattr(record, 'fuel_distance', None) is not None


def _converted(value, source, target):
    if value is None:
        return None
    return round(_distance_in(value, source.get_effective_odometer_unit(),
                              target.get_effective_odometer_unit()), 1)


def _misfits(records, target, convert):
    """How many moved readings run against ``target``'s history by date."""
    staying = {record.id for record in records if record.vehicle_id == target.id}
    history = target.get_odometer_readings()
    count = 0
    for record in records:
        value = reading_of(record)
        if value is None or record.id in staying:
            continue
        if convert:
            value = _converted(value, record.vehicle, target)
        below = max((r for day, r in history if day < record.date), default=None)
        above = min((r for day, r in history if day > record.date), default=None)
        if (below is not None and value < below) or (above is not None and value > above):
            count += 1
    return count


def _wrong_fuel(records, target):
    """How many fill-ups hold a fuel ``target`` does not take."""
    takes = {fuel_family(resolve_price_fuel_type(None, target.fuel_type))}
    if target.secondary_fuel_type:
        takes.add(fuel_family(resolve_price_fuel_type(None, target.secondary_fuel_type)))
    return sum(1 for record in records
               if record.vehicle_id != target.id
               and hasattr(record, 'effective_fuel_type')
               and fuel_family(record.effective_fuel_type) not in takes)


def move_option(records, target):
    """What moving ``records`` to ``target`` would involve.

    ``blocked``: engine hours and distance cannot stand in for each other.
    ``unit_from``: set when readings are in another distance unit, so the
    user has to say whether to convert them.
    """
    moving = [r for r in records if r.vehicle_id != target.id]
    with_reading = [r for r in moving if _carries_reading(r)]
    blocked = any(r.vehicle.tracks_hours() != target.tracks_hours() for r in with_reading)
    option = {'vehicle': target, 'blocked': blocked, 'moving': len(moving),
              'unit_from': None, 'example': None, 'misfits': 0, 'misfits_converted': 0,
              'wrong_fuel': 0}
    if blocked:
        return option
    if not target.tracks_hours():
        unit = target.get_effective_odometer_unit()
        other = [r for r in with_reading if r.vehicle.get_effective_odometer_unit() != unit]
        if other:
            option['unit_from'] = other[0].vehicle.get_effective_odometer_unit()
            sample = next((r for r in other if reading_of(r)), None)
            if sample:
                option['example'] = (reading_of(sample),
                                     _converted(reading_of(sample), sample.vehicle, target))
            option['misfits_converted'] = _misfits(records, target, convert=True)
    option['misfits'] = _misfits(records, target, convert=False)
    option['wrong_fuel'] = _wrong_fuel(records, target)
    return option


def move_records(records, target, convert=False):
    """Put ``records`` on ``target``; return how many moved."""
    moved = 0
    for record in records:
        source = record.vehicle
        if source.id == target.id:
            continue
        if convert and not target.tracks_hours() and not source.tracks_hours():
            if reading_of(record) is not None:
                record.odometer = _converted(record.odometer, source, target)
            if getattr(record, 'fuel_distance', None) is not None:
                record.fuel_distance = _converted(record.fuel_distance, source, target)
        record.vehicle = target
        moved += 1
        if hasattr(record, 'effective_fuel_type'):
            _sync_price_row(record, None, record.user_id)
    return moved
