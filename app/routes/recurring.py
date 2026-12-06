from datetime import date, timedelta
from math import isfinite
from secrets import token_hex

from itsdangerous import BadData, URLSafeTimedSerializer
from flask import abort, current_app, Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from flask_babel import gettext as _
from app import db
from app.utils import parse_decimal, utcnow
from app.models import RecurringExpense, RecurringHistoryConfirmation, Vehicle, EXPENSE_CATEGORIES
from app.services.loan_interest import submitted_terms
from app.routes.expenses import loan_preview, _known_vendors
from app.services.recurring_processor import expense_for_date, generate_expense_for_period
from app.services.recurring_history import (HistoryLimitExceeded, MAX_PAST_PAYMENTS, split_schedule,
                                            possible_matches, match_signature)

PREVIEW_LIFETIME = 3600

bp = Blueprint('recurring', __name__, url_prefix='/recurring')


bp.add_url_rule('/loan-estimate', view_func=loan_preview, methods=['POST'])


@bp.route('/')
@login_required
def index():
    """List all recurring expenses."""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]

    recurring = RecurringExpense.query.filter(
        RecurringExpense.vehicle_id.in_(vehicle_ids)
    ).order_by(RecurringExpense.next_due.asc()).all()

    return render_template('recurring/index.html',
                         recurring=recurring,
                         vehicles=vehicles,
                         categories=EXPENSE_CATEGORIES)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Create a new recurring expense."""
    vehicles = current_user.get_all_vehicles()

    if not vehicles:
        flash(_('Please add a vehicle first.'), 'warning')
        return redirect(url_for('vehicles.new'))

    if request.method == 'POST':
        vehicle_id = request.form.get('vehicle_id', type=int)

        # Verify user has access to vehicle
        vehicle = db.session.get(Vehicle, vehicle_id)
        if not vehicle or vehicle not in vehicles:
            flash(_('Invalid vehicle.'), 'error')
            return redirect(url_for('recurring.new'))

        # The column is NOT NULL, so a blank start date has to stop here.
        if not request.form.get('start_date'):
            flash(_('Please choose a start date.'), 'error')
            return redirect(url_for('recurring.new'))
        try:
            start_date = date.fromisoformat(request.form['start_date'])
            amount = parse_decimal(request.form.get('amount'))
            frequency = request.form['frequency']
            category = request.form['category']
            if frequency not in ('weekly', 'biweekly', 'monthly', 'quarterly', 'biannual', 'yearly'):
                raise ValueError
            if category not in dict(EXPENSE_CATEGORIES) or (amount is not None and
                    (not isfinite(amount) or amount < 0)):
                raise ValueError
            reminder = int(request.form.get('remind_days_before', 7))
        except (ValueError, OverflowError):
            return _('Invalid data submitted. Please check the date and amount fields.'), 400

        values = dict(vehicle_id=vehicle.id, user_id=current_user.id, name=request.form['name'],
                      category=category, frequency=frequency, amount=amount,
                      vendor=request.form.get('vendor'), description=request.form.get('description'),
                      auto_create=request.form.get('auto_create') == 'on', notify_before_days=reminder)
        try:
            values['loan_terms'] = submitted_terms(request.form, amount, start_date, frequency)
        except (ValueError, TypeError, OverflowError):
            return _('Check the loan terms, payment amount and payment date.'), 400
        recurring = RecurringExpense(**values, start_date=start_date)
        action = request.form.get('history_action', 'skip')
        if action not in ('skip', 'preview', 'confirm'):
            abort(400)
        try:
            past, recurring.next_due = split_schedule(recurring, date.today(), include_past=action != 'skip')
        except HistoryLimitExceeded:
            flash(_('Too many past payments to preview (limit %(limit)s). Please check the start date.',
                    limit=MAX_PAST_PAYMENTS), 'error')
            return redirect(url_for('recurring.new', vehicle=vehicle.id))
        if action != 'skip':
            if not past or amount is None:
                return _('Invalid data submitted. Please check the date and amount fields.'), 400
            if action == 'confirm':
                # Serialize confirmations for a vehicle before rechecking matches,
                # including on SQLite where SELECT FOR UPDATE is ignored.
                db.session.execute(db.update(Vehicle).where(Vehicle.id == vehicle.id).values(id=vehicle.id))
            matches = possible_matches(recurring, past)
            signer = URLSafeTimedSerializer(current_app.secret_key, salt='new-recurring-history')
            state = [values, start_date.isoformat(), recurring.next_due.isoformat() if recurring.next_due else None, match_signature(matches)]
            if action == 'preview':
                return render_template('recurring/preview.html', recurring=recurring, past=past,
                                       matches=matches, token=signer.dumps([token_hex(16), state]), vehicle=vehicle)
            try:
                nonce, reviewed = signer.loads(request.form.get('preview_token', ''), max_age=PREVIEW_LIFETIME)
            except (BadData, ValueError):
                abort(400)
            if reviewed != state or db.session.get(RecurringHistoryConfirmation, nonce) is not None:
                return _('The preview has changed. Please start again.'), 409
            selected = set(request.form.getlist('payment_date'))
            eligible = {day.isoformat(): day for day in past}
            if not selected or not selected.issubset(eligible):
                abort(400)
            # Commit the receipt with the expenses. It survives later edits and deletions.
            now = utcnow()
            RecurringHistoryConfirmation.query.filter(RecurringHistoryConfirmation.expires_at < now).delete()
            # The signer accepts the entire last second of its validity window.
            expires_at = now + timedelta(seconds=PREVIEW_LIFETIME + 1)
            db.session.add(RecurringHistoryConfirmation(nonce=nonce, expires_at=expires_at))
            dates = sorted(eligible[value] for value in selected)
            db.session.add_all(expense_for_date(recurring, day) for day in dates)
            recurring.last_generated = dates[-1]

        db.session.add(recurring)
        db.session.commit()

        flash(_('Recurring expense created.'), 'success')
        return redirect(url_for('recurring.index'))

    return render_template('recurring/form.html',
                         vehicles=vehicles,
                         categories=EXPENSE_CATEGORIES,
                         known_vendors=_known_vendors([v.id for v in vehicles]),
                         selected_vehicle=request.args.get('vehicle'), today=date.today())


@bp.route('/<int:recurring_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(recurring_id):
    """Edit a recurring expense."""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]
    recurring = RecurringExpense.query.filter(
        RecurringExpense.id == recurring_id,
        RecurringExpense.vehicle_id.in_(vehicle_ids)
    ).first_or_404()

    if request.method == 'POST':
        if not request.form.get('start_date'):
            flash(_('Please choose a start date.'), 'error')
            return redirect(url_for('recurring.edit', recurring_id=recurring.id))
        start_date = date.fromisoformat(request.form['start_date'])

        next_due = None
        if request.form.get('next_due'):
            next_due = date.fromisoformat(request.form['next_due'])

        try:
            recurring.loan_terms = submitted_terms(request.form, parse_decimal(request.form.get('amount')),
                                                  next_due or recurring.last_generated or start_date,
                                                  request.form['frequency'])
        except (ValueError, TypeError, OverflowError):
            return _('Check the loan terms, payment amount and payment date.'), 400
        recurring.name = request.form['name']
        recurring.category = request.form['category']
        recurring.frequency = request.form['frequency']
        recurring.amount = parse_decimal(request.form['amount']) if request.form.get('amount') else None
        recurring.vendor = request.form.get('vendor')
        recurring.start_date = start_date
        recurring.next_due = next_due
        recurring.description = request.form.get('description')
        recurring.auto_create = request.form.get('auto_create') == 'on'
        recurring.notify_before_days = int(request.form.get('remind_days_before', 7))

        db.session.commit()

        flash(_('Recurring expense updated.'), 'success')
        return redirect(url_for('recurring.index'))

    return render_template('recurring/form.html',
                         recurring=recurring,
                         vehicles=[recurring.vehicle],
                         categories=EXPENSE_CATEGORIES,
                         known_vendors=_known_vendors(vehicle_ids))


@bp.route('/<int:recurring_id>/delete', methods=['POST'])
@login_required
def delete(recurring_id):
    """Delete a recurring expense."""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]
    recurring = RecurringExpense.query.filter(
        RecurringExpense.id == recurring_id,
        RecurringExpense.vehicle_id.in_(vehicle_ids)
    ).first_or_404()

    db.session.delete(recurring)
    db.session.commit()

    flash(_('Recurring expense deleted.'), 'success')
    return redirect(url_for('recurring.index'))


@bp.route('/<int:recurring_id>/generate', methods=['POST'])
@login_required
def generate(recurring_id):
    """Manually generate an expense entry from a recurring expense."""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]
    recurring = RecurringExpense.query.filter(
        RecurringExpense.id == recurring_id,
        RecurringExpense.vehicle_id.in_(vehicle_ids)
    ).first_or_404()

    # Create a single expense for the current period and advance the schedule,
    # sharing the same logic as the background auto-generation processor.
    if generate_expense_for_period(recurring) is None:
        return redirect(url_for('recurring.index'))
    db.session.commit()

    flash(_('Expense created for %(name)s.') % {'name': recurring.name}, 'success')
    return redirect(url_for('recurring.index'))


@bp.route('/<int:recurring_id>/toggle', methods=['POST'])
@login_required
def toggle_active(recurring_id):
    """Toggle active status of a recurring expense."""
    vehicles = current_user.get_all_vehicles()
    vehicle_ids = [v.id for v in vehicles]
    recurring = RecurringExpense.query.filter(
        RecurringExpense.id == recurring_id,
        RecurringExpense.vehicle_id.in_(vehicle_ids)
    ).first_or_404()

    recurring.is_active = not recurring.is_active
    db.session.commit()

    status = 'activated' if recurring.is_active else 'paused'
    flash(_('Recurring expense %(status)s.') % {'status': status}, 'success')
    return redirect(url_for('recurring.index'))
