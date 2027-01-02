import json
import re
import pytest
from datetime import date
from app import db
from app.models import Vehicle, Expense


class TestVehicleIndex:
    def test_list_requires_auth(self, client):
        resp = client.get('/vehicles/', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_list_returns_200(self, auth_client):
        resp = auth_client.get('/vehicles/')
        assert resp.status_code == 200

    def test_list_shows_vehicles(self, auth_client, sample_vehicle):
        resp = auth_client.get('/vehicles/')
        assert b'Test Car' in resp.data


class TestVehicleNew:
    def test_get_new_form_requires_auth(self, client):
        resp = client.get('/vehicles/new', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_get_new_form_returns_200(self, auth_client):
        resp = auth_client.get('/vehicles/new')
        assert resp.status_code == 200

    def test_create_vehicle(self, auth_client, test_user):
        resp = auth_client.post('/vehicles/new', data={
            'name': 'My New Car',
            'vehicle_type': 'car',
            'make': 'Honda',
            'model': 'Civic',
            'year': '2022',
            'fuel_type': 'petrol',
            'tracking_unit': 'mileage',
        }, follow_redirects=True)
        assert resp.status_code == 200
        vehicle = Vehicle.query.filter_by(name='My New Car').first()
        assert vehicle is not None
        assert vehicle.make == 'Honda'
        assert vehicle.owner_id == test_user.id


class TestVehicleView:
    def test_view_requires_auth(self, client, sample_vehicle):
        resp = client.get(f'/vehicles/{sample_vehicle.id}', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_view_returns_200(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert b'Test Car' in resp.data

    def test_view_404_for_nonexistent(self, auth_client):
        resp = auth_client.get('/vehicles/99999')
        assert resp.status_code == 404


class TestVehicleExpenseChart:
    """Per-vehicle expense breakdown chart (#287)."""

    def _add_expense(self, vehicle, user, category, cost):
        expense = Expense(
            vehicle_id=vehicle.id,
            user_id=user.id,
            date=date(2024, 3, 1),
            category=category,
            description=f'{category} spend',
            cost=cost,
        )
        db.session.add(expense)
        db.session.commit()
        return expense

    def _chart_data(self, body):
        """The category totals handed to the chart, as rendered into the page."""
        match = re.search(r'const categoryData = (\{.*?\});', body, re.DOTALL)
        assert match, 'chart data not found in page'
        return json.loads(match.group(1))

    def test_chart_shows_categories(self, auth_client, sample_vehicle, test_user):
        self._add_expense(sample_vehicle, test_user, 'maintenance', 100.0)
        self._add_expense(sample_vehicle, test_user, 'insurance', 250.5)
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        body = resp.data.decode()
        assert 'canvas id="expensesChart"' in body
        assert self._chart_data(body) == {'Maintenance': 100.0, 'Insurance': 250.5}

    def test_chart_excludes_other_vehicles(self, auth_client, sample_vehicle, test_user):
        self._add_expense(sample_vehicle, test_user, 'maintenance', 100.0)
        other = Vehicle(
            owner_id=test_user.id,
            name='Other Car',
            vehicle_type='car',
            fuel_type='petrol',
        )
        db.session.add(other)
        db.session.commit()
        self._add_expense(other, test_user, 'insurance', 250.5)

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert self._chart_data(resp.data.decode()) == {'Maintenance': 100.0}

    def test_no_chart_without_expenses(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert b'canvas id="expensesChart"' not in resp.data


class TestVehicleEdit:
    def test_edit_requires_auth(self, client, sample_vehicle):
        resp = client.get(f'/vehicles/{sample_vehicle.id}/edit', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_get_edit_form_returns_200(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit')
        assert resp.status_code == 200

    def test_edit_form_renders_null_fields_blank(self, auth_client, sample_vehicle):
        # Nullable numeric fields (tank capacity etc.) must render as empty
        # strings, not the literal text "None", which blocks validation on
        # save (#241).
        sample_vehicle.tank_capacity = None
        db.session.commit()
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit')
        assert resp.status_code == 200
        assert b'value="None"' not in resp.data

    def test_edit_vehicle(self, auth_client, sample_vehicle):
        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': 'Updated Car',
            'vehicle_type': 'car',
            'make': 'Toyota',
            'model': 'Camry',
            'year': '2024',
            'fuel_type': 'petrol',
            'tracking_unit': 'mileage',
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.name == 'Updated Car'
        assert sample_vehicle.model == 'Camry'


class TestVehicleDelete:
    def test_delete_requires_auth(self, client, sample_vehicle):
        resp = client.post(f'/vehicles/{sample_vehicle.id}/delete', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_delete_vehicle(self, auth_client, sample_vehicle):
        vehicle_id = sample_vehicle.id
        resp = auth_client.post(f'/vehicles/{vehicle_id}/delete', follow_redirects=True)
        assert resp.status_code == 200
        assert db.session.get(Vehicle, vehicle_id) is None


class TestVehicleArchive:
    def test_archive_vehicle(self, auth_client, sample_vehicle):
        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/archive', follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.is_active is False

    def test_unarchive_vehicle(self, auth_client, sample_vehicle):
        sample_vehicle.is_active = False
        db.session.commit()

        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/unarchive', follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.is_active is True

    def test_archived_vehicles_shown_with_param(self, auth_client, sample_vehicle):
        sample_vehicle.is_active = False
        db.session.commit()

        resp = auth_client.get('/vehicles/?archived=true')
        assert resp.status_code == 200
        assert b'Test Car' in resp.data


class TestVehicleSharing:
    def test_is_shared_defaults_false(self, sample_vehicle):
        assert sample_vehicle.is_shared is False

    def test_shared_vehicle_visible_to_other_user(self, app, test_user, sample_vehicle):
        from app.models import User
        other = User(username='other_user', email='other@example.com')
        other.set_password('OtherPass123!')
        db.session.add(other)
        db.session.commit()

        # Not shared yet — other user should not see it
        assert sample_vehicle not in other.get_all_vehicles()

        # Mark as shared
        sample_vehicle.is_shared = True
        db.session.commit()

        assert sample_vehicle in other.get_all_vehicles()

    def test_edit_vehicle_sets_is_shared(self, auth_client, sample_vehicle):
        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': sample_vehicle.vehicle_type,
            'fuel_type': sample_vehicle.fuel_type,
            'tracking_unit': 'mileage',
            'is_active': 'on',
            'is_shared': 'on',
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.is_shared is True

    def test_edit_vehicle_clears_is_shared(self, auth_client, sample_vehicle):
        sample_vehicle.is_shared = True
        db.session.commit()

        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': sample_vehicle.vehicle_type,
            'fuel_type': sample_vehicle.fuel_type,
            'tracking_unit': 'mileage',
            'is_active': 'on',
            # is_shared omitted → checkbox unchecked
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.is_shared is False

    def test_shared_badge_shown_in_vehicle_list(self, auth_client, sample_vehicle):
        sample_vehicle.is_shared = True
        db.session.commit()
        resp = auth_client.get('/vehicles/')
        assert resp.status_code == 200
        assert b'Shared' in resp.data


class TestVehicleViewMaintenancePanel:
    def test_view_shows_maintenance_panel(self, auth_client, app, test_user, sample_vehicle):
        from app.models import MaintenanceSchedule
        from datetime import date, timedelta
        schedule = MaintenanceSchedule(
            vehicle_id=sample_vehicle.id,
            user_id=test_user.id,
            name='Oil Change',
            maintenance_type='oil_change',
            next_due_date=date.today() + timedelta(days=15),
            is_active=True,
        )
        db.session.add(schedule)
        db.session.commit()
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert b'Upcoming Maintenance' in resp.data
        assert b'Oil Change' in resp.data

    def test_view_hides_maintenance_panel_when_empty(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert b'Upcoming Maintenance' not in resp.data


class TestVehicleReportReceipts:
    """#219 — receipt images attached to the vehicle PDF report."""

    @staticmethod
    def _attach(tmp_path, record, name, contents=b'fake-image-bytes', write=True):
        from app.models import Attachment
        stored = f'stored_{name}'
        if write:
            (tmp_path / stored).write_bytes(contents)
        attachment = Attachment(
            filename=stored,
            original_filename=name,
            file_type=name.rsplit('.', 1)[1].lower(),
            expense_id=record.id if record.__tablename__ == 'expenses' else None,
            fuel_log_id=record.id if record.__tablename__ == 'fuel_logs' else None,
        )
        db.session.add(attachment)
        db.session.commit()
        return attachment

    def test_images_are_inlined_as_data_uris(self, app, tmp_path, sample_expense):
        from app.routes.vehicles import collect_receipts
        self._attach(tmp_path, sample_expense, 'receipt.png')

        receipts, omitted = collect_receipts([], [sample_expense], str(tmp_path))

        assert omitted == []
        assert len(receipts) == 1
        assert receipts[0]['data_uri'].startswith('data:image/png;base64,')
        assert receipts[0]['title'] == 'Oil change'
        assert receipts[0]['cost'] == 75.0

    def test_jpg_uses_jpeg_mime_type(self, app, tmp_path, sample_expense):
        from app.routes.vehicles import collect_receipts
        self._attach(tmp_path, sample_expense, 'receipt.jpg')

        receipts, _omitted = collect_receipts([], [sample_expense], str(tmp_path))

        assert receipts[0]['data_uri'].startswith('data:image/jpeg;base64,')

    def test_fuel_log_receipts_included(self, app, tmp_path, sample_fuel_log):
        from app.routes.vehicles import collect_receipts
        self._attach(tmp_path, sample_fuel_log, 'fillup.webp')

        receipts, _omitted = collect_receipts([sample_fuel_log], [], str(tmp_path))

        assert len(receipts) == 1
        assert receipts[0]['cost'] == 60.0

    def test_pdf_attachment_is_listed_not_embedded(self, app, tmp_path, sample_expense):
        from app.routes.vehicles import collect_receipts
        self._attach(tmp_path, sample_expense, 'receipt.pdf')

        receipts, omitted = collect_receipts([], [sample_expense], str(tmp_path))

        assert receipts == []
        assert len(omitted) == 1
        assert omitted[0]['filename'] == 'receipt.pdf'
        assert 'data_uri' not in omitted[0]

    def test_missing_file_is_listed_not_fatal(self, app, tmp_path, sample_expense):
        from app.routes.vehicles import collect_receipts
        self._attach(tmp_path, sample_expense, 'gone.png', write=False)

        receipts, omitted = collect_receipts([], [sample_expense], str(tmp_path))

        assert receipts == []
        assert len(omitted) == 1

    def test_oversized_receipts_are_skipped(self, app, tmp_path, monkeypatch, sample_expense):
        from app.routes import vehicles as vehicles_routes
        self._attach(tmp_path, sample_expense, 'big.png', contents=b'x' * 64)
        monkeypatch.setattr(vehicles_routes, 'MAX_RECEIPT_BYTES', 8)

        receipts, omitted = vehicles_routes.collect_receipts(
            [], [sample_expense], str(tmp_path))

        assert receipts == []
        assert len(omitted) == 1

    def test_receipts_sorted_newest_first(self, app, tmp_path, test_user, sample_vehicle):
        from datetime import date
        from app.models import Expense
        from app.routes.vehicles import collect_receipts

        older = Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                        date=date(2024, 1, 1), category='repairs',
                        description='Older', cost=10.0)
        newer = Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                        date=date(2024, 6, 1), category='repairs',
                        description='Newer', cost=20.0)
        db.session.add_all([older, newer])
        db.session.commit()
        self._attach(tmp_path, older, 'older.png')
        self._attach(tmp_path, newer, 'newer.png')

        receipts, _omitted = collect_receipts([], [older, newer], str(tmp_path))

        assert [r['title'] for r in receipts] == ['Newer', 'Older']

    def test_template_renders_receipt_images(self, app, sample_vehicle, test_user):
        from datetime import date, datetime
        from flask import render_template
        from app.models import AppSettings

        with app.test_request_context():
            html = render_template(
                'vehicles/report_pdf.html',
                vehicle=sample_vehicle, fuel_logs=[], expenses=[], specs=[],
                stats={'total_fuel_cost': 0, 'total_expense_cost': 0, 'total_cost': 0,
                       'total_distance': 0, 'avg_consumption': None,
                       'fuel_logs_count': 0, 'expenses_count': 0},
                user=test_user, branding=AppSettings.get_all_branding(),
                include_receipts=True,
                receipts=[{'kind': 'Expense', 'date': date(2024, 1, 20),
                           'title': 'Oil change', 'subtitle': 'Halfords',
                           'cost': 75.0, 'filename': 'receipt.png',
                           'data_uri': 'data:image/png;base64,AAAA'}],
                receipts_omitted=[{'kind': 'Expense', 'date': date(2024, 2, 1),
                                   'title': 'Tyres', 'subtitle': '',
                                   'cost': 200.0, 'filename': 'scan.pdf',
                                   'reason': 'not an image'}],
                generated_at=datetime(2024, 3, 1, 12, 0),
            )

        assert 'Receipts (1 image)' in html
        assert 'data:image/png;base64,AAAA' in html
        assert 'scan.pdf' in html

    def test_template_omits_receipts_section_by_default(self, app, sample_vehicle, test_user):
        from datetime import datetime
        from flask import render_template
        from app.models import AppSettings

        with app.test_request_context():
            html = render_template(
                'vehicles/report_pdf.html',
                vehicle=sample_vehicle, fuel_logs=[], expenses=[], specs=[],
                stats={'total_fuel_cost': 0, 'total_expense_cost': 0, 'total_cost': 0,
                       'total_distance': 0, 'avg_consumption': None,
                       'fuel_logs_count': 0, 'expenses_count': 0},
                user=test_user, branding=AppSettings.get_all_branding(),
                include_receipts=False, receipts=[], receipts_omitted=[],
                generated_at=datetime(2024, 3, 1, 12, 0),
            )

        assert 'Receipts' not in html

    def test_view_offers_receipt_report_link(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
        assert resp.status_code == 200
        assert f'/vehicles/{sample_vehicle.id}/report?receipts=1'.encode() in resp.data

    def test_report_route_embeds_receipts(self, auth_client, app, tmp_path,
                                          monkeypatch, sample_expense):
        """The route feeds the receipt images through to the rendered HTML."""
        import sys
        import types

        rendered = {}

        class FakeHTML:
            def __init__(self, string, base_url=None):
                rendered['html'] = string

            def write_pdf(self):
                return b'%PDF-fake'

        fake = types.ModuleType('weasyprint')
        fake.HTML = FakeHTML
        fake.CSS = object
        monkeypatch.setitem(sys.modules, 'weasyprint', fake)
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._attach(tmp_path, sample_expense, 'receipt.png')

        resp = auth_client.get(
            f'/vehicles/{sample_expense.vehicle_id}/report?receipts=1')

        assert resp.status_code == 200
        assert resp.mimetype == 'application/pdf'
        assert 'data:image/png;base64,' in rendered['html']

    def test_report_route_skips_receipts_by_default(self, auth_client, app, tmp_path,
                                                    monkeypatch, sample_expense):
        import sys
        import types

        rendered = {}

        class FakeHTML:
            def __init__(self, string, base_url=None):
                rendered['html'] = string

            def write_pdf(self):
                return b'%PDF-fake'

        fake = types.ModuleType('weasyprint')
        fake.HTML = FakeHTML
        fake.CSS = object
        monkeypatch.setitem(sys.modules, 'weasyprint', fake)
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._attach(tmp_path, sample_expense, 'receipt.png')

        resp = auth_client.get(f'/vehicles/{sample_expense.vehicle_id}/report')

        assert resp.status_code == 200
        assert 'data:image/png;base64,' not in rendered['html']
        assert 'Receipts' not in rendered['html']


class TestVehicleReportParts:
    """#235 — the parts list appears in the vehicle PDF report."""

    @staticmethod
    def _add_part(vehicle, user, name='Engine Oil', part_type='oil', **kwargs):
        from app.models import VehiclePart
        part = VehiclePart(vehicle_id=vehicle.id, user_id=user.id,
                           name=name, part_type=part_type, **kwargs)
        db.session.add(part)
        db.session.commit()
        return part

    @staticmethod
    def _render(app, vehicle, user, **overrides):
        from datetime import datetime
        from flask import render_template
        from app.models import AppSettings

        kwargs = dict(
            vehicle=vehicle, fuel_logs=[], expenses=[], specs=[], parts=[],
            part_type_labels={},
            stats={'total_fuel_cost': 0, 'total_expense_cost': 0, 'total_cost': 0,
                   'total_distance': 0, 'avg_consumption': None,
                   'fuel_logs_count': 0, 'expenses_count': 0},
            user=user, branding=AppSettings.get_all_branding(),
            include_receipts=False, receipts=[], receipts_omitted=[],
            generated_at=datetime(2024, 3, 1, 12, 0),
        )
        kwargs.update(overrides)
        with app.test_request_context():
            return render_template('vehicles/report_pdf.html', **kwargs)

    @staticmethod
    def _fake_weasyprint(monkeypatch):
        """Swap WeasyPrint for a stub and return the dict it records HTML into."""
        import sys
        import types

        rendered = {}

        class FakeHTML:
            def __init__(self, string, base_url=None):
                rendered['html'] = string

            def write_pdf(self):
                return b'%PDF-fake'

        fake = types.ModuleType('weasyprint')
        fake.HTML = FakeHTML
        fake.CSS = object
        monkeypatch.setitem(sys.modules, 'weasyprint', fake)
        return rendered

    def test_template_renders_parts_table(self, app, sample_vehicle, test_user):
        part = self._add_part(sample_vehicle, test_user, specification='10W-40',
                              quantity=3.5, unit='L', part_number='ABC-123')

        html = self._render(app, sample_vehicle, test_user, parts=[part],
                            part_type_labels={'oil': 'Engine Oil'})

        assert 'Parts (1)' in html
        assert '10W-40' in html
        assert '3.5 L' in html
        assert 'ABC-123' in html

    def test_template_falls_back_to_raw_part_type(self, app, sample_vehicle, test_user):
        part = self._add_part(sample_vehicle, test_user, part_type='custom')

        html = self._render(app, sample_vehicle, test_user, parts=[part])

        assert 'custom' in html

    def test_template_omits_parts_section_when_none(self, app, sample_vehicle, test_user):
        html = self._render(app, sample_vehicle, test_user)

        assert 'Parts (' not in html

    def test_template_shows_fuel_sales_tax(self, app, sample_vehicle, test_user,
                                          sample_fuel_log):
        """#225 — the report an accountant sees carries the tax and its total."""
        sample_fuel_log.sales_tax = 7.8
        db.session.commit()

        html = self._render(app, sample_vehicle, test_user,
                            fuel_logs=[sample_fuel_log])

        assert 'Sales Tax' in html
        assert 'Sales tax total' in html
        assert '7.80' in html

    def test_template_omits_sales_tax_column_when_unused(self, app, sample_vehicle,
                                                         test_user, sample_fuel_log):
        html = self._render(app, sample_vehicle, test_user,
                            fuel_logs=[sample_fuel_log])

        assert 'Sales Tax' not in html
        assert 'Sales tax total' not in html

    def test_report_route_includes_parts(self, auth_client, app, tmp_path,
                                         monkeypatch, sample_vehicle, test_user):
        rendered = self._fake_weasyprint(monkeypatch)
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._add_part(sample_vehicle, test_user, name='Oil Filter',
                       part_type='oil_filter', part_number='KN-204')

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}/report')

        assert resp.status_code == 200
        assert resp.mimetype == 'application/pdf'
        assert 'Oil Filter' in rendered['html']
        assert 'KN-204' in rendered['html']

    def test_report_route_omits_parts_section_when_none(self, auth_client, app, tmp_path,
                                                        monkeypatch, sample_vehicle):
        rendered = self._fake_weasyprint(monkeypatch)
        app.config['UPLOAD_FOLDER'] = str(tmp_path)

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}/report')

        assert resp.status_code == 200
        assert 'Parts (' not in rendered['html']


class TestVehiclePhotos:
    """#147 — a vehicle keeps a gallery of photos, stored as attachments."""

    @staticmethod
    def _file(name='photo.png', content=b'fake-image'):
        import io
        return (io.BytesIO(content), name)

    def _upload(self, client, vehicle_id, *files, follow_redirects=True):
        return client.post(
            f'/vehicles/{vehicle_id}/photos',
            data={'photo': list(files) or [self._file()]},
            content_type='multipart/form-data',
            follow_redirects=follow_redirects,
        )

    @staticmethod
    def _add_photo(vehicle, filename='existing.png', upload_folder=None):
        from app.models import Attachment
        if upload_folder:
            (upload_folder / filename).write_bytes(b'fake-image')
        photo = Attachment(filename=filename, original_filename=filename,
                           file_type='png', vehicle_id=vehicle.id)
        db.session.add(photo)
        db.session.commit()
        return photo

    def test_upload_requires_auth(self, client, sample_vehicle):
        resp = self._upload(client, sample_vehicle.id, follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_upload_stores_photos(self, auth_client, app, tmp_path, sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)

        resp = self._upload(auth_client, sample_vehicle.id,
                            self._file('front.png'), self._file('rear.jpg'))

        assert resp.status_code == 200
        photos = Attachment.query.filter_by(vehicle_id=sample_vehicle.id).all()
        assert len(photos) == 2
        assert {p.original_filename for p in photos} == {'front.png', 'rear.jpg'}
        for photo in photos:
            assert (tmp_path / photo.filename).exists()
        assert b'2 photos added' in resp.data

    def test_upload_without_a_file_says_so(self, auth_client, app, tmp_path,
                                           sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)

        resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/photos',
                                data={'photo': []},
                                content_type='multipart/form-data',
                                follow_redirects=True)

        assert resp.status_code == 200
        assert b'No photos were selected' in resp.data
        assert Attachment.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0

    def test_first_photo_becomes_main_image(self, auth_client, app, tmp_path,
                                            sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        assert sample_vehicle.image_filename is None

        self._upload(auth_client, sample_vehicle.id, self._file('front.png'))

        db.session.refresh(sample_vehicle)
        photo = Attachment.query.filter_by(vehicle_id=sample_vehicle.id).one()
        assert sample_vehicle.image_filename == photo.filename

    def test_upload_keeps_existing_main_image(self, auth_client, app, tmp_path,
                                              sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        sample_vehicle.image_filename = 'chosen.png'
        db.session.commit()

        self._upload(auth_client, sample_vehicle.id, self._file('front.png'))

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename == 'chosen.png'

    def test_unsupported_file_type_is_skipped(self, auth_client, app, tmp_path,
                                              sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)

        resp = self._upload(auth_client, sample_vehicle.id,
                            self._file('manual.pdf'), self._file('front.png'))

        assert resp.status_code == 200
        photos = Attachment.query.filter_by(vehicle_id=sample_vehicle.id).all()
        assert [p.original_filename for p in photos] == ['front.png']
        assert b'manual.pdf' in resp.data

    def test_non_owner_cannot_upload(self, client, app, tmp_path, sample_vehicle):
        from app.models import Attachment, User
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        sample_vehicle.is_shared = True
        other = User(username='other_user', email='other@example.com')
        other.set_password('OtherPass123!')
        db.session.add(other)
        db.session.commit()
        client.post('/auth/login', data={'username': 'other_user',
                                         'password': 'OtherPass123!'},
                    follow_redirects=True)

        self._upload(client, sample_vehicle.id, self._file('front.png'))

        assert Attachment.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0

    def test_view_lists_photos(self, auth_client, app, tmp_path, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._add_photo(sample_vehicle, 'existing.png', tmp_path)

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')

        assert resp.status_code == 200
        assert b'existing.png' in resp.data
        assert b'Photos' in resp.data

    def test_view_shows_carousel_arrows_for_several_photos(self, auth_client, app,
                                                           tmp_path, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        sample_vehicle.image_filename = 'main.png'
        db.session.commit()
        self._add_photo(sample_vehicle, 'second.png', tmp_path)

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')

        assert b'stepVehicleCarousel' in resp.data
        assert b'1 / 2' in resp.data

    def test_view_omits_carousel_arrows_for_single_photo(self, auth_client, app,
                                                         tmp_path, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        sample_vehicle.image_filename = 'main.png'
        db.session.commit()

        resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')

        assert b'stepVehicleCarousel' not in resp.data

    def test_set_primary_photo(self, auth_client, app, tmp_path, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        photo = self._add_photo(sample_vehicle, 'gallery.png', tmp_path)

        resp = auth_client.post(
            f'/vehicles/{sample_vehicle.id}/photos/{photo.id}/primary',
            follow_redirects=True)

        assert resp.status_code == 200
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename == 'gallery.png'

    def test_set_primary_keeps_previous_main_image_in_gallery(self, auth_client, app,
                                                              tmp_path, sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        (tmp_path / 'abc123_old.png').write_bytes(b'fake-image')
        sample_vehicle.image_filename = 'abc123_old.png'
        db.session.commit()
        photo = self._add_photo(sample_vehicle, 'gallery.png', tmp_path)

        auth_client.post(f'/vehicles/{sample_vehicle.id}/photos/{photo.id}/primary',
                         follow_redirects=True)

        kept = Attachment.query.filter_by(filename='abc123_old.png').one()
        assert kept.vehicle_id == sample_vehicle.id
        assert kept.original_filename == 'old.png'
        assert (tmp_path / 'abc123_old.png').exists()

    def test_photo_of_another_vehicle_is_rejected(self, auth_client, app, tmp_path,
                                                  test_user, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        other = Vehicle(owner_id=test_user.id, name='Other Car', vehicle_type='car')
        db.session.add(other)
        db.session.commit()
        photo = self._add_photo(other, 'other.png', tmp_path)

        auth_client.post(f'/vehicles/{sample_vehicle.id}/photos/{photo.id}/primary',
                         follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename is None

    def test_delete_photo_removes_record_and_file(self, auth_client, app, tmp_path,
                                                  sample_vehicle):
        from app.models import Attachment
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        photo = self._add_photo(sample_vehicle, 'gallery.png', tmp_path)

        resp = auth_client.post(
            f'/vehicles/{sample_vehicle.id}/photos/{photo.id}/delete',
            follow_redirects=True)

        assert resp.status_code == 200
        assert db.session.get(Attachment, photo.id) is None
        assert not (tmp_path / 'gallery.png').exists()

    def test_deleting_main_photo_falls_back_to_another(self, auth_client, app,
                                                       tmp_path, sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        first = self._add_photo(sample_vehicle, 'first.png', tmp_path)
        self._add_photo(sample_vehicle, 'second.png', tmp_path)
        sample_vehicle.image_filename = 'first.png'
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/photos/{first.id}/delete',
                         follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename == 'second.png'

    def test_deleting_last_photo_clears_main_image(self, auth_client, app, tmp_path,
                                                   sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        photo = self._add_photo(sample_vehicle, 'only.png', tmp_path)
        sample_vehicle.image_filename = 'only.png'
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/photos/{photo.id}/delete',
                         follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename is None

    def test_new_main_image_upload_keeps_gallery_file(self, auth_client, app,
                                                      tmp_path, sample_vehicle):
        """Replacing the main image must not delete a file the gallery still uses."""
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._add_photo(sample_vehicle, 'gallery.png', tmp_path)
        sample_vehicle.image_filename = 'gallery.png'
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'image': self._file('new.png'),
        }, content_type='multipart/form-data', follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.image_filename != 'gallery.png'
        assert (tmp_path / 'gallery.png').exists()

    def test_deleting_vehicle_removes_photo_files(self, auth_client, app, tmp_path,
                                                  sample_vehicle):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        self._add_photo(sample_vehicle, 'gallery.png', tmp_path)

        auth_client.post(f'/vehicles/{sample_vehicle.id}/delete',
                         follow_redirects=True)

        assert not (tmp_path / 'gallery.png').exists()

    def test_viewer_without_edit_rights_sees_no_controls(self, client, app, tmp_path,
                                                         sample_vehicle):
        from app.models import User
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        sample_vehicle.is_shared = True
        db.session.commit()
        self._add_photo(sample_vehicle, 'gallery.png', tmp_path)
        other = User(username='other_user', email='other@example.com')
        other.set_password('OtherPass123!')
        db.session.add(other)
        db.session.commit()
        client.post('/auth/login', data={'username': 'other_user',
                                         'password': 'OtherPass123!'},
                    follow_redirects=True)

        resp = client.get(f'/vehicles/{sample_vehicle.id}')

        assert resp.status_code == 200
        assert b'gallery.png' in resp.data
        assert b'Set as main' not in resp.data


class TestVehicleCapacities:
    """Fuel-type capacity fields and volume_unit conversions."""

    def test_tank_capacity_converts_from_us_gallons(self, auth_client, test_user):
        from app.models import Vehicle
        test_user.volume_unit = 'us_gal'
        db.session.commit()

        resp = auth_client.post('/vehicles/new', data={
            'name': 'US Sedan',
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'petrol',
            'tank_capacity': '16',
        }, follow_redirects=False)
        assert resp.status_code == 302

        v = Vehicle.query.filter_by(name='US Sedan').first()
        assert v is not None
        assert v.tank_capacity == pytest.approx(60.56656, rel=1e-4)
        assert v.battery_capacity is None

        edit_page = auth_client.get(f'/vehicles/{v.id}/edit').get_data(as_text=True)
        assert 'US gal' in edit_page
        assert 'value="16"' in edit_page

    def test_electric_shows_battery_only_and_clears_tank(self, auth_client, sample_vehicle):
        sample_vehicle.tank_capacity = 50.0
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'electric',
            'tank_capacity': '50',
            'battery_capacity': '72.8',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity is None
        assert sample_vehicle.battery_capacity == 72.8

        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'id="tank-capacity-field" hidden' in edit_page
        assert 'id="battery-capacity-field"' in edit_page
        assert 'id="battery-capacity-field" hidden' not in edit_page

    @pytest.mark.parametrize('fuel_type', ['hybrid', 'plugin_hybrid'])
    def test_hybrid_shows_and_saves_both_capacities(
        self, auth_client, test_user, sample_vehicle, fuel_type
    ):
        test_user.volume_unit = 'gal'
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': fuel_type,
            'tank_capacity': '10',
            'battery_capacity': '18.1',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(45.4609, rel=1e-4)
        assert sample_vehicle.battery_capacity == 18.1

        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'id="tank-capacity-field" hidden' not in edit_page
        assert 'id="battery-capacity-field" hidden' not in edit_page

    @pytest.mark.parametrize('primary,secondary', [('petrol', 'electric'), ('electric', 'petrol')])
    def test_secondary_fuel_enables_both_capacities(
        self, auth_client, sample_vehicle, primary, secondary
    ):
        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': primary,
            'secondary_fuel_type': secondary,
            'tank_capacity': '40',
            'battery_capacity': '14.4',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(40.0)
        assert sample_vehicle.battery_capacity == 14.4
        assert sample_vehicle.uses_fuel() is True
        assert sample_vehicle.is_electric() is True

        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'id="tank-capacity-field" hidden' not in edit_page
        assert 'id="secondary-tank-capacity-field" hidden' in edit_page
        assert 'id="battery-capacity-field" hidden' not in edit_page

    @pytest.mark.parametrize('primary,secondary', [
        ('petrol', 'lpg'),
        ('diesel', 'adblue'),
        ('petrol', 'petrol_mid'),
        ('petrol_mid', 'petrol'),
    ])
    def test_dual_liquid_fuels_save_secondary_tank_capacity(
        self, auth_client, test_user, sample_vehicle, primary, secondary
    ):
        test_user.volume_unit = 'us_gal'
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': primary,
            'secondary_fuel_type': secondary,
            'tank_capacity': '15',
            'secondary_tank_capacity': '5',
            'battery_capacity': '50',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(56.78115, rel=1e-4)
        assert sample_vehicle.secondary_tank_capacity == pytest.approx(18.92705, rel=1e-4)
        assert sample_vehicle.get_secondary_tank_capacity('us_gal') == pytest.approx(5.0, rel=1e-4)
        assert sample_vehicle.battery_capacity is None
        assert sample_vehicle.to_dict()['secondary_tank_capacity'] == sample_vehicle.secondary_tank_capacity

        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'id="tank-capacity-field"' in edit_page
        assert 'id="tank-capacity-field" hidden' not in edit_page
        assert 'id="secondary-tank-capacity-field"' in edit_page
        assert 'id="secondary-tank-capacity-field" hidden' not in edit_page
        assert 'id="battery-capacity-field" hidden' in edit_page
        assert 'id="secondary-battery-capacity-field" hidden' in edit_page

    @pytest.mark.parametrize('primary,secondary,expect', [
        ('electric', 'electric', (False, False, True, True)),
        ('hybrid', 'electric', (True, False, True, True)),
        ('petrol', 'petrol_premium', (True, True, False, False)),
        ('petrol', 'petrol_mid', (True, True, False, False)),
        ('petrol_mid', 'petrol', (True, True, False, False)),
        ('petrol', 'petrol', (True, True, False, False)),
        ('hybrid', 'petrol', (True, True, True, False)),
        ('hybrid', 'lpg', (True, True, True, False)),
        ('petrol', 'lpg', (True, True, False, False)),
        ('diesel', 'adblue', (True, True, False, False)),
        ('electric', 'petrol', (True, False, True, False)),
    ])
    def test_capacity_fields_matrix(self, primary, secondary, expect):
        from app.models import capacity_fields_for
        assert capacity_fields_for(primary, secondary) == expect

    def test_capacity_slots_follow_their_fuel_selectors(self, auth_client, sample_vehicle):
        from app.models import capacity_slots_for
        assert capacity_slots_for('electric', 'petrol') == (['battery_capacity'], ['tank_capacity'])
        assert capacity_slots_for('petrol', 'electric') == (['tank_capacity'], ['battery_capacity'])

        sample_vehicle.fuel_type = 'electric'
        sample_vehicle.secondary_fuel_type = 'petrol'
        db.session.commit()
        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        primary_slot_idx = edit_page.index('id="primary-capacity-slot"')
        secondary_slot_idx = edit_page.index('id="secondary-capacity-slot"')
        battery_idx = edit_page.index('id="battery-capacity-field"')
        tank_idx = edit_page.index('id="tank-capacity-field"')
        assert primary_slot_idx < battery_idx < secondary_slot_idx < tank_idx

    def test_electric_twice_saves_both_batteries_and_clears_tanks(self, app, auth_client, sample_vehicle, test_user):
        from datetime import datetime
        from flask import render_template
        from app.models import AppSettings, capacity_fields_for

        sample_vehicle.tank_capacity = 50.0
        sample_vehicle.secondary_tank_capacity = 18.0
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'electric',
            'secondary_fuel_type': 'electric',
            'tank_capacity': '50',
            'secondary_tank_capacity': '18',
            'battery_capacity': '80',
            'secondary_battery_capacity': '2.4',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity is None
        assert sample_vehicle.secondary_tank_capacity is None
        assert sample_vehicle.battery_capacity == 80.0
        assert sample_vehicle.secondary_battery_capacity == 2.4
        assert sample_vehicle.to_dict()['secondary_battery_capacity'] == 2.4

        edit_page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'id="tank-capacity-field" hidden' in edit_page
        assert 'id="secondary-tank-capacity-field" hidden' in edit_page
        assert 'id="battery-capacity-field" hidden' not in edit_page
        assert 'id="secondary-battery-capacity-field" hidden' not in edit_page

        with app.test_request_context():
            pdf_html = render_template(
                'vehicles/report_pdf.html',
                vehicle=sample_vehicle, fuel_logs=[], expenses=[], specs=[],
                stats={'total_fuel_cost': 0, 'total_expense_cost': 0, 'total_cost': 0,
                       'total_distance': 0, 'avg_consumption': None,
                       'fuel_logs_count': 0, 'expenses_count': 0},
                user=test_user,
                capacity_fields=capacity_fields_for(sample_vehicle.fuel_type, sample_vehicle.secondary_fuel_type),
                branding=AppSettings.get_all_branding(),
                include_receipts=False, receipts=[], receipts_omitted=[],
                generated_at=datetime(2024, 3, 1, 12, 0),
            )
        assert '80 kWh' in pdf_html
        assert 'Secondary Battery Capacity' in pdf_html
        assert '2.4 kWh' in pdf_html

    def test_trip_fuel_used_and_pdf_respect_volume_unit(
        self, app, auth_client, sample_vehicle, sample_trip, test_user
    ):
        from datetime import datetime
        from flask import render_template
        from app.models import AppSettings, capacity_fields_for, volume_unit_label

        test_user.volume_unit = 'us_gal'
        sample_vehicle.secondary_fuel_type = 'adblue'
        sample_vehicle.tank_capacity = 37.8541  # 10 US gal in litres
        sample_vehicle.secondary_tank_capacity = 0.1514164  # 0.04 US gal in litres
        sample_trip.start_fuel_level = 80.0
        sample_trip.end_fuel_level = 30.0
        db.session.commit()

        assert sample_trip.fuel_used == pytest.approx(18.92705, rel=1e-4)
        assert sample_trip.get_fuel_used('us_gal') == pytest.approx(5.0, rel=1e-4)

        trips_page = auth_client.get('/trips/').get_data(as_text=True)
        assert '5.0 <span class="ds-log__unit">us_gal</span>' in trips_page

        with app.test_request_context():
            pdf_html = render_template(
                'vehicles/report_pdf.html',
                vehicle=sample_vehicle, fuel_logs=[], expenses=[], specs=[],
                stats={'total_fuel_cost': 0, 'total_expense_cost': 0, 'total_cost': 0,
                       'total_distance': 0, 'avg_consumption': None,
                       'fuel_logs_count': 0, 'expenses_count': 0},
                user=test_user,
                volume_unit_label=volume_unit_label(test_user.volume_unit),
                capacity_fields=capacity_fields_for(sample_vehicle.fuel_type, sample_vehicle.secondary_fuel_type),
                branding=AppSettings.get_all_branding(),
                include_receipts=False, receipts=[], receipts_omitted=[],
                generated_at=datetime(2024, 3, 1, 12, 0),
            )
        assert '10 US gal' in pdf_html
        assert 'Secondary Tank Capacity' in pdf_html
        assert '0.04 US gal' in pdf_html

    def test_edit_form_uses_step_any_and_disables_hidden_inputs(
        self, auth_client, test_user, sample_vehicle
    ):
        import re

        test_user.volume_unit = 'us_gal'
        sample_vehicle.fuel_type = 'petrol'
        sample_vehicle.secondary_fuel_type = None
        sample_vehicle.tank_capacity = 50.0
        db.session.commit()

        page = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert 'value="13.21"' in page
        assert 'name="capacity_volume_unit" value="us_gal"' in page
        assert 'slotDrafts' in page

        for field_id in (
            'tank_capacity',
            'secondary_tank_capacity',
            'battery_capacity',
            'secondary_battery_capacity',
        ):
            tag = re.search(rf'<input\b[^>]*id="{field_id}"[^>]*>', page)
            assert tag is not None
            assert 'step="any"' in tag.group(0)
            if field_id == 'tank_capacity':
                assert ' disabled' not in tag.group(0)
            else:
                assert ' disabled' in tag.group(0)

    def test_unrelated_edit_preserves_exact_capacity_and_submitted_unit(
        self, auth_client, test_user, sample_vehicle
    ):
        test_user.volume_unit = 'gal'
        sample_vehicle.fuel_type = 'petrol'
        sample_vehicle.tank_capacity = 50.0  # renders as '11' gal via round(2)
        db.session.commit()

        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': 'Renamed Car',
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'petrol',
            'tank_capacity': '11',
            'initial_tank_capacity': '11',
            'capacity_volume_unit': 'gal',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.name == 'Renamed Car'
        assert sample_vehicle.tank_capacity == 50.0

        # Switching account preference after opening the form honours the form's unit
        test_user.volume_unit = 'L'
        db.session.commit()
        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': 'US Gal Tab',
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'petrol',
            'tank_capacity': '16',
            'initial_tank_capacity': '11',
            'capacity_volume_unit': 'us_gal',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(60.56656, rel=1e-4)

    def test_slot_reassignment_does_not_reuse_previous_slot_stored_value(
        self, auth_client, test_user, sample_vehicle
    ):
        test_user.volume_unit = 'gal'
        sample_vehicle.fuel_type = 'petrol'
        sample_vehicle.secondary_fuel_type = 'lpg'
        sample_vehicle.tank_capacity = 50.0
        sample_vehicle.secondary_tank_capacity = 49.9
        db.session.commit()

        # Both rendered as '11' gal; switching primary petrol -> electric reassigns
        # tank_capacity to the secondary lpg slot, so 50.00699 L (11 * 4.54609) is
        # parsed rather than wrongly keeping petrol's exact 50.0.
        auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'electric',
            'secondary_fuel_type': 'lpg',
            'tank_capacity': '11',
            'initial_tank_capacity': '11',
            'capacity_volume_unit': 'gal',
            'is_active': 'on',
        }, follow_redirects=True)

        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(50.00699, rel=1e-5)
        assert sample_vehicle.secondary_tank_capacity is None

    @pytest.mark.parametrize('field,bad_value,volume_unit', [
        ('tank_capacity', '-1', 'L'),
        ('tank_capacity', 'abc', 'L'),
        ('tank_capacity', 'nan', 'L'),
        ('tank_capacity', 'inf', 'L'),
        ('tank_capacity', '1e308', 'us_gal'),
        ('tank_capacity', '1e308', 'gal'),
        ('battery_capacity', '-2.5', 'L'),
    ])
    def test_invalid_capacities_rejected_on_create_and_edit(
        self, auth_client, test_user, sample_vehicle, field, bad_value, volume_unit
    ):
        from app.models import Vehicle

        test_user.volume_unit = volume_unit
        sample_vehicle.fuel_type = 'hybrid'
        sample_vehicle.tank_capacity = 45.0
        sample_vehicle.battery_capacity = 14.4
        db.session.commit()

        create_resp = auth_client.post('/vehicles/new', data={
            'name': 'Bad Form Vehicle',
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'hybrid',
            'capacity_volume_unit': volume_unit,
            field: bad_value,
        }, follow_redirects=True)
        assert create_resp.status_code == 200
        assert b'Capacity values must be nonnegative numbers.' in create_resp.data
        assert Vehicle.query.filter_by(name='Bad Form Vehicle').first() is None

        edit_resp = auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
            'name': sample_vehicle.name,
            'vehicle_type': 'car',
            'tracking_unit': 'mileage',
            'fuel_type': 'hybrid',
            'tank_capacity': '45',
            'battery_capacity': '14.4',
            'capacity_volume_unit': volume_unit,
            field: bad_value,
            'is_active': 'on',
        }, follow_redirects=True)
        assert edit_resp.status_code == 200
        assert b'Capacity values must be nonnegative numbers.' in edit_resp.data
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.tank_capacity == pytest.approx(45.0)
        assert sample_vehicle.battery_capacity == pytest.approx(14.4)

