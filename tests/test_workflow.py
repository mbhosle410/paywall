import pytest

from billing.workflow import InvalidTransition, next_status


@pytest.mark.parametrize(
    "status, event, expected",
    [
        ("pending", "payment_succeeded", "active"),
        ("pending", "payment_failed", "cancelled"),
        ("active", "payment_failed", "past_due"),
        ("past_due", "payment_succeeded", "active"),
        ("active", "period_ended", "cancelled"),
        ("past_due", "grace_ended", "cancelled"),
    ],
)
def test_allowed(status, event, expected):
    assert next_status(status, event) == expected


@pytest.mark.parametrize(
    "status, event", [("cancelled", "payment_succeeded"), ("pending", "period_ended"), ("active", "grace_ended")]
)
def test_refused(status, event):
    with pytest.raises(InvalidTransition):
        next_status(status, event)
