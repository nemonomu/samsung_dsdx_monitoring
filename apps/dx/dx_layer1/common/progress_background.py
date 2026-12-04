"""Keep filesystem and history reads off the first collection-count response."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import logging

from django.core.cache import cache


_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='layer1-progress')
_lock = Lock()
_pending = set()
_miss = object()
_log = logging.getLogger(__name__)


def cached_progress(key, load, *, ttl=15):
    """Return ready evidence or enqueue one bounded best-effort refresh."""
    cache_key = f'layer1-progress:{key}'
    ready = cache.get(cache_key, _miss)
    if ready is not _miss:
        return ready
    with _lock:
        if cache_key in _pending or len(_pending) >= 24:
            return None
        _pending.add(cache_key)

    def refresh():
        try:
            cache.set(cache_key, load(), ttl)
        except Exception as exc:
            _log.warning('Collection progress refresh failed: %s', type(exc).__name__)
            cache.set(cache_key, None, 5)
        finally:
            with _lock:
                _pending.discard(cache_key)

    try:
        _pool.submit(refresh)
    except RuntimeError:
        with _lock:
            _pending.discard(cache_key)
    return None
