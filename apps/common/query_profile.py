"""Opt-in, request-local DX query timing without SQL or parameter values."""
import contextvars
import hashlib
import heapq
import inspect
import logging
from pathlib import Path
import time
import threading

from django.conf import settings
import psycopg2.extensions
from apps.common.db_timeout import current_timeout

_current = contextvars.ContextVar('dx_query_profile', default=None)
logger = logging.getLogger('dx.query_profile')


def _timed(method, query, args, kwargs):
    profile = _current.get()
    if profile is None:
        return method(query, *args, **kwargs)
    start = time.perf_counter()
    try:
        return method(query, *args, **kwargs)
    finally:
        elapsed = time.perf_counter() - start
        # Only a hash is logged: SQL may contain interpolated secrets or values.
        digest = hashlib.sha256(str(query).encode('utf-8', errors='replace')).hexdigest()[:16]
        frame = inspect.currentframe().f_back.f_back
        if frame and frame.f_code.co_name == 'execute_dx_query' and frame.f_back:
            frame = frame.f_back
        site = 'unknown'
        if frame:
            path = Path(frame.f_code.co_filename)
            try:
                path = path.resolve().relative_to(Path(settings.BASE_DIR).resolve())
            except ValueError:
                path = Path(path.name)
            site = f'{path.as_posix()}:{frame.f_lineno}'
        with profile['lock']:
            if not profile['closed']:
                profile['count'] += 1
                profile['seconds'] += elapsed
                entry = (elapsed, profile['count'], digest, site)
                if len(profile['slowest']) < 20:
                    heapq.heappush(profile['slowest'], entry)
                else:
                    heapq.heappushpop(profile['slowest'], entry)


class ProfiledCursor(psycopg2.extensions.cursor):
    def execute(self, query, *args, **kwargs):
        return _timed(super().execute, query, args, kwargs)

    def executemany(self, query, *args, **kwargs):
        return _timed(super().executemany, query, args, kwargs)


def submit_profiled(pool, function, *args, **kwargs):
    if _current.get() is None and current_timeout() is None:
        return pool.submit(function, *args, **kwargs)
    context = contextvars.copy_context()
    return pool.submit(context.run, function, *args, **kwargs)


def cursor_factory():
    return ProfiledCursor if _current.get() is not None else None


class QueryProfileMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.DEBUG:
            return self.get_response(request)
        return self.profile_request(request)

    def profile_request(self, request):
        """Also used explicitly by the read-only lab with production table names."""
        profile = {'count': 0, 'seconds': 0.0, 'slowest': [],
                   'lock': threading.Lock(), 'closed': False}
        token = _current.set(profile)
        try:
            return self.get_response(request)
        finally:
            _current.reset(token)
            with profile['lock']:
                profile['closed'] = True
                count, seconds, slowest = profile['count'], profile['seconds'], list(profile['slowest'])
            logger.warning('dx_query_profile view=%s count=%s total_ms=%.3f top20=%s',
                           getattr(getattr(request, 'resolver_match', None), 'view_name', None), count, seconds * 1000,
                           [(round(t * 1000, 3), digest, site)
                            for t, _, digest, site in sorted(slowest, reverse=True)])
