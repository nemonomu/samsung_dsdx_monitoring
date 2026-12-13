"""Short-lived DX aggregate cache shared by workers on one server.

Only explicitly decorated, user-independent aggregate views are cached. The
directory must be private to the application, outside static/media roots.
"""
import hashlib
import json
import logging
import os
import tempfile
import time
import uuid
from datetime import date
from functools import lru_cache, wraps
from pathlib import Path

from django.conf import settings
from django.core.cache.backends.filebased import FileBasedCache
from django.core.files import locks
from django.http import HttpResponse

logger = logging.getLogger(__name__)
TTL = 60


def _root():
    directory = getattr(settings, 'MONITORING_CACHE_DIR', None)
    base = Path(directory) if directory is not None else settings.BASE_DIR / '.cache' / 'dx-monitoring'
    root = base / ('test' if settings.DEBUG else 'production')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@lru_cache(maxsize=4)
def _backend(root):
    return FileBasedCache(str(root / 'responses'), {
        'TIMEOUT': TTL, 'OPTIONS': {'MAX_ENTRIES': 512},
    })


def _generation_state(root):
    try:
        raw = (root / 'generation').read_text(encoding='ascii')
    except FileNotFoundError:
        raw = 'initial'
    # Existing workers and previous versions used a single opaque generation.
    if not raw.startswith('{'):
        return {'all': raw, 'any': raw}
    return json.loads(raw)


def _scope_key(region, layer):
    return f'{region or "*"}:{layer}'


def _generation(root, scope=None):
    state = _generation_state(root)
    if scope is None:
        return state['any']
    key = _scope_key(*scope)
    return f"{state['all']}:{key}:{state.get(key, 'initial')}"


def _ttl(scope):
    if scope is None:
        return TTL
    return getattr(settings, 'DX_MONITORING_CACHE_TTL_BY_LAYER', {}).get(scope[1], TTL)


def monitoring_cache_generation(scope=None):
    """Generation of a scoped snapshot or, by default, all DX data."""
    return _generation(_root(), scope)


def invalidate_monitoring_cache(scopes=()):
    """Update affected generations atomically across processes; no scope means all."""
    path = None
    try:
        root = _root()
        with (root / 'generation.lock').open('a+b') as lock:
            if not locks.lock(lock, locks.LOCK_EX):
                raise OSError('File locking unavailable')
            try:
                token = uuid.uuid4().hex
                if scopes:
                    state = _generation_state(root)
                    state['any'] = token
                    for region, layer in scopes:
                        state[_scope_key(region, layer)] = token
                        state[_scope_key(None, layer)] = token
                    generation = json.dumps(state, separators=(',', ':'))
                else:
                    generation = token
                with tempfile.NamedTemporaryFile(mode='w', dir=root, delete=False,
                                                 encoding='ascii') as file:
                    path = file.name
                    file.write(generation)
                os.replace(path, root / 'generation')
            finally:
                locks.unlock(lock)
    except OSError:
        logger.warning('DX aggregate cache invalidation failed', exc_info=True)
    finally:
        try:
            if path and os.path.exists(path):
                os.unlink(path)
        except OSError:
            logger.warning('DX cache temporary file cleanup failed', exc_info=True)


def _has_error(value, *, reject_partial=False):
    if isinstance(value, dict):
        if value.get('error') or value.get('refresh_error'):
            return True
        if reject_partial and (value.get('partial') or value.get('has_error')):
            return True
        statuses = ('ERROR', 'PARTIAL') if reject_partial else ('ERROR',)
        if any(str(value.get(key, '')).upper() in statuses
               for key in ('status', 'overall_status')):
            return True
        return any(_has_error(item, reject_partial=reject_partial) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_error(item, reject_partial=reject_partial) for item in value)
    return False


def _value_digest(namespace, identity):
    return hashlib.sha256(json.dumps(['value', namespace, identity],
                                    sort_keys=True).encode()).hexdigest()


def monitoring_cached_value(namespace, identity, loader=None, *, cacheable=None, refresh=False,
                            lock_namespace=None, scope=None):
    """Read a shared snapshot; optionally compute it once on a cache miss.

    A lookup without a loader returns None on a miss. Callers may reuse a
    broader snapshot without writing a narrower copy and extending its TTL.
    FileBasedCache deserializes a fresh object for every hit, so source context
    added to one review page cannot mutate another page's saved audit values.
    """
    if not getattr(settings, 'MONITORING_CACHE_ENABLED', True):
        return loader() if loader else None
    ttl = _ttl(scope)
    digest = _value_digest(namespace, identity)
    lock_name = f'lock-{lock_namespace}-{digest[:2]}' if lock_namespace else 'lock-' + digest[:2]
    result, computed, computing = None, False, False
    try:
        root = _root()
        cache = _backend(root)
        with (root / lock_name).open('a+b') as lock:
            if not locks.lock(lock, locks.LOCK_EX):
                raise OSError('File locking unavailable')
            try:
                generation = _generation(root, scope)
                key = f'{generation}:{ttl}:{digest}'
                entry = cache.get(key)
                if entry is not None and not refresh:
                    return entry['value']
                if loader is None:
                    return None
                started = time.time()
                computing = True
                result = loader()
                computing, computed = False, True
                remaining = ttl - (time.time() - started)
                if (remaining > 0 and generation == _generation(root, scope)
                        and (cacheable(result) if cacheable else not _has_error(result))):
                    cache.set(key, {'value': result}, timeout=remaining)
                elif refresh:
                    cache.delete(key)
            finally:
                locks.unlock(lock)
    except (OSError, ValueError):
        if computing:
            raise
        logger.warning('DX snapshot cache unavailable; using uncached result', exc_info=True)
    return result if computed else loader() if loader else None


def cached_monitoring_stats(view=None, *, reject_partial=False, scope=None):
    """Coalesce identical requests; expire source data from the start of the read."""
    if view is None:
        return lambda actual_view: cached_monitoring_stats(actual_view, reject_partial=reject_partial, scope=scope)

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if (getattr(request, 'method', 'GET') != 'GET'
                or not getattr(getattr(request, 'user', None), 'is_authenticated', False)
                or not getattr(settings, 'MONITORING_CACHE_ENABLED', True)):
            return view(request, *args, **kwargs)
        read_scope = scope(request) if callable(scope) else scope
        ttl = _ttl(read_scope)
        started = time.time()
        query = sorted((key, request.GET.getlist(key)) for key in request.GET
                       if key != 'refresh')
        identity = json.dumps([view.__module__, view.__name__, date.today().isoformat(), query])
        # Older responses can contain zero counts with no indication that SQL failed.
        if reject_partial:
            identity = 'complete-stats-v1:' + identity
        digest = hashlib.sha256(identity.encode()).hexdigest()
        response = None
        computing = False
        try:
            root = _root()
            cache = _backend(root)
            # Fixed lock buckets bound file count; OS releases locks on exit.
            with (root / ('lock-' + digest[:2])).open('a+b') as lock:
                if not locks.lock(lock, locks.LOCK_EX):
                    raise OSError('File locking unavailable')
                try:
                    generation = _generation(root, read_scope)
                    key = f'{generation}:{ttl}:{digest}'
                    entry = cache.get(key)
                    force = request.GET.get('refresh') == '1'
                    if entry and (not force or entry['started'] > started
                                  or (not reject_partial and entry['started'] == started)):
                        response = HttpResponse(entry['content'], content_type='application/json')
                    else:
                        read_started = time.time()
                        computing = True
                        response = view(request, *args, **kwargs)
                        computing = False
                        remaining = ttl - (time.time() - read_started)
                        if (response.status_code == 200 and not response.streaming
                                and remaining > 0 and _generation(root, read_scope) == generation
                                and not response.cookies
                                and not _has_error(json.loads(response.content), reject_partial=reject_partial)):
                            cache.set(key, {'content': response.content, 'started': read_started},
                                      timeout=remaining)
                        elif force and reject_partial:
                            cache.delete(key)
                finally:
                    locks.unlock(lock)
        except (OSError, ValueError):
            if computing:
                raise
            logger.warning('DX aggregate cache unavailable; using uncached result', exc_info=True)
        if response is None:
            response = view(request, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response
    return wrapped


class MonitoringCacheInvalidationMiddleware:
    """Discard aggregates before and after DX writes, even partial failures.

Generation checks also prevent a read already in flight from repopulating an
old result after a write. Legacy layer URLs use the same invalidation path.
"""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # VM operations never change Layer 1/2 statistics.
        if request.path_info.startswith('/dx/infra/api/'):
            return self.get_response(request)
        # These routes write separate records or copy originals to backup tables.
        if request.path_info in ('/dx/documents/manual/save/',
                                 '/dx/layer1/retail/api/backup/',
                                 '/layer1/retail/api/backup/',
                                 '/dx/layer2/api/admin-review/check/',
                                 '/layer2/api/admin-review/check/',
                                 '/dx/layer1/rank/api/review/',
                                 '/dx/layer1/api/column-statistics/notes/'):
            return self.get_response(request)
        invalidate = (request.method not in ('GET', 'HEAD', 'OPTIONS')
                      and request.path_info.startswith((
                          '/dx/', '/layer1/', '/layer2/', '/layer3/', '/layer4/', '/layer5/')))
        if not invalidate:
            return self.get_response(request)
        from apps.common.cache_scopes import write_scopes
        scopes = write_scopes(request)
        invalidate_monitoring_cache(scopes)
        try:
            return self.get_response(request)
        finally:
            invalidate_monitoring_cache(scopes)
