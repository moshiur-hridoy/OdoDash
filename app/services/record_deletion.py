"""Deleting a record together with what hangs off it.

The web pages and the API both delete through here, so neither leaves a
receipt file or a station price behind. Callers check access first.
"""
from flask import current_app

from app import db
from app.models import FuelPriceHistory
from app.services.uploads import remove_unused_upload


def delete_fuel_log(log, user_id):
    """Delete a fuel log, its station price and its receipts, and commit.

    ``user_id`` is whoever is deleting; it narrows the search for price rows
    saved before they were linked to their log.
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
    # unlinked rows so it can never delete another log's price entry.
    entries = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).all()
    if not entries and log.price_per_unit and log.date:
        entries = FuelPriceHistory.query.filter(
            FuelPriceHistory.user_id == user_id,
            FuelPriceHistory.date == log.date,
            FuelPriceHistory.price_per_unit == log.price_per_unit,
            FuelPriceHistory.fuel_log_id.is_(None)
        ).all()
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
