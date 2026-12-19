"""Home Screen and install icons in the branding Primary Color.

The bundled icon is a white mark on a flat ``#0284c7`` square. iOS and other
installers save whichever icon the page offers at the moment of install, so a
recoloured instance otherwise ends up with a blue icon. This module repaints
the square in the configured colour and keeps the white mark, including its
anti-aliased edge.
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


@lru_cache(maxsize=64)
def themed_icon_png(color, size=512):
    """PNG bytes of the app icon at ``size`` px with a ``color`` background."""
    if size not in ICON_SIZES:
        raise ValueError(f'unsupported icon size: {size}')
    color = normalise_hex(color)
    with Image.open(_SOURCE) as src:
        src = src.convert('RGBA')
        # 0 where the source is background, 255 where it is the white mark.
        mask = src.getchannel('R').point(
            lambda v: max(0, min(255, round((v - _SOURCE_BG_RED) * 255 / (255 - _SOURCE_BG_RED)))))
        rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        out = Image.composite(Image.new('RGBA', src.size, (255, 255, 255, 255)),
                              Image.new('RGBA', src.size, rgb + (255,)), mask)
        out.putalpha(src.getchannel('A'))
    if size != out.width:
        out = out.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format='PNG')
    return buf.getvalue()
