"""Optional OpenID Connect sign-in (#48).

Off unless OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET are all set, and
never in the public demo. Password login stays; this only adds a second way in.

An identity provider user is matched to an existing account by verified email.
The provider's stable ``sub`` is pinned on the account at the first SSO login,
so a later email change at the provider cannot reach somebody else's account.
No account is created unless OIDC_AUTO_CREATE is set, and then it is read-only.
"""
import re
import secrets

from authlib.integrations.flask_client import OAuth
from flask import current_app, url_for
from flask_babel import lazy_gettext as _l
from sqlalchemy import func

from app import db
from app.models import User, ROLE_VIEWER


class OidcError(Exception):
    """A sign-in that must be refused. str() is a translated message that is
    safe to show the user."""


def is_enabled():
    cfg = current_app.config
    if cfg.get('DEMO_MODE'):
        return False
    return bool(cfg.get('OIDC_ISSUER') and cfg.get('OIDC_CLIENT_ID') and cfg.get('OIDC_CLIENT_SECRET'))


def provider_name():
    return current_app.config.get('OIDC_PROVIDER_NAME') or 'SSO'


def get_client():
    """The Authlib client, registered once per app from the current config."""
    app = current_app._get_current_object()
    oauth = app.extensions.get('oidc_oauth')
    if oauth is None:
        oauth = OAuth(app)
        issuer = app.config['OIDC_ISSUER']
        oauth.register(
            name='oidc',
            client_id=app.config['OIDC_CLIENT_ID'],
            client_secret=app.config['OIDC_CLIENT_SECRET'],
            server_metadata_url=f'{issuer}/.well-known/openid-configuration',
            client_kwargs={
                'scope': app.config.get('OIDC_SCOPES') or 'openid email profile',
                # PKCE on top of state and nonce.
                'code_challenge_method': 'S256',
            },
        )
        app.extensions['oidc_oauth'] = oauth
    return oauth.oidc


def redirect_uri():
    """Where the provider sends the user back.

    OIDC_REDIRECT_URI wins, then APP_URL (set by the operator, so a forged Host
    header cannot redirect the code elsewhere), then the request itself.
    """
    cfg = current_app.config
    explicit = (cfg.get('OIDC_REDIRECT_URI') or '').strip()
    if explicit:
        return explicit
    path = url_for('auth.oidc_callback')
    base = (cfg.get('APP_URL') or '').strip().rstrip('/')
    if base.startswith(('http://', 'https://')):
        return base + path
    return url_for('auth.oidc_callback', _external=True)


def _truthy(value):
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes')
    return bool(value)


def read_claims(client, token):
    """The user's claims: the ID token's, topped up from the userinfo endpoint.

    Some providers (Authelia 4.39 and later) keep the email out of the ID token
    and serve it from userinfo only.
    """
    claims = dict(token.get('userinfo') or {})
    if claims.get('email'):
        return claims
    try:
        extra = dict(client.userinfo(token=token))
    except Exception:
        # An account that is already linked only needs the ID token's sub.
        if not claims.get('sub'):
            raise
        current_app.logger.warning('OIDC: could not read userinfo', exc_info=True)
        return claims
    # OpenID Connect Core 5.3.2: never use an answer about another subject.
    if claims.get('sub') and extra.get('sub') != claims['sub']:
        raise ValueError('userinfo sub does not match the ID token')
    claims.update(extra)
    return claims


def _unique_username(claims, email):
    base = (claims.get('preferred_username') or email.split('@')[0] or 'user').strip()
    base = re.sub(r'[^A-Za-z0-9_.-]', '', base)[:48] or 'user'
    name, n = base, 1
    while User.query.filter(func.lower(User.username) == name.lower()).first():
        n += 1
        name = f'{base}{n}'
    return name


def resolve_user(claims):
    """Return the account for these ID-token claims, or raise OidcError."""
    sub = str(claims.get('sub') or '').strip()
    email = str(claims.get('email') or '').strip()
    if not sub:
        raise OidcError(_l('The sign-in provider did not return a user id.'))

    # A returning user is found by the pinned id, whatever the email says now.
    user = User.query.filter_by(oidc_sub=sub).first()
    if user:
        return user

    if not email:
        raise OidcError(_l('The sign-in provider did not return an email address.'))
    # When the provider says nothing about verification, trust its email;
    # when it says the email is unverified, refuse.
    if 'email_verified' in claims and not _truthy(claims['email_verified']):
        raise OidcError(_l('Your email address is not verified at the sign-in provider.'))

    user = User.query.filter(func.lower(User.email) == email.lower()).first()
    if user:
        if user.oidc_sub and user.oidc_sub != sub:
            raise OidcError(_l('This account is linked to a different sign-in identity.'))
        user.oidc_sub = sub
        db.session.commit()
        return user

    if not current_app.config.get('OIDC_AUTO_CREATE'):
        raise OidcError(_l('No account matches this email address. Ask an administrator to create one.'))

    user = User(username=_unique_username(claims, email), email=email, role=ROLE_VIEWER, oidc_sub=sub)
    # The account has no password of its own; a random one keeps the column
    # filled and cannot be guessed. A password reset can still set a real one.
    user.set_password(secrets.token_urlsafe(32))
    db.session.add(user)
    db.session.commit()
    return user
