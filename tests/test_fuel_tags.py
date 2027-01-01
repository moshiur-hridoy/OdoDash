"""Tags on fuel logs: what a fill-up was for (vacation, business, ...) (#88)."""
import importlib.util
import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import g

from app import db
from app.models import FuelLog, Tag, User, Vehicle, fuel_log_tags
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
