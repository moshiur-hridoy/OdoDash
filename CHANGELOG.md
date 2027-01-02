# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This file starts at 0.28.0. Notes for earlier releases are on the
[GitHub releases page](https://github.com/dannymcc/may/releases).

## [Unreleased]

## [0.60.1] - 2027-01-02

### Security

- Password reset by email now needs `APP_URL`. Before, without it the emailed link took its address from the request, so someone who knew an account's email could send that person a genuine reset link pointing at their own site. **If you use email password resets and have not set `APP_URL`, set it**: until then the "Forgot password?" link is hidden and no reset email is sent. Reported by @p-w (GHSA-c4ff-5g3g-fp4p).

## [0.60.0] - 2027-01-02

### Security

- Tessie can only be used by an administrator, on vehicles an administrator owns. Before, any account could reach cars on the administrator's Tessie account, including charging locations. Reported by @ooclaar (GHSA-jw4g-9757-wq8f). Vehicles owned by other accounts no longer sync with Tessie, and charging sessions they already imported are not removed.

### Added

- Tags on fuel logs, to record what a fill-up was for: Vacation, Business, Yosemite 2026, or any name you choose, several per fill-up (#88). Type them comma-separated on the fuel form or tap one already used on your vehicles; the fuel list shows them beside each fill-up. On a shared vehicle everyone sees the same tags, and anyone who can edit the fill-up can change them. Full backups include tags, and a restore brings them back. New tables `tags` and `fuel_log_tags`; `tags` is not fuel-specific, so other records can be tagged later.
- A **Tag** filter on the fuel list, with **No tags** for fill-ups that have none (#88). Its filtered total answers "what did this trip cost in fuel?", and it combines with the vehicle, station and year filters. Bulk edit can add a tag to many fill-ups at once or remove one, leaving their other tags alone.
- Tags in the REST API and exports (#88). Fuel logs from `/api/v1` list their `tags`, and creating or updating one accepts a list of names; an update that leaves `tags` out keeps them. `fuel_logs.csv` gains a `tags` column at the end, separated by commas, and the JSON export lists them on each fill-up.

### Changed

- The vehicle form now shows **Tank Capacity** in your account's volume unit (`L`, `gal`, or `US gal`), switches to **Battery Capacity (kWh)** for electric vehicles, offers **Secondary Tank Capacity** when both fuel selectors use liquid/gaseous fuels (such as Petrol + Mid-grade petrol, Petrol + LPG, or Diesel + AdBlue), offers **Secondary Battery Capacity (kWh)** when both fuel selectors are electric/hybrid (e.g. a hybrid or EV carrying an auxiliary power station), places each capacity input beneath its matching fuel selector, and offers both tank and battery capacity for hybrids and plug-in hybrids. **Run the database migration on upgrade**: it adds `secondary_tank_capacity` and `secondary_battery_capacity` to vehicles.

### Fixed

- Single sign-on works with providers whose issuer ends in a slash, such as Authentik (#99).
- The fuel log form calculates a missing volume from the unit price and total cost, including any per-unit discount.
- Annual Mileage uses odometer readings from fuel logs, trips, charging sessions, and expenses through today (#94).
- The calendar feed no longer fails when a maintenance schedule has a due date, and event details now show real line breaks instead of `\n` (#93).

## [0.59.1] - 2026-12-28

### Security

- Fixed server-side request forgery (SSRF) in HTTP notifications. Connections use verified destination addresses on every request and redirect. Only admins can send ntfy or Gotify notifications to private network addresses. Gotify requires HTTPS on shared CGNAT addresses. Reported by @ucsurf.
- Fixed an open redirect after password and single sign-on logins. Invalid or external return addresses now lead to the user's configured start page. Reported by @dutchteaa.

## [0.59.0] - 2026-12-24

### Security

- Only the account that added a fuel station, or an admin, can now edit, favourite or delete it. Before, any account allowed to change stations could do this to another account's station by its address. Everyone can still see and use every station. Reported by @Hatim-Bousseta (GHSA-qcrh-rhw2-ppf4).

### Added

- The Home Screen and install icon follows Branding → Primary Color, on iOS and Android. Without an uploaded logo, the iPhone touch icon and the web app manifest's icons are PNGs drawn in the chosen colour (`/app-icon-<size>.png`), and the manifest's `theme_color` matches it. On very light colours, where a white mark would fall below 3:1 contrast, the mark is drawn dark instead. The manifest is now served from `/manifest.webmanifest` with an explicit `id` of `/`, the identity browsers already gave it, so existing installs carry over; the old `/static/manifest.json` URL serves the same branded manifest for installs that keep checking it. Previously iOS got an SVG touch icon, which it does not use, and every instance installed with the default blue icon. On iOS an icon already on the Home Screen keeps its old colour until it is removed and added again; Chrome for Android updates installed apps on its own after its next daily manifest check.

### Fixed

- Schema recovery during startup no longer self-deadlocks on PostgreSQL when adding columns or indexes: `_run_schema_migrations` now reflects the schema on its active migration transaction connection rather than borrowing a second pooled connection.
- Container `HEALTHCHECK` now passes `timeout=5` to `urllib.request.urlopen()` so stalled `/health` checks terminate instead of accumulating orphaned `python` processes.

## [0.58.0] - 2026-12-16

### Added

- Optional single sign-on with OpenID Connect (#48). Set `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` and the login page gets a **Sign in with …** button for Pocket ID, Authelia, Authentik, Keycloak or any other standard provider. It is off by default and password login is unchanged. Each person connects their account once under Settings → Account & Security; `OIDC_LINK_BY_EMAIL=true` matches accounts by email instead (an address the provider marks as unverified is refused), only for instances where registration is closed and the provider does not let people claim addresses they do not own. No account is created unless `OIDC_AUTO_CREATE=true`, and then it is read-only. New column `users.oidc_sub`. See the Configuration docs.
- The Telegram quick log understands gallons: `gal`, `gallons` and prices such as `$3.65/gal`. A unit typed in the message is converted to your volume unit, and you get a warning when the unit price is far from what the vehicle usually pays.

### Changed

- Maintenance History is grouped by month with a total for each, and shows the day beside every entry, the way the Fuel and Expenses lists do.

### Fixed

- Telegram asks you to clarify a bare `@amount` when the volume uses a different unit from your settings or the price differs sharply from recent fill-ups. Nothing is saved until you send the whole message again with a total and its currency, or a price with its unit (#80).
- The Trips list excludes archived vehicles from its filters, trip rows and statistics (#81).
- The Expenses list no longer fails with a server error on PostgreSQL. It now reads years and months with standard SQL instead of the SQLite-only `strftime`. Contributed by [@higyigma](https://github.com/higyigma) in #82.
- Maintenance History rows have their side padding again. The dates, amounts and notes no longer touch the edges of the card.

## [0.57.0] - 2026-12-10

### Added

- Discord and Slack notifications (#28). Choose Webhook as the notification method and paste the Discord or Slack webhook address. The message now carries the `content` and `text` fields those services read, built from the title and message, so it no longer arrives as an empty message. Every field the webhook already sent is still there. Discord's 2000 character limit is respected.
- Gotify notifications (#28). Pick Gotify under Settings → Notifications, then enter your server address and an application token. The token is kept out of the address, never shown again after saving (leave the box blank to keep it, or tick Remove the saved token), and is only sent over `https://`, except to a server on your home network, which may use `http://`. **Run the database migration on upgrade**: it adds two columns to users, which the container does by itself on startup.
- The Location box on the charging form offers your saved stations, favourites and most used first, the way the fuel form does (#78). Any typed name still works.
- Scheduled Backups has an on/off switch in its header. Frequency and Copies to keep appear only while it is on. A failed-disk warning is now a callout instead of a loose line.
- Fuel and Expenses lists show their tick boxes only after you press **Bulk edit**. The button reads **Done** while you are selecting, and pressing it again leaves selection mode.

### Changed

- Notification and integration errors (email, ntfy, Pushover, webhook, DVLA, Tessie, reminders) now show a short reason instead of the raw error text, and the full detail goes to the server log. Before, the text could name a host, a port or a request address.

### Fixed

- The default vehicle from Settings is now pre-selected on the Charging, Maintenance, Documents, Reminders and Recurring add forms. They used to pick the first vehicle alphabetically (#77).
- A long expense description no longer pushes the group badge and receipt count onto a second line. The name is cut with an ellipsis (the full text is in the tooltip) and the badges stay in view.
- The bulk action bar, and on phones the tick column, no longer flash on screen for a moment when the page loads.
- On phones, a single filter on the Fuel or Expenses list now fills its row, and log rows line up their title with the amount.

### Security

- A failed Telegram request no longer shows the bot token. It says "Could not reach Telegram" and logs the detail on the server.
- The demo-mode refusal only returns to a page on this site, and buttons that post to an address only post to this site. This closes the open CodeQL alerts for error text, redirects and DOM text.

## [0.56.0] - 2026-12-08

### Added

- Bulk actions on the Fuel and Expenses lists. Tick several records (or every record matching the filters) and edit them together, move them to another vehicle, or delete them. Each action opens over the list (a bottom sheet on phones) and shows what is selected before anything changes. Editing covers expense category, maintenance type, part name and vendor, and fill-up station, fuel type, full tank and missed fill-up. Moving warns about odometer readings and fuel types that do not fit the other vehicle, and asks whether to convert when it uses another distance unit. There is no undo button: before an edit is applied, the old and new values are listed with what it takes to go back.
- Filters by station and year on the Fuel list, and by vendor on the Expenses list.
- Maintenance items have a "Remind Distance Before" setting. A reminder raised by the odometer shows the reading it is due at and how far is left, and becomes overdue when you pass it, not when a date goes by.
- Switching a feature off in Settings now hides it throughout the app, including
  the menu, dashboard, vehicle page and quick-add. Your saved records are kept.
- aCar import. Settings → Integrations → aCar accepts a full aCar backup (`.abp`) or a CSV export and brings in vehicles, fill-ups, services and expenses, plus vehicle parts, service reminders and vehicle details (body style, colour, engine, insurance policy, purchase price) from a backup. Payment type, fuel grade, locations and tags go into each record's notes. Volumes and odometer readings are converted to your unit settings, and importing the same file again skips what is already there. Trips are not imported yet. The existing Fuelly importer does not read aCar files, since aCar's columns differ from Fuelly's.

### Security

- Notifications no longer reach this server or a link-local address, including the cloud metadata address, and a redirect is checked the same way as the first request. A webhook address is now resolved before sending, so a public-looking name that points to a private address is refused. An ntfy server on your home network (for example `http://192.168.1.20`) still works; one on `localhost` does not, because `localhost` inside the container is the container itself.
- A crafted import file with thousands of unmatched brackets could keep the server busy for a long time. The Clarkson import now handles it at once. A row whose value contains a bracket, such as `Golf (Mk7)`, is skipped instead of being imported cut short.
- The Home Assistant fuel endpoint and the update check no longer return raw error text to the caller; the details go to the server log.

### Fixed

- Deleting a fill-up or expense through the API now removes its receipt files too, as deleting it on the web does. A deleted fill-up also takes its station price with it and lowers the station's "used" count. The Telegram bot's `/undo` does the same for a receipt or station you added to that fill-up. Files and prices already left behind by earlier deletes are not cleaned up.
- Deleting or editing a fill-up no longer removes or takes over a station price that a live price sync saved for the same day at the same price. Fill-ups from before price rows were linked to them are still cleaned up when the price was saved along with the fill-up; one that was added by editing the fill-up later now stays, and can be deleted from the station's price history.
- "Automatically create reminder when due" on maintenance items now creates a reminder, by date or by odometer. Before, the box was saved but nothing happened. **After upgrading, every item already inside its window gets a reminder on the next hourly check**, so you may see several at once.
- The vehicle page marks maintenance as overdue or due soon by odometer too, not only by date.
- Changing the vehicle while editing an expense, trip or charging session now moves it. Before, the form said it had saved but the entry stayed on the old vehicle.
- The monthly chart on the Timeline page counts entries dated the 1st in their own month, not the month before.
- Editing a charging session on a vehicle that takes its odometer from Tessie keeps the session's own reading, instead of replacing it with today's.

## [0.55.1] - 2026-12-06

### Security

- Password reset emails can now link to a public address you set with `APP_URL` (for example `https://cars.example.com`), instead of the address the request arrived on. **If you use email password resets, set `APP_URL`.** Without it the link is built as before. See Configuration.
  Reported privately by @p-w, thank you.

## [0.55.0] - 2026-12-06

### Added

- Chile fuel prices. Admins can enter a free CNE API account in Settings →
  Integrations → Chile Fuel Prices; saved stations are matched to the nearest
  CNE station within 1 km and their 93, 95, 97 and diesel prices recorded, in
  the background every six hours or with **Update Chile Prices**. Contributed by
  @seniordevops7 in #63.
- A "Mid-grade petrol" fuel type, for markets that sell three petrol grades.
  It keeps its own price series and counts as petrol for consumption.
- An administrator can now change a user's username on the Edit User page (Settings > Users), including their own, so the default `admin` name does not have to stay. A name that is empty, longer than 64 characters or already taken by another account (ignoring case) is refused. The person stays signed in, keeps their vehicles and records, and signs in with the new name from then on (#66).
- After you add a vehicle, an optional Set up reminders step lists its main paperwork (insurance, registration, road tax, MOT/inspection, tax token and fitness certificate) with a due-date field for each. Fill in the ones you want, leave the rest empty, or skip the step. Each reminder created repeats every year and is a normal reminder you can edit afterwards. A vehicle that already has reminders is not offered the step again (#41).
- Latitude and longitude on the station form. The two fields were hidden and nothing filled them; they are now visible and are what Chile price matching uses (and breaks ties for the UK).

### Changed

- A live price refresh (UK or Chile) no longer overwrites a price you recorded from a logged fill-up.

## [0.54.0] - 2026-12-02

### Added

- When creating a recurring expense, start with the next payment or choose past payments to record. The preview flags expenses within three days and supports up to 500 past payments. Month-based schedules recover after a short month and respect a manually moved next due date (#21).

- Scheduled backups. An administrator can have the full backup made daily or weekly under Settings > Import / Export and choose how many copies to keep (7 by default, up to 30). Every account with a vehicle or fuel station of its own gets its own copies, which only that account can list, download or delete. They are stored in the `backups` folder inside the data folder, or in `BACKUP_FOLDER`. It is off until an administrator turns it on (#29).
- The trip REST API now supports reusing the vehicle's latest odometer and latest trip location with `start_odometer_reuse_last` and `start_location_reuse_last`. Contributed by @ajain-93 in #60.
- A new trip now starts with the Start Location filled in from the selected vehicle's last trip, and it follows the vehicle when you switch. A location you type yourself is kept, and so is the prefilled one when you load a template that has no start location. Contributed by @ajain-93 in #55 (#54).
- A small database migration (a short-lived receipt table for the past-payment preview) runs automatically on start. Back up your data folder first (#21).

### Fixed

- The Home Assistant endpoints counted distance only up to the latest fuel-up. `total_distance` now comes from the odometer readings, as in the app, over the same period as the other figures, and the `/summary` total no longer adds kilometres, miles and engine hours together: it uses your distance unit and leaves out vehicles tracked in hours. Contributed by @ajain-93 in #53 (#52).
- Switching trip templates now restores the vehicle's last known start location when the selected template does not define one. (#60)
- The trip API no longer treats the zero fallback as a previous odometer reading when reusing the latest reading; callers must provide `start_odometer` if no reading exists. (#60)
- Deleting a user who still had records, such as a vehicle, a fuel station or a fill-up on a shared vehicle, ended in a server error. The account is now kept, and the message lists what it still has. An account whose only record was maintenance history was deleted and left that history behind for the next new account; it is now kept too.
- Choosing no template on the New Trip form no longer clears a start location you typed by hand.

## [0.53.0] - 2026-11-27

### Security

- CSV import now accepts only a vehicle you have access to. A signed-in user who sent another vehicle's ID could see its name and add records to it.
- The New Trip page no longer includes the odometer reading of a vehicle you have no access to when its ID is put in the address.
- An account's role now applies to every API and Home Assistant request according to the account the key belongs to. Some combinations of headers let a viewer or contributor key change data on vehicles shared with it.
- Restoring a backup now writes only the kinds of file the upload forms accept, and only when a record refers to them. A file name already used by another account is stored under a new name, and deleting a record no longer removes a file that something else still uses.
- Uploaded files other than pictures and PDFs are now sent as downloads rather than opened in the browser.
- A sign-in cookie left over from a deleted account can no longer open a newer account. **Everyone is signed out once after updating** and signs in again as usual. API and Home Assistant keys are not affected.

### Added

- Tax Token, Fitness Certificate and Route Permit, the papers a Bangladesh vehicle owner has to renew, can now be chosen as a reminder type and as a document type. A reminder of one of these types pre-selects a sensible expense category when you log the renewal (Road Tax, Inspection and Registration). Existing reminders and documents are unchanged, and the JSON export, full backup and restore carry the new types. Every shipped language has the three names (#39).
- Driving Licence as a reminder type and a document type, so its expiry gets a reminder like insurance or the Tax Token. A reminder needs a vehicle, so file the licence under the vehicle you drive most; a reminder that belongs to a person rather than a vehicle may follow if people ask for it (#40).

### Fixed

- Renaming a fuel station or changing its brand now updates the station text on the fuel logs that were saved with it; hand-typed station names are left alone (#37). Contributed by [@draarivpatel-ui](https://github.com/draarivpatel-ui) in #49.
- The Home Assistant endpoints (vehicle list, vehicle detail, stats and overview) now report the same current odometer as the app: the latest reading from fuel logs, trips, charging sessions or expenses, or from Tessie where it is set up. It used to come from fuel logs alone (#50). Contributed by [@ajain-93](https://github.com/ajain-93) in #51.
- On the New Reminder form, picking a type fills an empty title with the type's name again. A script error had stopped it from working.
- In Docker, uploading a picture or document no longer fails when the data folder on the host already belonged to the `PUID`/`PGID` user before the first start. The `uploads` folder was then created as root and stayed that way (#56). Reported by [@ubuntuaddicted](https://github.com/ubuntuaddicted).

### Changed

- The Station field on the Add and Edit Fuel Log form is a select menu of your saved stations, with a text box beside it for any other name, the same as the quick-fuel form. It used to be a text box with a suggestion list that only offered stations matching what it already held, so after a station was renamed the list looked empty (#38).
- The README and landing page screenshots are retaken for 0.52.0 (new logo, gauge colours, net cost setting), and the landing page lists Telegram among the integrations. `scripts/screenshots/` retakes them from a local demo.
- Dependencies: `certifi` >= 2026.11.20, `pytest` >= 9.2.0, `coverage` >= 7.17.4.
- Dependabot now sends the Python updates as one monthly pull request, skips patch releases (every image build already installs the newest release that satisfies `requirements.txt`), and no longer proposes Python base image bumps; moving to a new Python version is done by hand.

## [0.52.0] - 2026-11-24

### Security

- OdoDash no longer signs sessions with an example `SECRET_KEY`. The supplied `docker-compose.yml` used to pass `change-me-in-production` when you hadn't set a key, and anyone who knows that string can forge a login cookie. Compose now passes an empty value, and OdoDash ignores `change-me-in-production`, `change-me-in-staging`, `your-secret-key`, `your-secret-key-here` and `your-secure-random-string` with a warning in the logs, generating and saving its own key instead. If you were running on one of those values you are signed out once after updating; set your own key with `openssl rand -hex 32` to manage it yourself.

### Added

- An optional starting odometer on a vehicle. If tracking began before the first logged reading, enter the meter reading at the start and distance and running costs count from there. Leave it blank to keep the existing calculation; zero is a valid starting point. Distance uses the lower of the starting reading and the lowest logged one. The vehicle form, the API and backup/restore support the field. Contributed by [@emerrick](https://github.com/emerrick) in #16.
- An optional net cost per distance on the vehicle page and the dashboard, switched on in Settings → Units & Values. It deducts recorded mileage reimbursements from spending before dividing by tracked distance. Off by default. Contributed by [@emerrick](https://github.com/emerrick) in #17.
- The consumption gauge on the vehicle page is green, yellow or red by how the last three fill-ups (or charges) compare with the lifetime figure, with a line saying by how much. It needs more than three usable spans, and uses the same 5% margin and better-or-worse direction as the fuel list, so ordinary noise stays unmarked.

### Changed

- A month's total in the lists and the timeline now sits in a tinted band and reads "Total" before the amount, so it can no longer be mistaken for the cost of the entry below it.
- The Telegram bot is now documented in Integrations: setting up the bot, linking your chat, what a message can say, `/undo` and `/unlink`, and who can use it.
- The landing page has a short FAQ, a canonical address, structured data, a sitemap and a robots file, and the README and landing page name who designs and maintains OdoDash.
- Dependencies: `python-dotenv` >= 1.2.4, `gunicorn` >= 27.0.1, `python-dateutil` >= 4.0.0, `psycopg2-binary` >= 2.9.13, `coverage` >= 7.17.3.
- The project has a security policy (`SECURITY.md`), bug-report and feature-request issue forms, and a test run on every pull request into `dev` and `ododash-release`. Dependabot checks monthly and keeps at most three pull requests open.

### Fixed

- On a vehicle page, the Monthly Spending chart no longer leaves a block of empty space under it when the Upcoming Maintenance and Reminders lists beside it grow. The chart now takes the free height of its card, up to a limit, and keeps its fixed height on the dashboard and on a phone.
- The km/L consumption gauge had no scale, so its arc never drew. It now has one.

## [0.51.0] - 2026-11-22

### Added

- A separate Home Assistant key (`odoha_`) in Settings → Integrations → Home Assistant. It works only on the Home Assistant API, so Home Assistant no longer needs the account API key, which can also change and delete data; `/api/v1` and the calendar feed refuse it. A viewer's key still cannot log fuel. Existing setups with the account API key keep working.
- The Home Assistant panel in Settings is now three steps: create the key, install the [ododash-homeassistant](https://github.com/moshiur-hridoy/ododash-homeassistant) integration through HACS, and paste the server address and key. The YAML example moved under "Advanced: YAML sensors" and uses the Home Assistant key.
- `GET /api/ha/overview` returns every vehicle with its stats, last-30-days cost, latest EV charge and alerts in one request, so Home Assistant no longer needs one request per vehicle.
- Telegram as a reminder notification method. Once your chat is linked under Services, pick Telegram in Settings > Notifications and due reminders (and the test notification) arrive in that chat.
- A Loan payment expense category, and a biweekly option for recurring expenses. Contributed by [@emerrick](https://github.com/emerrick) in #15.
- Your name in Settings > Account. The dashboard greeting, the sidebar and the phone menu use it instead of the login username, which still signs you in.
- Average monthly cost. The vehicle page shows it above Monthly Spending, over the last twelve complete months (or fewer for a newer vehicle). The dashboard's This month view adds the year's monthly average beside the yearly projection.

### Fixed

- The Copy buttons in Settings (API key, Home Assistant key and address) now work when OdoDash is opened over plain HTTP, for example `http://192.168.0.80:5050` on a home network. Browsers only offer the clipboard API on HTTPS, so the button did nothing there.
- Saving a recurring expense with the Start Date left blank no longer fails with an Internal Server Error. The field is now marked required, and the server asks for a start date instead of crashing.
- Home Assistant now sees vehicles shared with you and instance-shared vehicles, not only your own. Every alert carries its `vehicle_id`, and each vehicle's consumption unit follows its own odometer unit (an hours-metered vehicle reports none).
- An empty Needs attention card centres its "All good" message in the card instead of sitting near the top.
- On a phone, the consumption gauge on the vehicle page sits in the middle of its card instead of hugging the left edge.
- The Add Fuel form's "Last odometer" and distance-since-last figures group digits by your thousands-separator setting, matching the vehicle cards above them.

### Changed

- The README shows the app on a phone: dashboard, vehicle page and the Add Fuel form.

## [0.50.0] - 2026-11-13

### Changed

- Charging is always green in the Expenses by Category chart, every category label is shown, and the app version sits beside the app name in the sidebar.
- A new look across the whole app. Every page now uses one design system:
  a calm light theme with a sidebar, a dark theme that follows your device,
  Inter type, odometer-style readings and an accent colour taken from
  Settings > Branding. Nothing about your data or how you log it changes.
- The dashboard leads with what you spent this month or this year and how
  that compares with the same point last month, then Needs attention, driven
  distance, cheapest fuel, your vehicles and recent activity.
- The vehicle page opens on a cockpit panel (last odometer, average
  consumption gauge, cost per km), followed by upcoming maintenance, trends
  and one activity log you can filter.
- Fuel, charging, expenses, trips, reminders, recurring expenses,
  maintenance, documents, notes, tyres, parts, stations, price history,
  mileage allowance and trip templates are lists grouped by month, with
  monthly totals and filters. On a phone each row stacks into two lines, so
  no page scrolls sideways.
- Every add and edit form shares one layout: the vehicle picker first,
  required fields marked, the primary action fixed in a footer. Fuel and
  charging forms read the odometer from the selected vehicle.
- Settings is rebuilt as a list of sections (Units, Menu, Notifications,
  Account, API, Import/Export, Integrations, Branding, Users, About). On a
  phone it shows the list first and each section on its own screen, with
  Back returning to the list. Users now sits inside Settings.
- Sign-in, registration, password change, CSV import, backup restore,
  timeline, search, trip report, document view, quick fuel, toasts, the
  offline page and the API docs follow the same design. The trip report
  shows bars instead of a doughnut.
- Maintenance Mark Complete opens a dialog, the stations list stars a
  favourite in place, and the notes list is paginated with a vehicle filter.

### Fixed

- Total distance, and the cost per km built on it, counts odometer readings
  from fuel logs, charging sessions, trips and expenses, not fuel logs alone.
  An electric car logged only through charging sessions showed no distance
  and no cost per km (#384, #412). Vehicles logged mostly through fuel see
  the same figure or a slightly longer span.
- The dashboard's change against last month compares the same number of
  days, so early in a month it no longer shows a large fall. Needs attention
  lists reminders due within 30 days. Cheapest Fuel reads only your own
  stations' prices (it used to rank every user's together) and appears only
  when your stations' recent prices differ, so it stays away where fuel
  prices are set by the state.
- The Telegram bot and its settings panel are translated into every
  language. In 0.48.0 they appeared in English everywhere, because their
  strings never reached the translation template. A test now fails when a
  string marked for translation is missing from the template.

## [0.48.0] - 2026-11-12

### Added

- Log fill-ups by messaging a Telegram bot. An admin pastes a @BotFather token
  into Settings > Integrations > Telegram, and each user links their own
  private chat with a one-time code. A message such as `40L 4800tk 45230km`
  is saved as a fuel log. `/undo` removes the last bot entry within 30
  minutes and `/unlink` disconnects the chat. It works offline, needs no
  public URL, follows the usual role rules (viewers cannot log) and is
  refused in demo mode.
- Password fields show the requirements as you type, with a tick beside each
  rule met and a check that the two entries match. The password error
  messages are now translated.
- A project landing page, published to GitHub Pages, and a ready-made
  Portainer stack for running a public demo (`docs/demo.md`).

### Security

- Login cookies are `HttpOnly` and `SameSite=Lax`. Set `COOKIE_SECURE=true`
  to also mark them `Secure` when OdoDash is only served over HTTPS.
- Sign-in is throttled: after 5 failed attempts for one username from one
  address within 15 minutes, that pair is refused until the window passes.
  Another address can still sign in, so a guesser cannot lock the owner out.
  Each failure is logged as `Failed login for '<username>' from <address>`
  for tools such as fail2ban. The public demo login is exempt.

### Fixed

- A PostgreSQL `DATABASE_URL` written as `postgresql://...` no longer fails at
  startup with "No module named 'psycopg'". SQLAlchemy 2.1 maps that scheme to
  psycopg 3, which the image does not ship; it is now pinned to the installed
  psycopg2 driver. URLs that name a driver are left as they are.
- Generating an API key works on PostgreSQL. New keys are 64 characters to
  fit their column (they were 68, which PostgreSQL refused); existing keys
  keep working, and new ones start with `odo_`.
- The Fuel Logs page shows 50 fill-ups per page with Newer and Older links,
  instead of every log at once. With ~500 logs it went from 1,571 database
  queries, 430 ms and 1.4 MB to 157 queries, 60 ms and 290 KB. The yearly
  sales-tax totals still cover every log.
- Log messages from the app after startup are no longer lost. Running the
  database migrations at startup disabled every existing logger, so scheduler
  output and errors written through the app's logger never appeared.
- Recurring expenses are no longer generated twice. Each Gunicorn worker ran
  its own hourly scheduler, so two workers could create the same due period;
  now one process runs the scheduler, and each period is claimed before it is
  generated so a second worker or container skips it. The same change stops
  reminders being sent twice (#403).
- A fuel log that fails validation comes back with everything you typed, the
  message under the field that failed and that field focused, instead of a
  blank form.
- Distances and odometer readings follow the thousand-separator preference
  everywhere, as money amounts already did. Users on the default "none"
  setting see no change.
- In dark mode, rows are no longer permanently highlighted and the settings
  toggles are visible again.
- Text on accent-coloured buttons stays legible whatever colour is chosen in
  branding. The coloured side stripes on reminders and dashboard notes are
  gone.

### Changed

- The users table gains three nullable columns for the Telegram link, added by
  a new migration that runs automatically at startup.

## [0.47.0] - 2026-11-12

### Added

- Demo mode: setting `DEMO_MODE=1` seeds a year of sample history under a
  shared `demo` / `demo` login on an empty database and shows the credentials
  on the login page. Uploads are capped at 5MB, and account, admin and
  outbound-integration changes are refused so one visitor cannot lock out the
  next.

### Fixed

- An admin entering mismatched or too-weak new passwords, or an email already
  in use, on the Settings page got a server error instead of the message. The
  rejected form is now discarded and the page reloads with the error (#414).
- Editing a fuel log no longer rejects a discount per unit above 1000, which
  blocked high-denomination currencies. New logs already allowed it
  (#393, #396).

### Security

- Pillow is raised to 13.0.0 or later and certifi to 2026.10.23 or later, and
  the Docker image now upgrades the base image's OS packages at build time
  (#419).

### Changed

- The dashboard is redesigned for phones and the installed app: stat cards sit
  in two columns with the cost-per-distance card (and Total Cost when it would
  sit alone) spanning the full width, figures are smaller with a lighter
  currency or unit, and the icon moves to the corner. Panels below use tighter
  padding, and Your Vehicles shows each vehicle as a compact row.
- On phones and tablets the hamburger menu is replaced by a bottom tab bar:
  Dashboard, the two most-used sections, a centre + button that opens a
  quick-add sheet (fuel, expense, trip, charging, reminder, note) and a More
  sheet with every other section, dark mode, search, settings and log out. It
  follows the menu-visibility settings and account role, so a viewer gets no +
  button and a contributor can only add fuel and charging. The installed app
  now pads for the status bar and home indicator.
- Quick Fuel Entry opens in a bottom sheet on phones (a centred dialog on
  desktop) from the + button or the sidebar, instead of leaving the page. Save
  closes it and refreshes the page; Save & Add Another keeps it open for the
  next fill-up. The full fuel form is still a page, linked from the sheet.
- App icons use the OdoDash logo.

## [0.46.1] - 2026-10-23

### Changed

- `docker-compose.yml`, `docker-compose.staging.yml` and the install guide now
  pull the OdoDash image (`ghcr.io/moshiur-hridoy/ododash`) instead of the
  upstream May image.
- The service worker cache is renamed so installed clients drop the old cache
  and pick up the current interface.
- "Owned for" on the vehicle page now shows years, months and days (for
  example 1 year, 3 months, 20 days) instead of years and a raw day count.
- Flash messages (saved, error, warning, info) now appear as dismissible toast
  notifications in the top-right corner with an icon and a countdown bar,
  instead of a banner above the page content. They pause on hover and
  respect reduced-motion settings.
- Leftover "May" wording in code comments and docstrings now says OdoDash.

## [0.46.0] - 2026-10-19

### Added

- Premium petrol (Octane) fuel type, priced separately from regular petrol.
  Station price history and the fuel form treat the two as separate fuels,
  while consumption and bi-fuel detection count them as one, so a vehicle that
  alternates grades keeps a single average. Existing logs are unchanged.
- The current version is shown in the sidebar and links to its release notes.
  Admins see an update notice with a link to what's new and the command to
  update. The check is cached for 12 hours and can be disabled with
  `CHECK_FOR_UPDATES=false`.
- A suggested Tailwind colour palette for the accent colour in Settings.
- Reminders and Notes tabs on the dashboard, beside Monthly Spending. Expenses
  by Category is always shown, with Cheapest Fuel beside it.

### Changed

- A new visual layer across the app: hairline-bordered cards in light mode,
  softer depth in dark mode, refined typography, motion, and a shared Chart.js
  theme with gradient fills and rounded bars.
- The vehicle page has a rebuilt header, quick actions, stat cards and a
  two-row details grid.
- Fuel and Expenses pages use the accent colour for their add buttons.
- Cost per km comes first on the dashboard's top row.

### Fixed

- Text on buttons and accent-coloured text stay readable on light accent
  colours.
- File chooser buttons share one style, with correct padding and a readable
  hover state in dark mode.

## [0.45.2] - 2026-10-17

### Added

- Bangladeshi taka (BDT, ৳) in the currency list.
- URLs in notes are clickable links. (#395)
- Tabular figures and slightly wider spacing for numbers. (#381)

### Fixed

- Fuel total cost and sales tax accept values above 100,000. (#2)
- Fuel form inputs enforce their limits before saving, so a rejected value no
  longer needs to be retyped after submit.
- Charging SOC rejects decimal or out-of-range values with a visible message
  instead of failing silently. (#390)
- Dark mode cards have a visible border, and the import file inputs no longer
  show a stray grey background.

## [0.45.1] - 2026-10-16

### Added

- Dark/light theme toggle in the sidebar footer, saved to the user's account.

### Changed

- Darker, more modern dark-mode palette.

### Fixed

- The Settings sub-menu no longer gets a stray panel background in dark mode.
- Theme switching no longer flickers.
- Updated two stale expense and maintenance filter tests so CI passes.

## [0.45.0] - 2026-10-16

### Added

- Left sidebar navigation replaces the top bar on desktop, with a hamburger
  menu on mobile.
- OdoDash logo that follows the theme colour chosen in Settings, shown in the
  sidebar and on the sign-in pages.
- Favicon that is black in light mode and white in dark mode.

### Fixed

- PostgreSQL upgrade no longer fails when startup schema recovery adds boolean
  columns such as `show_menu_tires`. (#410)
- Fuel unit prices above 1,000 are accepted, so high-denomination currencies
  work. The new cap is 1,000,000. (#393, #396)

## [0.44.2] - 2026-09-12

### Fixed

- The vehicle dashboard's Last Odometer tile now respects the user's thousands
  separator preference: comma, period, space, or no separator. (#379)

## [0.44.1] - 2026-09-12

### Fixed

- Quick fuel entry remembers the selected vehicle's latest primary-fuel price
  and keeps the price stable while editing the total. Switching vehicles updates
  the price, or clears it when no matching history exists. AdBlue and other fuel
  types cannot supply a primary-fuel default. (#376)
- Preserve zero-price defaults, calculated zero totals, and station history for
  free fill-ups. Vehicle defaults remain limited to accessible vehicles.
- Align quick fuel form controls while retaining dark-mode colours and spacing
  between entered values and unit labels.

## [0.44.0] - 2026-09-11

### Fixed

- Missing historical fuel readings no longer dilute consumption averages.
  Existing zero readings are kept but treated as unconfirmed; entering zero
  explicitly confirms a real zero reading. Spans containing an unrecorded
  fill-up are excluded, while other valid spans remain usable. Fuel CSV and
  backup round-trips preserve this distinction. (#367)
- Editing a historical fuel log no longer replaces its reading with today's
  Tessie reading.
- Fuel lookup failures distinguish unavailable or incomplete source data from
  a station matching problem. Saved prices remain intact when feeds fail,
  non-finite prices are rejected, and ambiguous postcode matches no longer
  select an arbitrary station. The Fuel Finder API replacement remains open. (#371)

### Added

- Maintenance History, accessible from schedules and each vehicle, retains
  service snapshots across schedule edits and deletion, and includes existing
  maintenance expenses. Upgrades preserve the latest known service details;
  previously overwritten history cannot be reconstructed. (#370)
- Tire fittings can cover front, rear or all axles. Replacing one pair leaves
  the other fitted and preserves its accumulated distance. Older fittings
  retain their existing all-axles meaning. (#357)
- JSON and full backups include service history and tire fitting history,
  including axle identity. New interface text is translated in all 19 locales.

## [0.43.0] - 2026-09-10

### Added

- Fuel unit prices can be calculated from volume and total paid, including
  per-unit discounts. Manual price edits remain authoritative. (#294)
- Dashboard and vehicle category charts include fuel and charging costs. (#367)

### Fixed

- Both category charts share currency-code axis labels and tooltips. (#369)
- Numeric validation accepts locale-formatted decimals, rejects malformed
  grouping and non-finite values, and checks derived prices before persistence.
- Correct the German Charging History translation. (#366)

### Changed

- Update minimum Gunicorn to 26.2.0 and Coverage to 7.16.0. (#362, #363)
- Review all open PRs and issues as one release batch; see
  [the review record](docs/release-review-0.43.0.md) for deferred items.

## [0.42.1] - 2026-09-02

### Fixed

- Mobile list rows no longer crush the name to a single letter. On the
  Recurring Expenses list and the Upcoming Reminders row, the name sat in a
  flex row beside a right-hand cluster of metadata and action buttons that
  could not be told not to shrink, so on a phone-width screen the browser
  shrank both sides to fit and the name's ellipsis collapsed it to the first
  letter — "R..." for "Roadside Assistance", half a letter on a reminder
  title. The right-hand cluster is now pinned at its natural width, and the
  name column truncates gracefully with room rather than vanishing.
  ([#347](https://github.com/dannymcc/may/issues/347))

## [0.42.0] - 2026-09-02

### Added

- The CSV importer understands Spritmonitor.de exports. It sniffs the
  semicolon delimiter those files use, maps their columns onto fuel logs, and
  where a row gives a total and a volume but no unit price it fills the price
  in at `total / volume` rather than leaving it blank. Duplicate rows are
  detected on the fields that actually identify a fill, so re-importing the
  same export does not double up the history. Credit to LukasLJL.
  ([#346](https://github.com/dannymcc/may/pull/346))
- Recurring expenses can record a vendor. The column and the copy of it onto
  each auto-generated expense already existed, but no field on the recurring
  form ever populated it, so the vendor had to be filled in by hand after the
  event. The form now carries a vendor input, with the same known-vendor
  suggestions as the one-off expense form, and both the create and the edit
  route read it. ([#349](https://github.com/dannymcc/may/issues/349))

### Fixed

- The vehicle charts respect the currency and date-format settings. The
  Expense by Category chart drew its value axis (the x axis, the bar being
  horizontal) as bare numbers with no unit, so it was not obvious the figures
  were money; those ticks now carry the configured currency symbol. And the
  Fuel Consumption Trend and Fuel Price Trend charts labelled their date axis
  straight from the API's ISO strings, ignoring Settings > Date Format; both
  now format each label to the chosen pattern, reading it from the same source
  the rest of the page does.
  ([#359](https://github.com/dannymcc/may/issues/359),
  [#358](https://github.com/dannymcc/may/issues/358))
- The mobile navigation no longer sits in a lighter grey block in dark mode.
  Every item in the menu, the hamburger button that opens it and the desktop
  "More" dropdown carried a stray `dark:bg-gray-600` beside an already-correct
  `dark:hover:bg-gray-700`. A resting background applies at all times, so the
  colour meant for hover was painted on permanently, against a darker nav bar.
  The 28 stray classes are deleted — each had the right hover class beside it,
  so nothing had to be guessed about the intended colour — and the layout tests
  gain a nav-scoped invariant that would catch the same slip again.
  ([#347](https://github.com/dannymcc/may/issues/347))
- The "Check Now" button on Settings > About now refreshes the Current Version
  it shows. The check reported update status but left the version as rendered
  at page load, so after updating the host over SSH the page went on showing
  the old number until the browser was reloaded. The check-updates response
  now carries the display version, dev channel's "-dev+sha" suffix intact, and
  the page updates in place.
  ([#348](https://github.com/dannymcc/may/issues/348))
- The Hungarian catalogue addresses the reader informally throughout. Hungarian
  distinguishes formal from informal address and the shipped catalogue used
  both: everything predating the bulk fill in #340 was informal, but a handful
  of the strings that fill added were written formal, and the trip templates
  strapline managed both registers in one sentence. Twenty-eight msgstrs are
  rewritten to the informal register the catalogue had already settled on.
  Register only — no wording otherwise changes.
  ([#350](https://github.com/dannymcc/may/issues/350))
- Six further Hungarian corrections, taken from #339 and applied against the
  catalogue as it now stands: the missing accent on "Kilometres (km)", the
  "toppic-ot" typo in the ntfy hint, "SMTP Host" translated rather than left
  as an English loanword, the "/" convention the catalogue already used for
  "Cost per kWh" extended to its neighbours, and one word for the instrument
  across the Odometer family — "Last Odometer" had been the mileage covered
  rather than the reading on the dial. #339's change of the bare msgid
  "Registration" is deliberately not carried over: since #342 that string
  carries the registration fee only, not the plate. Credit to burgatshow.
  ([#352](https://github.com/dannymcc/may/issues/352))

### Changed

- Minor corrections to the German catalogue: "Schnelladung" reads "DC
  Schnelladung", and a few multi-line entries were unwrapped (gettext
  concatenates the adjacent literals, so the msgids are unchanged). Credit to
  solluh. ([#361](https://github.com/dannymcc/may/pull/361))
- The nine other catalogues filled by #340 (de, fr, es, it, pt, nl, pl, cs and
  ru) were audited for the same formal/informal break as the Hungarian one and
  found consistent, so no msgstr needed correcting. Tests now record the
  register each catalogue settled on and fail if a future bulk fill introduces
  the other one, checking imperative conjugation as well as address pronouns
  for the pro-drop languages.
  ([#351](https://github.com/dannymcc/may/issues/351))

## [0.41.4] - 2026-08-26

### Changed

- Compiled translation catalogues (`app/translations/*/LC_MESSAGES/messages.mo`)
  are treated as build artefacts instead of tracked files. Git cannot merge a
  compiled catalogue, so two translation contributions touching the same
  language conflicted unresolvably, and a committed binary could drift from the
  `.po` the interface is meant to be showing. The `.po` files remain the tracked
  source; the container image compiles them during the build, the test suite
  compiles them before collection, and the app rebuilds any catalogue that is
  missing or older than its source on startup. Translation pull requests should
  now carry the `.po` only. Anyone running from a source checkout can build them
  explicitly with `pybabel compile -d app/translations`.
  ([#344](https://github.com/dannymcc/may/issues/344))

## [0.41.3] - 2026-08-26

### Fixed

- The number-plate label on the vehicle detail page no longer shares a
  translatable string with the "Registration" expense category (the
  registration/road-tax fee). The label is now "Registration plate" with its
  own catalogue entry, translated in the plate sense for all 19 shipped
  languages — German now reads "Kennzeichen" rather than "Registrierung",
  Czech "Registrační značka" rather than "Registrace", and so on. The expense
  category keeps its existing wording and translations.
  ([#342](https://github.com/dannymcc/may/issues/342))

## [0.41.2] - 2026-08-25

### Fixed

- More labels that never reached a translator are now translated: the import
  rows on Settings > Import / Export (the Hammond, Clarkson, Fuelly, Drivvo and
  CSV descriptions with their Import/Soon buttons), the reminder due-date
  caption ("Due today", "In N days" and the rest), and the vehicle timeline's
  "Fuel: N L" / "Charging: N kWh" titles. Strings that were already wrapped but
  had never been extracted — Role, Photos, "No photos yet.", "Restore May
  Backup" and the whole Tires page — now have catalogue entries as well, filled
  in for all 19 shipped languages.
  ([#340](https://github.com/dannymcc/may/issues/340))
- The times-used caption on Fuel Stations is a single translatable string with
  the count in it (`Used %(count)dx`) rather than a translated word followed by
  a bare number, so a locale can put the count first — Hungarian needs "180x
  használt", which the old two-piece wording made impossible.
  ([#340](https://github.com/dannymcc/may/issues/340))

### Changed

- The README's "Improving Translations" steps now say to recompile the
  catalogue with `pybabel compile -d app/translations` and to include the
  `.mo` in the pull request; the app reads the compiled file, so a `.po` edit
  on its own has no effect.

## [0.41.1] - 2026-08-25

### Changed

- Dependencies: `python-dotenv` >= 1.2.3
  ([#336](https://github.com/dannymcc/may/pull/336)) and `gunicorn` >= 26.1.0
  ([#337](https://github.com/dannymcc/may/pull/337)).

## [0.41.0] - 2026-08-25

### Added

- Each fill-up of a dual-fuel vehicle can record the **distance run on this
  fuel** since the last fill-up of it, entered in the vehicle's own unit. The
  odometer alone cannot say which miles were run on which fuel, so this is the
  only way to work out a consumption figure for a stretch of history in which
  both fuels were used. The field appears only for vehicles that genuinely burn
  two fuels.
- The fuel type and the distance attributed to it are included in the CSV and
  JSON exports and in backups, so a dual-fuel history survives a restore, and
  both `fuel_type` and `fuel_distance` can now be set on a fill-up over the REST
  API as well as read. ([#221](https://github.com/dannymcc/may/issues/221))

### Fixed

- A dual-fuel vehicle — a petrol car converted to run on LPG, say — now gets a
  separate average consumption for each fuel on its vehicle page, instead of
  one figure that mixed petrol litres and LPG litres over the same odometer
  span and so described neither.

  This is a visible change for dual-fuel vehicles: a stretch of history where
  both fuels were used will explain that the figure cannot be worked out,
  rather than showing an average derived from the wrong distance. To restore
  the figure, edit those fill-ups and enter the distance run on that fuel
  since the previous fill-up of it. Only stretches that actually mix the two
  fuels are affected — a car converted to LPG last year keeps its ordinary
  figures for the years it ran on petrol alone — and everything else on the
  page (totals, spend, price history and the per-fill-up records) is
  unchanged. Vehicles running a single fuel are unaffected, as are diesels
  tracking AdBlue, which propels nothing.
  ([#221](https://github.com/dannymcc/may/issues/221))

## [0.40.0] - 2026-08-25

### Changed

- The last places that still described an hour-metered vehicle's readings as a
  distance now follow the vehicle, completing the work started in #282. The
  trip and charging forms ask for engine hours rather than an odometer
  reading, as the fuel, expense, note, tyre and allowance forms already did,
  and the remaining forms now change the word as well as the unit beside it.
  The CSV exports state each row's own unit, so a tractor's engine hours are
  no longer filed under a distance heading alongside the cars, and the Home
  Assistant endpoints report the unit the reading is actually in. Totals that
  span both kinds of vehicle — the dashboard and the trip summaries — say
  "mixed units" instead of adding engine hours to miles and labelling the sum
  as a distance. Distance-metered vehicles are unchanged throughout.
  ([#324](https://github.com/dannymcc/may/issues/324))

## [0.39.0] - 2026-08-25

### Added

- A maintenance schedule for a vehicle tracked in engine hours is now set in
  hours — "every 250 hours" — rather than in kilometres or miles. The only
  reading-based intervals on offer were distances, and the next-due reading
  was worked out by running that distance through the km/mi conversion before
  adding it to a figure that was in hours, so a tractor could never be
  serviced to anything sensible. The km and miles boxes are hidden for such a
  vehicle and shown again for any other, before any script runs.
  ([#282](https://github.com/dannymcc/may/issues/282))

### Fixed

- Readings on an hours-tracked vehicle, and every figure derived from them,
  are labelled in hours rather than in distance: "h" beside a reading,
  "L / h" for consumption, "Cost per h", "kWh / 100 h", and "Engine hours"
  rather than "Odometer" on the maintenance form. The figures have been right
  since 0.36.1; only the labels beside them still said "mi" or "L/100km".
  Fuel, expenses, notes, tyres, mileage allowance, the vehicle page, the
  maintenance list, the calendar feed and the PDF report all follow the
  vehicle's own unit now. The trip and charging forms, and the timeline on the
  vehicle page, still label the reading with the account's distance unit, as
  they do for every vehicle.
  ([#282](https://github.com/dannymcc/may/issues/282))

- "Due soon" for a maintenance schedule on an hours-tracked vehicle means
  within 25 engine hours rather than within 500, which had put every such
  service permanently in the amber.
  ([#282](https://github.com/dannymcc/may/issues/282))

- The next-due reading in the maintenance list is labelled with the owning
  vehicle's unit rather than the account's distance preference, which was
  also wrong for any vehicle whose own odometer unit differed from it.
  ([#282](https://github.com/dannymcc/may/issues/282))

## [0.38.2] - 2026-08-25

### Changed

- Charging sessions logged on the same date are now listed in odometer order,
  the highest reading first, rather than in whatever order the database
  returned them — the same fix #325 made for trips. A session's date carries no
  time of day, so several charges on one day could appear out of sequence,
  which is easy to hit on a plug-in hybrid. The list is still ordered by date,
  most recent first. A session with no odometer recorded has nothing to order
  by, so it is left wherever the database puts it within that date.
  ([#329](https://github.com/dannymcc/may/issues/329))

## [0.38.1] - 2026-08-24

### Fixed

- The "L/100km" and "km/L" choices in Settings > Units & Values were the two
  options #310 missed: still hard-coded English, so they stayed as written
  whatever language was selected. They now go through the catalogues, which
  lets locales use their own convention — Hungarian, for instance, spaces the
  unit as "L/100 km". Translations are filled in for all shipped languages.
  ([#328](https://github.com/dannymcc/may/issues/328))

### Changed

- The test suite no longer emits thousands of deprecation warnings. The causes
  are fixed rather than silenced: a shared `app.utils.utcnow()` replaces
  `datetime.utcnow()` throughout (still naive UTC, matching every stored
  column), primary-key lookups use `db.session.get()` and `db.get_or_404()`
  instead of the legacy 1.x query API, and the deliberate user/vehicle foreign
  key cycle is marked `use_alter`. Behaviour is unchanged; a real failure is now
  legible in the CI log. ([#302](https://github.com/dannymcc/may/issues/302))
- README: the sales tax notes now say that quick entry mode does not ask for
  tax, so a fill-up logged that way leaves the yearly total short until the log
  is edited.

## [0.38.0] - 2026-08-24

### Added

- Fuel logs can record the sales tax paid on a fill-up — VAT, GST/HST/PST or
  whichever applies locally — entered as the amount on the receipt and counted
  as part of the total cost, not added to it. Where a jurisdiction charges more
  than one tax, enter the sum. The fuel log list totals the tax by calendar
  year and shows each fill-up's share under its cost, and the amount is
  included in the vehicle PDF report, the CSV and JSON exports, backups, CSV
  imports and the REST API.
  ([#225](https://github.com/dannymcc/may/issues/225))

### Fixed

- Adding a fuel log with an invalid number in any field returned a server error
  instead of the validation message: the handler tried to re-render a template
  that does not exist. It now returns to the form with the message shown.

## [0.37.0] - 2026-08-24

### Changed

- Trips logged on the same date are now listed in odometer order, the highest
  reading first, rather than in whatever order the database returned them. A
  trip's date carries no time of day, so several journeys on one day could
  appear out of sequence and the reading on the top row would not be the
  vehicle's latest — easily missed on a phone. The list is still ordered by
  date, most recent first.
  ([#325](https://github.com/dannymcc/may/issues/325))

## [0.36.1] - 2026-08-24

### Fixed

- A vehicle set to track engine hours has its readings treated as hours rather
  than as a distance. Its consumption is worked out in litres per hour, its
  running cost per hour, and a charged machine's energy use per 100 hours;
  none of those figures change any more when the vehicle's (distance-only)
  odometer unit is switched between km and miles, which used to scale 50
  engine hours into 80.5 as though they were miles. Vehicles tracked by
  mileage are unaffected. The labels shown alongside these figures still read
  in distance terms and are being corrected separately.
  ([#323](https://github.com/dannymcc/may/issues/323))

### Changed

- A vehicle's tracking unit can no longer be changed once anything has been
  logged against its odometer. Switching it would have reinterpreted every
  existing reading — 50 miles becoming 50 engine hours — so the rest of the
  edit saves and that one field is refused with a message.
  ([#323](https://github.com/dannymcc/may/issues/323))

- The README documents the tracking unit, including the note that the figures
  for an hours-tracked vehicle are correct while the labels beside them still
  read in distance terms. The API documentation says the same about
  `total_distance` and `average_consumption`, and that the tracking unit is
  neither exposed nor settable over the API.
  ([#323](https://github.com/dannymcc/may/issues/323))

- The vehicle response example in the API documentation includes
  `secondary_fuel_type`, which the API has returned since 0.36.0.

## [0.36.0] - 2026-08-24

### Added

- "AdBlue/DEF" is offered as a secondary fuel type, so the fluid a diesel
  tracks alongside its fuel can be named rather than logged as "Other". It
  counts as no tailpipe CO2, being an exhaust additive rather than a fuel.
  ([#319](https://github.com/dannymcc/may/issues/319))

- The Fuel Logs table shows the fuel type of each entry.
  ([#319](https://github.com/dannymcc/may/issues/319))

- Fuel logs returned by the REST API now carry a `fuel_type` field, and each
  point of the vehicle stats consumption series is labelled with the fuel it
  belongs to. Fuel type remains read-only over the API: a log created there
  takes the vehicle's own fuel type.
  ([#319](https://github.com/dannymcc/may/issues/319))

### Fixed

- Fuel consumption is now worked out per fuel type, so an AdBlue refill logged
  against a diesel no longer inflates that diesel's L/100km. The previous
  full-tank lookup, the litres counted in between and the consumption average
  all consider one fuel at a time, and the Fuel Consumption Trend draws a
  separate labelled line for each. Logs recorded before the fuel type selector
  existed count as the vehicle's own fuel type.
  ([#319](https://github.com/dannymcc/may/issues/319))

## [0.35.3] - 2026-08-24

### Fixed

- An empty `.secret_key` file in May's data folder no longer leaves every
  worker process signing sessions with a key of its own, which showed up as
  forms — creating a user, say — being refused with "The CSRF session token is
  missing" or doing nothing at all. May now fills in a key file that exists but
  holds nothing, instead of leaving it as it found it.
  ([#315](https://github.com/dannymcc/may/issues/315))

## [0.35.2] - 2026-08-24

### Fixed

- Running without `SECRET_KEY` set no longer bounces you back to the login page
  on every page change. May now generates a key on first start and saves it to
  `.secret_key` in its data folder, so all of its worker processes sign
  sessions with the same key and logins survive a restart. Setting `SECRET_KEY`
  yourself still takes precedence, and if the key file cannot be written May
  starts as before with a warning.
  ([#317](https://github.com/dannymcc/may/issues/317))

### Changed

- The README's configuration section notes that the supplied
  `docker-compose.yml` passes a placeholder `SECRET_KEY`, so Compose users get
  that rather than a generated key until they set or remove it.

## [0.35.1] - 2026-08-24

### Fixed

- Several pages ran off the right-hand side on a phone. The rows of action
  buttons at the top of the vehicle, trips, stations and document pages now
  wrap onto a second line instead of dragging the page wider than the screen,
  and the tyre fitting history, expenses spend-by-vendor, user management and
  backup preview tables scroll sideways like every other table rather than
  overflowing or being clipped.
  ([#314](https://github.com/dannymcc/may/issues/314))

## [0.35.0] - 2026-08-24

### Changed

- Deleting a fuel log accepts the same `return_to=vehicle` parameter the new
  and edit fuel routes take, so the vehicle page now says where it wants to be
  sent back to rather than relying on the default. The older `next` parameter
  still works exactly as before, so existing links and bookmarks are
  unaffected. ([#312](https://github.com/dannymcc/may/issues/312))
- The README's fuel logs section says where deleting a log leaves you.

## [0.34.1] - 2026-08-24

### Fixed

- The Date Format, Distance, Volume and Fuel Consumption choices in Settings >
  Units & Values are now translated. They were hard-coded English, so they
  stayed in English whatever language was selected — obvious on a non-Latin
  catalogue. Translations for the new labels are filled in for all shipped
  languages. ([#310](https://github.com/dannymcc/may/issues/310))
- The Hungarian catalogue was marked fuzzy in its header, so `pybabel compile`
  skipped it and its `.mo` file could not be rebuilt in place. The marker is
  gone and the catalogue compiles with the rest.

### Changed

- The distance option in Settings reads "Kilometres (km)", matching the
  per-vehicle odometer picker and reusing its existing translations.

## [0.34.0] - 2026-08-24

### Added

- Outstanding reminders now carry a "Log expense" action. It opens the expense
  form pre-filled with the reminder's vehicle, title and a matching category;
  saving the expense completes the reminder and schedules its next occurrence.
  The cost is entered at that point rather than stored on the reminder, so fees
  that change between payments stay accurate.
  ([#296](https://github.com/dannymcc/may/issues/296))

### Changed

- The reminders list and the expense form now complete a reminder through the
  same code, so both roll a recurrence forward identically and keep the
  duplicate guard added for [#232](https://github.com/dannymcc/may/issues/232).
- The README's reminders section describes the new action.

## [0.33.2] - 2026-08-24

### Fixed

- Saving an expense, fuel log or note no longer always lands on the vehicle
  page. Each now returns to its own list, so several entries can be added one
  after another. Starting from a vehicle page still returns you to that
  vehicle, as before. ([#283](https://github.com/dannymcc/may/issues/283))

### Changed

- The README describes where saving a fuel log, note or expense leaves you.
- Tests cover both directions for expenses, fuel logs and notes: adding or
  editing from a list returns to that list, and doing the same from a vehicle
  page returns to the vehicle.

## [0.33.1] - 2026-08-23

### Fixed

- Hungarian can now be chosen. The translation contributed by
  [@burgatshow](https://github.com/burgatshow) in
  [#290](https://github.com/dannymcc/may/pull/290) is now complete, but the
  language code was never added to the list the settings picker and Babel read
  from, so it did not appear in Settings and was never negotiated for browsers
  asking for it. ([#300](https://github.com/dannymcc/may/issues/300))

### Changed

- The supported languages table in the README now lists Hungarian, and the
  README explains that a new catalogue must also be registered in `LANGUAGES`
  before it can be selected.
- A test checks that every translation catalogue shipped in
  `app/translations/` is listed in `LANGUAGES` and that every listed language
  has a compiled catalogue behind it, so the two cannot drift apart again.

## [0.33.0] - 2026-08-23

### Added

- Tire sets. A vehicle can now own several sets of tires — summer, winter,
  all-season — each with its type, size, purchase date, purchase odometer and
  cost. Putting a set on or taking it off records the date and the odometer
  reading, and the distance covered on each set is the sum of every period it
  spent fitted, counting up to the vehicle's latest reading while the set is
  still on. Fitting a set takes whichever set is on the vehicle off at the
  same reading, so a seasonal swap is one action. Sets can be retired when
  worn out or sold, and the area can be hidden from the menu like the others.
  ([#293](https://github.com/dannymcc/may/issues/293))
- An expenses-by-category chart on each vehicle page, breaking that vehicle's
  spending down the way the dashboard chart does for the fleet as a whole. It
  sits with the other vehicle charts, remembers whether it was collapsed, and
  is shown for electric vehicles as well. Vehicles with no expenses recorded
  do not show it. ([#287](https://github.com/dannymcc/may/issues/287))

## [0.32.0] - 2026-08-23

### Added

- User roles. Each account now carries a role that an administrator sets when
  creating or editing the user: Editor (full access, the default and what
  every existing account keeps), Contributor (may record fuel fill-ups and
  charging sessions, everything else read-only) or Viewer (may see the data
  but change nothing). Administrators are unaffected and always have full
  access. The rules are applied to the web interface, the REST API and the
  Home Assistant endpoints alike, and controls the account cannot use are
  hidden rather than left to fail. What an account can see is unchanged and
  still follows vehicle ownership and sharing.
  ([#285](https://github.com/dannymcc/may/issues/285))
- Notes and attachments on the vehicle timeline. Each timeline entry now shows
  the note recorded against it, and fuel logs and expenses list their
  attachments as links, so the timeline can be read without opening every
  entry in turn. ([#284](https://github.com/dannymcc/may/issues/284))

### Fixed

- An odometer recorded against an expense, such as the reading taken at an oil
  change, now counts towards the vehicle's latest odometer. Previously only
  fuel logs, trips and charging sessions were considered, so registering
  maintenance left the last reading unchanged.
  ([#286](https://github.com/dannymcc/may/issues/286))

### Changed

- The API documentation page now describes what an API key may do under each
  role, and lists the `permission_denied` error code alongside `forbidden`.

## [0.31.0] - 2026-08-23

### Added

- Fuel level on trips. A trip can now record the fuel gauge reading at each
  end, as a percentage of a full tank, alongside the odometer readings. Where
  the vehicle has a tank capacity set, May works out the fuel used on the trip
  from the two readings and shows it on the trip list and while the trip is
  being logged, giving a per-trip picture of consumption rather than only one
  per fill-up. Both readings are optional, are carried in the API, CSV import
  and export, and the backup. ([#273](https://github.com/dannymcc/may/issues/273))

### Changed

- The README feature list now mentions trip logging, which was missing from it.

## [0.30.0] - 2026-08-23

### Added

- Restoring a May backup. Settings → Integrations → Import Data now has a
  "Restore May Backup" option that accepts both the JSON export and the full
  backup ZIP produced by the export page, so data can be moved from an old
  instance into a new one. Documents, attachments and vehicle images come
  across from a full backup ZIP; a JSON export carries the records only.
  The restore always merges into the signed-in account: nothing is deleted or
  overwritten, and records already present are skipped rather than duplicated.
  A preview showing exactly what will be added is displayed before anything is
  written. ([#265](https://github.com/dannymcc/may/issues/265))
- A photo gallery for vehicles. The vehicle page has a "Photos" section that
  takes as many photos as you like, several at a time; any of them can be made
  the main photo shown on the dashboard and vehicle list, and the header image
  steps through the rest with left and right arrows. Photos are stored as
  attachments against the vehicle, so they are already covered by the full
  backup export. Deleting a vehicle removes its photos; deleting the main one
  falls back to another photo, or clears the image if none are left.
  ([#147](https://github.com/dannymcc/may/issues/147))

### Changed

- Saved fuel stations now remember which forecourt a live price feed matched
  them to, rather than re-deriving it from postcode and address on every
  refresh. A station therefore keeps reporting the same forecourt after its
  postcode is edited, and a forecourt that drops out of the feed is reported as
  unmatched instead of quietly resolving to a different one. This is
  groundwork for the Tankerkönig integration; live German prices are not
  available yet. ([#155](https://github.com/dannymcc/may/issues/155))

### Fixed

- Hybrid fill-ups no longer appear as a "hybrid" series in the fuel station
  price charts. Hybrid is how a vehicle is driven, not what goes in the tank,
  so a fill-up is now recorded against petrol by default; the fuel type
  selector on the fuel form is offered for hybrids and plug-in hybrids so
  diesel hybrid owners can pick diesel instead. Changing a saved log's fuel
  type now moves its price history row to match. Existing price history is
  left as it stands. ([#268](https://github.com/dannymcc/may/issues/268))

## [0.29.0] - 2026-08-23

### Added

- UK fuel prices. Admins can switch on the government fuel price feeds in
  Settings → Integrations → UK Fuel Prices; saved stations are then matched to
  forecourts by postcode and their prices recorded, feeding the existing price
  history and Cheapest Fuel screens. Refreshes run every six hours in the
  background, or on demand with the "Update UK Prices" button on the Fuel
  Stations page or a station's price history. No API key is needed, and the
  retailer feed list can be overridden.
  ([#258](https://github.com/dannymcc/may/issues/258))
- The vehicle PDF report lists the vehicle's parts and consumables, with type,
  specification, quantity and part number, alongside the existing
  specifications, fuel logs and expenses. Vehicles with no parts recorded are
  unchanged. ([#235](https://github.com/dannymcc/may/issues/235))

## [0.28.0] - 2026-08-23

### Added

- Vehicle PDF reports can now include receipt images. The vehicle page has a
  "PDF + Receipts" button alongside the existing "PDF" one; it appends the
  images attached to the fuel logs and expenses in the report. Anything that
  cannot be inlined — a PDF scan, a missing file, or one that would push the
  report past the 20 MB image budget — is listed at the end of the report
  rather than dropped silently.
  ([#219](https://github.com/dannymcc/may/issues/219))
- Expenses accept more than one receipt. Select several files when adding or
  editing an expense, and the expandable row in the expense list links to each
  one. Files rejected for an unsupported extension are now reported rather than
  dropped silently. ([#234](https://github.com/dannymcc/may/issues/234))
- API v1 endpoints for trips and charging sessions: list, create, read, update
  and delete under `/api/v1/vehicles/{id}/trips`, `/api/v1/trips/{id}`,
  `/api/v1/vehicles/{id}/charging` and `/api/v1/charging/{id}`, plus
  `/api/v1/trip-purposes` and `/api/v1/charger-types`. Documented at `/api/docs`.
  ([#295](https://github.com/dannymcc/may/issues/295))
- Dashboard charts label their value axis with your currency, and tooltips show
  it too. ([#289](https://github.com/dannymcc/may/issues/289))
- Initial Hungarian translation files, contributed by
  [@burgatshow](https://github.com/burgatshow). Hungarian is not yet offered in
  the language picker while the remaining strings are filled in.
  ([#290](https://github.com/dannymcc/may/pull/290))

### Fixed

- `.env` settings were silently ignored. `config.py` now loads the `.env` file
  sitting next to it before reading the environment. Real environment variables
  still take precedence, so Docker deployments are unaffected.
  ([#297](https://github.com/dannymcc/may/issues/297))
- Deleting an entry from the fuel log bounced you to the vehicle page; it now
  leaves you where you were. ([#298](https://github.com/dannymcc/may/issues/298))

### Changed

- The expense list loads attachments in a single query rather than one per row.
- README and `.env.example` corrected: the real defaults for `DATABASE_URL` and
  `UPLOAD_FOLDER` are inside the application directory, the `sqlite:///` versus
  `sqlite:////` distinction is spelled out, and there is a note that `.env` does
  not drive those two keys under Docker Compose.
- The supported languages table in the README now lists Arabic, Czech, Russian
  and Turkish, which were already available in the app.
- Dependencies: `psycopg2-binary` >= 2.9.12
  ([#280](https://github.com/dannymcc/may/pull/280)), `coverage` >= 7.15.4
  ([#288](https://github.com/dannymcc/may/pull/288)), and `actions/setup-python`
  bumped from 6 to 7 in CI ([#263](https://github.com/dannymcc/may/pull/263)).
