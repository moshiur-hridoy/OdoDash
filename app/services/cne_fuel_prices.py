"""
Chile CNE fuel price integration

Chile's Comisión Nacional de Energía publishes the self-reported prices of
every service station ("Bencina en Línea") through its open data API. Access
is free but needs an account: register at https://api.cne.cl/register, then
an admin stores the email and password in Settings -> Integrations.

Each refresh logs in for a fresh token, downloads every station in one call,
matches them to saved stations by coordinates (there are no postcodes) and
records the prices into FuelPriceHistory, like the UK integration does.

API documentation: https://apidocs.cne.cl
"""

from datetime import datetime, timedelta
from math import isfinite

import requests

from app import db
from app.models import AppSettings, FuelStation
from app.services.uk_fuel_prices import UKFuelPriceService
from app.utils import utcnow

#: Value stored in FuelStation.price_source for stations from the CNE.
PRICE_SOURCE = 'cne_chile'

# Setting keys
SETTING_ENABLED = 'cne_fuel_prices_enabled'
SETTING_EMAIL = 'cne_api_email'
SETTING_PASSWORD = 'cne_api_password'
SETTING_LAST_RUN = 'cne_fuel_prices_last_run'

LOGIN_URL = 'https://api.cne.cl/api/login'
STATIONS_URL = 'https://api.cne.cl/api/v4/estaciones'


class CNEFuelPriceService:
    """Service for the Chilean CNE station price API"""

    #: CNE fuel codes -> May fuel type strings. Plain codes are the attended
    #: ("Asistido") price; the "A"-prefixed ones (A93, ADI, ...) are the
    #: self-service ("Autoservicio") price some stations also post, which is
    #: not recorded.
    FUEL_CODE_MAP = {
        '93': 'petrol',
        '95': 'petrol_mid',
        '97': 'petrol_premium',
        'DI': 'diesel',
    }

    #: A saved station has to be this close to a CNE station to match it.
    MATCH_RADIUS_KM = 1.0

    REQUEST_TIMEOUT = 30

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @classmethod
    def is_enabled(cls):
        """Whether an admin has switched the integration on"""
        return AppSettings.get(SETTING_ENABLED, 'false') == 'true'

    @classmethod
    def has_credentials(cls):
        return bool(AppSettings.get(SETTING_EMAIL) and AppSettings.get(SETTING_PASSWORD))

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    @staticmethod
    def normalise_price(value):
        """Convert a CNE price string ("1620.000", pesos per litre) to a float"""
        try:
            price = float(value)
        except (TypeError, ValueError):
            return None
        if not isfinite(price) or price <= 0:
            return None
        return round(price, 3)

    @classmethod
    def parse_stations(cls, payload):
        """Parse the /estaciones response into a list of station dicts.

        The API returns a bare list, one record per station, with the
        location under ``ubicacion`` and prices keyed by CNE fuel code under
        ``precios``. A {"data": [...]} wrapper is tolerated as well.
        Malformed entries are skipped rather than failing the whole download.
        """
        if isinstance(payload, dict):
            payload = payload.get('data')
        if not isinstance(payload, list):
            return []

        stations = []
        for raw in payload:
            if not isinstance(raw, dict) or raw.get('codigo') in (None, ''):
                continue

            prices = {}
            precios = raw.get('precios')
            for code, fuel in (precios.items() if isinstance(precios, dict) else ()):
                fuel_type = cls.FUEL_CODE_MAP.get(str(code).upper())
                if not fuel_type or not isinstance(fuel, dict):
                    continue
                # GLP and GNC are sold per m3, which a litre-based log cannot hold.
                if fuel.get('unidad_cobro', '$/L') != '$/L':
                    continue
                price = cls.normalise_price(fuel.get('precio'))
                if price is not None:
                    prices[fuel_type] = price
            if not prices:
                continue

            location = raw.get('ubicacion')
            if not isinstance(location, dict):
                location = {}
            try:
                latitude = float(location.get('latitud'))
                longitude = float(location.get('longitud'))
                if not (isfinite(latitude) and isfinite(longitude)
                        and -90 <= latitude <= 90 and -180 <= longitude <= 180):
                    latitude = longitude = None
            except (TypeError, ValueError):
                latitude = longitude = None

            stations.append({
                'site_id': str(raw['codigo']),
                'address': location.get('direccion'),
                'comuna': location.get('nombre_comuna'),
                'latitude': latitude,
                'longitude': longitude,
                'prices': prices,
            })
        return stations

    # ------------------------------------------------------------------
    # Fetching
    # ------------------------------------------------------------------

    @classmethod
    def fetch_stations(cls, timeout=None):
        """Log in and download every station.

        Returns:
            tuple: (stations: list[dict], errors: list[str])
        """
        email = AppSettings.get(SETTING_EMAIL)
        password = AppSettings.get(SETTING_PASSWORD)
        if not email or not password:
            return [], ['CNE: no API credentials configured']

        timeout = timeout or cls.REQUEST_TIMEOUT
        headers = {'User-Agent': 'OdoDash', 'Accept': 'application/json'}
        try:
            login = requests.post(
                LOGIN_URL, data={'email': email, 'password': password},
                timeout=timeout, headers=headers,
            )
            if login.status_code != 200:
                return [], [f'CNE: login failed (HTTP {login.status_code})']
            token = (login.json() or {}).get('token')
            if not token:
                return [], ['CNE: login returned no token']

            response = requests.get(
                STATIONS_URL, timeout=timeout,
                headers={**headers, 'Authorization': f'Bearer {token}'},
            )
            if response.status_code != 200:
                return [], [f'CNE: HTTP {response.status_code}']
            payload = response.json()
        except (ValueError, AttributeError):
            return [], ['CNE: invalid JSON']
        except requests.exceptions.Timeout:
            return [], ['CNE: request timed out']
        except requests.exceptions.RequestException as e:
            # Never echo the exception: a failed POST can carry the form body.
            return [], [f'CNE: {type(e).__name__}']

        stations = cls.parse_stations(payload)
        if not stations:
            return [], ['CNE: no usable station prices']
        return stations, []

    # ------------------------------------------------------------------
    # Matching and recording
    # ------------------------------------------------------------------

    @classmethod
    def match_station(cls, station, cne_stations):
        """Find the CNE station matching a saved station, or None.

        A station already linked to a CNE id is matched on that id alone.
        Otherwise the nearest CNE station within MATCH_RADIUS_KM wins, unless
        another one is just as close.
        """
        if station.price_source == PRICE_SOURCE and station.external_id:
            return next((s for s in cne_stations if s['site_id'] == station.external_id), None)

        lat, lng = station.latitude, station.longitude
        # The station form accepts "inf"; math.sin(inf) would abort the whole refresh.
        if not (lat is not None and lng is not None and isfinite(lat) and isfinite(lng)
                and -90 <= lat <= 90 and -180 <= lng <= 180):
            return None

        distance = UKFuelPriceService._distance_km
        located = [
            (distance(station.latitude, station.longitude, s['latitude'], s['longitude']), s)
            for s in cne_stations if s['latitude'] is not None
        ]
        nearby = sorted((t for t in located if t[0] <= cls.MATCH_RADIUS_KM), key=lambda t: t[0])
        if not nearby:
            return None
        if len(nearby) > 1 and nearby[1][0] - nearby[0][0] < 0.01:
            return None
        return nearby[0][1]

    @classmethod
    def refresh_prices(cls, stations=None, timeout=None):
        """Pull live CNE prices for saved stations.

        Returns:
            dict: {matched, unmatched, skipped, prices, errors, source_available}
        """
        # Only a full run moves the scheduler's clock; refreshing one station
        # must not postpone everyone else's update.
        full_run = stations is None
        if full_run:
            stations = FuelStation.query.all()

        stats = {
            'matched': 0,
            'unmatched': 0,
            'skipped': 0,
            'prices': 0,
            'errors': [],
            'source_available': False,
        }

        # A station already linked to another provider keeps that provider.
        matchable = [
            s for s in stations
            if s.price_source in (None, '', PRICE_SOURCE) and (
                (s.latitude is not None and s.longitude is not None)
                or (s.price_source == PRICE_SOURCE and s.external_id)
            )
        ]
        stats['skipped'] = len(stations) - len(matchable)
        if not matchable:
            return stats

        cne_stations, errors = cls.fetch_stations(timeout=timeout)
        stats['errors'] = errors
        if not cne_stations:
            stats['unmatched'] = len(matchable)
            # Count the attempt, so bad credentials or an outage wait out the
            # scheduler interval instead of logging in on every tick.
            if full_run:
                AppSettings.set(SETTING_LAST_RUN, utcnow().isoformat())
            return stats

        stats['source_available'] = True
        for station in matchable:
            match = cls.match_station(station, cne_stations)
            if not match:
                stats['unmatched'] += 1
                continue
            stats['matched'] += 1
            station.link_price_source(PRICE_SOURCE, match['site_id'])
            stats['prices'] += UKFuelPriceService.record_prices(station, match)

        db.session.commit()
        if full_run:
            AppSettings.set(SETTING_LAST_RUN, utcnow().isoformat())
        return stats

    @classmethod
    def refresh_if_due(cls, min_interval_hours=6):
        """Refresh from the background scheduler, at most every N hours.

        Returns the refresh stats, or None when disabled or not yet due.
        """
        if not cls.is_enabled():
            return None

        last_run = AppSettings.get(SETTING_LAST_RUN)
        if last_run:
            try:
                previous = datetime.fromisoformat(last_run)
            except ValueError:
                previous = None
            if previous and utcnow() - previous < timedelta(hours=min_interval_hours):
                return None

        return cls.refresh_prices()
