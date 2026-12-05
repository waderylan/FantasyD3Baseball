"""Business time, explicitly bound by an isolated simulation or a test."""
from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

_instant = ContextVar('fantasy_business_instant', default=None)


def now():
    return _instant.get() or timezone.now()


def localdate(value=None, timezone=None):
    from django.utils import timezone as django_timezone
    return django_timezone.localdate(now() if value is None else value, timezone=timezone)


def current_year():
    return localdate().year


@contextmanager
def bind(instant):
    if timezone.is_naive(instant):
        raise ValueError('Business time must be timezone-aware.')
    token = _instant.set(instant)
    try:
        yield instant
    finally:
        _instant.reset(token)
