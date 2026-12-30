"""Tags on records: cleaning the names people type and finding their tags.

Every way a tag reaches a record goes through :func:`parse_tag_names` and
:func:`tags_for`, so a name is cleaned and matched the same way wherever it
was entered.

Tags belong to nobody: a tag says something about the record, and everyone who
can see the record sees it. Names must therefore only be listed to a user by
way of the vehicles they can access (:func:`fuel_tag_names`), never straight
from the ``tags`` table, which holds the names used by every account.
"""
import re
import unicodedata

from flask_babel import gettext as _
from sqlalchemy.dialects import postgresql, sqlite

from app import db
from app.models import FuelLog, Tag, fuel_log_tags

MAX_TAGS_PER_RECORD = 20


class TagError(ValueError):
    """A list of tags that cannot be saved; the message says why."""


def clean_tag_name(name):
    """``name`` trimmed, with inner runs of whitespace made one space."""
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', name)).strip()


def tag_key(name):
    """What two spellings of one tag have in common; stored as ``Tag.name_key``.

    Worked out here rather than with SQL ``lower()``, which on SQLite only
    knows the letters A to Z and would keep "Été" and "été" apart.
    """
    return unicodedata.normalize('NFC', name.casefold())


def parse_tag_names(value, strict=True):
    """The distinct tag names in ``value``, in the order given.

    ``value`` is a comma-separated string (the form) or a list (a backup).
    Blank entries and anything that is not a string are dropped, and names
    differing only in case count once, keeping the first spelling.

    Strict (someone typing): raises :class:`TagError` for a name over
    :attr:`Tag.MAX_NAME_LENGTH` or more than :data:`MAX_TAGS_PER_RECORD` tags.
    Not strict (a backup being restored): long names are cut short and tags
    past the limit dropped, so the record still comes back.
    """
    if isinstance(value, str):
        value = value.split(',')
    elif not isinstance(value, (list, tuple)):
        return []
    names = {}
    for raw in value:
        if not isinstance(raw, str):
            continue
        # A comma separates names on the form, so none may hold one.
        name = clean_tag_name(raw.replace(',', ' ').replace('\x00', ''))
        if len(name) > Tag.MAX_NAME_LENGTH:
            if strict:
                raise TagError(_('A tag can be up to %(count)s characters long.', count=Tag.MAX_NAME_LENGTH))
            name = name[:Tag.MAX_NAME_LENGTH].strip()
        if name:
            names.setdefault(tag_key(name), name)
    if strict:
        check_tag_count(names)
    return list(names.values())[:MAX_TAGS_PER_RECORD]


def check_tag_count(tags):
    """Raise :class:`TagError` if ``tags`` are more than one record can have."""
    if len(tags) > MAX_TAGS_PER_RECORD:
        raise TagError(_('A record can have up to %(count)s tags.', count=MAX_TAGS_PER_RECORD))


def tags_for(names):
    """The tags called ``names``, creating any that do not exist yet.

    ``names`` should already be cleaned by :func:`parse_tag_names`. New tags
    are part of the current transaction; the caller commits.
    """
    wanted = {tag_key(name): name for name in names}
    if not wanted:
        return []
    found = _tags_by_key(wanted)
    # In a fixed order, so two saves adding the same names in a different order
    # cannot each hold one and wait for the other (a deadlock on PostgreSQL).
    missing = [{'name': wanted[key], 'name_key': key} for key in sorted(wanted) if key not in found]
    if missing:
        # Someone else may be adding the same name at this moment. Skipping
        # the conflict lets both saves go through and share the one tag.
        dialect = postgresql if db.session.get_bind().dialect.name == 'postgresql' else sqlite
        db.session.execute(
            dialect.insert(Tag.__table__).on_conflict_do_nothing(index_elements=['name_key']), missing)
        found = _tags_by_key(wanted)
    return [found[key] for key in wanted]


def _tags_by_key(keys):
    return {tag.name_key: tag for tag in Tag.query.filter(Tag.name_key.in_(list(keys)))}


def fuel_tag_names(vehicle_ids):
    """Names of the tags on these vehicles' fuel logs, sorted ignoring case."""
    if not vehicle_ids:
        return []
    rows = (db.session.query(Tag.name)
            .join(fuel_log_tags, fuel_log_tags.c.tag_id == Tag.id)
            .join(FuelLog, FuelLog.id == fuel_log_tags.c.fuel_log_id)
            .filter(FuelLog.vehicle_id.in_(vehicle_ids)).distinct())
    return sorted((name for (name,) in rows), key=tag_key)
