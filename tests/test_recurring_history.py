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


def test_edited_next_due_keeps_its_day(auth_client, history_form):
    auth_client.post('/recurring/new', data=history_form)
    schedule = RecurringExpense.query.one()
    assert auth_client.post(f'/recurring/{schedule.id}/edit', data={
        **history_form, 'next_due': '2026-12-15'}).status_code == 302
    assert auth_client.post(f'/recurring/{schedule.id}/generate').status_code == 302
    assert Expense.query.one().date == date(2026, 12, 15)
    assert schedule.next_due == date(2027, 1, 15)


def test_nearby_manual_matches_protect_year_selection(auth_client, history_form, test_user):
    for day, description in [(date(2026, 8, 29), 'Three days early'),
                             (date(2026, 9, 3), 'Two days late'),
                             (date(2026, 9, 4), 'Three days late'),
                             (date(2026, 9, 5), 'Four days late')]:
        db.session.add(Expense(vehicle_id=history_form['vehicle_id'], user_id=test_user.id,
                               date=day, category='insurance', cost=110, description=description))
    db.session.commit()
    page, confirm = preview(auth_client, history_form)
    assert re.search(r'value="2026-09-01"\s+data-match', page)
    assert page.count('data-match aria-describedby') == 1
    group = page.split('id="matches-2026-09-01"', 1)[1].split('</div>', 1)[0]
    assert all(label in group for label in ('Three days early', 'Two days late', 'Three days late'))
    assert '<time datetime="2026-09-03">' in group
    assert 'Four days late' not in page
    # Changing a match after preview still invalidates confirmation.
    Expense.query.filter_by(description='Two days late').one().date = date(2026, 9, 8)
    db.session.commit()
    assert auth_client.post('/recurring/new', data={**confirm, 'payment_date': '2026-08-01'}).status_code == 409


def test_preview_limit_checks_start_date_before_building_rows(auth_client, history_form, monkeypatch):
    from datetime import timedelta
    from app.services.recurring_history import MAX_PAST_PAYMENTS

    today = date(2026, 11, 28)
    form = {**history_form, 'frequency': 'weekly', 'history_action': 'preview'}
    boundary = today - timedelta(weeks=MAX_PAST_PAYMENTS)
    page, _ = preview(auth_client, {**form, 'start_date': boundary.isoformat()})
    assert page.count('name="payment_date"') == MAX_PAST_PAYMENTS

    calls = []
    advance = RecurringExpense.following_date

    def counted(self, period, steps=1):
        calls.append(steps)
        return advance(self, period, steps)

    monkeypatch.setattr(RecurringExpense, 'following_date', counted)
    for start in ((boundary - timedelta(weeks=1)).isoformat(), '0202-01-01'):
        for action in ('preview', 'confirm'):
            calls.clear()
            response = auth_client.post('/recurring/new', data={
                **form, 'history_action': action, 'start_date': start}, follow_redirects=True)
            assert 'Please check the start date.' in response.text
            assert len(calls) <= 2
            assert 'name="payment_date"' not in response.text
    assert Expense.query.count() == RecurringExpense.query.count() == 0
    calls.clear()
    assert auth_client.post('/recurring/new', data={
        **form, 'history_action': 'skip', 'start_date': '0202-01-01'}).status_code == 302
    assert len(calls) <= 2
    assert today <= RecurringExpense.query.one().next_due < today + timedelta(days=7)
    assert Expense.query.count() == 0
