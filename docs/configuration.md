# Configuration

[← Back to README](../README.md)

Copy `.env.example` to `.env` and configure:

```bash
# Secret key for session encryption (optional)
SECRET_KEY=your-secure-random-string

# Database location (optional, defaults to SQLite in the app's data folder)
# Note the slashes: sqlite:///path is relative, sqlite:////path is absolute.
DATABASE_URL=sqlite:////srv/may/data/may.db
# PostgreSQL is also supported:
# DATABASE_URL=******host:5432/may

# Upload folder for attachments (optional)
UPLOAD_FOLDER=/srv/may/data/uploads
```

If you don't set `SECRET_KEY`, OdoDash generates one on first start and saves it to
`.secret_key` in its data folder, so logins survive restarts. Set it yourself if
you'd rather manage the key, or if you run more than one instance behind a load
balancer and want them to share sessions.

The supplied `docker-compose.yml` passes `SECRET_KEY` through from `.env` next to
it, and passes an empty value when you haven't set one, in which case OdoDash
generates and keeps its own key. An example value such as
`change-me-in-production` or `your-secure-random-string` is never used: OdoDash
logs a warning, ignores it and generates a key instead, because anyone can look
those up. Use your own long random string, for example the output of
`openssl rand -hex 32`.

The `.env` file must sit next to `config.py` in the application directory, and
it is read when OdoDash starts. Variables set in the real environment take
precedence over `.env`.

Under Docker Compose, `.env` is only used for `${VAR}` substitution in
`docker-compose.yml` (for example `SECRET_KEY`). `DATABASE_URL` and
`UPLOAD_FOLDER` are set in the compose `environment:` block, so changing them
in `.env` has no effect — edit `docker-compose.yml` instead.

### Environment Variables

With Docker, set these in the `environment:` block of your compose file (or your
container manager). The single sign-on settings are listed under
[Single sign-on](#single-sign-on-openid-connect) below.

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | Session encryption key | Generated on first start and saved to `data/.secret_key` |
| `DATABASE_URL` | Database connection string (SQLite or PostgreSQL) | SQLite at `data/may.db` inside the application directory (`/app/data/may.db` in Docker) |
| `UPLOAD_FOLDER` | Path for file uploads | `data/uploads` inside the application directory (`/app/data/uploads` in Docker) |
| `BACKUP_FOLDER` | Path for [scheduled backups](usage.md#scheduled-backups) | `data/backups` inside the application directory (`/app/data/backups` in Docker) |
| `APP_URL` | Public address of this instance, for example `https://cars.example.com`. Password reset emails link to it. Set it if you use email password resets; without it the link is built from the address the request arrived on, which anyone who can reach the app can forge | Not set |
| `ADMIN_USERNAME` | Username of the admin account created on first start. Ignored once any account exists | `admin` |
| `ADMIN_EMAIL` | Email of that first admin account | `admin@example.com` |
| `ADMIN_PASSWORD` | Password of that first admin account | A random one, printed once in the log |
| `DEMO_MODE` | Run as a [public demo](demo.md): sample data, a shared `demo` / `demo` login, account and integration changes refused. Never turn it on for an instance with your own data | `false` |
| `PUID` | User ID the container runs as (linuxserver.io convention) | `1000` |
| `PGID` | Group ID the container runs as (linuxserver.io convention) | `1000` |
| `CHECK_FOR_UPDATES` | Let the sidebar ask GitHub for a newer release and show admins an update notice. Set to `false` to stop that request | `true` |
| `COOKIE_SECURE` | Send the login cookies only over HTTPS. Set to `true` when OdoDash is only reached through HTTPS (for example behind Caddy); leave it off if you open it over plain HTTP, or you will not stay signed in | `false` |
| `TAILWIND_ASSET_URL` | Local Tailwind Play CDN JS path | `/static/vendor/tailwindcss.js` |
| `TAILWIND_CDN_URL` | Tailwind CDN fallback URL | `https://cdn.tailwindcss.com` |
| `HTMX_ASSET_URL` | Local HTMX path | `/static/vendor/htmx.min.js` |
| `HTMX_CDN_URL` | HTMX CDN URL | `https://unpkg.com/htmx.org@1.9.10` |
| `FLATPICKR_JS_ASSET_URL` | Local date picker script path | `/static/vendor/flatpickr.min.js` |
| `FLATPICKR_JS_CDN_URL` | Date picker script CDN fallback | `https://cdn.jsdelivr.net/npm/flatpickr@4.6.13/dist/flatpickr.min.js` |
| `FLATPICKR_CSS_ASSET_URL` | Local date picker stylesheet path | `/static/vendor/flatpickr.min.css` |
| `FLATPICKR_CSS_CDN_URL` | Date picker stylesheet CDN fallback | `https://cdn.jsdelivr.net/npm/flatpickr@4.6.13/dist/flatpickr.min.css` |
| `RELEASE_CHANNEL` | Set to `dev` to mark the version number as a development build | `stable` |
| `FLASK_DEBUG` | Debug mode for the development server (`python run.py`) only. Never turn it on where others can reach the app | `false` |

### Single sign-on (OpenID Connect)

OdoDash can add a **Sign in with …** button next to the password form. It is
off unless `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are all set,
and it never replaces password login. Any standard OpenID Connect provider
works (Pocket ID, Authelia, Authentik, Keycloak, Google, and so on). One
provider can be configured per instance. It is switched off in the public demo.

#### Callback URL

Register this address at your provider as the redirect (callback) URL, with your
own OdoDash address in front:

```
https://cars.example.com/auth/oidc/callback
```

Set `APP_URL` to that public address when OdoDash sits behind a reverse proxy.
The callback is built from it, so the provider always sends people back to the
right host and scheme.

Use `https`. Many providers, Pocket ID among them, refuse a plain `http`
callback unless the host is `localhost`, and sign-in then fails with "Single
sign-on failed".

#### Settings

| Variable | Description | Default |
|----------|-------------|---------|
| `OIDC_ISSUER` | The provider's address, for example `https://auth.example.com`. OdoDash reads `<issuer>/.well-known/openid-configuration` | Not set (off) |
| `OIDC_CLIENT_ID` | Client ID from the provider | Not set |
| `OIDC_CLIENT_SECRET` | Client secret from the provider. Keep it in the environment, not in a file in the repository | Not set |
| `OIDC_SCOPES` | Scopes to request. `email` is required | `openid email profile` |
| `OIDC_PROVIDER_NAME` | Name on the button ("Sign in with Pocket ID") | `SSO` |
| `OIDC_REDIRECT_URI` | Full callback address, if it cannot be worked out from `APP_URL` | Not set |
| `OIDC_LINK_BY_EMAIL` | Set to `true` to attach a sign-in to the account with the same email, without connecting it from Settings first. See the warning below | `false` |
| `OIDC_AUTO_CREATE` | Set to `true` to create a read-only account for a verified email that has none yet | `false` |

**Connecting an account.** Sign in with your password once, open **Settings →
Account & Security** and press **Connect**. The provider's stable user id
(`sub`) is saved on your account, and from then on the sign-in button brings you
there, whatever email either side holds. **Disconnect** removes it again. An
identity belongs to one account at a time.

**Matching by email** is off by default. OdoDash does not verify the addresses
people type, so with it on, someone who registers your address first would
receive your first sign-in in an account whose password they know. Turn
`OIDC_LINK_BY_EMAIL` on only if registration is closed and you trust everyone
with an account, and the provider does not let people claim addresses they do not
own: an email the provider marks as unverified is refused, but one it says nothing
about is accepted.

Nobody is created by default. With `OIDC_AUTO_CREATE=true`, an email that no
account uses, and that the provider does not mark as unverified, gets a new
read-only account with a random password.

A connection belongs to one provider. After changing `OIDC_ISSUER`, everyone
connects again from Settings (**Disconnect**, then **Connect**).

Usernames and passwords, API keys and the Home Assistant key keep working as
before, and signing out only signs out of OdoDash.

Use an `https` issuer: the client secret and the tokens travel to the addresses
it publishes, and over plain `http` anyone on the network path can read them.

Matching by email and creating accounts are refused with "Your email address is
not verified at the sign-in provider" when the provider reports the email as
unverified. Connecting from Settings does not look at the email.

**Example: Pocket ID.** In Pocket ID create an OIDC client of the confidential
kind with the callback `https://cars.example.com/auth/oidc/callback`, and limit
which user groups may use it. Then give OdoDash:

```yaml
environment:
  - APP_URL=https://cars.example.com
  - OIDC_ISSUER=https://auth.example.com
  - OIDC_CLIENT_ID=<client id>
  - OIDC_CLIENT_SECRET=<client secret>
  - OIDC_PROVIDER_NAME=Pocket ID
```

Then each person connects their account from Settings, once.

By default, Tailwind loads from `app/static/vendor/tailwindcss.js` and falls back to the CDN URL if the local asset is missing.
