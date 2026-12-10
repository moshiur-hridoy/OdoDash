"""Tests for the notification service (ntfy auth behaviour, #90)."""
from unittest.mock import patch

from urllib.error import URLError

import json
import pytest

from app.services.notifications import NotificationService, _CheckedRedirects


class TestSendNtfy:
    def test_refuses_token_over_plain_http(self, app):
        """An access token must never be sent over an unencrypted connection."""
        success, error = NotificationService.send_ntfy(
            'http://ntfy.example.com/topic', 'Title', 'Message', token='tk_secret'
        )
        assert success is False
        assert 'plain HTTP' in error

    def test_plain_http_without_token_still_allowed(self, app):
        """Existing tokenless self-hosted HTTP setups keep working."""
        with patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_ntfy(
                'http://ntfy.lan/topic', 'Title', 'Message'
            )
        assert success is True
        req = mock_open.call_args[0][0]
        assert not req.has_header('Authorization')

    def test_token_sent_as_bearer_over_https(self, app):
        with patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_ntfy(
                'https://ntfy.example.com/topic', 'Title', 'Message', token='tk_secret'
            )
        assert success is True
        req = mock_open.call_args[0][0]
        assert req.get_header('Authorization') == 'Bearer tk_secret'

    def test_bare_topic_gets_no_header_without_token(self, app):
        with patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_ntfy(
                'my-topic', 'Title', 'Message'
            )
        assert success is True
        req = mock_open.call_args[0][0]
        assert req.full_url == 'https://ntfy.sh/my-topic'


class TestSendTelegram:
    def test_needs_bot_token(self, app):
        success, error = NotificationService.send_telegram('123', 'Title', 'Message')
        assert success is False
        assert 'not configured' in error

    def test_needs_linked_chat(self, app):
        with patch('app.services.telegram_bot.get_token', return_value='tok'):
            success, error = NotificationService.send_telegram(None, 'Title', 'Message')
        assert success is False
        assert 'not linked' in error

    def test_sends_message_to_chat(self, app):
        with patch('app.services.telegram_bot.get_token', return_value='tok'), \
                patch('app.services.telegram_bot.api_call') as api_call:
            success, error = NotificationService.send_telegram('123', 'Title', 'Message')
        assert success is True
        api_call.assert_called_once_with('tok', 'sendMessage', chat_id='123',
                                         text='Title\n\nMessage')

    def test_telegram_error_is_reported(self, app):
        from app.services.telegram_bot import TelegramError
        with patch('app.services.telegram_bot.get_token', return_value='tok'), \
                patch('app.services.telegram_bot.api_call', side_effect=TelegramError('blocked')):
            success, error = NotificationService.send_telegram('123', 'Title', 'Message')
        assert success is False
        assert error == 'blocked'


class TestSendWebhook:
    def test_refuses_a_name_that_now_resolves_to_a_private_address(self, app):
        """The address is checked again at send time, not only when it was saved."""
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(2, 1, 6, '', ('10.1.2.3', 0))]), \
                patch('app.services.notifications.urlopen') as mock_open:
            success, error = NotificationService.send_webhook(
                'https://hooks.example.com/x', {'a': 1})
        assert success is False
        assert 'private or reserved' in error
        mock_open.assert_not_called()

    def test_sends_to_a_public_address(self, app):
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(2, 1, 6, '', ('93.184.216.34', 0))]), \
                patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_webhook(
                'https://hooks.example.com/x', {'a': 1})
        assert success is True
        mock_open.assert_called_once()


class TestWebhookChatText:
    """Discord and Slack webhooks read content / text, not title / message (#28)."""

    @staticmethod
    def _sent(payload):
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(2, 1, 6, '', ('93.184.216.34', 0))]), \
                patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_webhook('https://hooks.example.com/x', payload)
        assert success is True, error
        return json.loads(mock_open.call_args.args[0].data)

    def test_discord_gets_content_and_slack_gets_text(self, app):
        sent = self._sent({'title': 'MOT due', 'message': 'Civic is due in 7 days'})

        assert sent['content'] == '**MOT due**\nCivic is due in 7 days'
        assert sent['text'] == 'MOT due\nCivic is due in 7 days'

    def test_the_existing_fields_are_still_sent(self, app):
        sent = self._sent({'title': 'T', 'message': 'M', 'user_email': 'a@b.c', 'test': True})

        assert (sent['title'], sent['message'], sent['user_email'], sent['test']) == ('T', 'M', 'a@b.c', True)

    def test_a_key_the_caller_set_is_kept(self, app):
        sent = self._sent({'title': 'T', 'message': 'M', 'content': 'mine'})

        assert sent['content'] == 'mine'

    def test_a_long_message_stays_within_discords_limit(self, app):
        sent = self._sent({'title': 'T', 'message': 'x' * 5000})

        assert len(sent['content']) == 2000 and len(sent['text']) == 2000

    def test_a_payload_with_no_text_is_sent_as_it_is(self, app):
        assert self._sent({'a': 1}) == {'a': 1}


class TestOutboundChecks:
    def test_ntfy_will_not_call_the_cloud_metadata_address(self, app):
        with patch('app.services.notifications.build_opener') as opener:
            success, error = NotificationService.send_ntfy(
                'http://169.254.169.254/latest/meta-data/', 'T', 'M')
        assert success is False
        opener.assert_not_called()

    def test_ntfy_will_not_call_this_server(self, app):
        with patch('app.services.notifications.build_opener') as opener:
            success, _ = NotificationService.send_ntfy('http://127.0.0.1:5050/x', 'T', 'M')
        assert success is False
        opener.assert_not_called()

    def test_ntfy_on_the_home_network_still_works(self, app):
        with patch('app.services.notifications.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = object()
            success, error = NotificationService.send_ntfy('http://192.168.1.20/topic', 'T', 'M')
        assert success is True and error is None

    def test_a_redirect_to_the_metadata_address_is_refused(self):
        handler = _CheckedRedirects(allow_lan=True)
        with pytest.raises(URLError):
            handler.redirect_request(None, None, 302, 'Found', {}, 'http://169.254.169.254/x')

    def test_a_redirect_to_a_private_address_is_refused_for_a_webhook_only(self):
        with pytest.raises(URLError):
            _CheckedRedirects(allow_lan=False).redirect_request(
                None, None, 302, 'Found', {}, 'http://192.168.1.5/x')


class TestSendGotify:
    def _send(self, url='https://gotify.example.com/', token='AbC123'):
        with patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            result = NotificationService.send_gotify(url, token, 'MOT due', 'Civic in 7 days')
        return result, mock_open

    def test_posts_to_the_message_endpoint_with_the_token_in_a_header(self, app):
        (success, error), mock_open = self._send()

        assert success is True and error is None
        req = mock_open.call_args[0][0]
        assert req.full_url == 'https://gotify.example.com/message'
        assert req.get_header('X-gotify-key') == 'AbC123'
        assert 'AbC123' not in req.full_url
        assert json.loads(req.data) == {'title': 'MOT due', 'message': 'Civic in 7 days', 'priority': 5}

    def test_a_server_on_the_home_network_may_use_plain_http(self, app):
        (success, error), mock_open = self._send(url='http://192.168.1.20:8080')

        assert success is True
        assert mock_open.call_args[0][0].full_url == 'http://192.168.1.20:8080/message'

    def test_refuses_the_token_over_plain_http_on_the_internet(self, app):
        (success, error), mock_open = self._send(url='http://8.8.8.8/')

        assert success is False
        assert 'plain HTTP' in error
        mock_open.assert_not_called()

    def test_needs_an_address_and_a_token(self, app):
        assert NotificationService.send_gotify('', 'tok', 'T', 'M')[0] is False
        assert NotificationService.send_gotify('https://g.example.com', '', 'T', 'M')[0] is False

    def test_will_not_call_this_server(self, app):
        with patch('app.services.notifications.build_opener') as opener:
            success, _ = NotificationService.send_gotify('https://127.0.0.1:5050', 'tok', 'T', 'M')
        assert success is False
        opener.assert_not_called()

    def test_a_failure_is_reported_without_the_address_or_token(self, app):
        with patch('app.services.notifications.urlopen', side_effect=URLError('boom gotify.example.com')):
            success, error = NotificationService.send_gotify('https://gotify.example.com', 'secret-tok', 'T', 'M')
        assert success is False
        assert 'secret-tok' not in error and 'gotify.example.com' not in error

    def test_is_used_when_it_is_the_chosen_method(self, app, test_user):
        test_user.notification_method = 'gotify'
        test_user.gotify_url = 'https://gotify.example.com'
        test_user.gotify_token = 'tok'
        with patch.object(NotificationService, 'send_gotify', return_value=(True, None)) as send:
            result = NotificationService.send_notification(test_user, 'T', 'M')
        assert result == (True, None)
        send.assert_called_once_with('https://gotify.example.com', 'tok', 'T', 'M')


class TestGotifySettings:
    def test_saving_keeps_the_token_when_the_box_is_left_blank(self, auth_client, test_user, app):
        auth_client.post('/auth/notifications', data={
            'notification_method': 'gotify', 'gotify_url': ' https://g.example.com ', 'gotify_token': 'tok1'})
        auth_client.post('/auth/notifications', data={
            'notification_method': 'gotify', 'gotify_url': 'https://g.example.com', 'gotify_token': ''})
        with app.app_context():
            from app.models import User
            from app import db
            user = db.session.get(User, test_user.id)
            assert (user.gotify_url, user.gotify_token) == ('https://g.example.com', 'tok1')

    def test_the_token_can_be_removed(self, auth_client, test_user, app):
        auth_client.post('/auth/notifications', data={'gotify_url': 'https://g.example.com', 'gotify_token': 'tok1'})
        auth_client.post('/auth/notifications', data={'gotify_url': 'https://g.example.com', 'clear_gotify_token': 'on'})
        with app.app_context():
            from app.models import User
            from app import db
            assert db.session.get(User, test_user.id).gotify_token is None

    def test_the_settings_page_never_prints_the_token(self, auth_client):
        auth_client.post('/auth/notifications', data={'gotify_url': 'https://g.example.com', 'gotify_token': 'tok-visible-check'})
        page = auth_client.get('/auth/settings').get_data(as_text=True)
        assert 'tok-visible-check' not in page
        assert 'id="notification-gotify"' in page

    def test_the_test_button_uses_the_typed_values(self, auth_client):
        with patch.object(NotificationService, 'send_gotify', return_value=(True, None)) as send:
            response = auth_client.post('/api/notifications/test', data={
                'notification_method': 'gotify', 'gotify_url': 'https://g.example.com', 'gotify_token': 'tok'})
        assert response.get_json() == {'success': True}
        assert send.call_args[0][:2] == ('https://g.example.com', 'tok')

    def test_the_test_button_asks_for_an_address(self, auth_client):
        response = auth_client.post('/api/notifications/test', data={'notification_method': 'gotify'})
        assert response.get_json()['success'] is False
