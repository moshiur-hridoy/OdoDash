"""Short, safe wording for a failed call to an outside service.

An exception's own text can carry a host name, a port, a request URL or a
library's internals, and the routes hand these messages straight back to the
browser. ``describe_error`` gives the person a reason they can act on and keeps
the exception itself in the server log, where an admin can read it.
"""
import logging
import smtplib
import socket
import ssl
from urllib.error import HTTPError, URLError

import requests

logger = logging.getLogger(__name__)


def describe_error(exc, what='The request'):
    """A one-line reason for ``exc``, safe to show; ``exc`` itself is logged.

    ``what`` names the thing that failed, e.g. "The mail server".
    """
    logger.warning('%s failed: %s: %s', what, type(exc).__name__, exc)

    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return f'{what} refused the username or password'
    if isinstance(exc, (socket.timeout, TimeoutError, requests.exceptions.Timeout)):
        return f'{what} timed out'
    if isinstance(exc, ssl.SSLError) or isinstance(exc, requests.exceptions.SSLError):
        return f'{what} could not set up a secure connection'
    if isinstance(exc, (HTTPError, requests.exceptions.HTTPError)):
        code = getattr(exc, 'code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
        return f'{what} answered with an error (HTTP {code})' if code else f'{what} answered with an error'
    if isinstance(exc, smtplib.SMTPException):
        return f'{what} refused the message'
    if isinstance(exc, (URLError, OSError, requests.exceptions.ConnectionError)):
        return f'Could not connect. {what} may be down or the address may be wrong'
    return f'{what} failed. The server log has the details'
