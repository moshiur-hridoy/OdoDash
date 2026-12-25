import os
from pathlib import Path

from dotenv import load_dotenv

basedir = Path(__file__).parent.absolute()

# Load the .env file sitting next to this module before anything reads the
# environment (#297). Values already present in the real environment win, so
# Docker deployments that set these via compose are unaffected.
load_dotenv(basedir / '.env')


APP_VERSION = '0.59.0'
RELEASE_CHANNEL = os.environ.get('RELEASE_CHANNEL', 'stable')
GIT_SHA = os.environ.get('GIT_SHA', '')[:7]  # Short SHA
GITHUB_REPO = 'moshiur-hridoy/OdoDash'
# The sidebar asks GitHub whether a newer release exists. Set to false to keep
# the instance from making that outbound request.
CHECK_FOR_UPDATES = os.environ.get('CHECK_FOR_UPDATES', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
TAILWIND_ASSET_URL = os.environ.get('TAILWIND_ASSET_URL', '/static/vendor/tailwindcss.js')
TAILWIND_CDN_URL = os.environ.get('TAILWIND_CDN_URL', 'https://cdn.tailwindcss.com')
HTMX_ASSET_URL = os.environ.get('HTMX_ASSET_URL', '/static/vendor/htmx.min.js')
HTMX_CDN_URL = os.environ.get('HTMX_CDN_URL', 'https://unpkg.com/htmx.org@1.9.10')
FLATPICKR_JS_ASSET_URL = os.environ.get('FLATPICKR_JS_ASSET_URL', '/static/vendor/flatpickr.min.js')
FLATPICKR_JS_CDN_URL = os.environ.get('FLATPICKR_JS_CDN_URL', 'https://cdn.jsdelivr.net/npm/flatpickr@4.6.13/dist/flatpickr.min.js')
FLATPICKR_CSS_ASSET_URL = os.environ.get('FLATPICKR_CSS_ASSET_URL', '/static/vendor/flatpickr.min.css')
FLATPICKR_CSS_CDN_URL = os.environ.get('FLATPICKR_CSS_CDN_URL', 'https://cdn.jsdelivr.net/npm/flatpickr@4.6.13/dist/flatpickr.min.css')

# Build display version (e.g., "0.5.0" for stable, "0.5.0-dev+abc1234" for dev)
if RELEASE_CHANNEL == 'dev' and GIT_SHA:
    DISPLAY_VERSION = f"{APP_VERSION}-dev+{GIT_SHA}"
elif RELEASE_CHANNEL == 'dev':
    DISPLAY_VERSION = f"{APP_VERSION}-dev"
else:
    DISPLAY_VERSION = APP_VERSION


SECRET_KEY_FILE = basedir / 'data' / '.secret_key'


def _read_secret_key(path):
    """The key held in ``path``: the empty string if the file holds no key,
    None if there is no reading it at all (it is missing, it belongs to
    another user, it is a directory)."""
    try:
        return path.read_text().strip()
    except OSError:
        return None


# Example values that shipped in docker-compose.yml, .env.example and the docs.
# Anyone can read them, so a key signed with one is no key at all.
PLACEHOLDER_SECRET_KEYS = frozenset({
    'change-me-in-production',
    'change-me-in-staging',
    'your-secret-key',
    'your-secret-key-here',
    'your-secure-random-string',
})


def _secret_key_from_environment():
    """The SECRET_KEY the operator set, or None if there is no usable one.

    An empty value counts as unset, and so does a placeholder copied from an
    example file: it is ignored with a warning so OdoDash falls back to its own
    generated key instead of signing sessions with a publicly known string.
    """
    key = (os.environ.get('SECRET_KEY') or '').strip()
    if not key:
        return None
    if key.lower() in PLACEHOLDER_SECRET_KEYS:
        import warnings
        warnings.warn(
            f"SECRET_KEY is set to the example value {key!r}, which anyone can "
            "look up, so it is being ignored and a generated key is used "
            "instead. Set SECRET_KEY to your own long random string, for "
            "example the output of: openssl rand -hex 32",
            RuntimeWarning
        )
        return None
    return key


def _warn_secret_key_not_saved(path):
    import warnings
    warnings.warn(
        "SECRET_KEY environment variable not set and the generated key "
        f"could not be saved to {path}. Sessions will not persist across "
        "restarts, and will break between worker processes. "
        "Set SECRET_KEY for production.",
        RuntimeWarning
    )


def _claim_empty_secret_key(path, key):
    """Write ``key`` into an existing but empty key file.

    The write goes to a temporary file that is then renamed over the empty
    one, so a worker reading the file while this happens sees either nothing
    or a whole key, never half of one. What is returned is the key on disk
    afterwards rather than the one just written, so a worker repairing the
    file a moment behind another falls in behind it. Two workers repairing it
    in the very same instant can still end up with a key each until the next
    restart, when both read the one that survived — a good deal better than
    the empty file everyone falls back from for good.
    """
    tmp_path = path.with_name(f'{path.name}.{os.getpid()}')
    try:
        fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, key.encode())
        finally:
            os.close(fd)
        os.replace(tmp_path, path)
    except OSError:
        _warn_secret_key_not_saved(path)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return key
    return _read_secret_key(path) or key


def _load_or_create_secret_key(path=SECRET_KEY_FILE):
    """Return a session-signing key, generating and persisting one if needed.

    A generated key has to be stable across processes as well as restarts:
    gunicorn runs several workers, each importing this module separately, so a
    key held only in memory differs per worker. A session cookie signed by one
    worker then fails validation on another and the user is bounced back to
    the login page on the next request (#317), or a form they have just filled
    in is refused with "The CSRF session token is missing" (#315). Keeping the
    key in a file under the data directory gives every worker the same key,
    and sessions survive a restart too.

    If the file cannot be written (a read-only filesystem, say) this falls
    back to the previous behaviour: an in-memory key, with a warning.
    """
    import secrets

    key = _read_secret_key(path)
    if key:
        return key

    key = secrets.token_hex(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Exclusive create so two workers booting together cannot clobber
            # each other's key; the loser reads the winner's instead.
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            existing = _read_secret_key(path)
            if existing:
                return existing
            if existing is None:
                # Something is at that path that we cannot read — a file
                # belonging to another user, or a directory. It may well hold
                # the key the other workers are using, so leave it be and warn
                # rather than write over it.
                raise
            # The file is there but holds no key — a container killed between
            # creating it and writing to it, a full disk, or someone who made
            # the file by hand meaning to fill it in later. Nothing repairs it
            # on a later boot, so left alone every worker would keep falling
            # back to a key of its own and sessions would keep breaking
            # between them (#315). Claim the empty file instead.
            return _claim_empty_secret_key(path, key)
        try:
            os.write(fd, key.encode())
        finally:
            os.close(fd)
    except OSError:
        _warn_secret_key_not_saved(path)
    return key


class Config:
    APP_VERSION = APP_VERSION
    DISPLAY_VERSION = DISPLAY_VERSION
    RELEASE_CHANNEL = RELEASE_CHANNEL
    GIT_SHA = GIT_SHA
    GITHUB_REPO = GITHUB_REPO
    CHECK_FOR_UPDATES = CHECK_FOR_UPDATES
    TAILWIND_ASSET_URL = TAILWIND_ASSET_URL
    TAILWIND_CDN_URL = TAILWIND_CDN_URL
    HTMX_ASSET_URL = HTMX_ASSET_URL
    HTMX_CDN_URL = HTMX_CDN_URL
    FLATPICKR_JS_ASSET_URL = FLATPICKR_JS_ASSET_URL
    FLATPICKR_JS_CDN_URL = FLATPICKR_JS_CDN_URL
    FLATPICKR_CSS_ASSET_URL = FLATPICKR_CSS_ASSET_URL
    FLATPICKR_CSS_CDN_URL = FLATPICKR_CSS_CDN_URL
    SECRET_KEY = _secret_key_from_environment() or _load_or_create_secret_key()
    _database_url = os.environ.get('DATABASE_URL') or f'sqlite:///{basedir}/data/may.db'
    # SQLAlchemy 2.x dropped the legacy 'postgres://' scheme still emitted by
    # some hosting providers; normalise it so those URLs keep working (#239).
    if _database_url.startswith('postgres://'):
        _database_url = _database_url.replace('postgres://', 'postgresql://', 1)
    # SQLAlchemy 2.1 maps a bare 'postgresql://' to the psycopg 3 driver, but
    # the image ships psycopg2, so such URLs failed at startup with
    # "No module named 'psycopg'". Pin the driver we install; a URL that
    # already names a driver ('postgresql+psycopg://') is left alone.
    if _database_url.startswith('postgresql://'):
        _database_url = _database_url.replace('postgresql://', 'postgresql+psycopg2://', 1)
    SQLALCHEMY_DATABASE_URI = _database_url
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.environ.get('UPLOAD_FOLDER') or str(basedir / 'data' / 'uploads')
    MAX_CONTENT_LENGTH = 300 * 1024 * 1024  # 300MB max upload
    # Scheduled backups (#29). No route serves this folder directly.
    BACKUP_FOLDER = os.environ.get('BACKUP_FOLDER') or str(basedir / 'data' / 'backups')
    # Public address of this instance (https://cars.example.com). Password reset
    # links are built from it rather than from the request's Host header.
    APP_URL = os.environ.get('APP_URL', '').strip().rstrip('/')

    # Optional OpenID Connect sign-in (#48). Off unless the issuer, client id
    # and client secret are all set; password login is never replaced. The
    # secret only ever comes from the environment.
    OIDC_ISSUER = os.environ.get('OIDC_ISSUER', '').strip().rstrip('/')
    OIDC_CLIENT_ID = os.environ.get('OIDC_CLIENT_ID', '').strip()
    OIDC_CLIENT_SECRET = os.environ.get('OIDC_CLIENT_SECRET', '').strip()
    OIDC_SCOPES = os.environ.get('OIDC_SCOPES', '').strip() or 'openid email profile'
    OIDC_PROVIDER_NAME = os.environ.get('OIDC_PROVIDER_NAME', '').strip() or 'SSO'
    # Leave empty to build the callback from APP_URL (or the request).
    OIDC_REDIRECT_URI = os.environ.get('OIDC_REDIRECT_URI', '').strip()
    # Attach a sign-in to the account with the same verified email. Off by
    # default: OdoDash does not check the addresses people type, so otherwise
    # each person connects their own account from Settings.
    OIDC_LINK_BY_EMAIL = os.environ.get('OIDC_LINK_BY_EMAIL', '').strip().lower() in ('1', 'true', 'yes', 'on')
    # Create a read-only account for a verified email that has none yet.
    OIDC_AUTO_CREATE = os.environ.get('OIDC_AUTO_CREATE', '').strip().lower() in ('1', 'true', 'yes', 'on')

    # Session and "remember me" cookies: never readable from JavaScript, and
    # not sent on cross-site subrequests (form posts, images, iframes), which
    # blunts CSRF and login-state probing. Lax still sends them when a user
    # follows a link into the app. Secure is opt-in because many instances
    # are reached over plain HTTP on a home network; set COOKIE_SECURE=true
    # when the app is only served over HTTPS.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = REMEMBER_COOKIE_SECURE = (
        os.environ.get('COOKIE_SECURE', '').strip().lower() in ('1', 'true', 'yes', 'on'))
    # Public demo instance: seeds sample data under a shared demo/demo login
    # and refuses account, admin and outbound-integration changes (app/demo.py).
    DEMO_MODE = os.environ.get('DEMO_MODE', '').strip().lower() in ('1', 'true', 'yes', 'on')
