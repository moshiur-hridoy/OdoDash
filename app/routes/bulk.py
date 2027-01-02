"""Review, then apply: bulk actions on the fuel and expense lists (#42).

Not a blueprint of its own. ``fuel`` and ``expenses`` each register the two
routes, so the write scopes in ``app.permissions`` cover them like any other
write to that area.

The first request only shows what is selected and what would happen, in a
dialog over the list or, without JavaScript, on a page of its own. Nothing
changes until that is submitted, and the whole action is refused if any
selected record is not one the user can see.
"""
from collections import Counter
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import current_user

from app import db
from app.models import Attachment, Vehicle
from app.security import get_safe_redirect_url
from app.services.bulk_changes import move_option, move_records
from app.services.scheduled_backup import get_frequency
from app.services.tags import TagError

ACTIONS = ('edit', 'move', 'delete')
PREVIEW_ROWS = 5
VALUE_CHIPS = 6
MAX_TEXT = 100


@dataclass
class Kind:
    """What differs between the two lists."""
    model: type
    list_endpoint: str
    list_title: str
    apply_endpoint: str
    attachment_column: str
    matching: Callable      # (vehicles, args) -> query for "select all matching"
    title: Callable         # record -> the line that names it
    cost: Callable          # record -> amount
    fields: Callable        # records -> the fields bulk edit offers
    edit: Callable          # (records, changes) -> number changed
    delete: Callable        # records -> None, commits
    titles: dict            # action -> heading with %(count)s
    done: dict              # action -> flash with %(count)s (and %(vehicle)s)


def parse_ids(values):
    ids = (int(part) for value in values for part in value.split(',') if part.isdecimal())
    return list(dict.fromkeys(ids))


def values_in_use(records, label_of):
    """``[(label, count)]`` of what the selected records hold now, commonest first."""
    return Counter(str(label_of(record) or _('None')) for record in records).most_common()


def _selection(kind, vehicles):
    """The records the request names, or None if any of them is off limits."""
    accessible = [vehicle.id for vehicle in vehicles]
    if request.form.get('all_matching') == '1':
        # A vehicle filter that no longer resolves must not widen the selection.
        if request.form.get('vehicle') and request.form.get('vehicle', type=int) not in accessible:
            return None
        records = kind.matching(vehicles, request.form).all()
    else:
        ids = parse_ids(request.form.getlist('ids'))
        records = kind.model.query.filter(
            kind.model.id.in_(ids), kind.model.vehicle_id.in_(accessible)).all() if ids else []
        if len(records) != len(ids):
            return None
    return sorted(records, key=lambda r: (r.date, r.id), reverse=True)


def _return_url(kind, drop=()):
    """Back to the list as it was, minus the filters that no longer apply."""
    url = get_safe_redirect_url(request.form.get('next'), default=None) or url_for(kind.list_endpoint)
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key not in drop]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _in_dialog():
    return request.headers.get('X-Bulk-Dialog') == '1'


def _leave(url):
    """Back to the list.

    The dialog is told where to go instead of being redirected: a redirect
    followed in the background would use up the message meant for the list.
    """
    if _in_dialog():
        return '', 204, {'X-Bulk-Redirect': url}
    return redirect(url)


def _start(kind):
    action = request.form.get('action')
    if action not in ACTIONS:
        abort(400)
    vehicles = current_user.get_all_vehicles()
    records = _selection(kind, vehicles)
    if records is None:
        flash(_('Some of the selected records are not available. Please select them again.'), 'error')
    elif not records:
        flash(_('Select at least one record first.'), 'warning')
    return action, vehicles, records


def _page(kind, action, vehicles, records, error=None):
    attachment_ids = getattr(Attachment, kind.attachment_column)
    dates = [record.date for record in records]
    context = {
        'kind': kind,
        'action': action,
        'title': kind.titles[action] % {'count': len(records)},
        'ids': ','.join(str(record.id) for record in records),
        'count': len(records),
        'back_url': _return_url(kind),
        'error': error,
        'vehicle_names': sorted({record.vehicle.name for record in records}),
        'first_date': min(dates),
        'last_date': max(dates),
        'total': sum(kind.cost(record) for record in records),
        'by_others': sum(1 for record in records if record.user_id != current_user.id),
        'preview': [(r.date, kind.title(r), kind.cost(r)) for r in records[:PREVIEW_ROWS]],
        'more': max(0, len(records) - PREVIEW_ROWS),
    }
    if action == 'edit':
        context['fields'] = kind.fields(records)
        context['chips'] = VALUE_CHIPS
    elif action == 'move':
        options = (move_option(records, vehicle) for vehicle in vehicles)
        context['targets'] = [option for option in options if option['moving']]
    else:
        context['receipts'] = Attachment.query.filter(
            attachment_ids.in_([record.id for record in records])).count()
        context['backups_off'] = get_frequency() == 'off'
    context['dialog'] = _in_dialog()
    template = 'bulk/_review.html' if context['dialog'] else 'bulk/review.html'
    return render_template(template, **context), 422 if error else 200


def review(kind):
    action, vehicles, records = _start(kind)
    if not records:
        return _leave(_return_url(kind))
    return _page(kind, action, vehicles, records)


def _changes(fields):
    """Only the fields the user filled in.

    A typed field may bring its own ``parse``, which raises
    :class:`~app.services.tags.TagError` for a value it refuses.
    """
    changes = {}
    for field in fields:
        value = (request.form.get(field['name']) or '').strip()
        if not value:
            continue
        if 'parse' in field:
            parsed = field['parse'](value)
            if parsed:
                changes[field['name']] = parsed
        elif field['options'] is None:
            changes[field['name']] = value[:MAX_TEXT]
        else:
            allowed = {str(key): key for key, _label in field['options']}
            if value not in allowed:
                abort(400)
            changes[field['name']] = field.get('values', {}).get(value, allowed[value])
    return changes


def apply(kind):
    action, vehicles, records = _start(kind)
    if not records:
        return _leave(_return_url(kind))
    count = len(records)

    if action == 'delete':
        kind.delete(records)
        flash(kind.done[action] % {'count': count}, 'success')
        return _leave(_return_url(kind, drop=('page',)))

    if action == 'edit':
        fields = kind.fields(records)
        try:
            changes = _changes(fields)
            changed = kind.edit(records, changes) if changes else None
        except TagError as error:
            db.session.rollback()
            return _page(kind, action, vehicles, records, error=str(error))
        if changed is None:
            return _page(kind, action, vehicles, records,
                         error=_('Fill in at least one field to change.'))
        db.session.commit()
        flash(kind.done[action] % {'count': changed}, 'success')
        # A filter on a field that just changed would now hide the result.
        drop = {field.get('filter', field['name']) for field in fields if field['name'] in changes}
        if 'category' in drop:
            drop |= {'maintenance_group', 'maintenance_part'}
        return _leave(_return_url(kind, drop=drop))

    target_id = request.form.get('vehicle_id', type=int)
    target = next((vehicle for vehicle in vehicles if vehicle.id == target_id), None)
    if target is None:
        return _page(kind, action, vehicles, records, error=_('Choose a vehicle to move to.'))
    option = move_option(records, db.session.get(Vehicle, target.id))
    if option['blocked'] or not option['moving']:
        return _page(kind, action, vehicles, records, error=_('Choose a vehicle to move to.'))
    readings = request.form.get(f'readings_{target.id}')
    if option['unit_from'] and readings not in ('convert', 'keep'):
        return _page(kind, action, vehicles, records,
                     error=_('Choose what to do with the odometer readings.'))
    moved = move_records(records, target, convert=readings == 'convert')
    db.session.commit()
    flash(kind.done[action] % {'count': moved, 'vehicle': target.name}, 'success')
    return _leave(_return_url(kind, drop=('page',)))
