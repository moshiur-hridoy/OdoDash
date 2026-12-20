# Administration, Roles and API

[← Back to README](../README.md)

## Admin Settings

Administrators can configure:
- **SMTP Settings**: Email server for notifications
- **Pushover**: Application token for push notifications
- **DVLA API**: API key for UK vehicle lookups ([get one here](https://developer-portal.driver-vehicle-licensing.api.gov.uk/))
- **UK Fuel Prices**: live forecourt prices for saved stations (see below)
- **Chile Fuel Prices**: CNE station prices, with a free api.cne.cl account (see [Integrations](integrations.md#chile-fuel-prices-cne))
- **Branding**: Custom logo, app name, tagline, and primary color
  - Without a custom logo, the Home Screen / install icon is drawn in the primary color (with a dark mark in place of the white one if the color is very light), on iPhone and iPad (Safari's **Add to Home Screen**) and on Android (**Install app** or **Add to Home screen** in Chrome, Samsung Internet or Firefox).
  - After changing the color: on iPhone and iPad, remove OdoDash from the Home Screen and add it again; iOS keeps the icon it saved at install time. On Android, Chrome checks for changes about once a day when the installed app is opened and updates the icon on its own; depending on the Chrome version it may ask first, or offer **Review app update** in its menu. Removing and reinstalling works everywhere.
- **Scheduled Backups**: how often every account's full backup is made, and how many copies are kept (see [Scheduled Backups](usage.md#scheduled-backups))
- **User Management**: Create, edit, and manage user accounts, including each account's role

## Keeping an Instance Private

Anyone who can reach the login page can register while **Allow Registration** is on, and it is on by default. For a private instance, sign in as an administrator after the first login, open Settings → Users and turn **Allow Registration** off. The Register link disappears and the registration page refuses new accounts. You then add people yourself with Settings → Users → Add user. There is no environment variable for this; the choice is saved in the database.

## Deleting a User

An account can be deleted once no records belong to it. While it still owns a
vehicle or a fuel station, or has entries such as fill-ups or expenses on a
vehicle shared with it, **Delete** keeps the account and lists what is left.
Access to other people's vehicles does not count and is removed with the account.
Deleting an account also removes its scheduled backups.

## User Roles

Every account has a role, set by an administrator when the account is created
or from Settings → Users → Edit:

| Role | What the account can do |
| --- | --- |
| **Editor** | Full control of the vehicles and data the account can see. This is the default, and matches how OdoDash behaved before roles existed. |
| **Contributor** | Record fuel fill-ups and charging sessions. Everything else — expenses, maintenance, trips, reminders, vehicles — is read-only. Suited to drivers. |
| **Viewer** | See everything the account has access to, but change nothing. Suited to a vehicle owner who only wants the figures. |

Administrators always have full access whatever role is stored against them.
Roles decide what an account may *change*; what it can *see* is still governed
by vehicle ownership and sharing, so a driver only sees the vehicles shared
with them.

Roles apply everywhere, not just in the browser: the REST API and the Home
Assistant endpoints refuse writes the account's role does not cover, returning
`403` with a `permission_denied` code. Every account can still manage its own
settings, password, notifications and API key.

## API

OdoDash includes a REST API for automation and integrations:

```bash
# Generate an API key in Settings > API
curl -H "Authorization: ******" \
  http://localhost:5050/api/v1/vehicles
```

Vehicles, fuel logs, expenses, trips, and charging sessions can all be read and
created through the API. See the API documentation at `/api/docs` when logged in.
