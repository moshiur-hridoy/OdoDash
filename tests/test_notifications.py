"""Tests for the notification service (ntfy auth behaviour, #90)."""
from io import BytesIO
import socket
import ssl
from unittest.mock import MagicMock, patch

from urllib.error import URLError
from urllib.request import Request

import json
import pytest

from app.security import NotificationDestinationError
from app.services.notifications import NotificationService, urlopen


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
                'http://ntfy.lan/topic', 'Title', 'Message', allow_lan=True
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
                patch('app.services.notifications.socket.socket') as connect:
            success, error = NotificationService.send_webhook(
                'https://hooks.example.com/x', {'a': 1})
        assert success is False
        assert 'private or reserved' in error
        connect.assert_not_called()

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


def _response_socket(response=b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n'):
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(response)
    return sock


class TestOutboundChecks:
    def test_https_uses_the_checked_address_and_keeps_hostname_verification(self):
        address = ('93.184.216.34', 8443)
        sock = _response_socket()
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', address)]) as resolve, \
                patch('app.services.notifications.socket.socket', return_value=sock), \
                patch.object(ssl.SSLContext, 'wrap_socket', autospec=True, return_value=sock) as tls:
            with urlopen(Request('https://notifications.example:8443/topic')) as response:
                assert response.status == 200
        resolve.assert_called_once_with('notifications.example', 8443, type=socket.SOCK_STREAM)
        sock.connect.assert_called_once_with(address)
        assert tls.call_args.kwargs['server_hostname'] == 'notifications.example'
        assert tls.call_args.args[0].check_hostname is True
        assert b'Host: notifications.example:8443' in sock.sendall.call_args.args[0]

    def test_each_redirect_gets_its_own_checked_address(self, monkeypatch):
        monkeypatch.setenv('http_proxy', 'http://proxy.example:8080')
        first = ('93.184.216.34', 80)
        second = ('8.8.8.8', 80)
        redirect = _response_socket(
            b'HTTP/1.1 302 Found\r\nLocation: http://other.example/topic\r\nContent-Length: 0\r\n\r\n'
        )
        destination = _response_socket()
        with patch('app.security.socket.getaddrinfo', side_effect=[
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', first)],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', second)],
        ]) as resolve, patch('app.services.notifications.socket.socket', side_effect=[redirect, destination]):
            with urlopen(Request('http://notifications.example/topic')) as response:
                assert response.status == 200
        assert [call.args[0] for call in resolve.call_args_list] == ['notifications.example', 'other.example']
        redirect.connect.assert_called_once_with(first)
        destination.connect.assert_called_once_with(second)

    def test_a_redirect_to_a_private_destination_is_refused_by_default(self):
        first = ('93.184.216.34', 80)
        redirect = _response_socket(
            b'HTTP/1.1 302 Found\r\nLocation: http://notifications.lan/topic\r\nContent-Length: 0\r\n\r\n'
        )
        with patch('app.security.socket.getaddrinfo', side_effect=[
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', first)],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.168.1.20', 80))],
        ]), patch('app.services.notifications.socket.socket', return_value=redirect) as sockets:
            with pytest.raises(NotificationDestinationError, match='private'):
                urlopen(Request('http://notifications.example/topic'))
        assert sockets.call_count == 1

    def test_redirects_can_only_use_http_or_https(self):
        address = ('93.184.216.34', 80)
        redirect = _response_socket(
            b'HTTP/1.1 302 Found\r\nLocation: ftp://notifications.example/topic\r\nContent-Length: 0\r\n\r\n'
        )
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', address)]) as resolve, \
                patch('app.services.notifications.socket.socket', return_value=redirect):
            with pytest.raises(NotificationDestinationError, match='http:// or https://'):
                urlopen(Request('http://notifications.example/topic'))
        resolve.assert_called_once_with('notifications.example', 80, type=socket.SOCK_STREAM)

    def test_the_initial_url_can_only_use_http_or_https(self):
        with patch('app.services.notifications.socket.socket') as connect:
            with pytest.raises(NotificationDestinationError, match='http:// or https://'):
                urlopen(Request('ftp://notifications.example/topic'))
        connect.assert_not_called()

    def test_ntfy_cannot_follow_a_redirect_to_plain_http_with_a_token(self):
        address = ('93.184.216.34', 443)
        redirect = _response_socket(
            b'HTTP/1.1 302 Found\r\nLocation: http://notifications.example/topic\r\nContent-Length: 0\r\n\r\n'
        )
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', address)]) as resolve, \
                patch('app.services.notifications.socket.socket', return_value=redirect), \
                patch.object(ssl.SSLContext, 'wrap_socket', return_value=redirect):
            success, error = NotificationService.send_ntfy(
                'https://notifications.example/topic', 'T', 'M', token='tk_example'
            )
        assert success is False and 'plain HTTP' in error
        resolve.assert_called_once_with('notifications.example', 443, type=socket.SOCK_STREAM)

    @pytest.mark.parametrize('allow_lan', [False, True])
    def test_ntfy_on_the_home_network_requires_lan_permission(self, allow_lan):
        sock = _response_socket()
        with patch('app.services.notifications.socket.socket', return_value=sock) as connect:
            success, _ = NotificationService.send_ntfy(
                'http://192.168.1.20/topic', 'T', 'M', allow_lan=allow_lan
            )
        assert success is allow_lan
        assert connect.called is allow_lan


class TestSendGotify:
    def _send(self, url='https://gotify.example.com/', token='AbC123', **kwargs):
        with patch('app.services.notifications.urlopen') as mock_open:
            mock_open.return_value.__enter__.return_value = object()
            result = NotificationService.send_gotify(url, token, 'MOT due', 'Civic in 7 days', **kwargs)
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
        sock = _response_socket()
        with patch('app.services.notifications.socket.socket', return_value=sock):
            success, error = NotificationService.send_gotify(
                'http://192.168.1.20:8080', 'tok', 'T', 'M', allow_lan=True
            )

        assert success is True and error is None
        sock.connect.assert_called_once_with(('192.168.1.20', 8080))

    def test_refuses_the_token_over_plain_http_on_the_internet(self, app):
        with patch('app.services.notifications.socket.socket') as connect:
            success, error = NotificationService.send_gotify('http://8.8.8.8/', 'tok', 'T', 'M')

        assert success is False
        assert 'plain HTTP' in error
        connect.assert_not_called()

    def test_refuses_the_token_over_plain_http_on_cgnat(self):
        address = ('100.64.0.2', 80)
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', address)]), \
                patch('app.services.notifications.socket.socket') as connect:
            success, error = NotificationService.send_gotify(
                'http://gotify.example', 'tok', 'T', 'M', allow_lan=True
            )

        assert success is False
        assert 'plain HTTP' in error
        connect.assert_not_called()

    def test_cgnat_server_can_use_https(self):
        address = ('100.64.0.2', 443)
        sock = _response_socket()
        with patch('app.security.socket.getaddrinfo',
                   return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', address)]), \
                patch('app.services.notifications.socket.socket', return_value=sock), \
                patch.object(ssl.SSLContext, 'wrap_socket', return_value=sock):
            success, error = NotificationService.send_gotify(
                'https://gotify.example', 'tok', 'T', 'M', allow_lan=True
            )

        assert success is True and error is None
        sock.connect.assert_called_once_with(address)

    def test_needs_an_address_and_a_token(self, app):
        assert NotificationService.send_gotify('', 'tok', 'T', 'M')[0] is False
        assert NotificationService.send_gotify('https://g.example.com', '', 'T', 'M')[0] is False

    def test_will_not_call_this_server(self, app):
        with patch('app.services.notifications.socket.socket') as connect:
            success, _ = NotificationService.send_gotify('https://127.0.0.1:5050', 'tok', 'T', 'M')
        assert success is False
        connect.assert_not_called()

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
        send.assert_called_once_with('https://gotify.example.com', 'tok', 'T', 'M', allow_lan=False)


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
        assert send.call_args.kwargs == {'allow_lan': False}

    def test_the_test_button_allows_an_admin_to_use_a_lan_address(self, admin_client):
        with patch.object(NotificationService, 'send_gotify', return_value=(True, None)) as send:
            response = admin_client.post('/api/notifications/test', data={
                'notification_method': 'gotify', 'gotify_url': 'http://192.168.1.20', 'gotify_token': 'tok'})
        assert response.get_json() == {'success': True}
        assert send.call_args.kwargs == {'allow_lan': True}

    def test_the_test_button_asks_for_an_address(self, auth_client):
        response = auth_client.post('/api/notifications/test', data={'notification_method': 'gotify'})
        assert response.get_json()['success'] is False
