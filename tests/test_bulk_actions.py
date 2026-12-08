"""Bulk edit, move and delete on the fuel and expense lists (#42)."""
import re
from datetime import date, timedelta

import pytest

from app import db
from app.models import (
    Attachment, Expense, FuelLog, FuelPriceHistory, FuelStation, User, Vehicle,
    ROLE_CONTRIBUTOR, ROLE_VIEWER,
)


def _vehicle(owner, name='Second', **fields):
    fields.setdefault('fuel_type', 'petrol')
    fields.setdefault('odometer_unit', 'km')
    vehicle = Vehicle(owner_id=owner.id, name=name, vehicle_type='car', **fields)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _expense(vehicle, user, **fields):
    fields.setdefault('date', date(2024, 3, 1))
    fields.setdefault('category', 'other')
    fields.setdefault('description', 'Wash')
    fields.setdefault('cost', 10.0)
    expense = Expense(vehicle_id=vehicle.id, user_id=user.id, **fields)
    db.session.add(expense)
    db.session.commit()
    return expense


def _log(vehicle, user, **fields):
    fields.setdefault('date', date(2024, 3, 1))
    fields.setdefault('odometer', 10000.0)
    fields.setdefault('volume', 30.0)
    fields.setdefault('total_cost', 45.0)
    log = FuelLog(vehicle_id=vehicle.id, user_id=user.id, **fields)
    db.session.add(log)
    db.session.commit()
    return log


def _post(client, area, action, records=(), apply=True, **data):
    data.setdefault('ids', ','.join(str(r.id) for r in records))
    url = f'/{area}/bulk/apply' if apply else f'/{area}/bulk'
    return client.post(url, data={'action': action, **data})


def _other_user(username, role=None, vehicle=None):
    user = User(username=username, email=f'{username}@example.com', role=role)
    user.set_password('TestPass123!')
    db.session.add(user)
    db.session.commit()
    if vehicle is not None:
        vehicle.shared_users.append(user)
        db.session.commit()
    return user


def _login(client, username):
    client.post('/auth/login', data={'username': username, 'password': 'TestPass123!'})


@pytest.fixture
def uploads(app, tmp_path):
    folder = tmp_path / 'uploads'
    folder.mkdir()
    app.config['UPLOAD_FOLDER'] = str(folder)
    return folder


class TestList:
    @pytest.mark.parametrize('area', ['fuel', 'expenses'])
    def test_rows_can_be_selected(self, auth_client, sample_fuel_log, sample_expense, area):
        body = auth_client.get(f'/{area}/').get_data(as_text=True)
        assert 'data-bulk-item' in body
        assert f'action="/{area}/bulk"' in body

    @pytest.mark.parametrize('area, role, selectable', [
        ('fuel', ROLE_VIEWER, False), ('expenses', ROLE_VIEWER, False),
        ('fuel', ROLE_CONTRIBUTOR, True), ('expenses', ROLE_CONTRIBUTOR, False),
    ])
    def test_checkboxes_follow_the_role(self, client, sample_vehicle, sample_fuel_log,
                                        sample_expense, area, role, selectable):
        _other_user('guest', role, sample_vehicle)
        _login(client, 'guest')
        body = client.get(f'/{area}/').get_data(as_text=True)
        assert ('data-bulk-item' in body) is selectable

    def test_station_filter(self, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, station='Padma')
        _log(sample_vehicle, test_user, station='Meghna', odometer=10500)
        body = auth_client.get('/fuel/?station=Padma').get_data(as_text=True)
        assert body.count('data-bulk-item') == 1
        assert 'data-total="1"' in body

    def test_vendor_filter(self, auth_client, test_user, sample_vehicle):
        _expense(sample_vehicle, test_user, vendor='QuickLube')
        _expense(sample_vehicle, test_user, vendor='Other Garage')
        body = auth_client.get('/expenses/?vendor=QuickLube').get_data(as_text=True)
        assert body.count('data-bulk-item') == 1


class TestSelection:
    def test_review_changes_nothing(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'delete', [sample_expense], apply=False)
        assert resp.status_code == 200
        assert 'Delete expenses (1)' in resp.get_data(as_text=True)
        assert Expense.query.count() == 1

    def test_nothing_selected(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'delete', apply=False)
        assert resp.status_code == 302

    def test_unknown_action(self, auth_client, sample_expense):
        assert _post(auth_client, 'expenses', 'burn', [sample_expense]).status_code == 400

    @pytest.mark.parametrize('apply', [False, True])
    def test_one_record_off_limits_refuses_the_lot(self, auth_client, sample_expense, apply):
        stranger = _other_user('stranger')
        theirs = _expense(_vehicle(stranger, 'Theirs'), stranger)
        resp = _post(auth_client, 'expenses', 'delete', [sample_expense, theirs], apply=apply)
        assert resp.status_code == 302
        assert Expense.query.count() == 2

    def test_all_matching_reaches_past_the_page(self, auth_client, test_user, sample_vehicle):
        for i in range(60):
            _expense(sample_vehicle, test_user, vendor='QuickLube', date=date(2024, 1, 1) + timedelta(days=i))
        kept = _expense(sample_vehicle, test_user, vendor='Other Garage').id

        body = auth_client.post('/expenses/bulk', data={
            'action': 'delete', 'all_matching': '1', 'vendor': 'QuickLube'}).get_data(as_text=True)
        assert 'Delete expenses (60)' in body
        assert Expense.query.count() == 61

        # The review page hands the resolved ids on to the second step.
        ids = re.search(r'name="ids" value="([\d,]+)"', body).group(1)
        _post(auth_client, 'expenses', 'delete', ids=ids)
        assert [e.id for e in Expense.query.all()] == [kept]

    def test_all_matching_never_widens_past_an_unavailable_vehicle(
            self, auth_client, sample_expense):
        resp = auth_client.post('/expenses/bulk', data={
            'action': 'delete', 'all_matching': '1', 'vehicle': '999'})
        assert resp.status_code == 302

    def test_review_counts_what_others_added(self, auth_client, sample_vehicle, sample_expense):
        partner = _other_user('partner', vehicle=sample_vehicle)
        theirs = _expense(sample_vehicle, partner)
        body = _post(auth_client, 'expenses', 'delete', [sample_expense, theirs],
                     apply=False).get_data(as_text=True)
        assert 'Added by other users: 1' in body


class TestPermissions:
    @pytest.mark.parametrize('area, role', [
        ('fuel', ROLE_VIEWER), ('expenses', ROLE_VIEWER), ('expenses', ROLE_CONTRIBUTOR),
    ])
    def test_role_without_the_scope_changes_nothing(
            self, client, sample_vehicle, sample_fuel_log, sample_expense, area, role):
        _other_user('guest', role, sample_vehicle)
        _login(client, 'guest')
        record = sample_fuel_log if area == 'fuel' else sample_expense
        _post(client, area, 'delete', [record])
        assert FuelLog.query.count() == 1 and Expense.query.count() == 1

    def test_contributor_may_bulk_delete_fuel(self, client, sample_vehicle, sample_fuel_log):
        _other_user('driver', ROLE_CONTRIBUTOR, sample_vehicle)
        _login(client, 'driver')
        _post(client, 'fuel', 'delete', [sample_fuel_log])
        assert FuelLog.query.count() == 0


class TestDelete:
    def test_deletes_only_the_selected(self, auth_client, test_user, sample_vehicle):
        first, second, third = (_expense(sample_vehicle, test_user) for _ in range(3))
        keep = third.id
        _post(auth_client, 'expenses', 'delete', [first, second])
        assert [e.id for e in Expense.query.all()] == [keep]

    def test_receipts_and_station_prices_go_too(
            self, auth_client, test_user, sample_vehicle, uploads):
        station = FuelStation(user_id=test_user.id, name='Padma', times_used=2)
        db.session.add(station)
        logs = [_log(sample_vehicle, test_user, price_per_unit=1.5, odometer=o) for o in (1, 2)]
        for log in logs:
            db.session.add(FuelPriceHistory(station=station, user_id=test_user.id, fuel_log_id=log.id,
                                            date=log.date, fuel_type='petrol', price_per_unit=1.5))
        (uploads / 'r.pdf').write_bytes(b'x')
        db.session.add(Attachment(filename='r.pdf', original_filename='r.pdf', fuel_log_id=logs[0].id))
        db.session.commit()

        _post(auth_client, 'fuel', 'delete', logs)

        assert FuelLog.query.count() == 0 and FuelPriceHistory.query.count() == 0
        assert db.session.get(FuelStation, station.id).times_used == 0
        assert not (uploads / 'r.pdf').exists()


class TestEditExpenses:
    def test_sets_only_what_was_filled_in(self, auth_client, test_user, sample_vehicle):
        a = _expense(sample_vehicle, test_user, vendor='quicklube', description='Wash')
        b = _expense(sample_vehicle, test_user, vendor='Quick lube', category='parking')
        _post(auth_client, 'expenses', 'edit', [a, b], vendor='Quick Lube', category='')
        assert {a.vendor, b.vendor} == {'Quick Lube'}
        assert (a.category, b.category, a.description) == ('other', 'parking', 'Wash')

    def test_leaving_maintenance_drops_its_details(self, auth_client, test_user, sample_vehicle):
        a = _expense(sample_vehicle, test_user, category='maintenance',
                     maintenance_group='parts', maintenance_part='Belt')
        _post(auth_client, 'expenses', 'edit', [a], category='repairs')
        assert (a.category, a.maintenance_group, a.maintenance_part) == ('repairs', None, None)

    def test_maintenance_fields_skip_other_categories(self, auth_client, test_user, sample_vehicle):
        a = _expense(sample_vehicle, test_user, category='maintenance')
        b = _expense(sample_vehicle, test_user, category='parking')
        _post(auth_client, 'expenses', 'edit', [a, b], maintenance_group='servicing')
        assert (a.maintenance_group, b.maintenance_group) == ('servicing', None)

    def test_empty_form_is_shown_again(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'edit', [sample_expense])
        assert resp.status_code == 422
        assert 'Fill in at least one field' in resp.get_data(as_text=True)

    def test_unknown_choice_is_refused(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'edit', [sample_expense], category='bribes')
        assert resp.status_code == 400
        assert sample_expense.category == 'maintenance'

    def test_returns_to_the_list_without_the_stale_filter(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'edit', [sample_expense], vendor='New',
                     next='/expenses/?vendor=Old&year=2024')
        assert resp.headers['Location'] == '/expenses/?year=2024'

    def test_offsite_next_is_ignored(self, auth_client, sample_expense):
        resp = _post(auth_client, 'expenses', 'edit', [sample_expense], vendor='New',
                     next='https://evil.example/')
        assert 'evil.example' not in resp.headers['Location']


class TestEditFuel:
    def test_flags_and_fuel_type(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user)
        _post(auth_client, 'fuel', 'edit', [a], is_full_tank='no', is_missed='yes', fuel_type='diesel')
        assert (a.is_full_tank, a.is_missed, a.fuel_type) == (False, True, 'diesel')

    def test_station_moves_the_price_row(self, auth_client, test_user, sample_vehicle):
        old = FuelStation(user_id=test_user.id, name='padma stn', times_used=1)
        new = FuelStation(user_id=test_user.id, name='Padma', times_used=0)
        db.session.add_all([old, new])
        linked = _log(sample_vehicle, test_user, station='padma stn', price_per_unit=1.5)
        unlinked = _log(sample_vehicle, test_user, station='padma', price_per_unit=1.6, odometer=10500)
        db.session.add(FuelPriceHistory(station=old, user_id=test_user.id, fuel_log_id=linked.id,
                                        date=linked.date, fuel_type='petrol', price_per_unit=1.5))
        db.session.commit()

        _post(auth_client, 'fuel', 'edit', [linked, unlinked], station='Padma')

        assert (linked.station, unlinked.station) == ('Padma', 'Padma')
        assert {row.station_id for row in FuelPriceHistory.query.all()} == {new.id}
        assert FuelPriceHistory.query.count() == 2
        assert (old.times_used, new.times_used) == (0, 2)

    def test_station_moves_a_price_row_from_before_the_link(self, auth_client, test_user,
                                                            sample_vehicle):
        old = FuelStation(user_id=test_user.id, name='padma stn', times_used=2)
        new = FuelStation(user_id=test_user.id, name='Padma', times_used=0)
        db.session.add_all([old, new])
        log = _log(sample_vehicle, test_user, station='padma stn', price_per_unit=1.5)
        own = FuelPriceHistory(station=old, user_id=test_user.id, date=log.date,
                               fuel_type='petrol', price_per_unit=1.5,
                               created_at=log.created_at)
        synced = FuelPriceHistory(station=old, user_id=test_user.id, date=log.date,
                                  fuel_type='petrol', price_per_unit=1.5,
                                  created_at=log.created_at + timedelta(hours=1))
        db.session.add_all([own, synced])
        db.session.commit()

        _post(auth_client, 'fuel', 'edit', [log], station='Padma')

        assert (own.station_id, own.fuel_log_id) == (new.id, log.id)
        assert (synced.station_id, synced.fuel_log_id) == (old.id, None)
        assert FuelPriceHistory.query.count() == 2
        assert (old.times_used, new.times_used) == (1, 1)


class TestMove:
    def test_moves_between_vehicles_in_one_unit(self, auth_client, test_user, sample_vehicle):
        target = _vehicle(test_user)
        log = _log(sample_vehicle, test_user)
        _post(auth_client, 'fuel', 'move', [log], vehicle_id=str(target.id))
        assert (log.vehicle_id, log.odometer) == (target.id, 10000.0)

    def test_other_unit_needs_a_choice(self, auth_client, test_user, sample_vehicle):
        target = _vehicle(test_user, odometer_unit='mi')
        log = _log(sample_vehicle, test_user)
        resp = _post(auth_client, 'fuel', 'move', [log], vehicle_id=str(target.id))
        assert resp.status_code == 422
        assert log.vehicle_id == sample_vehicle.id

    @pytest.mark.parametrize('choice, reading, distance', [
        ('convert', 52195.2, 62.1), ('keep', 84000.0, 100.0),
    ])
    def test_readings_convert_or_stay(self, auth_client, test_user, sample_vehicle,
                                      choice, reading, distance):
        target = _vehicle(test_user, odometer_unit='mi')
        log = _log(sample_vehicle, test_user, odometer=84000.0, fuel_distance=100.0)
        _post(auth_client, 'fuel', 'move', [log], vehicle_id=str(target.id),
              **{f'readings_{target.id}': choice})
        assert (log.vehicle_id, log.odometer, log.fuel_distance) == (target.id, reading, distance)

    def test_hours_vehicle_refuses_distance_readings(self, auth_client, test_user, sample_vehicle):
        generator = _vehicle(test_user, 'Generator', tracking_unit='hours')
        log = _log(sample_vehicle, test_user)
        resp = _post(auth_client, 'fuel', 'move', [log], vehicle_id=str(generator.id))
        assert resp.status_code == 422
        assert log.vehicle_id == sample_vehicle.id

    def test_expense_without_a_reading_can_move_anywhere(
            self, auth_client, test_user, sample_vehicle):
        generator = _vehicle(test_user, 'Generator', tracking_unit='hours')
        expense = _expense(sample_vehicle, test_user)
        _post(auth_client, 'expenses', 'move', [expense], vehicle_id=str(generator.id))
        assert expense.vehicle_id == generator.id

    def test_target_must_be_available(self, auth_client, sample_expense, sample_vehicle):
        theirs = _vehicle(_other_user('stranger'), 'Theirs')
        resp = _post(auth_client, 'expenses', 'move', [sample_expense], vehicle_id=str(theirs.id))
        assert resp.status_code == 422
        assert sample_expense.vehicle_id == sample_vehicle.id

    def test_review_warns_about_readings_and_fuel(self, auth_client, test_user, sample_vehicle):
        target = _vehicle(test_user, fuel_type='diesel')
        _log(target, test_user, date=date(2024, 1, 1), odometer=200000.0)
        log = _log(sample_vehicle, test_user, odometer=10000.0)
        body = _post(auth_client, 'fuel', 'move', [log], apply=False).get_data(as_text=True)
        assert 'do not fit this vehicle’s history: 1' in body
        assert 'a fuel this vehicle does not take: 1' in body


class TestDialog:
    """The same action, answered for the dialog over the list."""
    HEADERS = {'X-Bulk-Dialog': '1'}

    def _post(self, client, area, action, records, apply=False, **data):
        url = f'/{area}/bulk/apply' if apply else f'/{area}/bulk'
        data = {'action': action, 'ids': ','.join(str(r.id) for r in records), **data}
        return client.post(url, data=data, headers=self.HEADERS)

    def test_only_an_edit_asks_a_second_time(self, auth_client, sample_expense):
        edit = self._post(auth_client, 'expenses', 'edit', [sample_expense]).get_data(as_text=True)
        assert 'data-bulk-confirm hidden' in edit
        assert 'data-bulk-final' in edit
        assert 'There is no undo button' in edit
        assert 'This cannot be undone.' not in edit
        delete = self._post(auth_client, 'expenses', 'delete', [sample_expense]).get_data(as_text=True)
        assert 'data-bulk-confirm' not in delete
        # Without JavaScript the review page is itself the confirmation.
        page = auth_client.post('/expenses/bulk', data={
            'action': 'edit', 'ids': str(sample_expense.id)}).get_data(as_text=True)
        assert 'data-bulk-confirm' not in page
        assert 'data-bulk-final' not in page
        assert 'This cannot be undone.' in page

    def test_second_step_says_how_to_go_back(self, auth_client, test_user, sample_vehicle):
        def station_field(*stations):
            logs = [_log(sample_vehicle, test_user, station=name) for name in stations]
            body = self._post(auth_client, 'fuel', 'edit', logs).get_data(as_text=True)
            return body.split('id="bulk-station"')[1].split('>')[0]

        one = station_field('Shell "A1"', 'Shell "A1"')
        assert 'set it to Shell &#34;A1&#34;.' in one
        assert 'data-same="Shell &#34;A1&#34;"' in one
        mixed = station_field('Shell', 'Shell', 'BP')
        assert 'data-from="Shell · 2, BP · 1"' in mixed
        assert 'select each group separately' in mixed
        assert 'data-same' not in mixed
        assert 'These were empty.' in station_field(None, None)
        assert 'some were empty' in station_field('Shell', None)

    def test_leaving_maintenance_says_what_is_removed(
            self, auth_client, test_user, sample_vehicle):
        expense = _expense(sample_vehicle, test_user, category='maintenance',
                           maintenance_part='Oil filter')
        body = self._post(auth_client, 'expenses', 'edit', [expense]).get_data(as_text=True)
        assert 'data-clears-unless="maintenance"' in body
        other = _expense(sample_vehicle, test_user, category='insurance')
        body = self._post(auth_client, 'expenses', 'edit', [other]).get_data(as_text=True)
        assert 'data-clears-unless' not in body

    @pytest.mark.parametrize('area', ['fuel', 'expenses'])
    def test_lists_carry_the_dialog(self, auth_client, sample_fuel_log, sample_expense, area):
        assert 'data-bulk-dialog' in auth_client.get(f'/{area}/').get_data(as_text=True)

    @pytest.mark.parametrize('action', ['edit', 'move', 'delete'])
    def test_only_the_form_comes_back(self, auth_client, sample_expense, action):
        response = self._post(auth_client, 'expenses', action, [sample_expense])
        body = response.get_data(as_text=True)
        assert response.status_code == 200
        assert '<html' not in body
        assert 'id="bulk-dialog-title"' in body
        assert '<details class="bulk-records">' in body

    def test_without_the_dialog_it_is_a_page(self, auth_client, sample_expense):
        body = _post(auth_client, 'expenses', 'edit', [sample_expense], apply=False).get_data(as_text=True)
        assert '<html' in body and 'id="bulk-dialog-title"' not in body

    def test_success_names_the_list_and_keeps_the_message(self, auth_client, sample_expense):
        response = self._post(auth_client, 'expenses', 'edit', [sample_expense], apply=True,
                              vendor='Quick Lube', next='/expenses/?category=maintenance')
        assert response.status_code == 204
        assert response.headers['X-Bulk-Redirect'] == '/expenses/?category=maintenance'
        assert 'Expenses updated: 1' in auth_client.get('/expenses/').get_data(as_text=True)

    def test_a_mistake_stays_in_the_dialog(self, auth_client, sample_expense):
        response = self._post(auth_client, 'expenses', 'edit', [sample_expense], apply=True)
        body = response.get_data(as_text=True)
        assert response.status_code == 422
        assert 'role="alert"' in body and '<html' not in body

    def test_records_that_are_gone_send_back_to_the_list(self, auth_client):
        response = auth_client.post('/fuel/bulk', data={'action': 'delete', 'ids': '999'},
                                    headers=self.HEADERS)
        assert response.status_code == 204
        assert response.headers['X-Bulk-Redirect'] == '/fuel/'

    def test_one_shared_value_goes_into_the_list(self, auth_client, test_user, sample_vehicle):
        logs = [_log(sample_vehicle, test_user, station=name) for name in ('Padma', 'Padma')]
        body = self._post(auth_client, 'fuel', 'edit', logs).get_data(as_text=True)
        assert 'Keep as is (Petrol/Gasoline)' in body and 'Petrol/Gasoline · 2' not in body
        # A typed name keeps its chip even when every record agrees.
        assert 'Padma · 2' in body

    def test_mixed_values_keep_their_chips(self, auth_client, test_user, sample_vehicle):
        logs = [_log(sample_vehicle, test_user, is_full_tank=full) for full in (True, False)]
        body = self._post(auth_client, 'fuel', 'edit', logs).get_data(as_text=True)
        assert 'Yes · 1' in body and 'No · 1' in body
