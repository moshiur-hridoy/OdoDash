"""Deleting a record together with what hangs off it.

The web pages, the API and the Telegram bot delete through here, so none of
them leaves a receipt file or a station price behind. Callers check access
first.
"""
from flask import current_app

from app import db
from app.models import FuelPriceHistory
from app.services.uploads import remove_unused_upload


def delete_fuel_log(log, user_id=None):
    """Delete a fuel log, its station price and its receipts, and commit.

    ``user_id`` is whoever is deleting. Give it to also look for that user's
    price rows saved before they were linked to their log; leave it out for a
    log too new to have one.
    """
    # Clean up matching fuel price history entries and keep each affected
    # station's usage counter in step with the chart view (#252): deleting a
    # log must decrement the overview "used N times" counter, not just drop the
    # price-history row the chart reads from.
    # Prefer the exact FK link (#254); the legacy heuristic only considers
    # unlinked rows so it can never delete another log's price entry.
    entries = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).all()
    if not entries and user_id and log.price_per_unit and log.date:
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

    _delete_with_receipts(log)


def delete_expense(expense):
    """Delete an expense and its receipts, and commit."""
    _delete_with_receipts(expense)


def _delete_with_receipts(record):
    filenames = [attachment.filename for attachment in record.attachments.all()]
    db.session.delete(record)
    db.session.commit()
    # Only after the commit: a file goes once no record points at it.
    for filename in filenames:
        remove_unused_upload(current_app.config['UPLOAD_FOLDER'], filename)
