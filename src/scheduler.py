"""Scheduling logic: compute the next :26 / :30 check times.

The bot checks for slots at fixed minutes past every hour
(e.g. 10:26, 10:30, 11:26, 11:30, ...). This module answers one
question: given "now", when is the next check?
"""

from __future__ import annotations

from datetime import datetime, timedelta


def next_check_time(now: datetime, check_minutes: list[int]) -> datetime:
    """Return the next datetime at which a check should run.

    If `now` is exactly on a check minute (seconds == 0), that moment
    counts as the next check. Otherwise the next upcoming minute wins,
    rolling into the next hour when needed.
    """
    if not check_minutes:
        raise ValueError("check_minutes must not be empty")
    minutes = sorted(set(check_minutes))

    candidate = now.replace(second=0, microsecond=0)
    for m in minutes:
        if candidate.minute < m or (
            candidate.minute == m and now.second == 0 and now.microsecond == 0
        ):
            return candidate.replace(minute=m)
    # All of this hour's check minutes have passed -> first one next hour.
    return (candidate + timedelta(hours=1)).replace(minute=minutes[0])


def seconds_until(target: datetime, now: datetime) -> float:
    return max(0.0, (target - now).total_seconds())


def upcoming_checks(now: datetime, check_minutes: list[int], count: int = 6) -> list[datetime]:
    """Return the next `count` check times starting from `now`."""
    out = []
    cursor = now
    for _ in range(count):
        nxt = next_check_time(cursor, check_minutes)
        out.append(nxt)
        # Step just past this check so the following call finds the next one.
        cursor = nxt + timedelta(seconds=1)
    return out
