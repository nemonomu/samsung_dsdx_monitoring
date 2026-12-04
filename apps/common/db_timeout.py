"""Statement limits for DX monitoring reads, in seconds."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from django.conf import settings


_seconds = ContextVar('dx_statement_timeout_seconds', default=None)


def current_timeout(seconds=None):
    active = _seconds.get()
    if seconds is None:
        return active
    if type(seconds) is not int or not 1 <= seconds <= 2147483:
        raise ValueError('statement timeout must be a positive integer in seconds (max 2147483)')
    return min(active, seconds) if active is not None else seconds


@contextmanager
def dx_statement_timeout(seconds):
    token = _seconds.set(current_timeout(seconds))
    try:
        yield
    finally:
        _seconds.reset(token)


def dx_read_timeout(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        with dx_statement_timeout(getattr(settings, 'DX_WEB_STATEMENT_TIMEOUT_SECONDS', 20)):
            return view(*args, **kwargs)
    return wrapped


def is_read_timeout(error):
    return _seconds.get() is not None and (
        isinstance(error, TimeoutError)
        or getattr(error, 'pgcode', None) == '57014'
        or getattr(error, 'sqlstate', None) == '57014'
    )


def raise_if_read_timeout(error):
    if is_read_timeout(error):
        raise error


def cap_statement_timeout(cursor, seconds, *, local):
    # pg_settings reports statement_timeout in milliseconds, including zero for unlimited.
    milliseconds = seconds * 1000
    cursor.execute(
        "SELECT set_config('statement_timeout', %s, %s) FROM pg_settings "
        "WHERE name = 'statement_timeout' AND (setting::int = 0 OR setting::int > %s)",
        (str(milliseconds), local, milliseconds),
    )
