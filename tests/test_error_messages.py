"""What a failed outside call says to the browser (CodeQL stack-trace-exposure).

The routes return these messages as they are, so they must not carry a host
name, a request URL or a token. The detail goes to the server log instead.
"""
import smtplib
import socket
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest
import requests

from app.services import telegram_bot
from app.services.errors import describe_error
from app.services.notifications import NotificationService

SECRET = 'db.internal.example:5432/bot123456:SECRET-TOKEN'


@pytest.mark.parametrize('exc, expected', [
    (smtplib.SMTPAuthenticationError(535, b'bad creds ' + SECRET.encode()), 'refused the username'),
    (socket.timeout(SECRET), 'timed out'),
    (requests.exceptions.Timeout(SECRET), 'timed out'),
    (requests.exceptions.ConnectionError(SECRET), 'Could not connect'),
    (URLError(SECRET), 'Could not connect'),
    (HTTPError('https://x.example/' + SECRET, 404, SECRET, {}, None), 'HTTP 404'),
    (smtplib.SMTPRecipientsRefused({SECRET: (550, b'no')}), 'refused the message'),
    (RuntimeError(SECRET), 'server log'),
])
def test_the_reason_is_short_and_leaks_nothing(exc, expected):
    message = describe_error(exc, 'The mail server')

    assert expected in message
    assert 'SECRET' not in message and 'internal' not in message


def test_the_exception_still_reaches_the_log(caplog):
    with caplog.at_level('WARNING'):
        describe_error(RuntimeError('db.internal.example'), 'The webhook')

    assert 'db.internal.example' in caplog.text


class TestServicesDoNotEchoExceptions:
    def test_email(self, app):
        config = dict(NotificationService.get_smtp_config(), host='smtp.internal.example', username='u')
        with patch.object(NotificationService, 'get_smtp_config', return_value=config), \
                patch('app.services.notifications.smtplib.SMTP', side_effect=OSError(SECRET)):
            ok, error = NotificationService.send_email('a@b.c', 's', 'b')

        assert ok is False and 'SECRET' not in error and 'internal' not in error

    def test_smtp_test_button(self, app):
        with patch('app.services.notifications.smtplib.SMTP', side_effect=OSError(SECRET)):
            ok, error = NotificationService.test_smtp(
                {'host': 'smtp.internal.example', 'port': '587', 'username': 'u', 'password': 'p'})

        assert ok is False and 'SECRET' not in error

    def test_ntfy(self, app):
        with patch('app.services.notifications.build_opener', side_effect=OSError(SECRET)):
            ok, error = NotificationService.send_ntfy('https://ntfy.example/topic', 'T', 'M')

        assert ok is False and 'SECRET' not in error

    def test_webhook(self, app):
        with patch('app.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 0))]), \
                patch('app.services.notifications.urlopen', side_effect=URLError(SECRET)):
            ok, error = NotificationService.send_webhook('https://hooks.example.com/x', {'a': 1})

        assert ok is False and 'SECRET' not in error

    def test_the_reminder_run_does_not_return_exception_text(self, app):
        from app.services import reminder_processor
        source = open(reminder_processor.__file__).read()

        assert 'str(e)' not in source


def test_a_telegram_outage_does_not_name_the_bot_token():
    url_with_token = 'https://api.telegram.org/bot123456:SECRET-TOKEN/sendMessage'
    with patch('app.services.telegram_bot.requests.post',
               side_effect=requests.exceptions.ConnectionError(url_with_token)):
        with pytest.raises(telegram_bot.TelegramError) as caught:
            telegram_bot.api_call('123456:SECRET-TOKEN', 'sendMessage', chat_id=1, text='x')

    assert 'SECRET' not in str(caught.value)
