"""Creation-time selection of past expenses and anchored recurrence dates."""
from datetime import date
import re

import pytest

from app import db
from app.models import Expense, RecurringExpense
from app.services.recurring_processor import process_due_recurring_expenses


@pytest.fixture
def history_form(monkeypatch, sample_vehicle):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 28)

    monkeypatch.setattr('app.routes.recurring.date', Today)
    monkeypatch.setattr('app.services.recurring_processor.date', Today)
    return dict(vehicle_id=sample_vehicle.id, category='insurance', name='Insurance',
                amount='125', start_date='2026-07-01', frequency='monthly', auto_create='on')


def preview(client, form):
    response = client.post('/recurring/new', data={**form, 'history_action': 'preview'})
    assert response.status_code == 200
    token = re.search(r'name="preview_token" value="([^"]+)"', response.text)[1]
    return response.text, {**form, 'history_action': 'confirm', 'preview_token': token}


@pytest.mark.parametrize('start,due,count', [('2026-07-01', date(2026, 12, 1), 0),
                                            ('2026-07-28', date(2026, 11, 28), 1)])
def test_skip_and_hourly_processor(auth_client, history_form, start, due, count):
    assert auth_client.post('/recurring/new', data={**history_form, 'start_date': start}).status_code == 302
    assert RecurringExpense.query.one().next_due == due
    assert Expense.query.count() == 0
    assert process_due_recurring_expenses()['generated'] == count
    assert process_due_recurring_expenses()['generated'] == 0


@pytest.mark.parametrize('category', ['insurance', 'loan_payment'])
def test_selected_expenses_and_independent_edit(auth_client, history_form, category):
    form = {**history_form, 'category': category}
    page, confirm = preview(auth_client, form)
    assert '/recurring/' in page
    assert Expense.query.count() == RecurringExpense.query.count() == 0
    days = ['2026-07-01', '2026-09-01', '2026-11-01']
    confirm['payment_date'] = days + days[:1]
    assert auth_client.post('/recurring/new', data=confirm).status_code == 302
    rows = Expense.query.order_by(Expense.date).all()
    assert [(row.date.isoformat(), row.cost, row.category) for row in rows] == [
        (day, 125, category) for day in days]
    assert auth_client.post('/recurring/new', data=confirm).status_code == 409
    assert RecurringExpense.query.count() == 1
    assert process_due_recurring_expenses()['generated'] == 0
    assert auth_client.post(f'/expenses/{rows[0].id}/edit', data={
        'category': category, 'description': 'Correction', 'cost': '110'}).status_code == 302
    assert rows[0].cost == 110
    assert RecurringExpense.query.one().amount == 125
    assert RecurringExpense.query.one().next_due == date(2026, 12, 1)


def test_match_cancel_and_invalid_confirm(auth_client, history_form, sample_vehicle, test_user):
    manual = Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id, category='insurance',
                     description='Existing premium', date=date(2026, 9, 1), cost=110)
    db.session.add(manual)
    db.session.commit()
    page, confirm = preview(auth_client, history_form)
    assert 'Existing premium' in page and '110' in page and 'data-match' in page
    assert auth_client.get('/recurring/').status_code == 200
    assert RecurringExpense.query.count() == 0
    for change in ({'payment_date': ['2026-07-01', '2026-07-02']},
                   {'payment_date': '2026-12-01'}, {'vehicle_id': -1},
                   {'amount': '100', 'payment_date': '2026-07-01'}):
        response = auth_client.post('/recurring/new', data={**confirm, **change})
        assert response.status_code in (302, 400, 409)
        assert RecurringExpense.query.count() == 0
        assert Expense.query.count() == 1


def test_variable_amount_can_skip_but_cannot_backfill(auth_client, history_form):
    form = {**history_form, 'amount': ''}
    assert auth_client.post('/recurring/new', data={**form, 'history_action': 'preview'}).status_code == 400
    assert auth_client.post('/recurring/new', data=form).status_code == 302
    assert RecurringExpense.query.one().amount is None


@pytest.mark.parametrize('frequency,start,steps', [
    ('monthly', '2025-01-31', ['2025-02-28', '2025-03-31']),
    ('monthly', '2024-01-31', ['2024-02-29', '2024-03-31']),
    ('quarterly', '2026-01-31', ['2026-04-30', '2026-07-31']),
    ('biannual', '2025-08-31', ['2026-02-28', '2026-08-31']),
    ('yearly', '2024-02-29', ['2025-02-28', '2026-02-28', '2027-02-28', '2028-02-29']),
    ('weekly', '2026-12-24', ['2026-12-31', '2027-01-07']),
    ('biweekly', '2026-12-24', ['2027-01-07', '2027-01-21']),
])
def test_anchored_occurrences(frequency, start, steps):
    recurring = RecurringExpense(start_date=date.fromisoformat(start), frequency=frequency)
    for expected in steps:
        recurring.calculate_next_due()
        assert recurring.next_due.isoformat() == expected
        recurring.last_generated = recurring.next_due


@pytest.mark.parametrize('change', ['move', 'recategorize', 'delete'])
def test_confirmation_stays_used_after_payment_changes(auth_client, history_form, change):
    _, confirm = preview(auth_client, history_form)
    confirm['payment_date'] = '2026-07-01'
    assert auth_client.post('/recurring/new', data=confirm).status_code == 302
    payment = Expense.query.one()
    if change == 'move':
        payment.date = date(2026, 7, 2)
    elif change == 'recategorize':
        payment.category = 'other'
    else:
        db.session.delete(payment)
    db.session.commit()

    assert auth_client.post('/recurring/new', data=confirm).status_code == 409
    assert RecurringExpense.query.count() == 1
    assert Expense.query.count() == (0 if change == 'delete' else 1)


def test_shared_vehicle_preview_uses_owner_currency(auth_client, history_form, sample_vehicle,
                                                    test_user, admin_user):
    admin_user.currency = 'EUR'
    sample_vehicle.owner = admin_user
    test_user.shared_vehicles.append(sample_vehicle)
    db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=admin_user.id, category='insurance',
                           date=date(2026, 9, 1), description='Existing premium', cost=110))
    db.session.commit()

    page, _ = preview(auth_client, history_form)
    assert 'data-currency="EUR"' in page
    assert '<small>EUR</small>' in page
    assert re.search(r'Existing premium · 110(?:\.00)? EUR', page)
