"""Optional process-local psycopg2 pool with close-compatible leases."""
import os
import math
import time
import threading
from functools import wraps

import psycopg2
from psycopg2.pool import ThreadedConnectionPool

_DEFAULT_WAIT = 10
_state = None
_state_lock = threading.Lock()
_inherited = []


class _Pool(ThreadedConnectionPool):
    def __init__(self, size, **kwargs):
        # Start without opening a connection; retain up to the configured limit.
        super().__init__(0, size, **kwargs)
        self.minconn = size

    def checkout(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self._lock.acquire(timeout=remaining):
            raise psycopg2.pool.PoolError('timed out waiting for a DX database connection')
        try:
            if self.closed:
                raise psycopg2.pool.PoolError('connection pool is closed')
            if self._pool:
                return self._getconn()
            key = self._getkey()
        finally:
            self._lock.release()

        # libpq has a minimum two-second, integer-second connect timeout.
        # Do not hold the pool lock during network connection establishment.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise psycopg2.pool.PoolError('timed out waiting for a DX database connection')
        kwargs = dict(self._kwargs, connect_timeout=max(2, math.ceil(remaining)))
        conn = psycopg2.connect(*self._args, **kwargs)
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self._lock.acquire(timeout=remaining):
            conn.close()
            raise psycopg2.pool.PoolError('timed out waiting for a DX database connection')
        try:
            if self.closed:
                conn.close()
                raise psycopg2.pool.PoolError('connection pool is closed')
            self._used[key] = conn
            self._rused[id(conn)] = key
        finally:
            self._lock.release()
        return conn


class _State:
    def __init__(self, size, **kwargs):
        self.pid = os.getpid()
        self.size = size
        self.slots = threading.BoundedSemaphore(size)
        self.defaults = {}
        self.pool = _Pool(size, **kwargs)


def _after_fork():
    global _state, _state_lock
    # Never call libpq close in the child: the inherited socket also belongs to
    # the parent. Keep references alive until this child exits.
    if _state is not None:
        _inherited.append(_state)
    _state = None
    _state_lock = threading.Lock()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork)


def _state_for(size, kwargs):
    global _state
    with _state_lock:
        if _state is not None and _state.pid != os.getpid():
            _after_fork()
        if _state is None:
            _state = _State(size, **kwargs)
        elif _state.size != size:
            raise RuntimeError('DX_DB_POOL_SIZE cannot change while the process is running')
        return _state


class _CursorLease:
    def __init__(self, owner, cursor):
        object.__setattr__(self, '_owner', owner)
        object.__setattr__(self, '_cursor', cursor)

    def _check(self):
        self._owner._check()
        if self._cursor.closed:
            raise psycopg2.InterfaceError('cursor already closed')

    @property
    def connection(self):
        self._check()
        return self._owner

    @property
    def closed(self):
        return self._owner.closed or self._cursor.closed

    def close(self):
        with self._owner._lock:
            if not self._owner.closed:
                self._cursor.close()

    def __getattr__(self, name):
        with self._owner._lock:
            self._check()
            value = getattr(self._cursor, name)
        if callable(value):
            @wraps(value)
            def call(*args, **kwargs):
                with self._owner._lock:
                    self._check()
                    return value(*args, **kwargs)
            return call
        return value

    def __setattr__(self, name, value):
        with self._owner._lock:
            self._check()
            setattr(self._cursor, name, value)

    def __enter__(self):
        with self._owner._lock:
            self._check()
            self._cursor.__enter__()
            return self

    def __exit__(self, *args):
        with self._owner._lock:
            self._check()
            return self._cursor.__exit__(*args)

    def __iter__(self):
        with self._owner._lock:
            self._check()
            return self

    def __next__(self):
        with self._owner._lock:
            self._check()
            return next(self._cursor)


class _ConnectionLease:
    def __init__(self, state, connection, defaults):
        object.__setattr__(self, '_state', state)
        object.__setattr__(self, '_connection', connection)
        object.__setattr__(self, '_defaults', defaults)
        object.__setattr__(self, '_pid', os.getpid())
        object.__setattr__(self, '_released', False)
        object.__setattr__(self, '_lock', threading.Lock())
        object.__setattr__(self, '_cursors', [])

    @property
    def closed(self):
        return int(self._released or self._pid != os.getpid() or self._connection.closed)

    def _check(self):
        if self.closed:
            raise psycopg2.InterfaceError('connection already closed')

    def cursor(self, *args, **kwargs):
        with self._lock:
            self._check()
            cursor = self._connection.cursor(*args, **kwargs)
            self._cursors.append(cursor)
            return _CursorLease(self, cursor)

    def close(self):
        if self._pid != os.getpid():
            object.__setattr__(self, '_released', True)
            return
        with self._lock:
            if self._released:
                return
            object.__setattr__(self, '_released', True)
            discard = bool(self._connection.closed)
            try:
                for cursor in self._cursors:
                    cursor.close()
                if not discard:
                    if self._connection.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                        self._connection.rollback()
                    self._connection.cursor_factory = None
                    self._connection.autocommit = True
                    with self._connection.cursor() as cursor:
                        cursor.execute('DISCARD ALL')
                    isolation, readonly, deferrable, _autocommit = self._defaults
                    self._connection.isolation_level = isolation
                    self._connection.readonly = readonly
                    self._connection.deferrable = deferrable
            except Exception:
                discard = True
            try:
                if discard:
                    self._state.defaults.pop(id(self._connection), None)
                self._state.pool.putconn(self._connection, close=discard)
            except Exception:
                self._state.defaults.pop(id(self._connection), None)
                self._connection.close()
                raise
            finally:
                self._state.slots.release()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __getattr__(self, name):
        with self._lock:
            self._check()
            value = getattr(self._connection, name)
        if callable(value) and name != 'cursor_factory':
            @wraps(value)
            def call(*args, **kwargs):
                with self._lock:
                    self._check()
                    return value(*args, **kwargs)
            return call
        return value

    def __setattr__(self, name, value):
        with self._lock:
            self._check()
            setattr(self._connection, name, value)

    def __enter__(self):
        with self._lock:
            self._check()
            self._connection.__enter__()
            return self

    def __exit__(self, *args):
        with self._lock:
            self._check()
            return self._connection.__exit__(*args)


def connect(size, *, connect_timeout=None, cursor_factory=None, statement_timeout=None, **kwargs):
    if size < 1:
        raise ValueError('pool size must be positive')
    state = _state_for(size, kwargs)
    wait = connect_timeout if connect_timeout is not None else _DEFAULT_WAIT
    if wait <= 0:
        raise ValueError('connect_timeout must be positive when pooling')
    deadline = time.monotonic() + wait
    if not state.slots.acquire(timeout=wait):
        raise psycopg2.pool.PoolError('timed out waiting for a DX database connection')
    conn = None
    try:
        for attempt in range(2):
            conn = state.pool.checkout(deadline)
            try:
                if conn.closed:
                    raise psycopg2.InterfaceError('connection already closed')
                defaults = state.defaults.setdefault(id(conn), (conn.isolation_level, conn.readonly, conn.deferrable, conn.autocommit))
                conn.cursor_factory = None
                conn.autocommit = True
                with conn.cursor() as cursor:
                    if statement_timeout is None:
                        cursor.execute('SELECT 1')
                    else:
                        from apps.common.db_timeout import cap_statement_timeout
                        cap_statement_timeout(cursor, statement_timeout, local=False)
                conn.autocommit = defaults[3]
                if time.monotonic() >= deadline:
                    raise psycopg2.pool.PoolError('timed out waiting for a DX database connection')
                break
            except (psycopg2.Error, OSError):
                state.defaults.pop(id(conn), None)
                state.pool.putconn(conn, close=True)
                conn = None
                if attempt:
                    raise
        conn.cursor_factory = cursor_factory
        return _ConnectionLease(state, conn, defaults)
    except BaseException:
        if conn is not None:
            try:
                state.defaults.pop(id(conn), None)
                state.pool.putconn(conn, close=True)
            except Exception:
                pass
        state.slots.release()
        raise
