"""Optional OpenID Connect sign-in (#48). The identity provider is mocked."""
import pytest
from authlib.integrations.base_client.errors import MismatchingStateError

from app import db
from app.models import User, ROLE_VIEWER, ROLE_EDITOR
from app.services import oidc


class FakeClient:
    """Stands in for the Authlib client: no network, claims chosen by the test."""

    def __init__(self, claims=None, error=None):
        self.claims = claims
        self.error = error
        self.redirect_to = None

    def authorize_redirect(self, uri):
        from flask import redirect
        self.redirect_to = uri
        return redirect('https://idp.example/authorize?state=link-state')

    def authorize_access_token(self):
        if self.error:
            raise self.error
        return {'userinfo': self.claims}

    def userinfo(self, token=None):
        return self.claims


@pytest.fixture
def oidc_on(app):
    app.config.update(
        OIDC_ISSUER='https://idp.example',
        OIDC_CLIENT_ID='client-id',
        OIDC_CLIENT_SECRET='client-secret',
        OIDC_PROVIDER_NAME='Pocket ID',
        OIDC_AUTO_CREATE=False,
        # Most tests below are about email matching, which is opt-in.
        OIDC_LINK_BY_EMAIL=True,
    )
    return app


def use_client(monkeypatch, **kwargs):
    fake = FakeClient(**kwargs)
    monkeypatch.setattr(oidc, 'get_client', lambda: fake)
    return fake


def signed_in_id(client):
    with client.session_transaction() as sess:
        value = sess.get('_user_id')
    # The cookie holds '<id>:<session token>' (see User.get_id).
    return value.split(':')[0] if value else None


def claims(**overrides):
    base = {'sub': 'sub-1', 'email': 'test@example.com', 'email_verified': True,
            'preferred_username': 'tester'}
    base.update(overrides)
    return base


class TestOffByDefault:
    def test_routes_are_404(self, client):
        assert client.get('/auth/oidc/login').status_code == 404
        assert client.get('/auth/oidc/callback').status_code == 404

    def test_login_page_has_no_button(self, client):
        assert b'/auth/oidc/login' not in client.get('/auth/login').data

    def test_partial_config_stays_off(self, app, client):
        app.config.update(OIDC_ISSUER='https://idp.example', OIDC_CLIENT_ID='x', OIDC_CLIENT_SECRET='')
        assert client.get('/auth/oidc/login').status_code == 404

    def test_demo_mode_disables_it(self, oidc_on, client):
        oidc_on.config['DEMO_MODE'] = True
        assert client.get('/auth/oidc/login').status_code == 404
        assert b'/auth/oidc/login' not in client.get('/auth/login').data


class TestLoginPage:
    def test_button_shows_with_provider_name(self, oidc_on, client):
        page = client.get('/auth/login').data
        assert b'/auth/oidc/login' in page
        assert b'Pocket ID' in page
        assert b'name="password"' in page  # password login is still there

    def test_login_redirects_to_provider(self, oidc_on, client, monkeypatch):
        fake = use_client(monkeypatch)
        response = client.get('/auth/oidc/login')
        assert response.status_code == 302
        assert response.headers['Location'].startswith('https://idp.example/')
        assert fake.redirect_to.endswith('/auth/oidc/callback')


class TestRedirectUri:
    def test_app_url_wins_over_request_host(self, oidc_on):
        oidc_on.config['APP_URL'] = 'https://cars.example.com'
        with oidc_on.test_request_context('/'):
            assert oidc.redirect_uri() == 'https://cars.example.com/auth/oidc/callback'

    def test_explicit_uri_wins(self, oidc_on):
        oidc_on.config['OIDC_REDIRECT_URI'] = 'https://other.example/cb'
        with oidc_on.test_request_context('/'):
            assert oidc.redirect_uri() == 'https://other.example/cb'

    def test_client_uses_pkce_and_discovery(self, oidc_on, provider):
        with oidc_on.test_request_context('/'):
            client = oidc.get_client()
        assert client.client_kwargs['code_challenge_method'] == 'S256'
        registry = oidc_on.extensions['oidc_oauth']._registry['oidc'][1]
        assert registry['server_metadata_url'] == 'https://idp.example/.well-known/openid-configuration'


class TestCallback:
    def test_matches_by_email_and_pins_sub(self, oidc_on, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims(email='TEST@Example.com'))
        response = client.get('/auth/oidc/callback')
        assert response.status_code == 302
        assert signed_in_id(client) is not None
        assert db.session.get(User, test_user.id).oidc_sub == oidc.identity_key('sub-1')

    def test_returning_user_found_by_sub_after_email_change(self, oidc_on, client, test_user, monkeypatch):
        test_user.oidc_sub = oidc.identity_key('sub-1')
        db.session.commit()
        use_client(monkeypatch, claims=claims(email='new-address@example.com'))
        client.get('/auth/oidc/callback')
        assert str(test_user.id) == signed_in_id(client)

    def test_other_identity_cannot_take_a_pinned_account(self, oidc_on, client, test_user, monkeypatch):
        test_user.oidc_sub = 'someone-else'
        db.session.commit()
        use_client(monkeypatch, claims=claims())
        response = client.get('/auth/oidc/callback', follow_redirects=True)
        assert signed_in_id(client) is None
        assert b'linked to a different sign-in identity' in response.data

    def test_unknown_email_refused(self, oidc_on, client, monkeypatch):
        use_client(monkeypatch, claims=claims(email='nobody@example.com'))
        response = client.get('/auth/oidc/callback', follow_redirects=True)
        assert signed_in_id(client) is None
        assert b'No account matches this email' in response.data
        assert User.query.filter_by(email='nobody@example.com').first() is None

    @pytest.mark.parametrize('flag', [False, 'false', 'no', 0])
    def test_unverified_email_refused(self, oidc_on, client, test_user, monkeypatch, flag):
        use_client(monkeypatch, claims=claims(email_verified=flag))
        client.get('/auth/oidc/callback')
        assert signed_in_id(client) is None
        assert db.session.get(User, test_user.id).oidc_sub is None

    def test_missing_verified_claim_is_accepted(self, oidc_on, client, test_user, monkeypatch):
        data = claims()
        del data['email_verified']
        use_client(monkeypatch, claims=data)
        client.get('/auth/oidc/callback')
        assert str(test_user.id) == signed_in_id(client)

    def test_missing_email_refused(self, oidc_on, client, monkeypatch):
        use_client(monkeypatch, claims={'sub': 'sub-9'})
        client.get('/auth/oidc/callback')
        assert signed_in_id(client) is None

    def test_matching_by_display_name_never_happens(self, oidc_on, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims(email='other@example.com', preferred_username='testuser',
                                              name='testuser'))
        client.get('/auth/oidc/callback')
        assert signed_in_id(client) is None

    def test_bad_state_is_a_clean_failure(self, oidc_on, client, monkeypatch):
        use_client(monkeypatch, error=MismatchingStateError())
        response = client.get('/auth/oidc/callback', follow_redirects=True)
        assert signed_in_id(client) is None
        assert b'Single sign-on failed' in response.data

    def test_safe_next_is_kept_and_external_dropped(self, oidc_on, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims())
        client.get('/auth/oidc/login?next=/fuel/')
        assert client.get('/auth/oidc/callback').headers['Location'].endswith('/fuel/')
        client.get('/auth/logout')
        client.get('/auth/oidc/login?next=https://evil.example/')
        location = client.get('/auth/oidc/callback').headers['Location']
        assert 'evil.example' not in location

    def test_malformed_return_address_falls_back_after_oidc(self, oidc_on, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims())
        client.get('/auth/oidc/login', query_string={'next': '/broken\\path'})
        response = client.get('/auth/oidc/callback')
        assert response.status_code == 302
        assert response.headers['Location'] == '/dashboard'
        assert signed_in_id(client) == str(test_user.id)


class TestAutoCreate:
    def test_off_by_default(self, oidc_on, client, monkeypatch):
        use_client(monkeypatch, claims=claims(email='new@example.com', sub='sub-new'))
        client.get('/auth/oidc/callback')
        assert User.query.filter_by(email='new@example.com').first() is None

    def test_creates_a_read_only_account(self, oidc_on, client, monkeypatch):
        oidc_on.config['OIDC_AUTO_CREATE'] = True
        use_client(monkeypatch, claims=claims(email='new@example.com', sub='sub-new',
                                              preferred_username='newbie'))
        client.get('/auth/oidc/callback')
        user = User.query.filter_by(email='new@example.com').first()
        assert user is not None and signed_in_id(client) == str(user.id)
        assert user.role == ROLE_VIEWER and user.role != ROLE_EDITOR
        assert not user.is_admin
        assert user.oidc_sub == oidc.identity_key('sub-new')
        assert user.username == 'newbie'

    def test_username_collision_gets_a_suffix(self, oidc_on, client, test_user, monkeypatch):
        oidc_on.config['OIDC_AUTO_CREATE'] = True
        use_client(monkeypatch, claims=claims(email='new@example.com', sub='sub-new',
                                              preferred_username='testuser'))
        client.get('/auth/oidc/callback')
        assert User.query.filter_by(email='new@example.com').first().username == 'testuser2'

    def test_unverified_email_never_creates(self, oidc_on, client, monkeypatch):
        oidc_on.config['OIDC_AUTO_CREATE'] = True
        use_client(monkeypatch, claims=claims(email='new@example.com', email_verified=False))
        client.get('/auth/oidc/callback')
        assert User.query.filter_by(email='new@example.com').first() is None


# ---------------------------------------------------------------------------
# End to end through Authlib itself: a fake provider answers discovery, the
# key set and the token request, so state, nonce, PKCE and the ID token
# signature are really checked.
# ---------------------------------------------------------------------------

import json
import time
from urllib.parse import urlparse, parse_qs

import requests
from joserfc import jwt
from joserfc.jwk import RSAKey

ISSUER = 'https://idp.example'


class FakeProvider:
    def __init__(self):
        self.issuer = ISSUER
        self.key = RSAKey.generate_key(2048, parameters={'kid': 'k1'})
        self.token_requests = []
        self.sign_with = self.key
        self.nonce = None
        self.email = 'test@example.com'
        # Authelia 4.39+ leaves the email out of the ID token.
        self.email_in_id_token = True
        self.userinfo_sub = 'sub-1'
        self.userinfo_down = False

    def id_token(self, client_id='client-id', nonce=None, aud=None):
        now = int(time.time())
        payload = {'iss': self.issuer, 'sub': 'sub-1', 'aud': aud or client_id, 'iat': now, 'exp': now + 300,
                   'nonce': nonce or self.nonce, 'preferred_username': 'tester'}
        if self.email_in_id_token:
            payload.update(email=self.email, email_verified=True)
        return jwt.encode({'alg': 'RS256', 'kid': 'k1'}, payload, self.sign_with)

    def handle(self, session, method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.headers['Content-Type'] = 'application/json'
        if url.endswith('/.well-known/openid-configuration'):
            body = {'issuer': self.issuer, 'authorization_endpoint': ISSUER + '/authorize',
                    'token_endpoint': ISSUER + '/token', 'jwks_uri': ISSUER + '/jwks',
                    'userinfo_endpoint': ISSUER + '/userinfo',
                    'id_token_signing_alg_values_supported': ['RS256']}
        elif url.endswith('/jwks'):
            body = {'keys': [self.key.as_dict(private=False)]}
        elif url.endswith('/token'):
            self.token_requests.append(kwargs.get('data'))
            body = {'access_token': 'at', 'token_type': 'Bearer', 'expires_in': 300,
                    'id_token': self.id_token()}
        elif url.endswith('/userinfo'):
            if self.userinfo_down:
                response.status_code = 500
                body = {}
            else:
                body = {'sub': self.userinfo_sub, 'email': self.email, 'email_verified': True}
        else:
            raise AssertionError('unexpected request to ' + url)
        response._content = json.dumps(body).encode()
        return response


@pytest.fixture
def provider(oidc_on, monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(requests.Session, 'request', lambda self, method, url, **kw: fake.handle(self, method, url, **kw))
    return fake


def start(client):
    """Begin sign-in and return the query the provider was sent."""
    location = client.get('/auth/oidc/login').headers['Location']
    assert location.startswith(ISSUER + '/authorize')
    return {k: v[0] for k, v in parse_qs(urlparse(location).query).items()}


class TestFullFlow:
    @pytest.mark.parametrize('configured, published', [
        (ISSUER + '/', ISSUER + '/'),  # Authentik (#99)
        (ISSUER, ISSUER + '/'),
        (ISSUER + '/', ISSUER),
    ])
    def test_trailing_slash_does_not_matter(self, provider, client, test_user, configured, published):
        client.application.config['OIDC_ISSUER'] = configured
        provider.issuer = published
        query = start(client)
        provider.nonce = query['nonce']
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': query['state']})
        assert signed_in_id(client) == str(test_user.id)
        registry = client.application.extensions['oidc_oauth']._registry['oidc'][1]
        assert registry['issuer'] == published
        assert registry['server_metadata_url'] == ISSUER + '/.well-known/openid-configuration'

    def test_a_different_issuer_is_not_adopted(self, provider, client):
        provider.issuer = 'https://other.example'
        client.get('/auth/oidc/login')
        registry = client.application.extensions['oidc_oauth']._registry['oidc'][1]
        assert registry['issuer'] == ISSUER

    def test_sign_in_succeeds_and_sends_state_nonce_and_pkce(self, provider, client, test_user):
        query = start(client)
        assert query['response_type'] == 'code'
        assert query['code_challenge_method'] == 'S256' and query['code_challenge']
        assert query['state'] and query['nonce']
        provider.nonce = query['nonce']

        response = client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': query['state']})
        assert response.status_code == 302
        assert signed_in_id(client) == str(test_user.id)
        # The code verifier went to the token endpoint, and the callback is the registered one.
        sent = provider.token_requests[0]
        assert 'code_verifier=' in sent if isinstance(sent, str) else sent.get('code_verifier')

    def test_wrong_state_is_refused(self, provider, client, test_user):
        query = start(client)
        provider.nonce = query['nonce']
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': 'forged'})
        assert signed_in_id(client) is None

    def test_wrong_nonce_is_refused(self, provider, client, test_user):
        query = start(client)
        provider.nonce = 'not-the-nonce'
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': query['state']})
        assert signed_in_id(client) is None

    def test_token_signed_with_another_key_is_refused(self, provider, client, test_user):
        query = start(client)
        provider.nonce = query['nonce']
        provider.sign_with = RSAKey.generate_key(2048, parameters={'kid': 'k1'})
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': query['state']})
        assert signed_in_id(client) is None

    def test_callback_without_starting_is_refused(self, provider, client, test_user):
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': 'x'})
        assert signed_in_id(client) is None


class TestEmailOnlyAtUserinfo:
    def sign_in(self, provider, client):
        query = start(client)
        provider.nonce = query['nonce']
        provider.email_in_id_token = False
        client.get('/auth/oidc/callback', query_string={'code': 'abc', 'state': query['state']})
        return signed_in_id(client)

    def test_first_sign_in_reads_the_email_from_userinfo(self, provider, client, test_user):
        assert self.sign_in(provider, client) == str(test_user.id)
        assert db.session.get(User, test_user.id).oidc_sub == oidc.identity_key('sub-1')

    def test_userinfo_about_someone_else_is_refused(self, provider, client, test_user):
        provider.userinfo_sub = 'sub-2'
        assert self.sign_in(provider, client) is None
        assert db.session.get(User, test_user.id).oidc_sub is None

    def test_linked_account_signs_in_when_userinfo_is_down(self, provider, client, test_user):
        test_user.oidc_sub = oidc.identity_key('sub-1')
        db.session.commit()
        provider.userinfo_down = True
        assert self.sign_in(provider, client) == str(test_user.id)


ANSWER = '/auth/oidc/callback?state=link-state'


class TestConnectFromSettings:
    """Without OIDC_LINK_BY_EMAIL, an identity is only attached by its owner."""

    @pytest.fixture(autouse=True)
    def default_matching(self, oidc_on):
        oidc_on.config['OIDC_LINK_BY_EMAIL'] = False

    def sign_in_as(self, client, user):
        with client.session_transaction() as sess:
            sess['_user_id'] = user.get_id()
            sess['_fresh'] = True

    def test_matching_email_alone_does_not_sign_in(self, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims())
        response = client.get('/auth/oidc/callback', follow_redirects=True)
        assert signed_in_id(client) is None
        assert b'not connected to an account yet' in response.data
        assert db.session.get(User, test_user.id).oidc_sub is None

    def test_connect_then_sign_in_whatever_the_email(self, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims(email='other@elsewhere.example', email_verified=False))
        self.sign_in_as(client, test_user)
        client.post('/auth/oidc/link')
        response = client.get(ANSWER)
        assert response.headers['Location'].endswith('/auth/settings#account')
        assert db.session.get(User, test_user.id).oidc_sub == oidc.identity_key('sub-1')
        client.get('/auth/logout')
        client.get('/auth/oidc/callback')
        assert signed_in_id(client) == str(test_user.id)

    def test_identity_of_another_account_cannot_be_connected(self, client, test_user, admin_user, monkeypatch):
        admin_user.oidc_sub = oidc.identity_key('sub-1')
        db.session.commit()
        use_client(monkeypatch, claims=claims())
        self.sign_in_as(client, test_user)
        client.post('/auth/oidc/link')
        client.get(ANSWER)
        assert db.session.get(User, test_user.id).oidc_sub is None
        assert signed_in_id(client) == str(test_user.id)

    def test_connect_is_dropped_if_someone_else_signs_in_meanwhile(self, client, test_user, admin_user, monkeypatch):
        use_client(monkeypatch, claims=claims())
        self.sign_in_as(client, test_user)
        client.post('/auth/oidc/link')
        client.get('/auth/logout')
        self.sign_in_as(client, admin_user)
        client.get(ANSWER)
        assert db.session.get(User, test_user.id).oidc_sub is None
        assert db.session.get(User, admin_user.id).oidc_sub is None

    def test_answer_to_another_sign_in_does_not_connect(self, client, test_user, monkeypatch):
        use_client(monkeypatch, claims=claims())
        self.sign_in_as(client, test_user)
        client.post('/auth/oidc/link')
        client.get('/auth/oidc/callback?state=some-other-tab')
        assert db.session.get(User, test_user.id).oidc_sub is None
        client.get(ANSWER)
        assert db.session.get(User, test_user.id).oidc_sub == oidc.identity_key('sub-1')

    def test_link_does_not_follow_a_change_of_provider(self, oidc_on, client, test_user, monkeypatch):
        test_user.oidc_sub = oidc.identity_key('sub-1')
        db.session.commit()
        oidc_on.config['OIDC_ISSUER'] = 'https://another-idp.example'
        use_client(monkeypatch, claims=claims())
        client.get('/auth/oidc/callback')
        assert signed_in_id(client) is None

    def test_trailing_slash_is_still_the_same_provider(self, oidc_on):
        before = oidc.identity_key('sub-1')
        oidc_on.config['OIDC_ISSUER'] = oidc_on.config['OIDC_ISSUER'].rstrip('/') + '/'
        assert oidc.identity_key('sub-1') == before

    def test_read_only_account_can_connect_and_disconnect(self, client, test_user, monkeypatch):
        test_user.role = ROLE_VIEWER
        db.session.commit()
        use_client(monkeypatch, claims=claims())
        self.sign_in_as(client, test_user)
        client.post('/auth/oidc/link')
        client.get(ANSWER)
        assert db.session.get(User, test_user.id).oidc_sub == oidc.identity_key('sub-1')
        client.post('/auth/oidc/unlink')
        assert db.session.get(User, test_user.id).oidc_sub is None

    def test_settings_offers_connect_or_disconnect(self, client, test_user):
        self.sign_in_as(client, test_user)
        assert b'/auth/oidc/link' in client.get('/auth/settings').data
        test_user.oidc_sub = oidc.identity_key('sub-1')
        db.session.commit()
        assert b'/auth/oidc/unlink' in client.get('/auth/settings').data

    def test_link_needs_a_signed_in_user(self, client, monkeypatch):
        use_client(monkeypatch, claims=claims())
        assert '/auth/login' in client.post('/auth/oidc/link').headers['Location']
