import os
import uuid
from datetime import date, datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from flask_babel import gettext as _, lazy_gettext as _l
from sqlalchemy import func
from app import db
from app.utils import parse_decimal
from app.models import (Vehicle, Expense, Attachment, MaintenanceSchedule, Reminder,
                        EXPENSE_CATEGORIES, MAINTENANCE_GROUPS, MAINTENANCE_PART_TYPES)
from app.routes.reminders import complete_reminder
from app.services.maintenance_reminders import sync_schedule
from app.routes.log_helpers import move_to_posted_vehicle
from app.security import get_safe_redirect_url
from app.services.uploads import remove_unused_upload
from app.services.record_deletion import delete_expense, delete_expenses
from app.services.bulk_changes import edit_expenses
from app.routes import bulk as bulk_actions

bp = Blueprint('expenses', __name__, url_prefix='/expenses')

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf'}


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def parse_optional_float(value):
    """Parse an optional numeric form field, treating blank or literal
    'None' strings as an absent value rather than a parse error."""
    if value is None or value.strip() == '' or value.strip() == 'None':
        return None
    return parse_decimal(value)


def _save_attachments(expense, files):
    """Save uploaded receipts against an expense (#234).

    Accepts any number of files, ignores empty file inputs, and returns the
    names of the files skipped because of a disallowed extension so the
    caller can tell the user rather than dropping them silently.
    """
    skipped = []
    for file in files:
        if not file or not file.filename:
            continue
        if not allowed_file(file.filename):
            skipped.append(file.filename)
            continue

        filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
        file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))

        db.session.add(Attachment(
            filename=filename,
            original_filename=file.filename,
            file_type=file.filename.rsplit('.', 1)[1].lower(),
            expense_id=expense.id
        ))
    return skipped


def _flash_skipped_attachments(skipped):
    if skipped:
        flash(_('These files were not saved because the file type is not '
                'supported: %(names)s') % {'names': ', '.join(skipped)}, 'warning')


def _attachments_by_expense(expense_ids):
    """Attachments for the listed expenses, keyed by expense id.

    Expense.attachments is lazy='dynamic', so loading them in the template
    would run one query per row.
    """
    grouped = {}
    if not expense_ids:
        return grouped
    attachments = Attachment.query.filter(
        Attachment.expense_id.in_(expense_ids)
    ).order_by(Attachment.id).all()
    for attachment in attachments:
        grouped.setdefault(attachment.expense_id, []).append(attachment)
    return grouped


def _known_vendors(vehicle_ids):
    """Distinct vendors previously used on the user's expenses (#213)."""
    if not vehicle_ids:
        return []
    rows = db.session.query(Expense.vendor).filter(
        Expense.vehicle_id.in_(vehicle_ids),
        Expense.vendor.isnot(None),
        Expense.vendor != '',
    ).distinct().order_by(Expense.vendor).all()
    return [r[0] for r in rows]


def _active_schedules(vehicle_ids):
    """Active maintenance schedules for the linking dropdown (#86)."""
    if not vehicle_ids:
        return []
    return MaintenanceSchedule.query.filter(
        MaintenanceSchedule.vehicle_id.in_(vehicle_ids),
        MaintenanceSchedule.is_active.is_(True),
    ).order_by(MaintenanceSchedule.name).all()


def _open_reminder(reminder_id, vehicle_ids, vehicle_id=None):
    """The outstanding reminder this expense is being logged against (#296).

    Returns None unless the reminder exists, is still open and belongs to a
    vehicle the user can see — and, once the expense's vehicle is known, to
    that same vehicle. Completing a reminder is a write to the reminders
    area, so an account that may not change reminders never gets the link.
    """
    if not reminder_id or not current_user.can_write('reminders'):
        return None

    reminder = db.session.get(Reminder, reminder_id)
    if reminder is None or reminder.is_completed:
        return None
    if reminder.vehicle_id not in vehicle_ids:
        return None
    if vehicle_id is not None and reminder.vehicle_id != vehicle_id:
        return None
    return reminder


EXPENSES_PER_PAGE = 50


def _month_start(value):
    return date(value.year, value.month, 1)


def _next_month(value):
    return date(value.year + value.month // 12, value.month % 12 + 1, 1)


def _filter_expenses(vehicle_ids, args):
    """The list's filters applied: ``(query, what was selected)``."""
    category = args.get('category') if args.get('category') in dict(EXPENSE_CATEGORIES) else None
    year = args.get('year', type=int)
    if year is not None and not 1 <= year <= 9998:
        year = None
    maintenance_group = args.get('maintenance_group') or None
    maintenance_part = args.get('maintenance_part') or None
    vendor = args.get('vendor') or None
    # Maintenance filters only mean something inside the maintenance category;
    # switching to another category drops them rather than matching nothing.
    if category and category != 'maintenance':
        maintenance_group = maintenance_part = None

    query = Expense.query.filter(Expense.vehicle_id.in_(vehicle_ids))
    if category:
        query = query.filter(Expense.category == category)
    if year:
        query = query.filter(Expense.date >= date(year, 1, 1), Expense.date < date(year + 1, 1, 1))
    if maintenance_group:
        query = query.filter(Expense.category == 'maintenance',
                             Expense.maintenance_group == maintenance_group)
    if maintenance_part:
        query = query.filter(Expense.category == 'maintenance',
                             Expense.maintenance_part == maintenance_part)
    if vendor:
        query = query.filter(Expense.vendor == vendor)
    return query, {'category': category, 'year': year, 'vendor': vendor,
                   'maintenance_group': maintenance_group, 'maintenance_part': maintenance_part}


def _matching_expenses(vehicles, args):
    """Every expense the list shows for these filters, across all its pages."""
    wanted = args.get('vehicle', type=int)
    ids = [v.id for v in vehicles if v.id == wanted] or [v.id for v in vehicles]
    return _filter_expenses(ids, args)[0]


@bp.route('/')
@login_required
def index():
    from app.utils import utcnow

    vehicles = current_user.get_all_vehicles()
    # ?vehicle= narrows everything on the page to one vehicle.
    selected_vehicle = next((v for v in vehicles if v.id == request.args.get('vehicle', type=int)), None)
    vehicle_ids = [selected_vehicle.id] if selected_vehicle else [v.id for v in vehicles]
    category_labels = dict(EXPENSE_CATEGORIES)
    # Every figure on the page -- totals, months, categories, vendors --
    # reads from this one filtered query, so they always agree with the list.
    expense_query, selected = _filter_expenses(vehicle_ids, request.args)
    category, year = selected['category'], selected['year']
    maintenance_group = selected['maintenance_group']
    maintenance_part = selected['maintenance_part']

    pagination = expense_query.order_by(Expense.date.desc(), Expense.id.desc()).paginate(
        page=request.args.get('page', 1, type=int), per_page=EXPENSES_PER_PAGE, error_out=False)
    expenses = pagination.items

    def total_of(query):
        return float(query.with_entities(func.sum(Expense.cost)).scalar() or 0)

    this_month = _month_start(utcnow())
    filtered_total = total_of(expense_query)
    month_total = total_of(expense_query.filter(Expense.date >= this_month,
                                                Expense.date < _next_month(this_month)))

    # Month blocks: each month's total over every matching expense, not
    # just the ones on this page.
    months = sorted({_month_start(e.date) for e in expenses if e.date})
    month_totals = {}
    if months:
        y, m = func.strftime('%Y', Expense.date), func.strftime('%m', Expense.date)
        for row_year, row_month, total in expense_query.filter(
                Expense.date >= months[0], Expense.date < _next_month(months[-1])
        ).with_entities(y, m, func.sum(Expense.cost)).group_by(y, m).all():
            month_totals[date(int(row_year), int(row_month), 1)] = round(total or 0, 2)
    groups = []
    for expense in expenses:
        month = _month_start(expense.date) if expense.date else None
        if not groups or groups[-1]['month'] != month:
            groups.append({'month': month, 'total': month_totals.get(month), 'rows': []})
        groups[-1]['rows'].append(expense)

    by_category = [
        {'key': key, 'label': category_labels.get(key, key), 'total': round(total or 0, 2), 'count': count}
        for key, total, count in expense_query.with_entities(
            Expense.category, func.sum(Expense.cost), func.count(Expense.id)
        ).group_by(Expense.category).order_by(func.sum(Expense.cost).desc()).all()
    ]

    # Spend per vendor (#213)
    vendor_rows = expense_query.filter(
        Expense.vendor.isnot(None), Expense.vendor != '',
    ).with_entities(
        Expense.vendor, func.sum(Expense.cost), func.count(Expense.id)
    ).group_by(Expense.vendor).order_by(func.sum(Expense.cost).desc()).all()

    part_names = [name for (name,) in db.session.query(Expense.maintenance_part).filter(
        Expense.vehicle_id.in_(vehicle_ids),
        Expense.category == 'maintenance',
        Expense.maintenance_part.isnot(None),
        Expense.maintenance_part != '',
    ).distinct().order_by(Expense.maintenance_part).all()]

    year_column = func.strftime('%Y', Expense.date)
    years = [int(y) for (y,) in db.session.query(year_column).filter(
        Expense.vehicle_id.in_(vehicle_ids), Expense.date.isnot(None)
    ).distinct().order_by(year_column.desc()).all() if y]

    return render_template('expenses/index.html', expenses=expenses, vehicles=vehicles,
                           selected_vehicle=selected_vehicle,
                           pagination=pagination,
                           groups=groups,
                           vendor_totals=vendor_rows,
                           by_category=by_category,
                           expense_attachments=_attachments_by_expense([e.id for e in expenses]),
                           expense_categories=EXPENSE_CATEGORIES,
                           selected_category=category,
                           vendors=_known_vendors(vehicle_ids),
                           selected_vendor=selected['vendor'],
                           years=years,
                           selected_year=year,
                           maintenance_groups=MAINTENANCE_GROUPS,
                           selected_maintenance_group=maintenance_group,
                           part_names=part_names,
                           selected_maintenance_part=maintenance_part,
                           filtered_total=filtered_total,
                           month_total=month_total,
                           expense_count=pagination.total)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    vehicles = current_user.get_all_vehicles()

    if not vehicles:
        flash(_('Please add a vehicle first'), 'info')
        return redirect(url_for('vehicles.new'))

    if request.method == 'POST':
        vehicle_id = int(request.form.get('vehicle_id'))
        vehicle = db.get_or_404(Vehicle, vehicle_id)

        # Check access
        if vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('expenses.index'))

        date_str = request.form.get('date')
        date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.now().date()

        expense = Expense(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            date=date,
            category=request.form.get('category'),
            description=request.form.get('description'),
            cost=parse_decimal(request.form.get('cost')),
            odometer=parse_optional_float(request.form.get('odometer')),
            vendor=request.form.get('vendor'),
            notes=request.form.get('notes'),
            maintenance_group=(request.form.get('maintenance_group')
                               if request.form.get('category') == 'maintenance' else None),
            maintenance_part=(request.form.get('maintenance_part')
                              if request.form.get('category') == 'maintenance' else None)
        )

        db.session.add(expense)

        # Optionally mark a maintenance schedule as performed by this
        # expense (#86): stamps the expense's date/odometer onto the
        # schedule and recalculates the next due point.
        schedule_id = request.form.get('maintenance_schedule_id', type=int)
        if schedule_id:
            schedule = db.session.get(MaintenanceSchedule, schedule_id)
            if schedule and schedule.vehicle_id == vehicle_id:
                schedule.last_performed_date = date
                schedule.last_performed_odometer = (
                    expense.odometer or vehicle.get_last_odometer()
                )
                schedule.calculate_next_due()
                sync_schedule(schedule)

        # Optionally complete the reminder this expense was logged for
        # (#296), rolling a recurring reminder on to its next occurrence.
        reminder = _open_reminder(request.form.get('reminder_id', type=int),
                                  [v.id for v in vehicles], vehicle_id)
        reminder_message = complete_reminder(reminder) if reminder else None

        db.session.commit()

        # Handle attachment uploads (one or more)
        skipped = _save_attachments(expense, request.files.getlist('attachment'))
        db.session.commit()
        _flash_skipped_attachments(skipped)

        flash(_('Expense added successfully'), 'success')
        if reminder_message:
            flash(reminder_message, 'success')

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

        return redirect(url_for('expenses.index'))

    # Pre-select vehicle if provided
    selected_vehicle_id = request.args.get('vehicle_id', type=int) or current_user.default_vehicle_id

    vehicle_ids = [v.id for v in vehicles]

    # Logging the expense for a reminder pre-fills the form from it (#296)
    reminder = _open_reminder(request.args.get('reminder_id', type=int), vehicle_ids)
    if reminder:
        selected_vehicle_id = reminder.vehicle_id

    return render_template('expenses/form.html',
                           expense=None,
                           vehicles=vehicles,
                           categories=EXPENSE_CATEGORIES,
                           known_vendors=_known_vendors(vehicle_ids),
                           maintenance_schedules=_active_schedules(vehicle_ids),
                           maintenance_groups=MAINTENANCE_GROUPS,
                           maintenance_part_types=MAINTENANCE_PART_TYPES,
                           reminder=reminder,
                           selected_vehicle_id=selected_vehicle_id)


@bp.route('/<int:expense_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(expense_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_all_vehicles()

    # Check access
    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    if request.method == 'POST':
        try:
            date_str = request.form.get('date')
            expense.date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else expense.date
            expense.category = request.form.get('category')
            expense.description = request.form.get('description')
            expense.cost = parse_decimal(request.form.get('cost'))
            expense.odometer = parse_optional_float(request.form.get('odometer'))
            expense.vendor = request.form.get('vendor')
            expense.notes = request.form.get('notes')
            expense.maintenance_group = (request.form.get('maintenance_group')
                                         if expense.category == 'maintenance' else None)
            expense.maintenance_part = (request.form.get('maintenance_part')
                                        if expense.category == 'maintenance' else None)
        except (ValueError, TypeError):
            flash(_('Invalid data submitted. Please check the date and cost fields.'), 'error')
            return render_template('expenses/form.html',
                                   expense=expense,
                                   vehicles=vehicles,
                                   categories=EXPENSE_CATEGORIES,
                                   selected_vehicle_id=expense.vehicle_id)

        move_to_posted_vehicle(expense, vehicles)

        # Handle attachment uploads (one or more)
        skipped = _save_attachments(expense, request.files.getlist('attachment'))

        db.session.commit()
        _flash_skipped_attachments(skipped)
        flash(_('Expense updated successfully'), 'success')

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=expense.vehicle_id))

        return redirect(url_for('expenses.index'))

    return render_template('expenses/form.html',
                           expense=expense,
                           vehicles=vehicles,
                           categories=EXPENSE_CATEGORIES,
                           maintenance_groups=MAINTENANCE_GROUPS,
                           maintenance_part_types=MAINTENANCE_PART_TYPES,
                           selected_vehicle_id=expense.vehicle_id)


@bp.route('/<int:expense_id>/delete', methods=['POST'])
@login_required
def delete(expense_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_all_vehicles()

    # Check access
    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    vehicle_id = expense.vehicle_id

    delete_expense(expense)
    flash(_('Expense deleted successfully'), 'success')

    # Redirect back to vehicle page if we came from there (#283)
    if request.args.get('return_to') == 'vehicle':
        return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

    # The list posts its own URL, so a delete keeps the filters and page.
    next_url = get_safe_redirect_url(request.form.get('next'), default=None)
    return redirect(next_url or url_for('expenses.index'))


@bp.route('/<int:expense_id>/attachments/<int:attachment_id>/delete', methods=['POST'])
@login_required
def delete_attachment(expense_id, attachment_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_all_vehicles()

    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    attachment = db.get_or_404(Attachment, attachment_id)
    if attachment.expense_id != expense_id:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.edit', expense_id=expense_id))

    filename = attachment.filename
    db.session.delete(attachment)
    db.session.commit()
    remove_unused_upload(current_app.config['UPLOAD_FOLDER'], filename)
    flash(_('Attachment deleted'), 'success')
    return redirect(url_for('expenses.edit', expense_id=expense_id))


# ---------------------------------------------------------------------------
# Bulk actions (#42)
# ---------------------------------------------------------------------------

def _bulk_fields(expenses):
    """What bulk edit may set on expenses, with what they hold now."""
    ids = list({expense.vehicle_id for expense in expenses})
    categories = dict(EXPENSE_CATEGORIES)
    groups = dict(MAINTENANCE_GROUPS)
    in_use = bulk_actions.values_in_use
    maintenance = [e for e in expenses if e.category == 'maintenance']
    only_maintenance = _('Applies to maintenance expenses only.')
    # An expense moved out of maintenance loses these (services/bulk_changes.py).
    clears = any(e.maintenance_group or e.maintenance_part for e in maintenance) and {
        'unless': 'maintenance',
        'note': _('Maintenance type and part are removed from the maintenance records.')}
    return [
        {'name': 'category', 'label': _('Category'), 'options': EXPENSE_CATEGORIES, 'clears': clears,
         'current': in_use(expenses, lambda e: categories.get(e.category, e.category))},
        {'name': 'vendor', 'label': _('Vendor'), 'options': None,
         'suggestions': _known_vendors(ids), 'current': in_use(expenses, lambda e: e.vendor)},
        {'name': 'maintenance_group', 'label': _('Maintenance Type'), 'options': MAINTENANCE_GROUPS,
         'help': only_maintenance,
         'current': in_use(maintenance, lambda e: groups.get(e.maintenance_group, e.maintenance_group))},
        {'name': 'maintenance_part', 'label': _('Part Name'), 'options': None,
         'help': only_maintenance,
         'suggestions': [str(label) for _value, label in MAINTENANCE_PART_TYPES],
         'current': in_use(maintenance, lambda e: e.maintenance_part)},
    ]


BULK = bulk_actions.Kind(
    model=Expense,
    list_endpoint='expenses.index',
    list_title=_l('Expenses'),
    apply_endpoint='expenses.bulk_apply',
    attachment_column='expense_id',
    matching=_matching_expenses,
    title=lambda expense: expense.description,
    cost=lambda expense: expense.cost or 0,
    fields=_bulk_fields,
    edit=edit_expenses,
    delete=delete_expenses,
    titles={'edit': _l('Edit expenses (%(count)s)'),
            'move': _l('Move expenses (%(count)s)'),
            'delete': _l('Delete expenses (%(count)s)')},
    done={'edit': _l('Expenses updated: %(count)s'),
          'move': _l('Expenses moved to %(vehicle)s: %(count)s'),
          'delete': _l('Expenses deleted: %(count)s')},
)


@bp.route('/bulk', methods=['POST'])
@login_required
def bulk():
    return bulk_actions.review(BULK)


@bp.route('/bulk/apply', methods=['POST'])
@login_required
def bulk_apply():
    return bulk_actions.apply(BULK)
