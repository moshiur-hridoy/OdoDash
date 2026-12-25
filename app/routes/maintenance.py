from datetime import datetime, date
from types import SimpleNamespace
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from flask_babel import gettext as _
from app import db
from app.utils import parse_decimal
from app.services.maintenance_reminders import close_open_reminders, sync_schedule
from app.models import (
    Vehicle, MaintenanceSchedule, MaintenanceEvent, Expense, MAINTENANCE_TYPES,
    MAINTENANCE_GROUPS, MAINTENANCE_PART_TYPES, maintenance_group_for_type,
    EXPENSE_CATEGORIES
)

bp = Blueprint('maintenance', __name__, url_prefix='/maintenance')


def _expense_group(expense):
    if expense.maintenance_group:
        return expense.maintenance_group
    description = (expense.description or '').lower()
    if any(term in description for term in ('engine oil', 'oil change', 'synthetic oil', 'motor oil')):
        return 'engine_oil'
    if any(term in description for term in ('brake', 'filter', 'spark plug', 'battery', 'tyre', 'tire', 'chain', 'coolant')):
        return 'parts'
    if any(term in description for term in ('service', 'servicing', 'workshop', 'maintenance')):
        return 'servicing'
    return None


def _maintenance_type_from_form(form):
    group = form.get('maintenance_group')
    if group == 'engine_oil':
        return 'oil_change'
    if group == 'servicing':
        return 'full_service'
    if group == 'parts':
        return form.get('maintenance_part_type') or 'custom'
    return form.get('maintenance_type') or 'custom'


def _record_completion(schedule):
    """Preserve a known last-performed snapshot without duplicating a repeated save."""
    if schedule.last_performed_date is None and schedule.last_performed_odometer is None:
        return
    db.session.flush()
    existing = schedule.events.filter_by(
        performed_date=schedule.last_performed_date,
        odometer=schedule.last_performed_odometer,
    ).first()
    if existing is None:
        db.session.add(MaintenanceEvent(
            vehicle_id=schedule.vehicle_id, user_id=current_user.id,
            schedule_id=schedule.id, name=schedule.name,
            maintenance_type=schedule.maintenance_type,
            performed_date=schedule.last_performed_date,
            odometer=schedule.last_performed_odometer,
            notes=schedule.description,
        ))


@bp.route('/history')
@login_required
def history():
    vehicles = current_user.get_all_vehicles()
    vehicle_id = request.args.get('vehicle_id', type=int)
    group_filter = request.args.get('maintenance_group') or None
    part_filter = request.args.get('maintenance_part') or None
    ids = [v.id for v in vehicles]
    if vehicle_id is not None:
        if vehicle_id not in ids:
            from flask import abort
            abort(403)
        ids = [vehicle_id]
    events = MaintenanceEvent.query.filter(MaintenanceEvent.vehicle_id.in_(ids)).order_by(
        MaintenanceEvent.performed_date.desc(), MaintenanceEvent.id.desc()).all()
    # Existing maintenance expenses are also historical service records.
    maintenance_expenses = Expense.query.filter(
        Expense.vehicle_id.in_(ids), Expense.category == 'maintenance'
    ).all()
    expense_by_key = {
        (expense.vehicle_id, expense.description, expense.date, expense.odometer): expense
        for expense in maintenance_expenses
    }
    known = {(e.vehicle_id, e.name, e.performed_date, e.odometer) for e in events}
    filtered_events = []
    for event in events:
        event.maintenance_group = maintenance_group_for_type(event.maintenance_type)
        event.maintenance_part = event.name if event.maintenance_group == 'parts' else None
        linked_expense = expense_by_key.get((event.vehicle_id, event.name, event.performed_date, event.odometer))
        event.cost = linked_expense.cost if linked_expense else 0
        if (not group_filter or event.maintenance_group == group_filter) and (
                not part_filter or event.maintenance_part == part_filter):
            filtered_events.append(event)
    events = filtered_events
    for expense in maintenance_expenses:
        key = (expense.vehicle_id, expense.description, expense.date, expense.odometer)
        if key not in known:
            event = SimpleNamespace(
                id=None, vehicle=expense.vehicle, name=expense.description or _('Maintenance'),
                maintenance_type='custom', performed_date=expense.date,
                odometer=expense.odometer, notes=expense.notes,
                maintenance_group=_expense_group(expense),
                maintenance_part=expense.maintenance_part or (
                    expense.description if _expense_group(expense) == 'parts' else None),
                cost=expense.cost,
            )
            if (not group_filter or event.maintenance_group == group_filter) and (
                    not part_filter or event.maintenance_part == part_filter):
                events.append(event)
    if part_filter:
        events = [event for event in events if getattr(event, 'maintenance_part', None) == part_filter]
    events.sort(key=lambda e: (e.performed_date or date.min, e.id or 0), reverse=True)
    total_cost = sum(float(getattr(event, 'cost', 0) or 0) for event in events)
    # Month blocks, the way the Fuel and Expenses lists show their rows.
    groups = []
    for event in events:
        month = event.performed_date.replace(day=1) if event.performed_date else None
        if not groups or groups[-1]['month'] != month:
            groups.append({'month': month, 'total': 0, 'rows': []})
        groups[-1]['total'] += float(event.cost or 0)
        groups[-1]['rows'].append(event)
    part_names = sorted({event.maintenance_part for event in events if getattr(event, 'maintenance_part', None)})
    return render_template('maintenance/history.html', groups=groups, vehicles=vehicles,
                           selected_vehicle_id=vehicle_id,
                           maintenance_groups=MAINTENANCE_GROUPS,
                           selected_group=group_filter,
                           part_names=part_names,
                           selected_part=part_filter,
                           total_cost=total_cost)


@bp.route('/')
@login_required
def index():
    """List all maintenance schedules"""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]

    schedules = MaintenanceSchedule.query.filter(
        MaintenanceSchedule.vehicle_id.in_(vehicle_ids),
        MaintenanceSchedule.is_active == True
    ).order_by(MaintenanceSchedule.next_due_date).all()

    # Get current odometer for each vehicle
    vehicle_odometers = {}
    for v in vehicles:
        vehicle_odometers[v.id] = v.get_last_odometer()

    return render_template('maintenance/index.html',
                           schedules=schedules,
                           vehicles=vehicles,
                           vehicle_odometers=vehicle_odometers,
                           maintenance_types=MAINTENANCE_TYPES)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Create a new maintenance schedule"""
    vehicles = current_user.get_all_vehicles()

    if request.method == 'POST':
        vehicle_id = request.form.get('vehicle_id')
        vehicle = db.session.get(Vehicle, vehicle_id)

        if not vehicle or vehicle not in vehicles:
            flash(_('Invalid vehicle'), 'error')
            return redirect(url_for('maintenance.index'))

        schedule = MaintenanceSchedule(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            name=request.form.get('name'),
            maintenance_type=_maintenance_type_from_form(request.form),
            description=request.form.get('description'),
            interval_km=int(request.form.get('interval_km')) if request.form.get('interval_km') else None,
            interval_miles=int(request.form.get('interval_miles')) if request.form.get('interval_miles') else None,
            interval_hours=int(request.form.get('interval_hours')) if request.form.get('interval_hours') else None,
            interval_months=int(request.form.get('interval_months')) if request.form.get('interval_months') else None,
            estimated_cost=parse_decimal(request.form.get('estimated_cost')) if request.form.get('estimated_cost') else None,
            auto_remind=request.form.get('auto_remind') == 'on',
            remind_days_before=int(request.form.get('remind_days_before') or 14),
            remind_miles_before=int(request.form.get('remind_miles_before') or 500),
        )

        # Set last performed if provided
        if request.form.get('last_performed_date'):
            schedule.last_performed_date = datetime.strptime(
                request.form.get('last_performed_date'), '%Y-%m-%d'
            ).date()
        if request.form.get('last_performed_odometer'):
            schedule.last_performed_odometer = parse_decimal(request.form.get('last_performed_odometer'))

        # Calculate next due
        schedule.calculate_next_due()

        # If no next_due_date calculated but we have interval_months and no last date, set from today
        if not schedule.next_due_date and schedule.interval_months:
            from dateutil.relativedelta import relativedelta
            schedule.next_due_date = date.today() + relativedelta(months=schedule.interval_months)

        db.session.add(schedule)
        _record_completion(schedule)
        db.session.flush()
        sync_schedule(schedule)
        db.session.commit()

        flash(_('Maintenance schedule "%(name)s" created') % {'name': schedule.name}, 'success')
        return redirect(url_for('maintenance.index'))

    # Pre-select the requested vehicle, else the user's default (#77)
    selected_vehicle = request.args.get('vehicle_id') or current_user.default_vehicle_id

    return render_template('maintenance/form.html',
                           schedule=None,
                           vehicles=vehicles,
                           selected_vehicle=selected_vehicle,
                           maintenance_types=MAINTENANCE_TYPES,
                           maintenance_groups=MAINTENANCE_GROUPS,
                           maintenance_part_types=MAINTENANCE_PART_TYPES)


@bp.route('/<int:schedule_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(schedule_id):
    """Edit a maintenance schedule"""
    schedule = db.get_or_404(MaintenanceSchedule, schedule_id)
    vehicles = current_user.get_all_vehicles()

    if schedule.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('maintenance.index'))

    if request.method == 'POST':
        _record_completion(schedule)
        schedule.name = request.form.get('name')
        schedule.maintenance_type = _maintenance_type_from_form(request.form)
        schedule.description = request.form.get('description')
        schedule.interval_km = int(request.form.get('interval_km')) if request.form.get('interval_km') else None
        schedule.interval_miles = int(request.form.get('interval_miles')) if request.form.get('interval_miles') else None
        schedule.interval_hours = int(request.form.get('interval_hours')) if request.form.get('interval_hours') else None
        schedule.interval_months = int(request.form.get('interval_months')) if request.form.get('interval_months') else None
        schedule.estimated_cost = parse_decimal(request.form.get('estimated_cost')) if request.form.get('estimated_cost') else None
        schedule.auto_remind = request.form.get('auto_remind') == 'on'
        schedule.remind_days_before = int(request.form.get('remind_days_before') or 14)
        schedule.remind_miles_before = int(request.form.get('remind_miles_before') or 500)

        if request.form.get('last_performed_date'):
            schedule.last_performed_date = datetime.strptime(
                request.form.get('last_performed_date'), '%Y-%m-%d'
            ).date()
        if request.form.get('last_performed_odometer'):
            schedule.last_performed_odometer = parse_decimal(request.form.get('last_performed_odometer'))

        schedule.calculate_next_due()
        _record_completion(schedule)
        sync_schedule(schedule)
        db.session.commit()

        flash(_('Maintenance schedule updated'), 'success')
        return redirect(url_for('maintenance.index'))

    return render_template('maintenance/form.html',
                           schedule=schedule,
                           vehicles=vehicles,
                           selected_vehicle=schedule.vehicle_id,
                           maintenance_types=MAINTENANCE_TYPES,
                           maintenance_groups=MAINTENANCE_GROUPS,
                           maintenance_part_types=MAINTENANCE_PART_TYPES)


@bp.route('/<int:schedule_id>/complete', methods=['POST'])
@login_required
def complete(schedule_id):
    """Mark maintenance as completed and optionally create expense"""
    schedule = db.get_or_404(MaintenanceSchedule, schedule_id)
    vehicles = current_user.get_all_vehicles()

    if schedule.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('maintenance.index'))

    _record_completion(schedule)

    # Update last performed — honouring a user-chosen completion date (#220)
    performed_date = date.today()
    if request.form.get('performed_date'):
        try:
            performed_date = datetime.strptime(
                request.form.get('performed_date'), '%Y-%m-%d'
            ).date()
        except ValueError:
            pass
    schedule.last_performed_date = performed_date
    if request.form.get('odometer'):
        schedule.last_performed_odometer = parse_decimal(request.form.get('odometer'))
    else:
        schedule.last_performed_odometer = schedule.vehicle.get_last_odometer()

    # Calculate next due
    schedule.calculate_next_due()

    _record_completion(schedule)

    # Create expense if requested
    if request.form.get('create_expense') == 'on':
        # The checkbox is an explicit request: zero-cost DIY jobs still get an
        # expense entry so they appear in the vehicle's history (#271).
        cost = parse_decimal(request.form.get('actual_cost') or schedule.estimated_cost or 0)
        expense = Expense(
            vehicle_id=schedule.vehicle_id,
            user_id=current_user.id,
            date=performed_date,
            category='maintenance',
            maintenance_group=maintenance_group_for_type(schedule.maintenance_type),
            maintenance_part=(schedule.name if maintenance_group_for_type(schedule.maintenance_type) == 'parts' else None),
            description=schedule.name,
            cost=cost,
            odometer=schedule.last_performed_odometer,
            vendor=request.form.get('vendor'),
            notes=f'From maintenance schedule: {schedule.name}'
        )
        db.session.add(expense)

    sync_schedule(schedule)
    db.session.commit()
    flash(_('Maintenance "%(name)s" marked as completed') % {'name': schedule.name}, 'success')
    return redirect(url_for('maintenance.index'))


@bp.route('/<int:schedule_id>/delete', methods=['POST'])
@login_required
def delete(schedule_id):
    """Delete a maintenance schedule"""
    schedule = db.get_or_404(MaintenanceSchedule, schedule_id)
    vehicles = current_user.get_all_vehicles()

    if schedule.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('maintenance.index'))

    _record_completion(schedule)
    name = schedule.name
    close_open_reminders(schedule)
    db.session.delete(schedule)
    db.session.commit()

    flash(_('Maintenance schedule "%(name)s" deleted') % {'name': name}, 'success')
    return redirect(url_for('maintenance.index'))
