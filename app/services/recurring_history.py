"""Read-only preview of past dates for a new recurring expense."""
from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
from hashlib import sha256

from app.models import Expense


MAX_PAST_PAYMENTS = 500
MATCH_WINDOW = timedelta(days=3)


class HistoryLimitExceeded(ValueError):
    """The schedule has too many past occurrences to display."""


def split_schedule(recurring, today, *, include_past):
    """Count from the original start before allocating any preview rows."""
    start = recurring.start_date
    if today <= start:
        return [], start
    if recurring.frequency in recurring.WEEK_INTERVALS:
        count = (today - start).days // (7 * recurring.WEEK_INTERVALS[recurring.frequency])
    else:
        months = (today.year - start.year) * 12 + today.month - start.month
        count = months // recurring.MONTH_INTERVALS[recurring.frequency]
    due = recurring.following_date(start, count)
    if due < today:
        count += 1
        due = recurring.following_date(start, count)
    if recurring.loan_terms:
        from app.services.loan_interest import payment_count
        term = payment_count(recurring.loan_terms)
        if count >= term:
            count = term
            due = None
            recurring.is_active = False
    if not include_past:
        return [], due
    if count > MAX_PAST_PAYMENTS:
        raise HistoryLimitExceeded
    return [recurring.following_date(start, i) for i in range(count)], due


def possible_matches(recurring, dates):
    """Match within three days either side, including across month and year boundaries."""
    matches = defaultdict(list)
    if dates:
        expenses = Expense.query.filter(
            Expense.vehicle_id == recurring.vehicle_id,
            Expense.category == recurring.category,
            Expense.date.between(dates[0] - MATCH_WINDOW, dates[-1] + MATCH_WINDOW),
        ).order_by(Expense.date, Expense.id)
        for expense in expenses:
            # Occurrences are at least seven days apart, so the windows never overlap.
            index = bisect_left(dates, expense.date - MATCH_WINDOW)
            if index < len(dates) and dates[index] <= expense.date + MATCH_WINDOW:
                matches[dates[index]].append(expense)
    return matches


def match_signature(matches):
    """Detect changes to possible matches since the preview was displayed."""
    rows = [(e.id, e.date.isoformat(), e.cost, e.description)
            for entries in matches.values() for e in entries]
    return sha256(repr(rows).encode()).hexdigest()
