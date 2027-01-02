"""Tags on fuel logs: what a fill-up was for (vacation, business, ...) (#88)."""
import csv
import importlib.util
import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import g

from app import db
from app.models import FuelLog, Tag, User, Vehicle, fuel_log_tags
from app.routes.fuel import UNTAGGED
from app.services import tags as tag_service
from app.services.backup_export import build_full_backup
from app.services.tags import (
    MAX_TAGS_PER_RECORD, TagError, fuel_tag_names, parse_tag_names, tags_for,
)
from tests.test_backup_restore import (
    backup_json_bytes, make_backup_data, make_full_backup_zip, restore, upload,
)


def _form(vehicle, **fields):
    data = {'vehicle_id': str(vehicle.id), 'date': '2024-03-01', 'odometer': '15000',
            'volume': '40', 'price_per_unit': '1.50', 'is_full_tank': 'on'}
    data.update(fields)
    return data


def _log(vehicle, user, tags=(), **fields):
    fields.setdefault('date', date(2024, 3, 1))
    fields.setdefault('odometer', 10000.0)
    fields.setdefault('volume', 30.0)
    fields.setdefault('total_cost', 45.0)
    log = FuelLog(vehicle_id=vehicle.id, user_id=user.id, **fields)
    log.tags = tags_for(list(tags))
    db.session.add(log)
    db.session.commit()
    return log


def _tags_of(log_id):
    db.session.expire_all()
    return db.session.get(FuelLog, log_id).tag_names


def _other_user(role=None, username='other'):
    user = User(username=username, email=f'{username}@example.com')
    if role:
        user.role = role
    user.set_password('OtherPass123!')
    db.session.add(user)
    db.session.commit()
    return user


def _vehicle_of(user, name='Other Car'):
    vehicle = Vehicle(owner_id=user.id, name=name, vehicle_type='car', fuel_type='petrol')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _login(app, user):
    g.pop('_login_user', None)  # the test's app context outlives each request
    client = app.test_client()
    client.post('/auth/login', data={'username': user.username, 'password': 'OtherPass123!'})
    return client


class TestParseTagNames:
    def test_splits_trims_and_drops_blanks(self):
        assert parse_tag_names(' Vacation ,, business  trip ,') == ['Vacation', 'business trip']

    def test_same_name_in_another_case_counts_once_keeping_the_first(self):
        assert parse_tag_names('Vacation, vacation, Été, ÉTÉ') == ['Vacation', 'Été']

    def test_none_is_no_tags(self):
        assert parse_tag_names(None) == []

    def test_refuses_a_long_name(self):
        with pytest.raises(TagError):
            parse_tag_names('x' * (Tag.MAX_NAME_LENGTH + 1))

    def test_refuses_too_many(self):
        with pytest.raises(TagError):
            parse_tag_names(','.join(f't{i}' for i in range(MAX_TAGS_PER_RECORD + 1)))

    def test_lenient_cuts_down_instead(self):
        names = parse_tag_names(['x' * 80, 3, *[f't{i}' for i in range(30)]], strict=False)
        assert names[0] == 'x' * Tag.MAX_NAME_LENGTH
        assert len(names) == MAX_TAGS_PER_RECORD

    def test_a_comma_inside_a_listed_name_would_split_on_the_form(self):
        assert parse_tag_names(['Paris, France'], strict=False) == ['Paris France']


class TestTagsFor:
    @pytest.mark.parametrize('first, again', [
        ('Vacation', 'vacation'), ('Été', 'été'), ('Été', 'Été'), ('Отпуск', 'отпуск')])
    def test_reuses_an_existing_tag_ignoring_case(self, app, first, again):
        tag = tags_for([first])[0]
        db.session.commit()
        assert tags_for([again]) == [tag]
        assert [t.name for t in Tag.query] == [first]

    def test_two_people_adding_one_name_at_once_share_it(self, app, monkeypatch):
        """The name turns up between looking for it and adding it."""
        look_up, calls = tag_service._tags_by_key, []

        def raced(keys):
            if not calls:
                calls.append(1)
                db.session.add(Tag(name='VACATION', name_key='vacation'))
                db.session.flush()
                return {}
            return look_up(keys)

        monkeypatch.setattr(tag_service, '_tags_by_key', raced)
        assert [t.name for t in tags_for(['Vacation'])] == ['VACATION']
        assert Tag.query.count() == 1

    def test_new_names_are_added_in_a_fixed_order(self, app):
        """Otherwise two saves of "b, a" and "a, b" can deadlock on PostgreSQL."""
        assert [t.name for t in tags_for(['b', 'C', 'a'])] == ['b', 'C', 'a']
        assert [t.name for t in Tag.query.order_by(Tag.id)] == ['a', 'b', 'C']


class TestFuelForm:
    def test_new_log_saves_its_tags(self, auth_client, sample_vehicle):
        resp = auth_client.post('/fuel/new', data=_form(sample_vehicle, tags='Vacation, Business'))
        assert resp.status_code == 302
        assert FuelLog.query.one().tag_names == ['Business', 'Vacation']

    def test_new_log_without_tags_has_none(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(sample_vehicle))
        assert FuelLog.query.one().tags == []

    def test_edit_replaces_tags(self, auth_client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation', 'Business'])
        auth_client.post(f'/fuel/{log.id}/edit', data=_form(sample_vehicle, tags='Personal'))
        assert _tags_of(log.id) == ['Personal']

    def test_edit_can_clear_tags(self, auth_client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        auth_client.post(f'/fuel/{log.id}/edit', data=_form(sample_vehicle, tags=''))
        assert _tags_of(log.id) == []

    def test_edit_without_the_field_keeps_tags(self, auth_client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        auth_client.post(f'/fuel/{log.id}/edit', data=_form(sample_vehicle, notes='x'))
        assert _tags_of(log.id) == ['Vacation']
        assert db.session.get(FuelLog, log.id).notes == 'x'

    @pytest.mark.parametrize('editing', [False, True])
    def test_long_tag_is_refused_with_the_form_kept(
            self, auth_client, test_user, sample_vehicle, editing):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        url = f'/fuel/{log.id}/edit' if editing else '/fuel/new'
        resp = auth_client.post(url, data=_form(
            sample_vehicle, tags='x' * (Tag.MAX_NAME_LENGTH + 1), station='Shell'))
        assert resp.status_code == 422
        page = resp.data.decode()
        assert 'id="tags-error"' in page and 'value="Shell"' in page
        assert FuelLog.query.count() == 1
        assert _tags_of(log.id) == ['Vacation']

    @pytest.mark.parametrize('sent, shown', [({}, 'Vacation'), ({'tags': ''}, ''), ({'tags': 'New'}, 'New')])
    def test_refused_edit_shows_the_tags_sent_or_else_the_saved_ones(
            self, auth_client, test_user, sample_vehicle, sent, shown):
        log = _log(sample_vehicle, test_user, ['Vacation'])
        resp = auth_client.post(f'/fuel/{log.id}/edit',
                                data=_form(sample_vehicle, odometer='-5', **sent))
        assert resp.status_code == 422
        box = re.search(r'<input type="text" name="tags"[^>]*?value="([^"]*)"', resp.get_data(as_text=True))
        assert box.group(1) == shown
        assert _tags_of(log.id) == ['Vacation']

    def test_edit_form_shows_tags_and_suggestions(self, auth_client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        _log(sample_vehicle, test_user, tags=['Business'], odometer=10500.0)
        page = auth_client.get(f'/fuel/{log.id}/edit').data.decode()
        assert 'name="tags"' in page and 'value="Vacation"' in page
        assert 'data-tag="Business"' in page

    def test_list_shows_tags_as_badges(self, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, tags=['Vacation', '<b>x</b>'])
        page = auth_client.get('/fuel/').data.decode()
        assert 'ds-badge--accent">Vacation<' in page
        assert '<b>x</b>' not in page

    def test_deleting_logs_or_the_vehicle_removes_the_links(
            self, auth_client, test_user, sample_vehicle):
        """SQLite hands a deleted log's id out again; its tags must not come with it."""
        first = _log(sample_vehicle, test_user, tags=['Vacation'])
        _log(sample_vehicle, test_user, tags=['Vacation'], odometer=10500.0)
        auth_client.post(f'/fuel/{first.id}/delete')
        assert db.session.query(fuel_log_tags).count() == 1
        auth_client.post(f'/vehicles/{sample_vehicle.id}/delete')
        assert db.session.query(fuel_log_tags).count() == 0


class TestSharedVehicles:
    def test_everyone_sees_and_an_editor_changes_the_same_tags(
            self, app, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        other = _other_user()
        sample_vehicle.shared_users.append(other)
        db.session.commit()
        client = _login(app, other)

        assert 'ds-badge--accent">Vacation<' in client.get('/fuel/').data.decode()
        client.post(f'/fuel/{log.id}/edit', data=_form(sample_vehicle, tags='vacation, Yosemite'))
        assert _tags_of(log.id) == ['Vacation', 'Yosemite']
        assert Tag.query.count() == 2

    def test_a_viewer_sees_tags_but_cannot_change_them(self, app, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, tags=['Vacation'])
        viewer = _other_user(role='viewer')
        sample_vehicle.shared_users.append(viewer)
        db.session.commit()
        client = _login(app, viewer)

        assert 'ds-badge--accent">Vacation<' in client.get('/fuel/').data.decode()
        client.post(f'/fuel/{log.id}/edit', data=_form(sample_vehicle, tags='Mine'))
        assert _tags_of(log.id) == ['Vacation']

    def test_suggestions_come_only_from_vehicles_the_user_can_see(
            self, app, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, tags=['Vacation'])
        other = _other_user()
        private = _vehicle_of(other)
        _log(private, other, tags=['Secret Clinic'])

        page = auth_client.get('/fuel/new').data.decode()
        assert 'data-tag="Vacation"' in page and 'Secret Clinic' not in page

        # Also when the form comes back with an error.
        page = auth_client.post('/fuel/new', data=_form(sample_vehicle, tags='x' * 60)).data.decode()
        assert 'data-tag="Vacation"' in page and 'Secret Clinic' not in page

        private.shared_users.append(test_user)
        db.session.commit()
        assert 'data-tag="Secret Clinic"' in auth_client.get('/fuel/new').data.decode()

    def test_no_vehicles_means_no_suggestions(self, app, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, tags=['Vacation'])
        assert fuel_tag_names([]) == []

    def test_deleting_an_account_leaves_the_tags_it_added(
            self, app, admin_client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user)
        other = _other_user()
        other_id = other.id
        sample_vehicle.shared_users.append(other)
        db.session.commit()
        _login(app, other).post(
            f'/fuel/{log.id}/edit', data=_form(sample_vehicle, tags='Yosemite'))
        assert _tags_of(log.id) == ['Yosemite']

        g.pop('_login_user', None)
        admin_client.post(f'/auth/users/{other_id}/delete')
        db.session.expire_all()
        assert db.session.get(User, other_id) is None
        assert _tags_of(log.id) == ['Yosemite']


class TestBackup:
    def test_tags_survive_a_full_backup_and_restore(
            self, app, auth_client, test_user, sample_vehicle, tmp_path):
        _log(sample_vehicle, test_user, tags=['Vacation', 'Été'])
        _log(sample_vehicle, test_user, odometer=10500.0, date=date(2024, 4, 1))
        out = io.BytesIO()
        build_full_backup(test_user, str(tmp_path), out)
        with zipfile.ZipFile(io.BytesIO(out.getvalue())) as archive:
            name = next(n for n in archive.namelist() if n.endswith('.json'))
            logs = json.loads(archive.read(name))['vehicles'][0]['fuel_logs']
        assert sorted(log['tags'] for log in logs) == [[], ['Vacation', 'Été']]

        # Onto an instance that has none of it.
        db.session.delete(sample_vehicle)
        db.session.flush()
        Tag.query.delete()
        db.session.commit()
        restore(auth_client, out.getvalue(), 'may_full_backup.zip')
        restored = FuelLog.query.order_by(FuelLog.date).all()
        assert [log.tag_names for log in restored] == [['Vacation', 'Été'], []]

    def test_restore_cuts_bad_tags_down_and_takes_an_older_backup(self, auth_client):
        data = make_backup_data()
        data['vehicles'][0]['fuel_logs'][0]['tags'] = ['Vacation', 'x' * 80, 7]
        restore(auth_client, make_full_backup_zip(data), 'may_full_backup.zip')
        logs = FuelLog.query.order_by(FuelLog.date).all()
        assert logs[0].tag_names == ['Vacation', 'x' * Tag.MAX_NAME_LENGTH]
        assert logs[1].tags == []  # no "tags" at all: made before they existed

    def test_preview_saves_no_tags(self, auth_client):
        data = make_backup_data()
        data['vehicles'][0]['fuel_logs'][0]['tags'] = ['Vacation']
        upload(auth_client, backup_json_bytes(data))
        db.session.rollback()
        assert Tag.query.count() == 0


def test_migration_matches_the_models_and_can_be_repeated(monkeypatch):
    path = (Path(__file__).resolve().parents[1]
            / 'migrations/versions/a7b8c9d0e1f4_add_tags_and_fuel_log_tags.py')
    spec = importlib.util.spec_from_file_location('tags_migration', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE fuel_logs (id INTEGER PRIMARY KEY)'))
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()  # db.create_all() may have made the tables first.
        inspector = sa.inspect(connection)
        for table in (Tag.__table__, fuel_log_tags):
            assert ({c['name'] for c in inspector.get_columns(table.name)}
                    == {c.name for c in table.columns})
            assert ({(i['name'], bool(i['unique'])) for i in inspector.get_indexes(table.name)}
                    == {(i.name, bool(i.unique)) for i in table.indexes})
        migration.downgrade()
        assert sa.inspect(connection).get_table_names() == ['fuel_logs']


def _rows(client, query):
    """The list below the filters, whose menus name every station and tag."""
    page = client.get(f'/fuel/?{query}').data.decode()
    return page.split('id="filter-tag"', 1)[1].split('</form>', 1)[1]


class TestFilter:
    @pytest.fixture
    def logs(self, test_user, sample_vehicle):
        return (_log(sample_vehicle, test_user, tags=['Été', 'Work'], station='Beach Fuel', total_cost=10.0),
                _log(sample_vehicle, test_user, tags=['Work'], station='Office Fuel', total_cost=20.0,
                     odometer=10500.0),
                _log(sample_vehicle, test_user, station='Plain Fuel', total_cost=40.0, odometer=11000.0,
                     date=date(2023, 3, 1)))

    @pytest.mark.parametrize('query, shown, total', [
        ('tag=Work', {'Beach Fuel', 'Office Fuel'}, '30.00'),
        ('tag=%20work', {'Beach Fuel', 'Office Fuel'}, '30.00'),
        ('tag=ÉTÉ', {'Beach Fuel'}, '10.00'),
        (f'tag={UNTAGGED}', {'Plain Fuel'}, '40.00'),
        ('tag=Work&station=Office+Fuel', {'Office Fuel'}, '20.00'),
        ('tag=Work&year=2023', set(), None),
        ('tag=Unknown', set(), None),
    ])
    def test_rows_and_total(self, auth_client, logs, query, shown, total):
        rows = _rows(auth_client, query)
        assert {name for name in ('Beach Fuel', 'Office Fuel', 'Plain Fuel') if name in rows} == shown
        if total:
            assert f'<dd>{total}<span>' in rows

    @pytest.mark.parametrize('query, picked', [
        ('tag=work', 'Work'), (f'tag={UNTAGGED}', UNTAGGED), ('tag=Unknown', 'Unknown'), ('', None)])
    def test_the_menu_shows_what_is_filtered(self, auth_client, logs, query, picked):
        menu = auth_client.get(f'/fuel/?{query}').data.decode().split('id="filter-tag"')[1].split('</select>')[0]
        chosen = [part.split('"')[0] for part in menu.split('value="')[1:] if ' selected>' in part.split('</option>')[0]]
        assert chosen == ([picked] if picked else [])

    @pytest.mark.parametrize('name', ['__untagged__', UNTAGGED, 'No tags'])
    def test_a_tag_by_any_name_is_apart_from_no_tags(self, auth_client, logs, sample_vehicle, name):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, odometer='12000', station='Odd Fuel', tags=name))
        saved = FuelLog.query.filter_by(station='Odd Fuel').one().tag_names
        assert saved and UNTAGGED not in saved
        odd = [_rows(auth_client, urlencode({'tag': tag})) for tag in saved]
        assert all('Odd Fuel' in rows and 'Plain Fuel' not in rows for rows in odd)
        untagged = _rows(auth_client, urlencode({'tag': UNTAGGED}))
        assert 'Plain Fuel' in untagged and 'Odd Fuel' not in untagged

    def test_no_menu_without_tags(self, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user)
        assert 'id="filter-tag"' not in auth_client.get('/fuel/').data.decode()

    def test_other_peoples_tags_are_neither_listed_nor_found(self, auth_client, logs):
        other = _other_user()
        _log(_vehicle_of(other), other, tags=['Secret Clinic', 'Work'], station='Hidden Fuel')
        assert 'Secret Clinic' not in auth_client.get('/fuel/').data.decode()
        assert 'Hidden Fuel' not in _rows(auth_client, 'tag=Work')

    def test_the_filter_follows_the_pager_and_the_bulk_form(self, auth_client, logs, monkeypatch):
        monkeypatch.setattr('app.routes.fuel.FUEL_LOGS_PER_PAGE', 1)
        page = auth_client.get('/fuel/?tag=Work').data.decode()
        assert 'page=2&amp;tag=Work' in page or 'tag=Work&amp;page=2' in page
        assert '<input type="hidden" name="tag" value="Work">' in page


class TestBulkTags:
    def _apply(self, client, logs, **data):
        data.setdefault('ids', ','.join(str(log.id) for log in logs))
        return client.post('/fuel/bulk/apply', data={'action': 'edit', **data})

    def test_add_keeps_other_tags(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Business'])
        b = _log(sample_vehicle, test_user, odometer=10500.0)
        assert self._apply(auth_client, [a, b], add_tag='Vacation, Yosemite').status_code == 302
        assert _tags_of(a.id) == ['Business', 'Vacation', 'Yosemite']
        assert _tags_of(b.id) == ['Vacation', 'Yosemite']

    def test_remove_leaves_the_rest(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Business', 'Vacation'])
        self._apply(auth_client, [a], remove_tag='Vacation')
        assert _tags_of(a.id) == ['Business']

    def test_swap_one_tag_for_another(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        self._apply(auth_client, [a], add_tag='Holiday', remove_tag='Vacation')
        assert _tags_of(a.id) == ['Holiday']

    def test_counts_only_logs_that_changed(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        b = _log(sample_vehicle, test_user, odometer=10500.0)
        self._apply(auth_client, [a, b], add_tag='vacation')
        assert 'Fuel logs updated: 1' in auth_client.get('/fuel/').data.decode()

    def test_all_matching_respects_the_tag_filter(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        b = _log(sample_vehicle, test_user, odometer=10500.0)
        self._apply(auth_client, [], all_matching='1', tag=UNTAGGED, add_tag='Personal')
        assert (_tags_of(a.id), _tags_of(b.id)) == (['Vacation'], ['Personal'])

    @pytest.mark.parametrize('data', [{'add_tag': 'Work'}, {'remove_tag': 'Vacation'}])
    def test_the_result_is_not_hidden_by_the_tag_filter(
            self, auth_client, test_user, sample_vehicle, data):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        resp = self._apply(auth_client, [a], next='/fuel/?tag=Vacation&year=2024', **data)
        assert resp.headers['Location'].endswith('/fuel/?year=2024')

    @pytest.mark.parametrize('typed', ['x' * (Tag.MAX_NAME_LENGTH + 1), 'one more'])
    def test_what_does_not_fit_is_refused_and_changes_nothing(
            self, auth_client, test_user, sample_vehicle, typed):
        full = [f't{i:02}' for i in range(MAX_TAGS_PER_RECORD)]
        a = _log(sample_vehicle, test_user, odometer=10500.0)
        b = _log(sample_vehicle, test_user, tags=full)
        resp = self._apply(auth_client, [a, b], add_tag=typed, station='Shell')
        assert resp.status_code == 422
        assert 'role="alert"' in resp.data.decode()
        assert _tags_of(a.id) == [] and _tags_of(b.id) == full
        assert db.session.get(FuelLog, a.id).station is None
        assert Tag.query.count() == MAX_TAGS_PER_RECORD

    def test_blank_tag_is_not_a_change(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        assert self._apply(auth_client, [a], add_tag=' , ').status_code == 422
        assert _tags_of(a.id) == ['Vacation']

    def test_setting_only_a_no_is_still_a_change(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, is_full_tank=True)
        assert self._apply(auth_client, [a], is_full_tank='no').status_code == 302
        db.session.expire_all()
        assert db.session.get(FuelLog, a.id).is_full_tank is False

    def test_review_offers_known_tags(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user, tags=['Vacation'])
        _log(sample_vehicle, test_user, tags=['Work'], odometer=10500.0)
        other = _other_user()
        _log(_vehicle_of(other), other, tags=['Secret Clinic'])
        page = auth_client.post('/fuel/bulk', data={'action': 'edit', 'ids': str(a.id)}).data.decode()
        assert '<option value="Work">' in page.split('id="bulk-add_tag-list"')[1].split('</datalist>')[0]
        remove = page.split('id="bulk-remove_tag"')[1].split('</select>')[0]
        assert 'Vacation' in remove and 'Work' not in remove
        assert 'Secret Clinic' not in page

    def test_the_box_never_cuts_a_list_of_tags_short(self, auth_client, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user)
        page = auth_client.post('/fuel/bulk', data={'action': 'edit', 'ids': str(a.id)}).data.decode()

        def box(name):
            return re.search(rf'<input[^>]* id="bulk-{name}"[^>]*>', page).group()

        # The server refuses a list that is too long; the browser would drop its end.
        assert 'maxlength' not in box('add_tag')
        assert 'maxlength="100"' in box('station')
        longest = [f'{i:02}'.ljust(Tag.MAX_NAME_LENGTH, 'x') for i in range(MAX_TAGS_PER_RECORD)]
        self._apply(auth_client, [a], add_tag=', '.join(longest))
        assert _tags_of(a.id) == longest

    def test_a_viewer_cannot_tag_in_bulk(self, app, test_user, sample_vehicle):
        a = _log(sample_vehicle, test_user)
        viewer = _other_user(role='viewer')
        sample_vehicle.shared_users.append(viewer)
        db.session.commit()
        self._apply(_login(app, viewer), [a], add_tag='Mine')
        assert _tags_of(a.id) == []


def _headers(user):
    key = user.generate_api_key()
    db.session.commit()
    return {'X-API-Key': key}


class TestApi:
    def test_create_with_tags(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', headers=api_headers, json={
            'date': '2024-03-01', 'odometer': 15000, 'tags': ['Vacation', ' business ', 'VACATION']})
        assert resp.status_code == 201
        assert resp.get_json()['tags'] == ['business', 'Vacation']
        assert _tags_of(resp.get_json()['id']) == ['business', 'Vacation']

    @pytest.mark.parametrize('body', [{}, {'tags': None}, {'tags': []}])
    def test_create_without_tags(self, client, api_headers, sample_vehicle, body):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', headers=api_headers,
                           json={'date': '2024-03-01', 'odometer': 15000, **body})
        assert resp.status_code == 201
        assert resp.get_json()['tags'] == []

    @pytest.mark.parametrize('body, expected', [
        ({'notes': 'x'}, ['Vacation']),
        ({'tags': ['Business']}, ['Business']),
        ({'tags': []}, []),
        ({'tags': None}, []),
    ])
    def test_update_replaces_tags_only_when_sent(
            self, client, api_headers, test_user, sample_vehicle, body, expected):
        log = _log(sample_vehicle, test_user, ['Vacation'])
        resp = client.patch(f'/api/v1/fuel/{log.id}', headers=api_headers, json=body)
        assert resp.status_code == 200
        assert resp.get_json()['tags'] == expected
        assert _tags_of(log.id) == expected

    @pytest.mark.parametrize('tags', [
        'Vacation', {'name': 'Vacation'}, 5, False, ['ok', 5], ['ok', None], ['x' * 51],
        [f'tag {n}' for n in range(MAX_TAGS_PER_RECORD + 1)],
    ])
    def test_bad_tags_are_refused_and_change_nothing(
            self, client, api_headers, test_user, sample_vehicle, tags):
        log = _log(sample_vehicle, test_user, ['Vacation'], notes='before')
        update = client.patch(f'/api/v1/fuel/{log.id}', headers=api_headers,
                              json={'notes': 'after', 'tags': tags})
        create = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', headers=api_headers,
                             json={'date': '2024-03-02', 'odometer': 15000, 'tags': tags})
        for resp in (update, create):
            assert resp.status_code == 400
            assert resp.get_json()['code'] == 'validation_error'
        assert _tags_of(log.id) == ['Vacation']
        assert db.session.get(FuelLog, log.id).notes == 'before'
        assert FuelLog.query.count() == 1
        assert Tag.query.count() == 1

    def test_list_and_get_include_tags(self, client, api_headers, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, ['Vacation'])
        listed = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', headers=api_headers)
        assert listed.get_json()['fuel_logs'][0]['tags'] == ['Vacation']
        assert client.get(f'/api/v1/fuel/{log.id}', headers=api_headers).get_json()['tags'] == ['Vacation']

    def test_a_shared_vehicle_has_the_same_tags_for_everyone(self, client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, ['Vacation'])
        other = _other_user()
        sample_vehicle.shared_users.append(other)
        db.session.commit()
        headers = _headers(other)
        assert client.get(f'/api/v1/fuel/{log.id}', headers=headers).get_json()['tags'] == ['Vacation']
        client.patch(f'/api/v1/fuel/{log.id}', headers=headers, json={'tags': ['Business']})
        assert _tags_of(log.id) == ['Business']

    def test_a_viewer_cannot_change_tags(self, client, test_user, sample_vehicle):
        log = _log(sample_vehicle, test_user, ['Vacation'])
        viewer = _other_user(role='viewer')
        sample_vehicle.shared_users.append(viewer)
        db.session.commit()
        resp = client.patch(f'/api/v1/fuel/{log.id}', headers=_headers(viewer), json={'tags': []})
        assert resp.status_code == 403
        assert _tags_of(log.id) == ['Vacation']


class TestExports:
    def test_csv_has_a_tags_column_at_the_end(self, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, ['Vacation', 'Business'])
        _log(sample_vehicle, test_user, date=date(2024, 2, 1))
        resp = auth_client.get('/api/export/csv')
        with zipfile.ZipFile(io.BytesIO(resp.data)) as archive:
            reader = csv.DictReader(io.StringIO(archive.read('fuel_logs.csv').decode()))
            assert [row['tags'] for row in reader] == ['Business, Vacation', '']
        assert reader.fieldnames[-1] == 'tags'

    @pytest.mark.parametrize('tag', ['=1+1', '+1', '-1', '@SUM(A1)'])
    def test_csv_keeps_a_tag_from_running_as_a_formula(self, auth_client, test_user, sample_vehicle, tag):
        log = _log(sample_vehicle, test_user, [tag])
        resp = auth_client.get('/api/export/csv')
        with zipfile.ZipFile(io.BytesIO(resp.data)) as archive:
            row = next(csv.DictReader(io.StringIO(archive.read('fuel_logs.csv').decode())))
        assert row['tags'] == "'" + tag
        assert _tags_of(log.id) == [tag]
        data = json.loads(auth_client.get('/api/export/json').data)
        assert data['vehicles'][0]['fuel_logs'][0]['tags'] == [tag]

    def test_json_lists_tags(self, auth_client, test_user, sample_vehicle):
        _log(sample_vehicle, test_user, ['Vacation', 'Business'])
        data = json.loads(auth_client.get('/api/export/json').data)
        assert data['vehicles'][0]['fuel_logs'][0]['tags'] == ['Business', 'Vacation']
