"""The timeline's monthly chart keeps the 1st in its own month (dannymcc/may#462)."""
from datetime import date

from flask import template_rendered

from app.models import ChargingSession, Expense, FuelLog


def test_first_of_month_counts_in_that_month(app, _db, auth_client, test_user, sample_vehicle):
    first = date.today().replace(day=1)
    owner = {'vehicle_id': sample_vehicle.id, 'user_id': test_user.id, 'date': first}
    _db.session.add_all([
        FuelLog(odometer=1000, total_cost=10, **owner),
        Expense(category='other', description='Wash', cost=5, **owner),
        ChargingSession(total_cost=3, **owner),
    ])
    _db.session.commit()
    contexts = []

    def record(sender, template, context, **extra):
        contexts.append(context)

    with template_rendered.connected_to(record, app):
        assert auth_client.get(f'/timeline/{sample_vehicle.id}').status_code == 200

    chart = next(c['chart_data'] for c in contexts if 'chart_data' in c)
    assert [chart[key][-1] for key in ('fuel', 'expenses', 'charging')] == [10, 5, 3]
    assert [chart[key][-2] for key in ('fuel', 'expenses', 'charging')] == [0, 0, 0]
