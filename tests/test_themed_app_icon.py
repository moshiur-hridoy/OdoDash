"""The Home Screen / install icon follows the branding Primary Color."""
import io

import pytest
from PIL import Image

from app.models import AppSettings
from app.services.app_icon import normalise_hex, themed_icon_png


@pytest.mark.parametrize('value, expected', [
    ('#16A34A', '#16a34a'),
    ('16a34a', '#16a34a'),
    ('#abc', '#aabbcc'),
    ('', '#0284c7'),
    (None, '#0284c7'),
    ('red', '#0284c7'),
    ("#000000'</script>", '#0284c7'),
])
def test_normalise_hex(value, expected):
    assert normalise_hex(value) == expected


def test_icon_is_repainted_and_keeps_the_white_mark():
    img = Image.open(io.BytesIO(themed_icon_png('#16a34a', 512))).convert('RGB')
    assert img.size == (512, 512)
    assert img.getpixel((0, 0)) == (22, 163, 74)          # background
    assert img.getpixel((256, 256)) == (255, 255, 255)    # the mark
    # Nothing of the old blue is left behind.
    assert (2, 132, 199) not in {c for _, c in img.getcolors(1 << 20)}


def test_icon_rejects_unknown_sizes():
    with pytest.raises(ValueError):
        themed_icon_png('#16a34a', 1000)


def test_icon_route_uses_branding_colour(client):
    AppSettings.set('primary_color', '#dc2626')
    resp = client.get('/app-icon-180.png?v=dc2626')
    assert resp.status_code == 200
    assert resp.mimetype == 'image/png'
    assert 'immutable' in resp.headers['Cache-Control']
    img = Image.open(io.BytesIO(resp.data)).convert('RGB')
    assert img.size == (180, 180)
    assert img.getpixel((0, 0)) == (220, 38, 38)


def test_stale_icon_version_is_not_cached_for_good(client):
    AppSettings.set('primary_color', '#dc2626')
    resp = client.get('/app-icon-180.png?v=0284c7')
    assert resp.headers['Cache-Control'] == 'no-cache'


def test_icon_route_404s_on_unknown_size(client):
    assert client.get('/app-icon-999.png').status_code == 404


def test_manifest_follows_branding(client):
    AppSettings.set('primary_color', '#7c3aed')
    data = client.get('/manifest.webmanifest').get_json(force=True)
    assert data['theme_color'] == '#7c3aed'
    assert data['icons']
    assert all('/app-icon-' in i['src'] and 'v=7c3aed' in i['src'] for i in data['icons'])


def test_manifest_keeps_bundled_icons_when_a_logo_is_uploaded(client):
    AppSettings.set('logo_filename', 'logo_x.png')
    data = client.get('/manifest.webmanifest').get_json(force=True)
    assert all(i['src'].startswith('/static/icons/') for i in data['icons'])


def test_page_head_links_themed_icon_and_manifest(client):
    AppSettings.set('primary_color', '#7c3aed')
    html = client.get('/auth/login').get_data(as_text=True)
    assert 'rel="apple-touch-icon" sizes="180x180" href="/app-icon-180.png?v=7c3aed"' in html
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'icons/icon.svg' not in html


def test_manifest_is_installable_on_android(client):
    """Chrome on Android needs 192 and 512 PNGs, and keeps an installed app's
    identity only while its id (start_url by default) stays the same."""
    resp = client.get('/manifest.webmanifest')
    assert resp.mimetype == 'application/manifest+json'
    assert resp.headers['Cache-Control'] == 'no-cache'
    data = resp.get_json(force=True)
    assert data['id'] == '/' and data['start_url'] == '/'
    assert data['display'] == 'standalone'
    sizes = {i['sizes'] for i in data['icons'] if i['type'] == 'image/png'}
    assert {'192x192', '512x512'} <= sizes


def test_manifest_icons_are_served(client):
    AppSettings.set('primary_color', '#16a34a')
    for icon in client.get('/manifest.webmanifest').get_json(force=True)['icons']:
        resp = client.get(icon['src'])
        assert resp.status_code == 200
        size = int(icon['sizes'].split('x')[0])
        assert Image.open(io.BytesIO(resp.data)).size == (size, size)


def test_icon_is_safe_to_mask():
    """Android launchers crop maskable icons to any shape inside the centre
    circle of 80% diameter. The whole white mark has to sit inside it, and
    the background has to fill the square edge to edge."""
    img = Image.open(io.BytesIO(themed_icon_png('#16a34a', 512))).convert('RGBA')
    px = img.load()
    radius = 0.4 * 512
    for y in range(512):
        for x in range(512):
            r, g, b, a = px[x, y]
            assert a == 255
            if (x - 255.5) ** 2 + (y - 255.5) ** 2 > radius ** 2:
                assert (r, g, b) == (22, 163, 74), (x, y)


def test_old_manifest_url_follows_branding_too(client):
    """Installs made from pages that linked /static/manifest.json still get
    the branded manifest, whichever URL their update check uses."""
    AppSettings.set('primary_color', '#7c3aed')
    old = client.get('/static/manifest.json')
    new = client.get('/manifest.webmanifest')
    assert old.status_code == 200
    assert old.mimetype == 'application/manifest+json'
    assert old.headers['Cache-Control'] == 'no-cache'
    assert old.get_json(force=True) == new.get_json(force=True)
    assert old.get_json(force=True)['theme_color'] == '#7c3aed'


def test_other_static_files_are_still_served(client):
    assert client.get('/static/icons/icon-192x192.png').status_code == 200
