"""Real loopback PostgreSQL pool checks; never uses application DB credentials."""
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import psycopg2
from django.test import Client, override_settings
from django.urls import path
from apps.common import db, db_pool, query_profile
from apps.dx.dx_layer2.dashboard.api import layer_stats

urlpatterns = [path("dx/layer2/api/stats/", layer_stats)]


@unittest.skipUnless(os.environ.get('DX_POOL_TEST_PG_BIN'), 'isolated PostgreSQL binaries not provided')
class DXPoolPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dx-pool-pg-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.data = Path(cls.temp.name) / 'data'
        cls.bin = Path(os.environ['DX_POOL_TEST_PG_BIN'])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); cls.port = sock.getsockname()[1]
        subprocess.run([str(cls.bin/('initdb.exe' if os.name == 'nt' else 'initdb')),'-D',str(cls.data),'-U','fixture','-A','trust','--no-locale'],
                       check=True,capture_output=True)
        subprocess.run([str(cls.bin/('pg_ctl.exe' if os.name == 'nt' else 'pg_ctl')),'-D',str(cls.data),'-l',str(Path(cls.temp.name)/'server.log'),
                        '-o',f'-h 127.0.0.1 -p {cls.port}','-w','start'],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cls.addClassCleanup(subprocess.run,[str(cls.bin/('pg_ctl.exe' if os.name == 'nt' else 'pg_ctl')),'-D',str(cls.data),'-m','fast','-w','stop'],
                            check=True,capture_output=True)
        cls.config={'host':'127.0.0.1','port':cls.port,'user':'fixture','password':''}
        with psycopg2.connect(dbname='postgres',**cls.config) as conn:
            with conn.cursor() as cursor: cursor.execute('CREATE TABLE fixture (value integer)')

    def setUp(self):
        self.assertIsNone(db_pool._state)
        self.config_patch=patch.object(db,'DB_CONFIG',self.config)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.addCleanup(self.close_pool)

    def close_pool(self):
        if db_pool._state is not None:
            db_pool._state.pool.closeall()
            db_pool._state=None

    def test_statement_timeout_cancels_recovers_and_resets(self):
        from apps.common.db_timeout import cap_statement_timeout, dx_statement_timeout

        for size in (0, 1):
            with self.subTest(pool_size=size), override_settings(DX_DB_POOL_SIZE=size):
                with dx_statement_timeout(1), db.dx_connection(timeout=120) as (conn, cur):
                    cur.execute('SELECT pg_backend_pid()')
                    pid = cur.fetchone()[0]
                    cap_statement_timeout(cur, 12, local=True)
                    with self.assertRaises(psycopg2.errors.QueryCanceled):
                        cur.execute('SELECT pg_sleep(2)')
                    conn.rollback()
                    cur.execute("SELECT current_setting('statement_timeout'), 42")
                    self.assertEqual(cur.fetchone(), ('1s', 42))
                with db.dx_connection() as (_, cur):
                    cur.execute("SELECT current_setting('statement_timeout'), pg_backend_pid()")
                    setting, next_pid = cur.fetchone()
                    self.assertEqual(setting, '0')
                    if size:
                        self.assertEqual(next_pid, pid)
                with db.dx_connection(timeout=120) as (_, cur):
                    cur.execute('SHOW statement_timeout')
                    self.assertEqual(cur.fetchone()[0], '2min')

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_reuse_rollback_session_reset_and_stale_handles(self):
        first=db.get_dx_connection()
        cur=first.cursor(); cur.execute('SELECT pg_backend_pid()'); pid=cur.fetchone()[0]
        cur.execute('INSERT INTO fixture VALUES (1)')
        cur.execute('SET TIME ZONE \'Europe/Paris\'')
        cur.execute('CREATE TEMP TABLE private_temp (value int)')
        saved_execute=cur.execute; saved_commit=first.commit
        first.close(); first.close()
        self.assertTrue(first.closed)
        for action in (lambda:cur.execute('SELECT 1'),lambda:saved_execute('SELECT 1'),saved_commit):
            with self.assertRaises(psycopg2.InterfaceError): action()
        second=db.get_dx_connection()
        try:
            with second.cursor() as c:
                c.execute('SELECT pg_backend_pid()'); self.assertEqual(pid,c.fetchone()[0])
                c.execute('SELECT COUNT(*) FROM fixture'); self.assertEqual(c.fetchone()[0],0)
                c.execute('SHOW TIME ZONE'); self.assertNotEqual(c.fetchone()[0],'Europe/Paris')
                c.execute("SELECT to_regclass('pg_temp.private_temp')"); self.assertIsNone(c.fetchone()[0])
        finally: second.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_committed_session_objects_and_driver_settings_are_reset(self):
        conn=db.get_dx_connection()
        with conn.cursor() as cursor:
            cursor.execute('SELECT pg_backend_pid()'); old_pid=cursor.fetchone()[0]
            cursor.execute('CREATE TEMP TABLE retained_temp (n integer)')
            cursor.execute('LISTEN retained_channel')
            cursor.execute('PREPARE retained_plan AS SELECT 1')
            cursor.execute('SELECT pg_advisory_lock(42)')
        conn.commit()
        conn.set_session(isolation_level='SERIALIZABLE', readonly=True, deferrable=True)
        conn.close()
        conn=db.get_dx_connection()
        try:
            self.assertFalse(conn.autocommit)
            self.assertIn(conn.readonly, (None, False))
            self.assertIn(conn.deferrable, (None, False))
            self.assertIn(conn.isolation_level, (None, psycopg2.extensions.ISOLATION_LEVEL_DEFAULT))
            with conn.cursor() as cursor:
                cursor.execute('SELECT pg_backend_pid()'); self.assertEqual(cursor.fetchone()[0],old_pid)
                cursor.execute("SELECT to_regclass('pg_temp.retained_temp')"); self.assertIsNone(cursor.fetchone()[0])
                cursor.execute('SELECT COUNT(*) FROM pg_listening_channels()'); self.assertEqual(cursor.fetchone()[0],0)
                cursor.execute("SELECT COUNT(*) FROM pg_prepared_statements WHERE name='retained_plan'"); self.assertEqual(cursor.fetchone()[0],0)
                cursor.execute("SELECT COUNT(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()"); self.assertEqual(cursor.fetchone()[0],0)
        finally: conn.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_exception_without_close_releases_without_gc(self):
        def fail():
            conn=db.get_dx_connection(); cursor=conn.cursor()
            cursor.execute('SELECT 1/0')
        try: fail()
        except psycopg2.Error: pass
        conn=db.get_dx_connection(connect_timeout=1)
        with conn.cursor() as cursor:
            cursor.execute('SELECT 42'); self.assertEqual(cursor.fetchone()[0],42)
        conn.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_cursor_alone_keeps_lease_alive(self):
        cursor = db.get_dx_connection().cursor()
        cursor.execute('SELECT 42')
        self.assertEqual(cursor.fetchone()[0], 42)
        owner = cursor.connection
        cursor.close()
        owner.close()
        with self.assertRaises(psycopg2.InterfaceError):
            cursor.execute('SELECT 1')

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_wait_timeout_and_release_to_waiter(self):
        first=db.get_dx_connection()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(db.get_dx_connection,connect_timeout=1)
            with self.assertRaises(psycopg2.pool.PoolError): future.result(timeout=3)
            future=pool.submit(db.get_dx_connection,connect_timeout=3)
            time.sleep(0.1);self.assertFalse(future.done());first.close()
            second=future.result(timeout=3);second.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_profile_factory_does_not_leak(self):
        profile={'count':0,'seconds':0.0,'slowest':[],'lock':threading.Lock(),'closed':False}
        token=query_profile._current.set(profile)
        try:
            with db.dx_connection() as (_, cursor): cursor.execute('SELECT 42'); self.assertEqual(cursor.fetchone()[0],42)
        finally: query_profile._current.reset(token)
        self.assertEqual(profile['count'],1)
        with db.dx_connection() as (_, cursor):
            self.assertNotIsInstance(cursor._cursor,query_profile.ProfiledCursor)
            cursor.execute('SELECT 43');self.assertEqual(cursor.fetchone()[0],43)
        self.assertEqual(profile['count'],1)

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_original_readonly_setting_survives_reuse(self):
        real_connect=psycopg2.connect
        def readonly_connect(*args, **kwargs):
            conn=real_connect(*args, **kwargs)
            conn.set_session(readonly=True)
            return conn
        with patch.object(psycopg2, 'connect', side_effect=readonly_connect):
            first=db.get_dx_connection()
            with first.cursor() as cursor:
                cursor.execute('SHOW transaction_read_only'); self.assertEqual(cursor.fetchone()[0], 'on')
                cursor.execute('SELECT pg_backend_pid()'); pid=cursor.fetchone()[0]
            first.close()
            second=db.get_dx_connection()
            try:
                self.assertTrue(second.readonly)
                with second.cursor() as cursor:
                    cursor.execute('SHOW transaction_read_only'); self.assertEqual(cursor.fetchone()[0], 'on')
                    cursor.execute('SELECT pg_backend_pid()'); self.assertEqual(cursor.fetchone()[0], pid)
                    with self.assertRaises(psycopg2.errors.ReadOnlySqlTransaction):
                        cursor.execute('INSERT INTO fixture VALUES (3)')
            finally: second.close()

    @override_settings(DX_DB_POOL_SIZE=2)
    def test_parallel_leases_are_bounded(self):
        first=db.get_dx_connection(); second=db.get_dx_connection()
        try:
            with first.cursor() as a, second.cursor() as b:
                a.execute('SELECT pg_backend_pid()'); b.execute('SELECT pg_backend_pid()')
                self.assertNotEqual(a.fetchone()[0], b.fetchone()[0])
            with self.assertRaises(psycopg2.pool.PoolError):
                db.get_dx_connection(connect_timeout=1)
        finally:
            first.close(); second.close()
        again=db.get_dx_connection(connect_timeout=1); again.close()

    @override_settings(DX_DB_POOL_SIZE=2)
    def test_parallel_threads_use_separate_bounded_connections(self):
        entered=threading.Barrier(3)
        release=threading.Event()
        def work():
            with db.dx_connection() as (_, cursor):
                cursor.execute('SELECT pg_backend_pid()')
                backend=cursor.fetchone()[0]
                entered.wait(timeout=5)
                release.wait(timeout=5)
                return backend
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures=[executor.submit(work) for _ in range(2)]
            entered.wait(timeout=5)
            try:
                with self.assertRaises(psycopg2.pool.PoolError):
                    db.get_dx_connection(connect_timeout=1)
            finally: release.set()
            pids=[future.result(timeout=5) for future in futures]
        self.assertNotEqual(*pids)

    @unittest.skipUnless(hasattr(os, 'fork'), 'os.fork is unavailable on Windows')
    @override_settings(DX_DB_POOL_SIZE=1)
    def test_forked_child_uses_new_pool_without_closing_parent_connection(self):
        parent=db.get_dx_connection()
        with parent.cursor() as cursor:
            cursor.execute('SELECT pg_backend_pid()'); parent_pid=cursor.fetchone()[0]
        read_fd,write_fd=os.pipe()
        child=os.fork()
        if child==0:
            try:
                os.close(read_fd)
                with db.dx_connection() as (_, cursor):
                    cursor.execute('SELECT pg_backend_pid()')
                    os.write(write_fd,str(cursor.fetchone()[0]).encode('ascii'))
                os._exit(0)
            except BaseException:
                os._exit(2)
        os.close(write_fd)
        child_data=os.read(read_fd,100); os.close(read_fd)
        _,status=os.waitpid(child,0)
        try:
            self.assertEqual(os.waitstatus_to_exitcode(status),0)
            self.assertNotEqual(int(child_data),parent_pid)
            with parent.cursor() as cursor:
                cursor.execute('SELECT pg_backend_pid()'); self.assertEqual(cursor.fetchone()[0],parent_pid)
        finally: parent.close()

    @override_settings(DX_DB_POOL_SIZE=2)
    def test_slow_new_connection_does_not_block_return_or_idle_checkout(self):
        first=db.get_dx_connection()
        real_connect=psycopg2.connect
        connecting=threading.Event(); proceed=threading.Event()
        def slow_connect(*args, **kwargs):
            connecting.set()
            if not proceed.wait(4): raise RuntimeError('test connect did not resume')
            return real_connect(*args, **kwargs)
        with patch.object(psycopg2, 'connect', side_effect=slow_connect):
            with ThreadPoolExecutor(max_workers=1) as executor:
                future=executor.submit(db.get_dx_connection, connect_timeout=4)
                self.assertTrue(connecting.wait(2))
                start=time.monotonic(); first.close()
                self.assertLess(time.monotonic()-start,1.0)
                other=db.get_dx_connection(connect_timeout=1)
                with other.cursor() as cursor:
                    cursor.execute('SELECT 9'); self.assertEqual(cursor.fetchone()[0],9)
                other.close(); proceed.set()
                second=future.result(timeout=5); second.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_pool_lock_wait_uses_checkout_deadline(self):
        first=db.get_dx_connection();first.close()
        state=db_pool._state
        state.pool._lock.acquire()
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                start=time.monotonic()
                future=executor.submit(db.get_dx_connection, connect_timeout=1)
                with self.assertRaises(psycopg2.pool.PoolError): future.result(timeout=3)
                self.assertLess(time.monotonic()-start,2.5)
        finally: state.pool._lock.release()
        again=db.get_dx_connection(connect_timeout=1);again.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_connect_receives_only_remaining_budget(self):
        first=db.get_dx_connection()
        real_connect=psycopg2.connect
        supplied=[]
        def slow_connect(*args, **kwargs):
            supplied.append(kwargs.get('connect_timeout'))
            time.sleep(0.55)
            return real_connect(*args, **kwargs)
        with patch.object(psycopg2, 'connect', side_effect=slow_connect):
            with ThreadPoolExecutor(max_workers=1) as executor:
                future=executor.submit(db.get_dx_connection, connect_timeout=1)
                time.sleep(0.6)
                first._connection.close();first.close()
                with self.assertRaises(psycopg2.pool.PoolError): future.result(timeout=4)
        self.assertEqual(supplied,[2])  # libpq's smallest supported whole-second timeout
        again=db.get_dx_connection(connect_timeout=2);again.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_nested_checkout_times_out_without_leaking(self):
        first=db.get_dx_connection()
        try:
            with self.assertRaises(psycopg2.pool.PoolError):
                db.get_dx_connection(connect_timeout=1)
        finally: first.close()
        again=db.get_dx_connection(connect_timeout=1); again.close()

    @override_settings(DX_DB_POOL_SIZE=1, DEBUG=True, ROOT_URLCONF=__name__,
                       ALLOWED_HOSTS=['testserver'], MIDDLEWARE=[], MONITORING_CACHE_ENABLED=False)
    def test_null_endpoint_loads_settings_before_single_connection_is_borrowed(self):
        from apps.dx.dx_layer2.null_validation import services as nulls
        from apps.dx.dx_layer2.dashboard import services as dashboard
        from apps.common import retail_columns
        with psycopg2.connect(dbname='postgres', **self.config) as direct:
            with direct.cursor() as cursor:
                cursor.execute("""CREATE TABLE test_monitoring_null_category
                    (id integer,category_name text,display_name text,display_order integer,
                     has_retailer boolean,is_active boolean,is_del boolean);
                    CREATE TABLE test_monitoring_null_group
                    (id integer,category_id integer,check_name text,display_name text,
                     table_name text,date_column text,display_order integer,is_active boolean,is_del boolean);
                    CREATE TABLE test_monitoring_null_column
                    (id integer,group_id integer,check_column text,check_type text,
                     display_columns text,query_columns text,query_days integer,is_active boolean,is_del boolean);
                    CREATE TABLE monitoring_retail_columns
                    (id serial, product_line text, column_name text, retailer text,
                     skip_missing_check boolean, is_editable boolean, is_active boolean, is_del boolean);
                    CREATE TABLE monitoring_corrections
                    (table_name text,crawl_date text,correction_type text,status text,retailer text,column_name text);
                    CREATE TABLE fixture_null_products (crawl_datetime timestamp,sku text);
                    INSERT INTO test_monitoring_null_category VALUES (1,'fixture','Fixture',1,false,true,false);
                    INSERT INTO test_monitoring_null_group VALUES (1,1,'fixture','Fixture','fixture_null_products','crawl_datetime',1,true,false);
                    INSERT INTO test_monitoring_null_column VALUES (1,1,'sku','both','','',1,true,false);
                    INSERT INTO fixture_null_products VALUES ('2026-12-02 12:00:00',NULL),('2026-12-02 13:00:00','example');""")
        with patch.object(nulls,'_null_check_config_cache',None), \
             patch.object(nulls,'_null_check_config_cache_time',None), \
             patch.object(retail_columns,'_tse_retail_columns_cache',None), \
             patch.object(retail_columns,'_tse_retail_columns_cache_time',None), \
             patch.object(nulls,'SIEL_SOURCE_CONFIG',{}), \
             patch.object(nulls.seg_validation,'append_null_stats',return_value=0), \
             patch.object(nulls.seuk_null_validation,'append_null_stats',return_value=0), \
             patch.object(nulls.seib_null_validation,'append_null_stats',return_value=0), \
             patch.object(nulls.seda_null_validation,'append_null_stats',return_value=0), \
             patch.object(dashboard,'get_format_stats',side_effect=AssertionError('forbidden')):
            response=Client().get('/dx/layer2/api/stats/',{'date':'2026-12-02','section':'null_validation'})
            payload=response.json()
            self.assertEqual(response.status_code,200)
            self.assertNotIn('error',payload)
            self.assertEqual(payload['summary']['null_issues'],1)
            self.assertEqual(payload['validation_types'][0]['tables'][0]['total_records'],2)
        # Loader failure owns its own connection and must not poison a later one.
        with psycopg2.connect(dbname='postgres', **self.config) as direct:
            with direct.cursor() as cursor: cursor.execute('DROP TABLE test_monitoring_null_column')
        with patch.object(nulls,'_null_check_config_cache',None), \
             patch.object(nulls,'_null_check_config_cache_time',None), \
             patch.object(nulls,'SIEL_SOURCE_CONFIG',{}), \
             patch.object(nulls,'log_error'):
            with db.dx_connection(connect_timeout=1) as (_,cursor):
                cursor.execute('SELECT 1'); self.assertEqual(cursor.fetchone()[0], 1)
                self.assertEqual(nulls.load_null_check_config(cursor=cursor), {})
                cursor.execute('SELECT 42'); self.assertEqual(cursor.fetchone()[0],42)
        with psycopg2.connect(dbname='postgres', **self.config) as direct:
            with direct.cursor() as cursor: cursor.execute('DROP TABLE monitoring_retail_columns')
        with patch.object(retail_columns,'_tse_retail_columns_cache',None), \
             patch.object(retail_columns,'_tse_retail_columns_cache_time',None), \
             patch.object(retail_columns,'log_error'):
            with db.dx_connection(connect_timeout=1) as (_,cursor):
                cursor.execute('SELECT 7'); self.assertEqual(cursor.fetchone()[0],7)
                config=retail_columns.load_tse_retail_columns(cursor=cursor)
                self.assertTrue(all(not v for v in config.values()))
                cursor.execute('SELECT 43'); self.assertEqual(cursor.fetchone()[0],43)

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_close_waits_for_inflight_connection_operation(self):
        first=db.get_dx_connection()
        saved_commit=first.commit
        original=db_pool._ConnectionLease._check
        entered=threading.Event(); proceed=threading.Event(); close_done=threading.Event()
        def paused_check(lease):
            original(lease)
            if lease is first and threading.current_thread().name.startswith('lease-operation'):
                entered.set()
                if not proceed.wait(4): raise RuntimeError('test operation did not resume')
        with patch.object(db_pool._ConnectionLease, '_check', paused_check):
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix='lease-operation') as executor:
                worker=executor.submit(saved_commit)
                self.assertTrue(entered.wait(2))
                closer=threading.Thread(target=lambda: (first.close(), close_done.set()))
                closer.start()
                try:
                    self.assertFalse(close_done.wait(0.2), 'lease returned while commit was still running')
                finally:
                    proceed.set()
                    worker.result(timeout=3)
                    closer.join(timeout=3)
                self.assertTrue(close_done.is_set())
        next_lease=db.get_dx_connection(connect_timeout=1); next_lease.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_close_waits_for_inflight_cursor_operation(self):
        first=db.get_dx_connection(); cursor=first.cursor(); execute=cursor.execute
        original=db_pool._CursorLease._check
        entered=threading.Event(); proceed=threading.Event(); close_done=threading.Event()
        def paused_check(lease):
            original(lease)
            if lease is cursor and threading.current_thread().name.startswith('cursor-operation'):
                entered.set()
                if not proceed.wait(4): raise RuntimeError('test operation did not resume')
        with patch.object(db_pool._CursorLease, '_check', paused_check):
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix='cursor-operation') as executor:
                worker=executor.submit(execute, 'SELECT 1')
                self.assertTrue(entered.wait(2))
                closer=threading.Thread(target=lambda: (first.close(), close_done.set()))
                closer.start()
                try:
                    self.assertFalse(close_done.wait(0.2), 'lease returned while cursor was still running')
                finally:
                    proceed.set(); worker.result(timeout=3); closer.join(timeout=3)
                self.assertTrue(close_done.is_set())
        next_lease=db.get_dx_connection(connect_timeout=1); next_lease.close()

    @override_settings(DX_DB_POOL_SIZE=1)
    def test_server_closed_connection_is_discarded(self):
        first=db.get_dx_connection()
        with first.cursor() as cursor: cursor.execute('SELECT pg_backend_pid()'); pid=cursor.fetchone()[0]
        first.close()
        with psycopg2.connect(dbname='postgres',**self.config) as direct:
            with direct.cursor() as cursor: cursor.execute('SELECT pg_terminate_backend(%s)',(pid,))
        second=db.get_dx_connection(connect_timeout=3)
        try:
            with second.cursor() as cursor: cursor.execute('SELECT pg_backend_pid()'); self.assertNotEqual(pid,cursor.fetchone()[0])
        finally: second.close()
