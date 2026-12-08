"""Deleting a record together with what hangs off it.

The web pages, the API and the Telegram bot delete through here, so none of
them leaves a receipt file or a station price behind. Callers check access
first.
"""
from datetime import timedelta

from flask import current_app

from app import db
from app.models import FuelPriceHistory
from app.services.uploads import remove_unused_upload


# The add and quick-add forms save a log's price row straight after the log.
_SAVED_TOGETHER = timedelta(seconds=10)


def unlinked_price_rows(log, user_id, date, price):
    """Price rows saved for ``log`` before they carried its id (#254).

    A live price sync writes unlinked rows too, under the station owner's id,
    so a matching date and price is not enough: the row must also have been
    saved together with the log. A row that an old version added when the log
    was edited later does not pass, and stays until removed by hand.
    """
    if not log.created_at:
        return []
    return FuelPriceHistory.query.filter(
        FuelPriceHistory.user_id == user_id,
        FuelPriceHistory.date == date,
        FuelPriceHistory.price_per_unit == price,
        FuelPriceHistory.fuel_log_id.is_(None),
        FuelPriceHistory.created_at.between(
            log.created_at, log.created_at + _SAVED_TOGETHER),
    ).all()


def delete_fuel_log(log, user_id=None):
    """Delete a fuel log, its station price and its receipts, and commit.

    ``user_id`` is whoever is deleting. Give it to also look for that user's
    price rows saved before they were linked to their log; leave it out for a
    log too new to have one.
    """
    delete_fuel_logs([log], user_id)


def delete_fuel_logs(logs, user_id):
    """:func:`delete_fuel_log` for several logs, in one commit."""
    for log in logs:
        _delete_price_rows(log, user_id)
    _delete_with_receipts(logs)


def delete_expense(expense):
    """Delete an expense and its receipts, and commit."""
    delete_expenses([expense])


def delete_expenses(expenses):
    """:func:`delete_expense` for several expenses, in one commit."""
    _delete_with_receipts(expenses)


def _delete_price_rows(log, user_id):
    # Clean up matching fuel price history entries and keep each affected
    # station's usage counter in step with the chart view (#252): deleting a
    # log must decrement the overview "used N times" counter, not just drop the
    # price-history row the chart reads from.
    # Prefer the exact FK link (#254); the legacy heuristic only considers
    # unlinked rows saved with this log, which leaves other logs' price entries
    # and synced station prices alone.
    entries = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).all()
    if not entries and user_id and log.price_per_unit and log.date:
        entries = unlinked_price_rows(log, user_id, log.date, log.price_per_unit)
    for entry in entries:
        station = entry.station
        if station and station.times_used:
            station.times_used = max(0, station.times_used - 1)
        db.session.delete(entry)


def _delete_with_receipts(records):
    filenames = []
    for record in records:
        filenames += [attachment.filename for attachment in record.attachments.all()]
        db.session.delete(record)
    db.session.commit()
    # Only after the commit: a file goes once no record points at it.
    for filename in filenames:
        remove_unused_upload(current_app.config['UPLOAD_FOLDER'], filename)
