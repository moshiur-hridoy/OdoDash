"""Feature toggles hide entry points but keep the stored records.

Switching a ``show_menu_*`` preference off removes the feature's buttons,
links and summary cards from the vehicle page and the dashboard. The rows
in the database and the routes themselves are untouched.
"""
from datetime import date, timedelta

from app import db
from app.models import (ChargingSession, Expense, FuelLog, FuelPriceHistory, FuelStation,
                        MaintenanceSchedule, Note, Reminder, User, Vehicle)


def _switch_off(user, *keys):
    for key in keys:
        setattr(user, f'show_menu_{key}', False)
    db.session.commit()


def _vehicle_page(auth_client, vehicle):
    resp = auth_client.get(f'/vehicles/{vehicle.id}')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _dashboard(auth_client):
    resp = auth_client.get('/dashboard')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _ev(test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Electric Car',
                      vehicle_type='car', fuel_type='electric')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


class TestFeatureEnabled:
    def test_on(self, test_user):
        test_user.show_menu_charging = True
        db.session.commit()
        assert test_user.feature_enabled('charging') is True

    def test_off(self, test_user):
        test_user.show_menu_charging = False
        db.session.commit()
        assert test_user.feature_enabled('charging') is False

    def test_none_counts_as_on(self, test_user):
        test_user.show_menu_charging = None
        db.session.commit()
        assert test_user.feature_enabled('charging') is True

    def test_unknown_key_counts_as_on(self, test_user):
        assert test_user.feature_enabled('no_such_feature') is True


class TestVehiclePageToggles:
    def test_charging_on_shows_entry_points(self, auth_client, test_user):
        html = _vehicle_page(auth_client, _ev(test_user))
        assert '/charging/new' in html
        assert 'Total Charging Cost' in html

    def test_charging_off_hides_entry_points_but_keeps_records(
            self, auth_client, test_user):
        vehicle = _ev(test_user)
        db.session.add(ChargingSession(
            vehicle_id=vehicle.id, user_id=test_user.id, date=date(2024, 2, 1),
            kwh_added=30.0, total_cost=12.0))
        db.session.commit()

        _switch_off(test_user, 'charging')
        html = _vehicle_page(auth_client, vehicle)
        assert '/charging/new' not in html
        assert '/charging/' not in html
        assert 'Total Charging Cost' not in html
        assert 'Avg. Charging' not in html
        assert ChargingSession.query.filter_by(vehicle_id=vehicle.id).count() == 1

    def test_trips_toggle(self, auth_client, test_user, sample_vehicle):
        assert '/trips/new' in _vehicle_page(auth_client, sample_vehicle)
        _switch_off(test_user, 'trips')
        assert '/trips/new' not in _vehicle_page(auth_client, sample_vehicle)

    def test_expenses_toggle_hides_button_card_and_rows(
            self, auth_client, test_user, sample_vehicle):
        db.session.add(Expense(
            vehicle_id=sample_vehicle.id, user_id=test_user.id, date=date(2024, 1, 20),
            category='maintenance', description='Oil change', cost=75.0))
        db.session.commit()
        assert '/expenses/new' in _vehicle_page(auth_client, sample_vehicle)

        _switch_off(test_user, 'expenses')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/expenses/new' not in html
        assert 'Other Expenses' not in html
        assert 'Expenses by Category' not in html
        assert 'Oil change' not in html
        assert Expense.query.filter_by(vehicle_id=sample_vehicle.id).count() == 1

    def test_reminders_toggle_hides_section_but_keeps_records(
            self, auth_client, test_user, sample_vehicle):
        db.session.add(Reminder(
            vehicle_id=sample_vehicle.id, user_id=test_user.id,
            title='Renew insurance', reminder_type='insurance',
            due_date=date.today() + timedelta(days=3)))
        db.session.commit()
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/reminders/new' in html
        assert 'Upcoming Reminders' in html

        _switch_off(test_user, 'reminders')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/reminders/new' not in html
        assert '/reminders' not in html
        assert 'Upcoming Reminders' not in html
        assert 'Renew insurance' not in html
        assert Reminder.query.filter_by(vehicle_id=sample_vehicle.id).count() == 1

    def test_maintenance_toggle_hides_history_and_section(
            self, auth_client, test_user, sample_vehicle):
        db.session.add(MaintenanceSchedule(
            vehicle_id=sample_vehicle.id, user_id=test_user.id,
            name='Oil service', maintenance_type='oil_change',
            next_due_date=date.today() + timedelta(days=10), is_active=True))
        db.session.commit()
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/maintenance/history' in html
        assert 'Upcoming Maintenance' in html

        _switch_off(test_user, 'maintenance')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/maintenance/history' not in html
        assert '/maintenance' not in html
        assert 'Upcoming Maintenance' not in html
        assert 'Oil service' not in html
        assert MaintenanceSchedule.query.filter_by(
            vehicle_id=sample_vehicle.id).count() == 1

    def test_fuel_toggle(self, auth_client, test_user, sample_vehicle, sample_fuel_log):
        # The vehicle page links carry the vehicle (?vehicle_id=); the bare
        # /fuel/new in the mobile quick-fuel sheet lives outside this page.
        assert '/fuel/new?vehicle_id=' in _vehicle_page(auth_client, sample_vehicle)
        _switch_off(test_user, 'fuel')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert '/fuel/new?vehicle_id=' not in html
        assert 'Total Fuel Cost' not in html
        assert FuelLog.query.filter_by(vehicle_id=sample_vehicle.id).count() == 1

    def test_everything_off_still_renders_and_routes_stay_open(
            self, auth_client, test_user, sample_vehicle, sample_fuel_log,
            sample_charging_session):
        _switch_off(test_user, 'fuel', 'charging', 'trips', 'expenses', 'reminders',
                    'maintenance')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert 'Upcoming Reminders' not in html
        assert 'Upcoming Maintenance' not in html
        # The switch hides; it does not delete or lock anything away.
        assert FuelLog.query.count() == 1
        assert ChargingSession.query.count() == 1
        assert auth_client.get('/charging/').status_code == 200
        assert auth_client.get('/fuel/').status_code == 200


class TestDashboardToggles:
    def test_reminders_toggle(self, auth_client, test_user, sample_vehicle):
        db.session.add(Reminder(
            vehicle_id=sample_vehicle.id, user_id=test_user.id,
            title='Renew insurance', reminder_type='insurance',
            due_date=date.today() + timedelta(days=3)))
        db.session.commit()
        html = _dashboard(auth_client)
        assert '/reminders/new' in html
        assert 'Needs attention' in html

        _switch_off(test_user, 'reminders')
        html = _dashboard(auth_client)
        assert '/reminders/new' not in html
        assert '/reminders' not in html
        assert 'Needs attention' not in html
        assert Reminder.query.count() == 1

    def test_notes_toggle(self, auth_client, test_user, sample_vehicle):
        db.session.add(Note(
            vehicle_id=sample_vehicle.id, user_id=test_user.id,
            title='DPF regen', content='Ran a regeneration'))
        db.session.commit()
        assert '/notes/new' in _dashboard(auth_client)

        _switch_off(test_user, 'notes')
        html = _dashboard(auth_client)
        assert '/notes/new' not in html
        assert '/notes' not in html
        assert Note.query.count() == 1

    def test_expenses_toggle_hides_category_card(self, auth_client, test_user):
        assert 'Expenses by Category' in _dashboard(auth_client)
        _switch_off(test_user, 'expenses')
        assert 'Expenses by Category' not in _dashboard(auth_client)

    def test_stations_toggle_hides_cheapest_card(self, auth_client, test_user,
                                                sample_vehicle):
        for name, price in (('Dear', 1.60), ('Cheap', 1.45)):
            station = FuelStation(user_id=test_user.id, name=name)
            db.session.add(station)
            db.session.flush()
            db.session.add(FuelPriceHistory(
                station_id=station.id, user_id=test_user.id, fuel_type='petrol',
                price_per_unit=price, date=date.today() - timedelta(days=1)))
        db.session.commit()
        assert 'Cheapest Fuel' in _dashboard(auth_client)

        _switch_off(test_user, 'stations')
        html = _dashboard(auth_client)
        assert 'Cheapest Fuel' not in html
        assert '/stations/cheapest' not in html
        assert FuelPriceHistory.query.count() == 2

    def test_vehicles_toggle_hides_vehicle_card(self, auth_client, test_user,
                                               sample_vehicle):
        assert 'Your Vehicles' in _dashboard(auth_client)
        _switch_off(test_user, 'vehicles')
        assert 'Your Vehicles' not in _dashboard(auth_client)

    def test_everything_off_still_renders(self, auth_client, test_user):
        _switch_off(test_user, 'vehicles', 'reminders', 'notes', 'expenses',
                    'stations')
        html = _dashboard(auth_client)
        assert 'Needs attention' not in html
        assert 'Your Vehicles' not in html
        assert 'Expenses by Category' not in html


class TestEntryPointsOutsideTheFeaturePages:
    def test_fuel_off_removes_the_sidebar_quick_button(
            self, auth_client, test_user, sample_vehicle):
        test_user.show_quick_entry = True
        db.session.commit()
        button = '"/fuel/quick" data-quick-fuel class="ds-btn'
        assert button in _dashboard(auth_client)
        _switch_off(test_user, 'fuel')
        assert button not in _dashboard(auth_client)

    def test_expenses_off_removes_log_expense_from_reminders(
            self, auth_client, test_user, sample_vehicle):
        db.session.add(Reminder(
            vehicle_id=sample_vehicle.id, user_id=test_user.id,
            title='Renew insurance', reminder_type='insurance',
            due_date=date.today() + timedelta(days=3)))
        db.session.commit()
        assert '/expenses/new?reminder_id=' in auth_client.get('/reminders/').get_data(as_text=True)

        _switch_off(test_user, 'expenses')
        html = auth_client.get('/reminders/').get_data(as_text=True)
        assert 'Renew insurance' in html
        assert '/expenses/new' not in html


class TestEmptyActivityMessage:
    def test_fuel_off_does_not_claim_there_are_no_fuel_logs(
            self, auth_client, test_user, sample_vehicle):
        assert 'No fuel logs yet.' in _vehicle_page(auth_client, sample_vehicle)
        _switch_off(test_user, 'fuel')
        html = _vehicle_page(auth_client, sample_vehicle)
        assert 'No fuel logs yet.' not in html
        assert 'No activity recorded for this vehicle yet.' in html


class TestDashboardRecentActivity:
    def _log_one_of_each(self, vehicle, user):
        owner = {'vehicle_id': vehicle.id, 'user_id': user.id, 'date': date(2024, 3, 1)}
        db.session.add_all([
            FuelLog(odometer=1000, volume=10, station='Fuel stop', **owner),
            ChargingSession(kwh_added=20, location='Charge stop', **owner),
            Expense(category='other', description='Expense stop', cost=5, **owner),
        ])
        db.session.commit()

    def test_switched_off_features_leave_the_list(
            self, auth_client, test_user, sample_vehicle):
        self._log_one_of_each(sample_vehicle, test_user)
        names = {'fuel': 'Fuel stop', 'charging': 'Charge stop', 'expenses': 'Expense stop'}
        for off, name in names.items():
            _switch_off(test_user, off)
            assert name not in _dashboard(auth_client)
            setattr(test_user, f'show_menu_{off}', True)
            db.session.commit()

    def test_card_goes_when_fuel_is_off_and_nothing_else_is_logged(
            self, auth_client, test_user, sample_vehicle):
        assert 'Recent activity' in _dashboard(auth_client)
        _switch_off(test_user, 'fuel')
        assert 'Recent activity' not in _dashboard(auth_client)
