import os
import uuid
from base64 import b64encode
from io import BytesIO
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app, Response
from flask_login import login_required, current_user
from flask_babel import gettext as _
from sqlalchemy import func
from werkzeug.utils import secure_filename
from app import db
from app.utils import parse_capacity, parse_starting_odometer, parse_decimal, utcnow, consumption_trend, LOWER_IS_BETTER_UNITS
from app.models import Vehicle, VehicleSpec, VehiclePart, FuelLog, Expense, ChargingSession, User, Reminder, MaintenanceSchedule, Attachment, VEHICLE_TYPES, FUEL_TYPES, VEHICLE_SPEC_TYPES, REMINDER_TYPES, PART_TYPES, TRACKING_UNITS, ODOMETER_UNITS, TRIP_PURPOSES, EXPENSE_CATEGORIES, AppSettings, BATTERY_FUEL_TYPES, VOLUME_UNIT_LABELS, _to_litres, capacity_fields_for, capacity_slots_for, volume_unit_label
from app.services.tessie import TessieService
from app.services.uploads import remove_unused_upload

bp = Blueprint('vehicles', __name__, url_prefix='/vehicles')

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}


def _submitted_volume_unit(form, default_unit):
    """Return the volume unit rendered on the form, falling back to ``default_unit``."""
    submitted = form.get('capacity_volume_unit')
    return submitted if submitted in VOLUME_UNIT_LABELS else default_unit


def _same_capacity_slot(field_name, old_slots, new_slots):
    """True when ``field_name`` stays owned by the same fuel selector slot."""
    def _slot(slots):
        for idx, slot_fields in enumerate(slots):
            if field_name in slot_fields:
                return idx
        return None
    old_idx = _slot(old_slots)
    return old_idx is not None and old_idx == _slot(new_slots)


def _unchanged_edit_value(form, field_name, enabled, existing, old_slots, new_slots):
    """Return ``(True, stored)`` when an edited capacity field was left untouched."""
    if not enabled or existing is None:
        return False, None
    initial_key = f'initial_{field_name}'
    if initial_key not in form:
        return False, None
    if (form.get(field_name) or '').strip() != (form.get(initial_key) or '').strip():
        return False, None
    if not _same_capacity_slot(field_name, old_slots, new_slots):
        return False, None
    return True, getattr(existing, field_name)


def _parse_tank_field(form, field_name, enabled, volume_unit):
    """Parse an optional tank capacity input and convert from ``volume_unit`` to litres."""
    if not enabled:
        return None
    val = parse_capacity(form.get(field_name), field_name)
    if val is None:
        return None
    litres = _to_litres(val, volume_unit)
    if litres == float('inf'):
        raise ValueError(f'{field_name} must be a nonnegative finite number.')
    return litres


def _parse_battery_field(form, field_name, enabled):
    """Parse an optional battery capacity input in kWh."""
    if not enabled:
        return None
    return parse_capacity(form.get(field_name), field_name)


def _parse_vehicle_capacities(form, fuel_type, secondary_fuel_type, default_volume_unit, existing=None):
    """Parse tank (litres) and battery (kWh) capacities, preserving untouched edit values."""
    volume_unit = _submitted_volume_unit(form, default_volume_unit)
    fields = capacity_fields_for(fuel_type, secondary_fuel_type)
    new_slots = capacity_slots_for(fuel_type, secondary_fuel_type)
    old_slots = capacity_slots_for(existing.fuel_type, existing.secondary_fuel_type) if existing else ([], [])

    tank_specs = (('tank_capacity', fields.tank), ('secondary_tank_capacity', fields.secondary_tank))
    battery_specs = (('battery_capacity', fields.battery), ('secondary_battery_capacity', fields.secondary_battery))

    results = []
    for name, enabled in tank_specs:
        unchanged, kept = _unchanged_edit_value(form, name, enabled, existing, old_slots, new_slots)
        results.append(kept if unchanged else _parse_tank_field(form, name, enabled, volume_unit))
    for name, enabled in battery_specs:
        unchanged, kept = _unchanged_edit_value(form, name, enabled, existing, old_slots, new_slots)
        results.append(kept if unchanged else _parse_battery_field(form, name, enabled))
    return tuple(results)


def _capacity_form_context(vehicle=None):
    """Return template state for rendering and toggling capacity fields."""
    primary = vehicle.fuel_type if vehicle else 'petrol'
    secondary = vehicle.secondary_fuel_type if vehicle else None
    primary_fields, secondary_fields = capacity_slots_for(primary, secondary)
    fields = capacity_fields_for(primary, secondary)
    return {
        'primary_capacity_fields': primary_fields,
        'secondary_capacity_fields': secondary_fields,
        'show_tank': fields.tank,
        'show_secondary_tank': fields.secondary_tank,
        'show_battery': fields.battery,
        'show_secondary_battery': fields.secondary_battery,
        'battery_fuel_types': sorted(BATTERY_FUEL_TYPES),
    }

# Attachment types that can be inlined into the PDF report as pictures.
RECEIPT_IMAGE_TYPES = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

# Receipts are base64-encoded into the document, so cap the total to keep
# both the PDF and the memory used to build it within reason.
MAX_RECEIPT_BYTES = 20 * 1024 * 1024


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def _upload_path(filename):
    return os.path.join(current_app.config['UPLOAD_FOLDER'], filename)


def _delete_unused_upload(filename):
    """Remove an uploaded file unless some record still points at it.

    The main image and the gallery share the uploads folder, and setting a
    gallery photo as the main image reuses its file (#147), so a file may be
    referenced by both. Call this after the record that used it has changed.
    """
    remove_unused_upload(current_app.config['UPLOAD_FOLDER'], filename)


def _vehicle_photos(vehicle):
    """Gallery photos for a vehicle, oldest first (#147)."""
    return vehicle.attachments.order_by(Attachment.id).all()


def _owns_vehicle(vehicle):
    return vehicle.owner_id == current_user.id or current_user.is_admin


@bp.route('/')
@login_required
def index():
    show_archived = request.args.get('archived', 'false') == 'true'
    all_vehicles = current_user.get_all_vehicles()

    if show_archived:
        vehicles = [v for v in all_vehicles if not v.is_active]
    else:
        vehicles = [v for v in all_vehicles if v.is_active]

    archived_count = len([v for v in all_vehicles if not v.is_active])

    return render_template('vehicles/index.html',
                           vehicles=vehicles,
                           show_archived=show_archived,
                           archived_count=archived_count)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Create a vehicle with an optional validated cost-tracking baseline."""
    if request.method == 'POST':
        try:
            starting_odometer = parse_starting_odometer(request.form.get('starting_odometer'))
        except ValueError:
            flash(_('Starting odometer must be a nonnegative number.'), 'error')
            return redirect(url_for('vehicles.new'))

        fuel_type = request.form.get('fuel_type')
        secondary_fuel_type = request.form.get('secondary_fuel_type') or None
        try:
            tank_capacity, secondary_tank_capacity, battery_capacity, secondary_battery_capacity = _parse_vehicle_capacities(
                request.form, fuel_type, secondary_fuel_type, current_user.volume_unit
            )
        except ValueError:
            flash(_('Capacity values must be nonnegative numbers.'), 'error')
            return redirect(url_for('vehicles.new'))

        vehicle = Vehicle(
            owner_id=current_user.id,
            name=request.form.get('name'),
            vehicle_type=request.form.get('vehicle_type'),
            tracking_unit=request.form.get('tracking_unit', 'mileage'),
            odometer_unit=request.form.get('odometer_unit') or None,
            starting_odometer=starting_odometer,
            make=request.form.get('make'),
            model=request.form.get('model'),
            year=int(request.form.get('year')) if request.form.get('year') else None,
            purchase_date=datetime.strptime(request.form.get('purchase_date'), '%Y-%m-%d').date() if request.form.get('purchase_date') else None,
            registration=request.form.get('registration'),
            vin=request.form.get('vin'),
            fuel_type=fuel_type,
            secondary_fuel_type=secondary_fuel_type,
            tank_capacity=tank_capacity,
            secondary_tank_capacity=secondary_tank_capacity,
            battery_capacity=battery_capacity,
            secondary_battery_capacity=secondary_battery_capacity,
            notes=request.form.get('notes'),
            annual_mileage_limit=parse_decimal(request.form.get('annual_mileage_limit')) if request.form.get('annual_mileage_limit') else None,
            annual_mileage_start_date=datetime.strptime(request.form.get('annual_mileage_start_date'), '%Y-%m-%d').date() if request.form.get('annual_mileage_start_date') else None,
            default_trip_purpose=(request.form.get('default_trip_purpose')
                                  if request.form.get('default_trip_purpose') in dict(TRIP_PURPOSES)
                                  else 'business'),
        )

        # Handle image upload
        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
                file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))
                vehicle.image_filename = filename

        db.session.add(vehicle)
        db.session.flush()  # Get the vehicle ID

        # Handle specifications
        spec_types = request.form.getlist('spec_type[]')
        spec_labels = request.form.getlist('spec_label[]')
        spec_values = request.form.getlist('spec_value[]')

        for i, spec_type in enumerate(spec_types):
            if spec_values[i].strip():  # Only add if value is not empty
                label = spec_labels[i] if spec_type == 'custom' else str(dict(VEHICLE_SPEC_TYPES).get(spec_type, spec_labels[i]))
                spec = VehicleSpec(
                    vehicle_id=vehicle.id,
                    spec_type=spec_type,
                    label=label,
                    value=spec_values[i].strip()
                )
                db.session.add(spec)

        db.session.commit()

        flash(_('Vehicle "%(name)s" added successfully') % {'name': vehicle.name}, 'success')
        # Offer the main paperwork reminders as an optional next step (#41).
        return redirect(url_for('reminders.starter', vehicle_id=vehicle.id))

    tessie_configured = TessieService.is_configured()
    return render_template('vehicles/form.html',
                           vehicle=None,
                           vehicle_types=VEHICLE_TYPES,
                           fuel_types=FUEL_TYPES,
                           tracking_units=TRACKING_UNITS,
                           odometer_units=ODOMETER_UNITS,
                           spec_types=VEHICLE_SPEC_TYPES,
                           trip_purposes=TRIP_PURPOSES,
                           tessie_configured=tessie_configured,
                           volume_unit_label=volume_unit_label(current_user.volume_unit),
                           **_capacity_form_context())


@bp.route('/<int:vehicle_id>')
@login_required
def view(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    # Get recent activity
    recent_logs = vehicle.fuel_logs.order_by(FuelLog.date.desc(), FuelLog.odometer.desc()).limit(10).all()
    recent_expenses = vehicle.expenses.order_by(Expense.date.desc()).limit(10).all()
    recent_charges = (vehicle.charging_sessions.order_by(ChargingSession.date.desc()).limit(10).all()
                      if vehicle.uses_charging() else [])

    # One log for the page, newest first: the last ten of each kind, so a
    # filter to one kind still has ten rows to show.
    activity = ([{'kind': 'fuel', 'date': log.date, 'entry': log} for log in recent_logs]
                + [{'kind': 'charging', 'date': session.date, 'entry': session} for session in recent_charges]
                + [{'kind': 'expense', 'date': expense.date, 'entry': expense} for expense in recent_expenses])
    activity.sort(key=lambda row: _as_date(row['date']), reverse=True)

    # Spending for this vehicle over the last six months, oldest first, the
    # same columns the dashboard draws for every vehicle together.
    from app.routes.main import _spending_between, _add_months
    this_month = datetime(utcnow().year, utcnow().month, 1)
    month_totals = [(month, sum(_spending_between([vehicle.id], month, _add_months(month, 1)).values()))
                    for month in (_add_months(this_month, -i) for i in range(5, -1, -1))]

    # Average monthly running cost over the last twelve complete months. The
    # current month is left out because it is not over yet, and leading months
    # with nothing logged are dropped, so a newer vehicle is averaged over the
    # months it has actually been driven rather than diluted by empty ones.
    full_months = [(month, sum(_spending_between([vehicle.id], month, _add_months(month, 1)).values()))
                   for month in (_add_months(this_month, -i) for i in range(12, 0, -1))]
    while full_months and not full_months[0][1]:
        full_months.pop(0)
    month_average = None
    if full_months:
        month_average = {
            'value': sum(total for _, total in full_months) / len(full_months),
            'first': full_months[0][0],
            'last': full_months[-1][0],
        }

    # Get specifications
    specs = vehicle.specs.all()

    # Get statistics
    stats = {
        'total_fuel_cost': vehicle.get_total_fuel_cost(),
        'total_expense_cost': vehicle.get_total_expense_cost(),
        'total_charging_cost': vehicle.get_total_charging_cost(),
        'total_charging_kwh': vehicle.get_total_charging_kwh(),
        'avg_charging_consumption': vehicle.get_average_charging_consumption(),
        'cost_per_kwh': vehicle.get_cost_per_kwh(),
        'total_cost': vehicle.get_total_cost(),
        'total_allowance': vehicle.get_total_allowance(),
        'net_cost': vehicle.get_net_cost(),
        'total_distance': vehicle.get_total_distance(vehicle.get_effective_odometer_unit()),
        'avg_consumption': vehicle.get_average_consumption(current_user.consumption_unit, current_user.volume_unit),
        # Dual-fuel vehicles get a figure per fuel rather than one blended
        # number that describes neither fuel (#221).
        'consumption_by_fuel': [
            dict(entry, trend=_gauge_trend(
                entry['recent'],
                (vehicle.get_consumption_unit() or current_user.consumption_unit) in LOWER_IS_BETTER_UNITS))
            for entry in vehicle.get_average_consumption_by_fuel(
                current_user.consumption_unit, current_user.volume_unit)],
        'charging_trend': _gauge_trend(vehicle.get_recent_charging_consumption(), True),
        'cost_per_distance': vehicle.get_cost_per_distance(),
        'net_cost_per_distance': vehicle.get_net_cost_per_distance() if current_user.show_net_cost_per_distance else None,
        'total_fuel_volume': vehicle.get_total_fuel_volume(),
        'total_co2_kg': vehicle.get_total_co2_kg(current_user.volume_unit),
        'fuel_logs_count': vehicle.fuel_logs.count(),
        'expenses_count': vehicle.expenses.count(),
        'charging_sessions_count': vehicle.charging_sessions.count(),
    }

    # Expenses grouped by category for this vehicle only (#287),
    # with labels translated server-side like the dashboard chart
    category_rows = db.session.query(
        Expense.category, func.sum(Expense.cost)
    ).filter(
        Expense.vehicle_id == vehicle.id
    ).group_by(Expense.category).all()
    expenses_by_category = {
        str(dict(EXPENSE_CATEGORIES).get(cat, (cat or '').capitalize())): round(total, 2)
        for cat, total in category_rows if total
    }

    if stats['total_fuel_cost']:
        label = str(_('Fuel'))
        expenses_by_category[label] = round(expenses_by_category.get(label, 0) + stats['total_fuel_cost'], 2)
    if stats['total_charging_cost']:
        label = str(_('Charging'))
        expenses_by_category[label] = round(expenses_by_category.get(label, 0) + stats['total_charging_cost'], 2)

    # Get reminders for this vehicle (not completed, ordered by due date)
    reminders = vehicle.reminders.filter_by(is_completed=False).order_by(Reminder.due_date).all()

    # Get parts for this vehicle
    parts = vehicle.parts.order_by(VehiclePart.part_type, VehiclePart.name).all()

    # Get active maintenance schedules, sorted soonest-due first
    from datetime import date as date_type
    today = date_type.today()
    maintenance_schedules = vehicle.maintenance_schedules.filter_by(is_active=True).all()
    maintenance_schedules.sort(key=lambda s: (
        s.next_due_date or date_type(9999, 12, 31),
        s.next_due_odometer or float('inf')
    ))

    # Check if DVLA integration is configured
    from app.services.dvla import DVLAService
    dvla_configured = DVLAService.is_configured()

    # Check if Tessie integration is configured
    tessie_configured = TessieService.is_configured()

    return render_template('vehicles/view.html',
                           vehicle=vehicle,
                           recent_logs=recent_logs,
                           recent_expenses=recent_expenses,
                           last_charge=recent_charges[0] if recent_charges else None,
                           activity=activity,
                           month_totals=month_totals,
                           month_average=month_average,
                           specs=specs,
                           stats=stats,
                           expenses_by_category=expenses_by_category,
                           reminders=reminders,
                           reminder_types=REMINDER_TYPES,
                           parts=parts,
                           part_types=PART_TYPES,
                           maintenance_schedules=maintenance_schedules,
                           today=today,
                           dvla_configured=dvla_configured,
                           tessie_configured=tessie_configured,
                           photos=_vehicle_photos(vehicle),
                           can_edit=_owns_vehicle(vehicle),
                           annual_mileage_stats=vehicle.get_annual_mileage_stats())


def _gauge_trend(pair, lower_is_better):
    """How the latest spans compare with the lifetime figure, for a gauge.

    ``pair`` is ``(recent, average)`` from the vehicle, or None when there are
    too few spans to say. The trend is 'better' (green), 'steady' (yellow) or
    'worse' (red); ``change`` is the gap as a whole percentage.
    """
    if not pair:
        return None
    recent, average = pair
    trend = consumption_trend(recent, average, lower_is_better) or 'steady'
    return {'trend': trend, 'recent': recent, 'change': abs(round((recent / average - 1) * 100))}


def _as_date(value):
    """A date from a date or datetime, so the kinds of log sort together."""
    return value.date() if isinstance(value, datetime) else value


@bp.route('/<int:vehicle_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(vehicle_id):
    """Let owners and administrators update a vehicle and set or clear its starting odometer."""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    if request.method == 'POST':
        try:
            starting_odometer = (parse_starting_odometer(request.form.get('starting_odometer'))
                                 if 'starting_odometer' in request.form else vehicle.starting_odometer)
        except ValueError:
            flash(_('Starting odometer must be a nonnegative number.'), 'error')
            return redirect(url_for('vehicles.edit', vehicle_id=vehicle.id))
        vehicle.starting_odometer = starting_odometer

        vehicle.name = request.form.get('name')
        vehicle.vehicle_type = request.form.get('vehicle_type')
        # Changing the tracking unit would reinterpret every reading already
        # logged — 50 miles silently becoming 50 engine hours — so once a
        # vehicle has readings the unit is fixed (#323). The rest of the edit
        # still saves; only this field is refused.
        submitted_tracking_unit = request.form.get('tracking_unit', 'mileage')
        if submitted_tracking_unit != vehicle.tracking_unit and vehicle.has_odometer_readings():
            flash(_('Tracking unit cannot be changed once readings have been logged '
                    'for this vehicle. Existing readings were kept as they are.'), 'error')
        else:
            vehicle.tracking_unit = submitted_tracking_unit
        vehicle.odometer_unit = request.form.get('odometer_unit') or None
        vehicle.make = request.form.get('make')
        vehicle.model = request.form.get('model')
        vehicle.year = int(request.form.get('year')) if request.form.get('year') else None
        vehicle.purchase_date = datetime.strptime(request.form.get('purchase_date'), '%Y-%m-%d').date() if request.form.get('purchase_date') else None
        vehicle.registration = request.form.get('registration')
        vehicle.vin = request.form.get('vin')
        fuel_type = request.form.get('fuel_type')
        secondary_fuel_type = request.form.get('secondary_fuel_type') or None
        try:
            (
                vehicle.tank_capacity,
                vehicle.secondary_tank_capacity,
                vehicle.battery_capacity,
                vehicle.secondary_battery_capacity,
            ) = _parse_vehicle_capacities(
                request.form, fuel_type, secondary_fuel_type, current_user.volume_unit, existing=vehicle
            )
        except ValueError:
            flash(_('Capacity values must be nonnegative numbers.'), 'error')
            return redirect(url_for('vehicles.edit', vehicle_id=vehicle.id))
        vehicle.fuel_type = fuel_type
        vehicle.secondary_fuel_type = secondary_fuel_type
        vehicle.notes = request.form.get('notes')
        vehicle.annual_mileage_limit = parse_decimal(request.form.get('annual_mileage_limit')) if request.form.get('annual_mileage_limit') else None
        vehicle.annual_mileage_start_date = datetime.strptime(request.form.get('annual_mileage_start_date'), '%Y-%m-%d').date() if request.form.get('annual_mileage_start_date') else None

        vehicle.is_active = request.form.get('is_active') == 'on'
        vehicle.is_shared = request.form.get('is_shared') == 'on'
        submitted_purpose = request.form.get('default_trip_purpose')
        if submitted_purpose in dict(TRIP_PURPOSES):
            vehicle.default_trip_purpose = submitted_purpose

        # Handle Tessie integration fields
        # The form shows these only to an administrator, on a vehicle that may
        # use the shared token; anyone else's submission leaves them alone.
        if current_user.is_admin and vehicle.tessie_allowed():
            vehicle.tessie_vin = request.form.get('tessie_vin') or None
            vehicle.tessie_enabled = request.form.get('tessie_enabled') == 'on'

        # Handle image upload
        replaced_image = None
        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                replaced_image = vehicle.image_filename

                filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
                file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))
                vehicle.image_filename = filename

        # Handle specifications - delete existing and recreate
        VehicleSpec.query.filter_by(vehicle_id=vehicle.id).delete()

        spec_types = request.form.getlist('spec_type[]')
        spec_labels = request.form.getlist('spec_label[]')
        spec_values = request.form.getlist('spec_value[]')

        for i, spec_type in enumerate(spec_types):
            if spec_values[i].strip():  # Only add if value is not empty
                label = spec_labels[i] if spec_type == 'custom' else str(dict(VEHICLE_SPEC_TYPES).get(spec_type, spec_labels[i]))
                spec = VehicleSpec(
                    vehicle_id=vehicle.id,
                    spec_type=spec_type,
                    label=label,
                    value=spec_values[i].strip()
                )
                db.session.add(spec)

        db.session.commit()
        # Delete the old image, unless it is also a gallery photo
        _delete_unused_upload(replaced_image)
        flash(_('Vehicle updated successfully'), 'success')
        return redirect(url_for('vehicles.view', vehicle_id=vehicle.id))

    specs = vehicle.specs.all()
    tessie_configured = TessieService.is_configured()
    return render_template('vehicles/form.html',
                           vehicle=vehicle,
                           vehicle_types=VEHICLE_TYPES,
                           fuel_types=FUEL_TYPES,
                           tracking_units=TRACKING_UNITS,
                           odometer_units=ODOMETER_UNITS,
                           spec_types=VEHICLE_SPEC_TYPES,
                           specs=specs,
                           trip_purposes=TRIP_PURPOSES,
                           tessie_configured=tessie_configured,
                           volume_unit_label=volume_unit_label(current_user.volume_unit),
                           **_capacity_form_context(vehicle))


@bp.route('/<int:vehicle_id>/delete', methods=['POST'])
@login_required
def delete(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    # The main image and every gallery photo go with the vehicle (#147)
    filenames = {vehicle.image_filename}
    filenames.update(photo.filename for photo in _vehicle_photos(vehicle))

    db.session.delete(vehicle)
    db.session.commit()
    for filename in filenames:
        _delete_unused_upload(filename)
    flash(_('Vehicle deleted successfully'), 'success')
    return redirect(url_for('vehicles.index'))


@bp.route('/<int:vehicle_id>/photos', methods=['POST'])
@login_required
def add_photos(vehicle_id):
    """Add one or more photos to a vehicle's gallery (#147).

    Photos are stored as attachments against the vehicle, which is the same
    record type used for fuel and expense receipts, so they are already
    covered by the backup export.
    """
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    if not _owns_vehicle(vehicle):
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    skipped = []
    saved = 0
    for file in request.files.getlist('photo'):
        if not file or not file.filename:
            continue
        if not allowed_file(file.filename):
            skipped.append(file.filename)
            continue

        filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
        path = _upload_path(filename)
        file.save(path)

        db.session.add(Attachment(
            filename=filename,
            original_filename=file.filename,
            file_type=file.filename.rsplit('.', 1)[1].lower(),
            file_size=os.path.getsize(path) if os.path.exists(path) else None,
            vehicle_id=vehicle.id
        ))
        saved += 1

        # A vehicle with no picture yet gets its first photo as the main one
        if not vehicle.image_filename:
            vehicle.image_filename = filename

    db.session.commit()

    if skipped:
        flash(_('These files were not saved because the file type is not '
                'supported: %(names)s') % {'names': ', '.join(skipped)}, 'warning')
    if saved == 1:
        flash(_('Photo added'), 'success')
    elif saved:
        flash(_('%(count)s photos added') % {'count': saved}, 'success')
    elif not skipped:
        flash(_('No photos were selected'), 'info')

    return redirect(url_for('vehicles.view', vehicle_id=vehicle.id) + '#photos')


@bp.route('/<int:vehicle_id>/photos/<int:attachment_id>/primary', methods=['POST'])
@login_required
def set_primary_photo(vehicle_id, attachment_id):
    """Use a gallery photo as the vehicle's main picture (#147)."""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    if not _owns_vehicle(vehicle):
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    photo = db.get_or_404(Attachment, attachment_id)
    if photo.vehicle_id != vehicle.id:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.view', vehicle_id=vehicle.id))

    previous = vehicle.image_filename
    if previous and previous != photo.filename and not Attachment.query.filter_by(
            filename=previous).first():
        # The outgoing main image was uploaded through the vehicle form and is
        # not in the gallery. Keep it as a photo rather than losing it.
        original = previous.split('_', 1)[1] if '_' in previous else previous
        extension = original.rsplit('.', 1)[1].lower() if '.' in original else None
        path = _upload_path(previous)
        db.session.add(Attachment(
            filename=previous,
            original_filename=original,
            file_type=extension,
            file_size=os.path.getsize(path) if os.path.exists(path) else None,
            vehicle_id=vehicle.id
        ))

    vehicle.image_filename = photo.filename
    db.session.commit()
    flash(_('Main photo updated'), 'success')
    return redirect(url_for('vehicles.view', vehicle_id=vehicle.id) + '#photos')


@bp.route('/<int:vehicle_id>/photos/<int:attachment_id>/delete', methods=['POST'])
@login_required
def delete_photo(vehicle_id, attachment_id):
    """Remove a gallery photo (#147)."""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    if not _owns_vehicle(vehicle):
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    photo = db.get_or_404(Attachment, attachment_id)
    if photo.vehicle_id != vehicle.id:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.view', vehicle_id=vehicle.id))

    was_main = vehicle.image_filename == photo.filename
    filename = photo.filename

    db.session.delete(photo)
    db.session.flush()

    if was_main:
        # Fall back to another photo so the vehicle keeps a picture
        remaining = _vehicle_photos(vehicle)
        vehicle.image_filename = remaining[0].filename if remaining else None

    db.session.commit()
    _delete_unused_upload(filename)

    flash(_('Photo deleted'), 'success')
    return redirect(url_for('vehicles.view', vehicle_id=vehicle.id) + '#photos')


@bp.route('/<int:vehicle_id>/share', methods=['GET', 'POST'])
@login_required
def share(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    if request.method == 'POST':
        username = request.form.get('username')
        user = User.query.filter_by(username=username).first()

        if not user:
            flash(_('User not found'), 'error')
        elif user.id == current_user.id:
            flash(_('You are already the owner'), 'error')
        elif user in vehicle.shared_users.all():
            flash(_('Vehicle already shared with this user'), 'error')
        else:
            vehicle.shared_users.append(user)
            db.session.commit()
            flash(_('Vehicle shared with %(username)s') % {'username': user.username}, 'success')

        return redirect(url_for('vehicles.share', vehicle_id=vehicle.id))

    shared_users = vehicle.shared_users.all()
    return render_template('vehicles/share.html', vehicle=vehicle, shared_users=shared_users)


@bp.route('/<int:vehicle_id>/unshare/<int:user_id>', methods=['POST'])
@login_required
def unshare(vehicle_id, user_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    user = db.get_or_404(User, user_id)
    if user in vehicle.shared_users.all():
        vehicle.shared_users.remove(user)
        db.session.commit()
        flash(_('Sharing removed for %(username)s') % {'username': user.username}, 'success')

    return redirect(url_for('vehicles.share', vehicle_id=vehicle.id))


@bp.route('/<int:vehicle_id>/archive', methods=['POST'])
@login_required
def archive(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    vehicle.is_active = False
    db.session.commit()
    flash(_('Vehicle "%(name)s" has been archived') % {'name': vehicle.name}, 'success')
    return redirect(url_for('vehicles.index'))


@bp.route('/<int:vehicle_id>/unarchive', methods=['POST'])
@login_required
def unarchive(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check ownership
    if vehicle.owner_id != current_user.id and not current_user.is_admin:
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    vehicle.is_active = True
    db.session.commit()
    flash(_('Vehicle "%(name)s" has been restored') % {'name': vehicle.name}, 'success')
    return redirect(url_for('vehicles.index'))


def collect_receipts(fuel_logs, expenses, upload_folder):
    """Collect receipt attachments for the PDF report (#219).

    Returns a (receipts, omitted) pair. Receipts are image attachments read
    off disk and inlined as data URIs: WeasyPrint fetches remote URLs without
    the user's session, so a link to the uploads route would land it on the
    login page instead of the picture. Anything we cannot inline — a PDF scan,
    a missing file, or one big enough to bloat the document — is listed in
    omitted so the report can say so rather than silently dropping it.
    """
    receipts = []
    omitted = []
    budget_left = MAX_RECEIPT_BYTES

    def add(record, kind, title, subtitle, cost):
        nonlocal budget_left
        for attachment in record.attachments.order_by(Attachment.id).all():
            extension = (attachment.file_type or '').lower().lstrip('.')
            if not extension and '.' in attachment.filename:
                extension = attachment.filename.rsplit('.', 1)[1].lower()

            entry = {
                'kind': kind,
                'date': record.date,
                'title': title,
                'subtitle': subtitle,
                'cost': cost,
                'filename': attachment.original_filename or attachment.filename,
            }

            if extension not in RECEIPT_IMAGE_TYPES:
                omitted.append(dict(entry, reason='not an image'))
                continue

            path = os.path.join(upload_folder, attachment.filename)
            try:
                size = os.path.getsize(path)
            except OSError:
                omitted.append(dict(entry, reason='file missing'))
                continue

            if size > budget_left:
                omitted.append(dict(entry, reason='too large to embed'))
                continue

            try:
                with open(path, 'rb') as handle:
                    data = handle.read()
            except OSError:
                omitted.append(dict(entry, reason='file could not be read'))
                continue

            budget_left -= len(data)
            mime = 'image/jpeg' if extension in ('jpg', 'jpeg') else f'image/{extension}'
            entry['data_uri'] = 'data:%s;base64,%s' % (mime, b64encode(data).decode('ascii'))
            receipts.append(entry)

    for log in fuel_logs:
        add(log, 'Fuel',
            log.station or 'Fuel fill-up',
            log.notes or '',
            log.total_cost)

    for expense in expenses:
        add(expense, 'Expense',
            expense.description,
            expense.vendor or '',
            expense.cost)

    receipts.sort(key=lambda entry: entry['date'], reverse=True)
    omitted.sort(key=lambda entry: entry['date'], reverse=True)
    return receipts, omitted


@bp.route('/<int:vehicle_id>/report')
@login_required
def report(vehicle_id):
    """Generate a PDF report for a vehicle"""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    try:
        from weasyprint import HTML, CSS
    except ImportError:
        flash(_('PDF generation is not available. Please install weasyprint.'), 'error')
        return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

    # Gather all data for the report
    fuel_logs = vehicle.fuel_logs.order_by(FuelLog.date.desc(), FuelLog.odometer.desc()).all()
    expenses = vehicle.expenses.order_by(Expense.date.desc()).all()
    specs = vehicle.specs.all()
    parts = vehicle.parts.order_by(VehiclePart.part_type, VehiclePart.name).all()

    # Calculate statistics
    stats = {
        'total_fuel_cost': vehicle.get_total_fuel_cost(),
        'total_expense_cost': vehicle.get_total_expense_cost(),
        'total_cost': vehicle.get_total_cost(),
        'total_distance': vehicle.get_total_distance(vehicle.get_effective_odometer_unit()),
        'avg_consumption': vehicle.get_average_consumption(current_user.consumption_unit, current_user.volume_unit),
        'fuel_logs_count': len(fuel_logs),
        'expenses_count': len(expenses)
    }

    # Get branding
    branding = AppSettings.get_all_branding()

    # Receipts are opt-in (#219): they are what an accountant or employer
    # asks for, but they also make the file much bigger, so only attach
    # them when asked.
    include_receipts = request.args.get('receipts') == '1'
    receipts, receipts_omitted = [], []
    if include_receipts:
        receipts, receipts_omitted = collect_receipts(
            fuel_logs, expenses, current_app.config['UPLOAD_FOLDER'])

    # Render HTML template
    html_content = render_template(
        'vehicles/report_pdf.html',
        vehicle=vehicle,
        fuel_logs=fuel_logs,
        expenses=expenses,
        specs=specs,
        parts=parts,
        part_type_labels=dict(PART_TYPES),
        stats=stats,
        user=current_user,
        volume_unit_label=volume_unit_label(current_user.volume_unit),
        capacity_fields=capacity_fields_for(vehicle.fuel_type, vehicle.secondary_fuel_type),
        branding=branding,
        include_receipts=include_receipts,
        receipts=receipts,
        receipts_omitted=receipts_omitted,
        generated_at=utcnow()
    )

    # Generate PDF
    pdf = HTML(string=html_content, base_url=request.host_url).write_pdf()

    # Generate filename
    safe_name = vehicle.name.replace(' ', '_').replace('/', '-')
    filename = f'{safe_name}_report_{datetime.now().strftime("%Y%m%d")}.pdf'

    return Response(
        pdf,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename={filename}'}
    )


# --- Vehicle Parts CRUD ---

@bp.route('/<int:vehicle_id>/parts')
@login_required
def parts(vehicle_id):
    """List all parts for a vehicle"""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    # Get parts grouped by type
    parts = vehicle.parts.order_by(VehiclePart.part_type, VehiclePart.name).all()

    # Group parts by type for display
    parts_by_type = {}
    for part in parts:
        type_label = dict(PART_TYPES).get(part.part_type, part.part_type)
        if type_label not in parts_by_type:
            parts_by_type[type_label] = []
        parts_by_type[type_label].append(part)

    return render_template('vehicles/parts.html',
                           vehicle=vehicle,
                           parts=parts,
                           parts_by_type=parts_by_type,
                           part_types=PART_TYPES)


@bp.route('/<int:vehicle_id>/parts/new', methods=['GET', 'POST'])
@login_required
def new_part(vehicle_id):
    """Add a new part to a vehicle"""
    vehicle = db.get_or_404(Vehicle, vehicle_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    if request.method == 'POST':
        part = VehiclePart(
            vehicle_id=vehicle.id,
            user_id=current_user.id,
            name=request.form.get('name'),
            part_type=request.form.get('part_type'),
            specification=request.form.get('specification') or None,
            quantity=parse_decimal(request.form.get('quantity')) if request.form.get('quantity') else None,
            unit=request.form.get('unit') or None,
            part_number=request.form.get('part_number') or None,
            supplier_url=request.form.get('supplier_url') or None,
            notes=request.form.get('notes') or None
        )

        db.session.add(part)
        db.session.commit()

        flash(_('Part "%(name)s" added successfully') % {'name': part.name}, 'success')
        return redirect(url_for('vehicles.parts', vehicle_id=vehicle.id))

    return render_template('vehicles/part_form.html',
                           vehicle=vehicle,
                           part=None,
                           part_types=PART_TYPES)


@bp.route('/<int:vehicle_id>/parts/<int:part_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_part(vehicle_id, part_id):
    """Edit an existing part"""
    vehicle = db.get_or_404(Vehicle, vehicle_id)
    part = db.get_or_404(VehiclePart, part_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    # Verify part belongs to vehicle
    if part.vehicle_id != vehicle.id:
        flash(_('Part not found'), 'error')
        return redirect(url_for('vehicles.parts', vehicle_id=vehicle.id))

    if request.method == 'POST':
        part.name = request.form.get('name')
        part.part_type = request.form.get('part_type')
        part.specification = request.form.get('specification') or None
        part.quantity = parse_decimal(request.form.get('quantity')) if request.form.get('quantity') else None
        part.unit = request.form.get('unit') or None
        part.part_number = request.form.get('part_number') or None
        part.supplier_url = request.form.get('supplier_url') or None
        part.notes = request.form.get('notes') or None

        db.session.commit()

        flash(_('Part updated successfully'), 'success')
        return redirect(url_for('vehicles.parts', vehicle_id=vehicle.id))

    return render_template('vehicles/part_form.html',
                           vehicle=vehicle,
                           part=part,
                           part_types=PART_TYPES)


@bp.route('/<int:vehicle_id>/parts/<int:part_id>/delete', methods=['POST'])
@login_required
def delete_part(vehicle_id, part_id):
    """Delete a part"""
    vehicle = db.get_or_404(Vehicle, vehicle_id)
    part = db.get_or_404(VehiclePart, part_id)

    # Check access
    if vehicle not in current_user.get_all_vehicles():
        flash(_('Access denied'), 'error')
        return redirect(url_for('vehicles.index'))

    # Verify part belongs to vehicle
    if part.vehicle_id != vehicle.id:
        flash(_('Part not found'), 'error')
        return redirect(url_for('vehicles.parts', vehicle_id=vehicle.id))

    db.session.delete(part)
    db.session.commit()

    flash(_('Part deleted successfully'), 'success')
    return redirect(url_for('vehicles.parts', vehicle_id=vehicle.id))
