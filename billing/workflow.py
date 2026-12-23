"""Subscription lifecycle as plain rules, so they are easy to test and to read.

 pending --paid--> active --renewal failed--> past_due --paid--> active
    |                 |                           |
  failed       cancelled at period end      grace period over
    v                 v                           v
cancelled         cancelled                   cancelled
"""

from .models import Subscription

S = Subscription.Status

TRANSITIONS: dict[str, dict[str, str]] = {
    "payment_succeeded": {S.PENDING: S.ACTIVE, S.ACTIVE: S.ACTIVE, S.PAST_DUE: S.ACTIVE},
    "payment_failed": {S.PENDING: S.CANCELLED, S.ACTIVE: S.PAST_DUE, S.PAST_DUE: S.PAST_DUE},
    "period_ended": {S.ACTIVE: S.CANCELLED},
    "grace_ended": {S.PAST_DUE: S.CANCELLED},
}


class InvalidTransition(Exception):
    pass


def next_status(current: str, event: str) -> str:
    try:
        return TRANSITIONS[event][current]
    except KeyError:
        raise InvalidTransition(f"{event} is not allowed when a subscription is {current}") from None
