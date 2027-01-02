"""Tests for auth and admin routes in app/routes/auth.py."""
from unittest.mock import patch

import pytest
from app.models import (User, AppSettings, FuelLog, FuelStation, MaintenanceEvent,
                        Vehicle, vehicle_users)
from app import db
from app.services import account_deletion
from config import DISPLAY_VERSION


# ---------------------------------------------------------------------------
# Public routes
# ---------------------------------------------------------------------------

class TestLoginRoute:
    def test_get_login_renders(self, client):
        response = client.get('/auth/login')
        assert response.status_code == 200

    def test_valid_login_redirects(self, client, test_user):
        response = client.post('/auth/login', data={
            'username': 'testuser',
            'password': 'TestPass123!',
        })
        assert response.status_code == 302

    @pytest.mark.parametrize(('target', 'location'), [
        ('/fuel/?tab=history', '/fuel/?tab=history'),
        ('/broken\\path', '/dashboard'),
        ('http://[invalid', '/dashboard'),
    ])
    def test_login_validates_return_address(self, client, test_user, target, location):
        response = client.post('/auth/login', query_string={'next': target}, data={
            'username': 'testuser',
            'password': 'TestPass123!',
        })
        assert response.status_code == 302
        assert response.headers['Location'] == location

    def test_invalid_password_shows_error(self, client, test_user):
        response = client.post('/auth/login', data={
            'username': 'testuser',
            'password': 'wrongpassword',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Invalid username or password' in response.data

    def test_nonexistent_user_shows_error(self, client):
        response = client.post('/auth/login', data={
            'username': 'doesnotexist',
            'password': 'SomePass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Invalid username or password' in response.data

    def test_authenticated_user_redirected_from_login(self, auth_client):
        response = auth_client.get('/auth/login')
        assert response.status_code == 302


class TestRegisterRoute:
    def test_get_register_renders_when_enabled(self, client, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'true')
            db.session.commit()
        response = client.get('/auth/register')
        assert response.status_code == 200

    def test_get_register_redirects_when_disabled(self, client, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'false')
            db.session.commit()
        response = client.get('/auth/register')
        assert response.status_code == 302

    def test_register_creates_user(self, client, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'true')
            db.session.commit()
        response = client.post('/auth/register', data={
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password': 'NewPass123!',
            'confirm_password': 'NewPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Registration successful' in response.data
        with app.app_context():
            assert User.query.filter_by(username='newuser').first() is not None

    def test_register_rejects_duplicate_username(self, client, test_user, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'true')
            db.session.commit()
        response = client.post('/auth/register', data={
            'username': 'testuser',
            'email': 'other@example.com',
            'password': 'NewPass123!',
            'confirm_password': 'NewPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Username already exists' in response.data

    def test_register_rejects_duplicate_email(self, client, test_user, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'true')
            db.session.commit()
        response = client.post('/auth/register', data={
            'username': 'brandnewuser',
            'email': 'test@example.com',
            'password': 'NewPass123!',
            'confirm_password': 'NewPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Email already registered' in response.data

    def test_register_password_mismatch(self, client, app):
        with app.app_context():
            AppSettings.set('registration_enabled', 'true')
            db.session.commit()
        response = client.post('/auth/register', data={
            'username': 'anotheruser',
            'email': 'another@example.com',
            'password': 'NewPass123!',
            'confirm_password': 'DifferentPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Passwords do not match' in response.data


class TestForgotPasswordRoute:
    def test_get_forgot_password_redirects_when_smtp_not_configured(self, client):
        # SMTP is not configured in test env, so it redirects
        response = client.get('/auth/forgot-password')
        assert response.status_code == 302

    def test_get_forgot_password_renders_when_smtp_configured(self, client, app):
        app.config['APP_URL'] = 'https://cars.example.com'
        with app.app_context():
            AppSettings.set('smtp_enabled', 'true')
            AppSettings.set('smtp_host', 'smtp.example.com')
            AppSettings.set('smtp_username', 'user@example.com')
            db.session.commit()
        response = client.get('/auth/forgot-password')
        assert response.status_code == 200

    def test_post_forgot_password_accepts_valid_email(self, client, test_user, app):
        app.config['APP_URL'] = 'https://cars.example.com'
        with app.app_context():
            AppSettings.set('smtp_enabled', 'true')
            AppSettings.set('smtp_host', 'smtp.example.com')
            AppSettings.set('smtp_username', 'user@example.com')
            db.session.commit()
        response = client.post('/auth/forgot-password', data={
            'email': 'test@example.com',
        }, follow_redirects=True)
        assert response.status_code == 200
        # Always shows same message to prevent enumeration
        assert b'If an account with that email exists' in response.data

    def test_post_forgot_password_nonexistent_email(self, client, app):
        app.config['APP_URL'] = 'https://cars.example.com'
        with app.app_context():
            AppSettings.set('smtp_enabled', 'true')
            AppSettings.set('smtp_host', 'smtp.example.com')
            AppSettings.set('smtp_username', 'user@example.com')
            db.session.commit()
        response = client.post('/auth/forgot-password', data={
            'email': 'nobody@example.com',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'If an account with that email exists' in response.data


class TestResetLinkHost:
    """The emailed reset link must not take its host from the request."""

    @staticmethod
    def _request_reset(client, app, host, **config):
        from unittest.mock import patch
        with app.app_context():
            AppSettings.set('smtp_enabled', 'true')
            AppSettings.set('smtp_host', 'smtp.example.com')
            AppSettings.set('smtp_username', 'user@example.com')
            db.session.commit()
        # TestConfig pins SERVER_NAME; a real deployment has none, so the
        # host is whatever the request carried.
        app.config['SERVER_NAME'] = None
        app.config['APP_URL'] = config.get('APP_URL', '')
        with patch('app.routes.auth.NotificationService.send_email') as send:
            client.post('/auth/forgot-password', data={'email': 'test@example.com'},
                        base_url=f'http://{host}')
        assert send.call_count == 1
        return send.call_args.args[2]  # the plain-text body

    def test_app_url_beats_a_forged_host(self, client, test_user, app):
        body = self._request_reset(client, app, 'attacker.example', APP_URL='https://cars.example.com')
        assert 'https://cars.example.com/auth/reset-password/' in body
        assert 'attacker.example' not in body

    def test_trailing_slash_on_app_url_is_dropped(self, client, test_user, app):
        body = self._request_reset(client, app, 'attacker.example', APP_URL='https://cars.example.com/')
        assert 'https://cars.example.com/auth/reset-password/' in body
        assert 'example.com//auth' not in body

    @pytest.mark.parametrize('app_url', ['', 'cars.example.com'])
    def test_without_a_usable_app_url_nothing_is_sent(self, client, test_user, app, app_url):
        app.config['APP_URL'] = app_url
        with app.app_context():
            AppSettings.set('smtp_host', 'smtp.example.com')
            AppSettings.set('smtp_username', 'mailer@example.com')
        with patch('app.routes.auth.NotificationService.send_email') as send:
            response = client.post('/auth/forgot-password',
                                   data={'email': 'test@example.com'},
                                   headers={'Host': 'attacker.example'},
                                   follow_redirects=True)
        send.assert_not_called()
        assert b'Password reset by email is not available' in response.data
        assert b'/auth/forgot-password' not in response.data
        with app.app_context():
            assert db.session.get(User, test_user.id).password_reset_token is None


class TestLogoutRoute:
    def test_logout_redirects_to_login(self, auth_client):
        response = auth_client.get('/auth/logout', follow_redirects=False)
        assert response.status_code == 302
        assert '/auth/login' in response.headers['Location']

    def test_logout_unauthenticated_redirects(self, client):
        response = client.get('/auth/logout')
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# Authenticated user routes
# ---------------------------------------------------------------------------

class TestSettingsRoute:
    def test_get_settings_renders(self, auth_client):
        response = auth_client.get('/auth/settings')
        assert response.status_code == 200

    def test_get_settings_unauthenticated_redirects(self, client):
        response = client.get('/auth/settings')
        assert response.status_code == 302

    def test_post_settings_updates_preferences(self, auth_client, test_user, app):
        response = auth_client.post('/auth/settings', data={
            'distance_unit': 'mi',
            'volume_unit': 'gal',
            'consumption_unit': 'mpg',
            'currency': 'USD',
            'language': 'en',
            'date_format': 'MM/DD/YYYY',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Settings updated successfully' in response.data
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.distance_unit == 'mi'
            assert user.currency == 'USD'

    def test_post_settings_updates_currency(self, auth_client, test_user, app):
        response = auth_client.post('/auth/settings', data={
            'distance_unit': 'km',
            'volume_unit': 'L',
            'consumption_unit': 'L/100km',
            'currency': 'EUR',
            'language': 'en',
            'date_format': 'DD/MM/YYYY',
        }, follow_redirects=True)
        assert response.status_code == 200
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.currency == 'EUR'

    def test_post_settings_password_mismatch(self, auth_client):
        response = auth_client.post('/auth/settings', data={
            'distance_unit': 'km',
            'volume_unit': 'L',
            'consumption_unit': 'L/100km',
            'currency': 'USD',
            'language': 'en',
            'date_format': 'DD/MM/YYYY',
            'new_password': 'NewPass123!',
            'confirm_new_password': 'DifferentPass456!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Passwords do not match' in response.data

    @pytest.mark.parametrize('new_password, confirm, message', [
        ('NewPass123!', 'DifferentPass456!', b'Passwords do not match'),
        ('short', 'short', b'Password must be'),
    ])
    def test_admin_rejected_password_does_not_500(self, admin_client, app,
                                                  new_password, confirm, message):
        # An admin's settings page needs admin-only context (DVLA, SMTP, ...);
        # rendering it from the rejected POST without that context was a 500 (#414).
        response = admin_client.post('/auth/settings', data={
            'distance_unit': 'mi',
            'volume_unit': 'L',
            'consumption_unit': 'L/100km',
            'currency': 'JPY',
            'language': 'en',
            'date_format': 'DD/MM/YYYY',
            'new_password': new_password,
            'confirm_new_password': confirm,
        }, follow_redirects=True)
        assert response.status_code == 200
        assert message in response.data
        with app.app_context():
            admin = User.query.filter_by(is_admin=True).first()
            # The rejected form is discarded as a whole.
            assert admin.currency != 'JPY'
            assert admin.distance_unit != 'mi'


class TestNotificationsRoute:
    def test_post_notifications_updates_prefs(self, auth_client, test_user, app):
        response = auth_client.post('/auth/notifications', data={
            'email_reminders': 'true',
            'reminder_days_before': '14',
            'notification_method': 'email',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Notification preferences updated' in response.data
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.email_reminders is True
            assert user.reminder_days_before == 14

    def test_post_notifications_unauthenticated_redirects(self, client):
        response = client.post('/auth/notifications', data={
            'email_reminders': 'true',
        })
        assert response.status_code == 302

    def test_post_notifications_invalid_webhook_rejected(self, auth_client):
        response = auth_client.post('/auth/notifications', data={
            'email_reminders': 'false',
            'reminder_days_before': '7',
            'notification_method': 'webhook',
            'webhook_url': 'http://localhost/hook',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Invalid webhook URL' in response.data


class TestMenuPreferencesRoute:
    def test_post_menu_preferences_updates(self, auth_client, test_user, app):
        response = auth_client.post('/auth/menu-preferences', data={
            'start_page': 'fuel',
            'show_menu_vehicles': 'on',
            'show_menu_fuel': 'on',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Menu preferences updated' in response.data
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.start_page == 'fuel'
            assert user.show_menu_vehicles is True
            assert user.show_menu_fuel is True

    def test_post_menu_preferences_hidden_items(self, auth_client, test_user, app):
        response = auth_client.post('/auth/menu-preferences', data={
            'start_page': 'dashboard',
            # Not sending show_menu_fuel means it's off
        }, follow_redirects=True)
        assert response.status_code == 200
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.show_menu_fuel is False

    def test_post_menu_preferences_unauthenticated_redirects(self, client):
        response = client.post('/auth/menu-preferences', data={
            'start_page': 'dashboard',
        })
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# Admin-only routes
# ---------------------------------------------------------------------------

class TestBrandingRoute:
    def test_post_branding_admin_succeeds(self, admin_client, app):
        response = admin_client.post('/auth/branding', data={
            'app_name': 'MyFleet',
            'app_tagline': 'Fleet Manager',
            'primary_color': '#ff0000',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Branding settings updated successfully' in response.data
        with app.app_context():
            assert AppSettings.get('app_name') == 'MyFleet'

    def test_uploaded_logo_used_as_favicon(self, auth_client, app):
        # #259 — a branding logo should become the tab icon.
        with app.app_context():
            AppSettings.set('logo_filename', 'my-logo.png')
        resp = auth_client.get('/auth/login', follow_redirects=True)
        assert b'rel="icon" href="/api/uploads/my-logo.png"' in resp.data
        with app.app_context():
            AppSettings.set('logo_filename', '')

    def test_default_favicon_without_logo(self, auth_client):
        resp = auth_client.get('/auth/login', follow_redirects=True)
        assert b'rel="icon"' in resp.data
        assert b'icons/favicon.svg' in resp.data
        # Touch icon is the PNG drawn in the branding colour (iOS ignores SVG).
        assert b'rel="apple-touch-icon" sizes="180x180" href="/app-icon-180.png?v=0284c7"' in resp.data

    def test_post_branding_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/branding', data={
            'app_name': 'Hacked',
        }, follow_redirects=True)
        # Should redirect to dashboard with access denied flash
        assert response.status_code == 200
        assert b'Access denied' in response.data

    def test_post_branding_unauthenticated_redirects(self, client):
        response = client.post('/auth/branding', data={
            'app_name': 'Test',
        })
        assert response.status_code == 302


class TestRegistrationSettingsRoute:
    def test_post_registration_settings_admin_enable(self, admin_client, app):
        response = admin_client.post('/auth/registration-settings', data={
            'registration_enabled': 'on',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Registration settings updated' in response.data
        with app.app_context():
            assert AppSettings.get('registration_enabled') == 'true'

    def test_post_registration_settings_admin_disable(self, admin_client, app):
        response = admin_client.post('/auth/registration-settings', data={},
                                     follow_redirects=True)
        assert response.status_code == 200
        with app.app_context():
            assert AppSettings.get('registration_enabled') == 'false'

    def test_post_registration_settings_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/registration-settings', data={
            'registration_enabled': 'on',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data


class TestUsersListRoute:
    def test_get_users_admin_succeeds(self, admin_client):
        response = admin_client.get('/auth/users')
        assert response.status_code == 200

    def test_get_users_non_admin_forbidden(self, auth_client):
        response = auth_client.get('/auth/users', follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data

    def test_get_users_unauthenticated_redirects(self, client):
        response = client.get('/auth/users')
        assert response.status_code == 302


class TestToggleAdminRoute:
    def test_toggle_admin_on_another_user(self, admin_client, test_user, app):
        response = admin_client.post(
            f'/auth/users/{test_user.id}/toggle-admin',
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'Admin status updated' in response.data
        with app.app_context():
            user = db.session.get(User, test_user.id)
            assert user.is_admin is True

    def test_toggle_admin_on_self_no_change(self, admin_client, admin_user, app):
        original_status = admin_user.is_admin
        response = admin_client.post(
            f'/auth/users/{admin_user.id}/toggle-admin',
            follow_redirects=True
        )
        assert response.status_code == 200
        with app.app_context():
            user = db.session.get(User, admin_user.id)
            assert user.is_admin == original_status

    def test_toggle_admin_non_admin_forbidden(self, auth_client, test_user):
        response = auth_client.post(
            f'/auth/users/{test_user.id}/toggle-admin',
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'Access denied' in response.data


class TestDeleteUserRoute:
    def test_delete_user_admin_succeeds(self, admin_client, test_user, app):
        user_id = test_user.id
        response = admin_client.post(
            f'/auth/users/{user_id}/delete',
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'deleted' in response.data
        with app.app_context():
            assert db.session.get(User, user_id) is None

    def _delete(self, client, user):
        return client.post(f'/auth/users/{user.id}/delete', follow_redirects=True)

    def _driver(self, vehicle):
        """An account with access to someone else's vehicle and nothing else."""
        driver = User(username='driver', email='driver@example.com')
        driver.set_password('DriverPass123!')
        db.session.add(driver)
        driver.shared_vehicles.append(vehicle)
        db.session.commit()
        return driver

    def test_an_account_with_its_own_records_is_kept_and_told_why(
            self, admin_client, test_user, sample_vehicle):
        db.session.add(FuelStation(user_id=test_user.id, name='Corner Station'))
        db.session.commit()

        response = self._delete(admin_client, test_user)

        assert response.status_code == 200
        page = response.get_data(as_text=True)
        assert 'testuser was not deleted' in page
        assert 'Vehicles (1), Fuel Stations (1)' in page
        assert db.session.get(User, test_user.id) is not None
        assert db.session.get(Vehicle, sample_vehicle.id).owner_id == test_user.id

    def test_records_on_a_shared_vehicle_keep_the_account(
            self, admin_client, sample_vehicle):
        driver = self._driver(sample_vehicle)
        db.session.add(FuelLog(vehicle_id=sample_vehicle.id, user_id=driver.id, odometer=1000))
        db.session.commit()

        response = self._delete(admin_client, driver)

        assert response.status_code == 200
        assert 'Fuel Logs (1)' in response.get_data(as_text=True)
        assert db.session.get(User, driver.id) is not None

    def test_service_history_alone_keeps_the_account(self, admin_client, sample_vehicle):
        # Nothing but this table points at the driver, so the delete used to
        # succeed and leave the row for the next account to reuse the id.
        driver = self._driver(sample_vehicle)
        db.session.add(MaintenanceEvent(vehicle_id=sample_vehicle.id, user_id=driver.id,
                                        name='Oil change', maintenance_type='oil_change'))
        db.session.commit()

        response = self._delete(admin_client, driver)

        assert 'Maintenance History (1)' in response.get_data(as_text=True)
        assert db.session.get(User, driver.id) is not None

    def test_access_to_a_shared_vehicle_does_not_keep_the_account(
            self, admin_client, sample_vehicle):
        driver_id = self._driver(sample_vehicle).id

        self._delete(admin_client, db.session.get(User, driver_id))

        assert db.session.get(User, driver_id) is None
        assert db.session.get(Vehicle, sample_vehicle.id) is not None
        assert db.session.query(vehicle_users).filter_by(user_id=driver_id).count() == 0

    def test_every_record_that_can_keep_an_account_has_a_name(self, app):
        tables = {table.name for table in db.metadata.tables.values()
                  if table is not vehicle_users
                  and any(fk.column.table is User.__table__ for fk in table.foreign_keys)}

        assert tables == set(account_deletion.RECORD_LABELS)

    def test_delete_self_prevented(self, admin_client, admin_user, app):
        user_id = admin_user.id
        response = admin_client.post(
            f'/auth/users/{user_id}/delete',
            follow_redirects=True
        )
        assert response.status_code == 200
        with app.app_context():
            assert db.session.get(User, user_id) is not None

    def test_delete_user_non_admin_forbidden(self, auth_client, test_user):
        response = auth_client.post(
            f'/auth/users/{test_user.id}/delete',
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'Access denied' in response.data


class TestCreateUserRoute:
    def test_get_create_user_admin_succeeds(self, admin_client):
        response = admin_client.get('/auth/users/create')
        assert response.status_code == 200

    def test_post_create_user_admin_succeeds(self, admin_client, app):
        response = admin_client.post('/auth/users/create', data={
            'username': 'createdbyAdmin',
            'email': 'created@example.com',
            'password': 'CreatedPass123!',
            'confirm_password': 'CreatedPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'created successfully' in response.data
        with app.app_context():
            assert User.query.filter_by(username='createdbyAdmin').first() is not None

    def test_post_create_user_duplicate_username(self, admin_client, test_user):
        response = admin_client.post('/auth/users/create', data={
            'username': 'testuser',
            'email': 'unique@example.com',
            'password': 'CreatedPass123!',
            'confirm_password': 'CreatedPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Username already exists' in response.data

    def test_post_create_user_password_mismatch(self, admin_client):
        response = admin_client.post('/auth/users/create', data={
            'username': 'mismatchuser',
            'email': 'mismatch@example.com',
            'password': 'PassA123!',
            'confirm_password': 'PassB456!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Passwords do not match' in response.data

    def test_post_create_user_missing_fields(self, admin_client):
        response = admin_client.post('/auth/users/create', data={
            'username': '',
            'email': '',
            'password': '',
            'confirm_password': '',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'required' in response.data

    def test_get_create_user_non_admin_forbidden(self, auth_client):
        response = auth_client.get('/auth/users/create', follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data

    def test_post_create_user_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/users/create', data={
            'username': 'hackuser',
            'email': 'hack@example.com',
            'password': 'HackPass123!',
            'confirm_password': 'HackPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data


# ---------------------------------------------------------------------------
# Reset password routes
# ---------------------------------------------------------------------------

class TestResetPasswordRoute:
    def test_get_reset_password_invalid_token_redirects(self, client):
        response = client.get('/auth/reset-password/invalidtoken123', follow_redirects=True)
        assert response.status_code == 200
        assert b'Invalid or expired reset link' in response.data

    def test_get_reset_password_valid_token_renders(self, client, test_user, app):
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            token = user.generate_reset_token()
            db.session.commit()
        response = client.get(f'/auth/reset-password/{token}')
        assert response.status_code == 200

    def test_post_reset_password_valid(self, client, test_user, app):
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            token = user.generate_reset_token()
            db.session.commit()
        response = client.post(f'/auth/reset-password/{token}', data={
            'password': 'NewValid123!',
            'confirm_password': 'NewValid123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'password has been reset' in response.data

    def test_post_reset_password_mismatch(self, client, test_user, app):
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            token = user.generate_reset_token()
            db.session.commit()
        response = client.post(f'/auth/reset-password/{token}', data={
            'password': 'NewValid123!',
            'confirm_password': 'Different456!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Passwords do not match' in response.data

    def test_post_reset_password_invalid_token_redirects(self, client):
        response = client.post('/auth/reset-password/badtoken', data={
            'password': 'NewValid123!',
            'confirm_password': 'NewValid123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Invalid or expired reset link' in response.data

    def test_authenticated_user_redirected(self, auth_client, test_user, app):
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            token = user.generate_reset_token()
            db.session.commit()
        response = auth_client.get(f'/auth/reset-password/{token}')
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# check-updates route
# ---------------------------------------------------------------------------

class TestCheckUpdatesRoute:
    def test_check_updates_authenticated_returns_json(self, auth_client):
        response = auth_client.get('/auth/check-updates')
        # May succeed or fail depending on network, but should return JSON
        assert response.status_code == 200
        data = response.get_json()
        assert 'success' in data

    def test_check_updates_unauthenticated_redirects(self, client):
        response = client.get('/auth/check-updates')
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# SMTP settings route (admin-only)
# ---------------------------------------------------------------------------

class TestSmtpSettingsRoute:
    def test_post_smtp_settings_admin_succeeds(self, admin_client, app):
        response = admin_client.post('/auth/smtp-settings', data={
            'smtp_enabled': 'on',
            'smtp_host': 'smtp.example.com',
            'smtp_port': '587',
            'smtp_username': 'user@example.com',
            'smtp_password': 'secret',
            'smtp_sender': 'noreply@example.com',
            'smtp_sender_name': 'May App',
            'smtp_tls': 'on',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Notification settings updated' in response.data
        with app.app_context():
            assert AppSettings.get('smtp_host') == 'smtp.example.com'

    def test_post_smtp_settings_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/smtp-settings', data={
            'smtp_host': 'smtp.evil.com',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data

    def test_post_smtp_settings_unauthenticated_redirects(self, client):
        response = client.post('/auth/smtp-settings', data={})
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# Branding remove-logo route (admin-only)
# ---------------------------------------------------------------------------

class TestRemoveLogoRoute:
    def test_post_remove_logo_admin_succeeds(self, admin_client, app):
        # Set a fake logo filename first
        with app.app_context():
            AppSettings.set('logo_filename', '')
            db.session.commit()
        response = admin_client.post('/auth/branding/remove-logo', follow_redirects=True)
        assert response.status_code == 200
        assert b'Logo removed successfully' in response.data

    def test_post_remove_logo_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/branding/remove-logo', follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data


# ---------------------------------------------------------------------------
# DVLA settings route (admin-only)
# ---------------------------------------------------------------------------

class TestDvlaSettingsRoute:
    def test_post_dvla_settings_admin_succeeds(self, admin_client, app):
        response = admin_client.post('/auth/dvla-settings', data={
            'dvla_api_key': 'test-dvla-key-123',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'DVLA settings updated' in response.data
        with app.app_context():
            assert AppSettings.get('dvla_api_key') == 'test-dvla-key-123'

    def test_post_dvla_settings_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/dvla-settings', data={
            'dvla_api_key': 'stolen-key',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data


# ---------------------------------------------------------------------------
# Tessie settings route (admin-only)
# ---------------------------------------------------------------------------

class TestTessieSettingsRoute:
    def test_post_tessie_settings_admin_succeeds(self, admin_client, app):
        response = admin_client.post('/auth/tessie-settings', data={
            'tessie_api_token': 'tessie-token-abc',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Tessie settings updated' in response.data
        with app.app_context():
            assert AppSettings.get('tessie_api_token') == 'tessie-token-abc'

    def test_post_tessie_settings_non_admin_forbidden(self, auth_client):
        response = auth_client.post('/auth/tessie-settings', data={
            'tessie_api_token': 'stolen',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data


# ---------------------------------------------------------------------------
# Edit user route (admin-only)
# ---------------------------------------------------------------------------

class TestEditUserRoute:
    def test_get_edit_user_admin_renders(self, admin_client, test_user):
        response = admin_client.get(f'/auth/users/{test_user.id}/edit')
        assert response.status_code == 200

    def test_post_edit_user_update_email(self, admin_client, test_user, app):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'email': 'updated@example.com',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'updated successfully' in response.data
        with app.app_context():
            user = User.query.filter_by(username='testuser').first()
            assert user.email == 'updated@example.com'

    def test_post_edit_user_update_password(self, admin_client, test_user, app):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'email': 'test@example.com',
            'new_password': 'UpdatedPass123!',
            'confirm_new_password': 'UpdatedPass123!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'updated successfully' in response.data

    def test_post_edit_user_password_mismatch(self, admin_client, test_user):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'email': 'test@example.com',
            'new_password': 'PassA123!',
            'confirm_new_password': 'PassB456!',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Passwords do not match' in response.data

    def test_post_edit_user_duplicate_email(self, admin_client, test_user, admin_user):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'email': 'admin@example.com',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b'Email already in use' in response.data

    def test_edit_user_page_shows_editable_username(self, admin_client, test_user):
        response = admin_client.get(f'/auth/users/{test_user.id}/edit')
        assert b'name="username"' in response.data
        assert b'value="testuser"' in response.data

    def test_post_edit_user_rename(self, admin_client, test_user, app):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': '  driver_one  ',
            'email': 'test@example.com',
        }, follow_redirects=True)
        assert b'User driver_one updated successfully' in response.data
        with app.app_context():
            assert User.query.filter_by(username='testuser').first() is None
            assert User.query.filter_by(username='driver_one').first() is not None

    def test_renamed_user_logs_in_with_the_new_name_only(self, admin_client, client, test_user):
        admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': 'driver_one', 'email': 'test@example.com',
        })
        admin_client.get('/auth/logout')
        old = client.post('/auth/login', data={
            'username': 'testuser', 'password': 'TestPass123!'}, follow_redirects=True)
        assert b'Invalid username or password' in old.data
        new = client.post('/auth/login', data={
            'username': 'driver_one', 'password': 'TestPass123!'}, follow_redirects=True)
        assert b'Invalid username or password' not in new.data

    def test_rename_keeps_the_users_vehicles(self, admin_client, sample_vehicle, test_user, app):
        admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': 'driver_one', 'email': 'test@example.com',
        })
        with app.app_context():
            renamed = User.query.filter_by(username='driver_one').first()
            assert [v.id for v in renamed.get_all_vehicles()] == [sample_vehicle.id]

    def test_rename_to_taken_username_is_refused(self, admin_client, test_user, admin_user, app):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': 'admin', 'email': 'test@example.com',
        }, follow_redirects=True)
        assert b'Username already exists' in response.data
        with app.app_context():
            assert User.query.filter_by(username='testuser').first() is not None

    def test_rename_taken_check_ignores_case(self, admin_client, test_user, admin_user, app):
        response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': 'ADMIN', 'email': 'test@example.com',
        }, follow_redirects=True)
        assert b'Username already exists' in response.data
        with app.app_context():
            assert User.query.filter_by(username='testuser').first() is not None

    def test_rename_to_blank_or_too_long_is_refused(self, admin_client, test_user, app):
        for bad in ('   ', 'x' * 65):
            response = admin_client.post(f'/auth/users/{test_user.id}/edit', data={
                'username': bad, 'email': 'test@example.com',
            }, follow_redirects=True)
            assert b'Username is required' in response.data
        with app.app_context():
            assert User.query.filter_by(username='testuser').first() is not None

    def test_changing_only_the_case_of_own_name_is_allowed(self, admin_client, test_user, app):
        admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'username': 'TestUser', 'email': 'test@example.com',
        })
        with app.app_context():
            assert User.query.filter_by(username='TestUser').first() is not None

    def test_admin_can_rename_themselves_and_stay_signed_in(self, admin_client, admin_user, app):
        response = admin_client.post(f'/auth/users/{admin_user.id}/edit', data={
            'username': 'boss', 'email': 'admin@example.com',
        }, follow_redirects=True)
        assert b'updated successfully' in response.data
        # Still signed in: a protected page loads instead of bouncing to login.
        assert admin_client.get('/auth/settings').status_code == 200
        with app.app_context():
            assert User.query.filter_by(username='boss').first() is not None

    def test_post_without_username_field_keeps_the_name(self, admin_client, test_user, app):
        admin_client.post(f'/auth/users/{test_user.id}/edit', data={
            'email': 'other@example.com',
        })
        with app.app_context():
            assert User.query.filter_by(username='testuser').first().email == 'other@example.com'

    def test_get_edit_user_non_admin_forbidden(self, auth_client, test_user):
        response = auth_client.get(f'/auth/users/{test_user.id}/edit', follow_redirects=True)
        assert response.status_code == 200
        assert b'Access denied' in response.data

    def test_get_edit_user_unauthenticated_redirects(self, client, test_user):
        response = client.get(f'/auth/users/{test_user.id}/edit')
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# About page version refresh (issue #348)
# ---------------------------------------------------------------------------

class TestAboutPageVersionRefresh:
    """Issue #348: clicking "Check Now" should refresh the displayed Current Version,
    not just report update status, without requiring a manual page reload."""

    def test_settings_page_has_targetable_current_version_element(self, auth_client):
        response = auth_client.get('/auth/settings')
        assert response.status_code == 200
        html = response.data.decode('utf-8')
        # The "Current Version" value needs an id so JS can update it in place.
        assert 'id="current-version-value"' in html
        assert 'About OdoDash' in html
        assert 'https://github.com/moshiur-hridoy/OdoDash' in html
        assert 'dannymcc/may' not in html

    def test_check_for_updates_script_refreshes_current_version_display(self, auth_client):
        response = auth_client.get('/auth/settings')
        assert response.status_code == 200
        html = response.data.decode('utf-8')
        idx = html.index('function checkForUpdates()')
        script = html[idx:idx + 2000]
        # The check-updates JSON response already includes current_version;
        # the handler must use it to refresh the on-page "Current Version" display.
        assert 'current-version-value' in script
        assert 'data.current_version' in script

    def test_check_updates_response_carries_display_version(self, auth_client, monkeypatch):
        """The page renders DISPLAY_VERSION, so the JSON must offer it too, or a dev
        build's "0.41.4-dev+abc1234" would be overwritten with a bare "0.41.4"."""
        class FakeResponse:
            status_code = 200

            @staticmethod
            def json():
                return {
                    'tag_name': 'v99.0.0',
                    'html_url': 'https://example.invalid/release',
                    'body': '',
                    'published_at': '2026-01-01T00:00:00Z',
                }

        monkeypatch.setattr('app.routes.auth.requests.get', lambda *a, **kw: FakeResponse())

        response = auth_client.get('/auth/check-updates')
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert data['display_version'] == DISPLAY_VERSION


class TestSidebarVersion:
    def test_sidebar_shows_current_version(self, auth_client):
        from config import DISPLAY_VERSION
        body = auth_client.get('/dashboard').get_data(as_text=True)
        assert 'v%s' % DISPLAY_VERSION in body

    def test_update_notice_hidden_from_non_admins(self, auth_client):
        assert 'id="update-notice"' not in auth_client.get('/dashboard').get_data(as_text=True)

    def test_update_notice_present_for_admins(self, admin_client):
        assert 'id="update-notice"' in admin_client.get('/dashboard').get_data(as_text=True)

    def test_update_check_can_be_switched_off(self, app, admin_client):
        app.config['CHECK_FOR_UPDATES'] = False
        try:
            assert 'id="update-notice"' not in admin_client.get('/dashboard').get_data(as_text=True)
        finally:
            app.config['CHECK_FOR_UPDATES'] = True


COOKIE_SETTINGS = ('SESSION_COOKIE_HTTPONLY', 'SESSION_COOKIE_SAMESITE',
                   'SESSION_COOKIE_SECURE', 'REMEMBER_COOKIE_HTTPONLY',
                   'REMEMBER_COOKIE_SAMESITE', 'REMEMBER_COOKIE_SECURE')


# Flask-Login 0.6.3 stamps the remember cookie with the naive-UTC clock
# Python 3.12 deprecates; the warning is the library's, not ours.
@pytest.mark.filterwarnings('ignore::DeprecationWarning:flask_login')
class TestLoginCookies:
    @pytest.fixture(autouse=True)
    def _production_cookie_settings(self, app):
        # The test config does not inherit config.Config, so apply the
        # production cookie settings explicitly.
        from config import Config
        for name in COOKIE_SETTINGS:
            app.config[name] = getattr(Config, name)

    def _cookie_headers(self, client):
        response = client.post('/auth/login', data={
            'username': 'testuser', 'password': 'TestPass123!', 'remember': 'on',
        })
        return [h for h in response.headers.getlist('Set-Cookie')]

    def test_session_and_remember_cookies_are_httponly_and_lax(self, client, test_user):
        cookies = self._cookie_headers(client)
        names = {c.split('=', 1)[0] for c in cookies}
        assert {'session', 'remember_token'} <= names
        for cookie in cookies:
            assert 'HttpOnly' in cookie
            assert 'SameSite=Lax' in cookie

    def test_secure_flag_is_opt_in(self, client, test_user):
        # Plain-HTTP home-network installs must keep working by default.
        assert all('Secure' not in c for c in self._cookie_headers(client))


class TestLoginThrottle:
    def _fail(self, client, username='testuser'):
        return client.post('/auth/login', data={'username': username, 'password': 'wrong-password'})

    def test_fifth_failure_locks_the_pair(self, client, test_user):
        for _ in range(5):
            assert self._fail(client).status_code == 200
        blocked = client.post('/auth/login', data={
            'username': 'testuser', 'password': 'TestPass123!'})
        # Even the right password is refused while locked.
        assert blocked.status_code == 429
        assert b'Too many failed sign-in attempts' in blocked.data

    def test_success_clears_earlier_failures(self, client, test_user):
        for _ in range(4):
            self._fail(client)
        ok = client.post('/auth/login', data={'username': 'testuser', 'password': 'TestPass123!'})
        assert ok.status_code == 302
        client.get('/auth/logout')
        for _ in range(4):
            assert self._fail(client).status_code == 200

    def test_username_case_does_not_dodge_the_lock(self, client, test_user):
        for name in ('testuser', 'TestUser', 'TESTUSER', 'testUser', 'Testuser'):
            self._fail(client, name)
        assert self._fail(client).status_code == 429

    def test_another_address_is_not_locked(self, client, test_user):
        for _ in range(5):
            self._fail(client)
        other = client.post('/auth/login', data={
            'username': 'testuser', 'password': 'TestPass123!'},
            environ_base={'REMOTE_ADDR': '10.0.0.9'})
        assert other.status_code == 302

    def test_public_demo_login_is_not_throttled(self, app, client, test_user):
        app.config['DEMO_MODE'] = True
        for _ in range(6):
            assert self._fail(client, 'demo').status_code == 200

    def test_failures_are_logged(self, app, client, test_user, caplog):
        # Flask's app logger does not propagate to root, so listen on it.
        app.logger.addHandler(caplog.handler)
        try:
            self._fail(client)
        finally:
            app.logger.removeHandler(caplog.handler)
        assert "Failed login for 'testuser' from 127.0.0.1" in caplog.text


class TestLoginThrottleWindow:
    def test_lock_lifts_when_the_window_passes(self):
        from app.security import LoginThrottle
        now = [1000.0]
        throttle = LoginThrottle(max_failures=3, window_seconds=60, clock=lambda: now[0])
        for _ in range(3):
            throttle.record_failure('a', 'ip')
            now[0] += 1
        # Oldest failure at 1000, now 1003: it ages out at 1060.
        assert throttle.retry_after('a', 'ip') == 57
        now[0] += 57
        assert throttle.retry_after('a', 'ip') == 0
