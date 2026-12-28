"""Notification service for sending reminders via various methods."""
import smtplib
import json
import socket
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from urllib.request import HTTPHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from app.models import AppSettings
from app.security import NotificationDestinationError, resolve_notification_url, validate_webhook_url
from app.services.errors import describe_error
from app.utils import utcnow


class _NotificationHTTPHandler(HTTPHandler, HTTPSHandler):
    """Resolve and validate each request, including requests created by redirects."""

    def __init__(self, **policy):
        super().__init__()
        self.policy = policy

    def default_open(self, req):
        # Run before urllib dispatches to any protocol handler.
        if req.type not in ('http', 'https'):
            raise NotificationDestinationError("URL must start with http:// or https://")

    def do_open(self, connection_class, req, **kwargs):
        addresses = resolve_notification_url(req.full_url, **self.policy)

        def connect_to_address(_original_address, timeout, _source_address):
            last_error = OSError('No notification address available')
            for family, socktype, protocol, _, address in addresses:
                try:
                    sock = socket.socket(family, socktype, protocol)
                except OSError as error:
                    last_error = error
                    continue
                try:
                    sock.settimeout(timeout)
                    sock.connect(address)
                    return sock
                except OSError as error:
                    sock.close()
                    last_error = error
            raise last_error

        def connection_for_host(host, **options):
            connection = connection_class(host, **options)
            # Pin only the socket address. HTTP Host, TLS SNI and certificate
            # verification still use the requested hostname.
            connection._create_connection = connect_to_address
            return connection

        return super().do_open(connection_for_host, req, **kwargs)


def urlopen(req, timeout=10, **policy):
    # A proxy could resolve the hostname independently of the validated connection.
    opener = build_opener(ProxyHandler({}), _NotificationHTTPHandler(**policy))
    return opener.open(req, timeout=timeout)


def _notification_error(error, destination):
    if isinstance(error, NotificationDestinationError):
        return str(error)
    return describe_error(error, destination)


# Discord refuses a message over 2000 characters.
CHAT_TEXT_LIMIT = 2000


def _with_chat_text(payload):
    """``payload`` plus the text fields chat webhooks read (#28).

    Discord reads only ``content`` and rejects anything else as an empty message.
    Slack, Mattermost and Rocket.Chat read ``text``; its bold is not Discord's,
    so it stays plain. Other receivers see two extra keys and ignore them. A
    payload that already carries either key is left as the caller wrote it.
    """
    if 'title' not in payload and 'message' not in payload:
        return payload
    title = payload.get('title') or ''
    message = payload.get('message') or ''
    return {
        'content': f"**{title}**\n{message}".strip()[:CHAT_TEXT_LIMIT],
        'text': f"{title}\n{message}".strip()[:CHAT_TEXT_LIMIT],
        **payload,
    }


class NotificationService:
    """Service for sending notifications through various channels."""

    @staticmethod
    def get_smtp_config():
        """Get SMTP configuration from app settings."""
        return {
            'host': AppSettings.get('smtp_host'),
            'port': int(AppSettings.get('smtp_port', '587')),
            'username': AppSettings.get('smtp_username'),
            'password': AppSettings.get('smtp_password'),
            'sender': AppSettings.get('smtp_sender'),
            'sender_name': AppSettings.get('smtp_sender_name', 'OdoDash'),
            'use_tls': AppSettings.get('smtp_tls', 'true') == 'true',
            'use_ssl': AppSettings.get('smtp_ssl', 'false') == 'true',
        }

    @staticmethod
    def send_email(to_email, subject, body, html_body=None):
        """Send an email using configured SMTP settings."""
        config = NotificationService.get_smtp_config()

        if not config['host'] or not config['username']:
            return False, "SMTP not configured"

        try:
            msg = MIMEMultipart('alternative')
            msg['Subject'] = subject
            msg['From'] = f"{config['sender_name']} <{config['sender']}>"
            msg['To'] = to_email

            # Attach plain text
            msg.attach(MIMEText(body, 'plain'))

            # Attach HTML if provided
            if html_body:
                msg.attach(MIMEText(html_body, 'html'))

            # Connect to SMTP server
            if config['use_ssl']:
                server = smtplib.SMTP_SSL(config['host'], config['port'])
            else:
                server = smtplib.SMTP(config['host'], config['port'])
                if config['use_tls']:
                    server.starttls()

            server.login(config['username'], config['password'])
            server.sendmail(config['sender'], to_email, msg.as_string())
            server.quit()

            return True, None
        except Exception as e:
            return False, describe_error(e, 'The mail server')

    @staticmethod
    def send_webhook(webhook_url, payload):
        """Send a notification via webhook (HTTP POST with JSON)."""
        if not webhook_url:
            return False, "Webhook URL not configured"

        is_valid, error = validate_webhook_url(webhook_url, resolve_hostname=False)
        if not is_valid:
            return False, error

        try:
            data = json.dumps(_with_chat_text(payload)).encode('utf-8')
            req = Request(webhook_url, data=data, headers={
                'Content-Type': 'application/json',
                'User-Agent': 'OdoDash/1.0'
            })
            with urlopen(req, timeout=10) as response:
                return True, None
        except Exception as e:
            return False, _notification_error(e, 'The webhook')

    @staticmethod
    def send_ntfy(topic, title, message, priority='default', token=None, *, allow_lan=False):
        """Send a notification via ntfy.sh or self-hosted ntfy server.

        ``token`` is an optional ntfy access token for self-hosted servers
        with authentication enabled (#90), sent as a Bearer header.
        """
        if not topic:
            return False, "ntfy topic not configured"

        # Never leak the access token over an unencrypted connection.
        if token and topic.startswith('http://'):
            return False, "Refusing to send the ntfy access token over plain HTTP - use an https:// server URL"

        try:
            # Determine URL - if it looks like a URL, use it directly
            if topic.startswith('http://') or topic.startswith('https://'):
                url = topic
            else:
                url = f"https://ntfy.sh/{topic}"

            data = message.encode('utf-8')
            headers = {
                'Title': title,
                'Priority': priority,
                'Tags': 'car',
                'User-Agent': 'OdoDash/1.0',
            }
            req = Request(url, data=data, headers=headers)
            if token:
                req.add_unredirected_header('Authorization', f'Bearer {token}')
            with urlopen(req, timeout=10, allow_lan=allow_lan, require_https=bool(token)):
                return True, None
        except Exception as e:
            return False, _notification_error(e, 'The ntfy server')

    @staticmethod
    def send_pushover(user_key, title, message, priority=0):
        """Send a notification via Pushover."""
        app_token = AppSettings.get('pushover_app_token')

        if not app_token:
            return False, "Pushover app token not configured by administrator"
        if not user_key:
            return False, "Pushover user key not configured"

        try:
            data = {
                'token': app_token,
                'user': user_key,
                'title': title,
                'message': message,
                'priority': priority,
            }
            encoded_data = json.dumps(data).encode('utf-8')
            req = Request(
                'https://api.pushover.net/1/messages.json',
                data=encoded_data,
                headers={'Content-Type': 'application/json'}
            )
            with urlopen(req, timeout=10) as response:
                return True, None
        except Exception as e:
            return False, _notification_error(e, 'Pushover')

    @staticmethod
    def send_gotify(server_url, token, title, message, priority=5, *, allow_lan=False):
        """Send a notification through a Gotify server (#28).

        Gotify always needs an application token, so a server on the public
        internet must be reached over https. A server on the home network may
        use plain http, which is how most installs start.
        """
        if not server_url:
            return False, "Gotify server address not configured"
        if not token:
            return False, "Gotify application token not configured"
        try:
            data = json.dumps({'title': title, 'message': message, 'priority': priority}).encode('utf-8')
            req = Request(server_url.rstrip('/') + '/message', data=data, headers={
                'Content-Type': 'application/json',
                'User-Agent': 'OdoDash/1.0',
            })
            req.add_unredirected_header('X-Gotify-Key', token)
            with urlopen(req, timeout=10, allow_lan=allow_lan, http_lan_only=True):
                return True, None
        except Exception as e:
            return False, _notification_error(e, 'The Gotify server')

    @staticmethod
    def send_notification(user, title, message, reminder=None):
        """
        Send a notification to a user using their preferred method.

        Args:
            user: User object with notification preferences
            title: Notification title
            message: Notification message body
            reminder: Optional Reminder object for additional context
        """
        method = user.notification_method or 'email'

        # Build payload for webhook
        payload = {
            'title': title,
            'message': message,
            'user_email': user.email,
            'timestamp': utcnow().isoformat(),
        }
        if reminder:
            payload.update({
                'reminder_id': reminder.id,
                'reminder_title': reminder.title,
                'vehicle_name': reminder.vehicle.name if reminder.vehicle else None,
                'due_date': reminder.due_date.isoformat() if reminder.due_date and reminder.has_date() else None,
                'due_odometer': reminder.due_odometer,
                'reminder_type': reminder.reminder_type,
            })

        if method == 'email':
            html_body = f"""
            <html>
            <body style="font-family: Arial, sans-serif; padding: 20px;">
                <h2 style="color: #0284c7;">{title}</h2>
                <p>{message}</p>
                {"<p><strong>Vehicle:</strong> " + reminder.vehicle.name + "</p>" if reminder and reminder.vehicle else ""}
                {"<p><strong>Due Date:</strong> " + reminder.due_date.strftime('%B %d, %Y') + "</p>" if reminder and reminder.due_date and reminder.has_date() else ""}
                <hr style="border: none; border-top: 1px solid #e5e7eb; margin: 20px 0;">
                <p style="color: #6b7280; font-size: 12px;">This notification was sent by OdoDash.</p>
            </body>
            </html>
            """
            return NotificationService.send_email(user.email, title, message, html_body)

        elif method == 'webhook':
            return NotificationService.send_webhook(user.webhook_url, payload)

        elif method == 'ntfy':
            return NotificationService.send_ntfy(
                user.ntfy_topic, title, message, token=user.ntfy_token, allow_lan=user.is_admin
            )

        elif method == 'pushover':
            return NotificationService.send_pushover(user.pushover_user_key, title, message)

        elif method == 'gotify':
            return NotificationService.send_gotify(
                user.gotify_url, user.gotify_token, title, message, allow_lan=user.is_admin
            )

        elif method == 'telegram':
            return NotificationService.send_telegram(user.telegram_chat_id, title, message)

        else:
            return False, f"Unknown notification method: {method}"

    @staticmethod
    def send_telegram(chat_id, title, message):
        """Send a notification to a linked Telegram chat via the bot."""
        from app.services import telegram_bot

        token = telegram_bot.get_token()
        if not token:
            return False, "Telegram bot not configured by administrator"
        if not chat_id:
            return False, "Telegram chat not linked"

        try:
            telegram_bot.api_call(token, 'sendMessage', chat_id=chat_id,
                                  text=f"{title}\n\n{message}")
            return True, None
        except telegram_bot.TelegramError as e:
            # Written in telegram_bot: Telegram's own description or a fixed phrase.
            return False, str(e)

    @staticmethod
    def send_test_notification(user):
        """Send a test notification to verify user's settings."""
        return NotificationService.send_notification(
            user,
            "Test Notification from OdoDash",
            "This is a test notification to verify your notification settings are working correctly.",
        )

    @staticmethod
    def test_smtp(config):
        """Test SMTP settings with the provided configuration."""
        try:
            if config.get('use_ssl') == 'true' or config.get('use_ssl') is True:
                server = smtplib.SMTP_SSL(config['host'], int(config['port']))
            else:
                server = smtplib.SMTP(config['host'], int(config['port']))
                if config.get('use_tls') == 'true' or config.get('use_tls') is True:
                    server.starttls()

            server.login(config['username'], config['password'])
            server.quit()
            return True, "SMTP connection successful"
        except Exception as e:
            return False, describe_error(e, 'The mail server')
