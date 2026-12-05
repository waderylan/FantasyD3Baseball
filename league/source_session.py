"""Scoped live-source policy and wall-time request evidence.

The simulation clock never changes source retrieval timestamps. Context-local
state reaches nested recovery calls without changing ordinary scraper defaults.
"""
import datetime as dt
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class LiveSourceSession:
    observer: object
    capture_dir: object = None


_session = ContextVar('fantasy_live_source_session', default=None)


def current_source_session():
    return _session.get()


@contextmanager
def live_sources(observer, *, capture_dir=None):
    """Force fresh network retrieval throughout this context, including recovery."""
    token = _session.set(LiveSourceSession(observer=observer, capture_dir=capture_dir))
    try:
        yield
    finally:
        _session.reset(token)


@contextmanager
def observe_source_request(url, *, transport='http'):
    session = current_source_session()
    event = {'url': url, 'transport': transport, 'cache_read': False, 'http_attempted': False,
             'started_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'http_status': None}
    started = time.monotonic()
    try:
        yield event
        event['status'] = 'ok'
    except Exception as exc:
        event.update(status='error', error=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        event['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
        event['elapsed_ms'] = round((time.monotonic() - started) * 1000, 3)
        if session:
            session.observer(event)
