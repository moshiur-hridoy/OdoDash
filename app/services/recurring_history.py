"""Read-only preview of past dates for a new recurring expense."""
from collections import defaultdict
from hashlib import sha256

from app.models import Expense


def split_schedule(recurring, today):
    """Return past occurrences and the first occurrence due today or later."""
    past = []
    due = recurring.start_date
    while due < today:
        past.append(due)
        due = recurring.following_date(due)
    return past, due


def possible_matches(recurring, dates):
    """Show same-day expenses even if the historical amount was different."""
    matches = defaultdict(list)
    if dates:
        eligible = set(dates)
        expenses = Expense.query.filter(
            Expense.vehicle_id == recurring.vehicle_id,
            Expense.category == recurring.category,
            Expense.date.between(dates[0], dates[-1]),
        ).order_by(Expense.date, Expense.id)
        for expense in expenses:
            if expense.date in eligible:
                matches[expense.date].append(expense)
    return matches


def match_signature(matches):
    """Detect stale previews, including a previously accepted confirmation."""
    rows = [(e.id, e.date.isoformat(), e.cost, e.description)
            for entries in matches.values() for e in entries]
    return sha256(repr(rows).encode()).hexdigest()
