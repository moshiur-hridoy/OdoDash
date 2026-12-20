"""Home Screen and install icons in the branding Primary Color.

The bundled icon is a white mark on a flat ``#0284c7`` square. iOS and other
installers save whichever icon the page offers at the moment of install, so a
recoloured instance otherwise ends up with a blue icon. This module repaints
the square in the configured colour and keeps the mark, including its
anti-aliased edge. The mark stays white unless the colour is so light that
white would fall below 3:1 contrast; then it is drawn dark instead.
"""
import io
import os
import re
from functools import lru_cache

from PIL import Image

DEFAULT_COLOR = '#0284c7'
#: Sizes the routes will render. 180 is what iOS asks for; the rest match the
#: manifest's existing entries.
ICON_SIZES = (72, 96, 128, 144, 152, 180, 192, 384, 512)

_HEX = re.compile(r'^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$')
_SOURCE = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                       'static', 'icons', 'icon-512x512.png')
# Red channel of the bundled background. It is the channel furthest from
# white, so it gives the cleanest coverage mask for the white mark.
_SOURCE_BG_RED = 2


def normalise_hex(value, default=DEFAULT_COLOR):
    """Return ``value`` as a lowercase ``#rrggbb``, or ``default`` if it isn't one."""
    match = _HEX.match((value or '').strip())
    if not match:
        return default
    digits = match.group(1).lower()
    if len(digits) == 3:
        digits = ''.join(c * 2 for c in digits)
    return f'#{digits}'


#: Mark colour for light backgrounds, where white would disappear.
DARK_MARK = '#111827'
#: WCAG 2.1 minimum contrast for graphical objects (success criterion 1.4.11).
MIN_MARK_CONTRAST = 3.0


def _luminance(color):
    """WCAG relative luminance of a ``#rrggbb`` colour."""
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(int(color[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):
    """WCAG contrast ratio between two ``#rrggbb`` colours, from 1 to 21."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def mark_color(background):
    """White for the mark, unless it would fall below 3:1 on ``background``.

    White stays the mark for the default blue and other mid-tone brand colours,
    so their icons are unchanged; very light colours get ``DARK_MARK``, which
    then has at least about 5.9:1.
    """
    background = normalise_hex(background)
    if contrast_ratio('#ffffff', background) >= MIN_MARK_CONTRAST:
        return '#ffffff'
    return DARK_MARK


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


@lru_cache(maxsize=64)
def themed_icon_png(color, size=512):
    """PNG bytes of the app icon at ``size`` px with a ``color`` background."""
    if size not in ICON_SIZES:
        raise ValueError(f'unsupported icon size: {size}')
    color = normalise_hex(color)
    with Image.open(_SOURCE) as src:
        src = src.convert('RGBA')
        # 0 where the source is background, 255 where it is the mark. Partial
        # values are the anti-aliased edge, so blending through the mask keeps
        # it smooth whatever the mark colour.
        mask = src.getchannel('R').point(
            lambda v: max(0, min(255, round((v - _SOURCE_BG_RED) * 255 / (255 - _SOURCE_BG_RED)))))
        out = Image.composite(Image.new('RGBA', src.size, _rgb(mark_color(color)) + (255,)),
                              Image.new('RGBA', src.size, _rgb(color) + (255,)), mask)
        out.putalpha(src.getchannel('A'))
    if size != out.width:
        out = out.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format='PNG')
    return buf.getvalue()
