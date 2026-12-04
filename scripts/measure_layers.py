"""Time L1, L2 and L3 Django views in an isolated local history DB with the lab's read-only guard.

This is a query diagnostic. User-visible timings come from measure_layers.mjs.
Requires the existing local lab, an inspection date, a settings snapshot and an output file.
"""
import argparse
import ast
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', required=True)
    parser.add_argument('--lab-root', type=Path, required=True)
    parser.add_argument('--scope-settings', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--scope', action='append', help='Only profile this named scope (repeatable).')
    parser.add_argument('--first-only', action='store_true', help='Collect one diagnostic pass per scope.')
    parser.add_argument('--plan-inputs', type=Path, help='Optional private file for the 20 slowest distinct SELECT statements.')
    args = parser.parse_args()
    if args.plan_inputs and args.out.resolve() == args.plan_inputs.resolve():
        parser.error('Use separate paths for the public summary and private SQL.')
    if args.out.exists() or (args.plan_inputs and args.plan_inputs.exists()):
        parser.error('Choose a new output file to preserve previous observations.')
    sys.path.insert(0, str(ROOT))
    import config
    config.__path__.append(str(args.lab_root.resolve() / 'config'))
    from config import local_readonly, local_full_limit
    import psycopg2
    import pymysql
    from django.conf import settings
    from django.test import RequestFactory
    import django
    from django.core.management import call_command
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
    settings.DEBUG = False
    flags = json.loads(args.scope_settings.read_text(encoding='utf-8-sig'))
    for key in ('DX_DDAY_COLLECTION_REVISIONS', 'DX_COLUMN_HISTORY_REUSE_SCOPES', 'DX_COLUMN_PREPARED_SCOPES'):
        setattr(settings, key, frozenset(flags[key]) if isinstance(flags[key], list) else flags[key])

    # The guard verifies read-only on each new TLS connection, before the application cursor exists.
    def guarded(*args, **kwargs):
        conn = local_readonly.connect(*args, **kwargs)
        from apps.common.query_profile import cursor_factory
        factory = kwargs.get('cursor_factory') or cursor_factory()
        if factory:
            conn.cursor_factory = factory
        return conn

    with tempfile.TemporaryDirectory(prefix='dx-l1-baseline-') as temp, \
         ExitStack() as cleanup, patch.object(psycopg2, 'connect', guarded), patch.object(pymysql, 'connect', local_readonly.deny_mysql):
        history = Path(temp) / 'history.sqlite3'
        seed = args.lab_root.resolve() / 'state/candidate/history.sqlite3'
        with sqlite3.connect(seed.as_uri()+'?mode=ro',uri=True) as source, sqlite3.connect(history) as dest:
            source.backup(dest)
        source.close()
        dest.close()
        settings.DATABASES = {'default': {'ENGINE':'django.db.backends.sqlite3','NAME':str(history)}}
        settings.MONITORING_CACHE_DIR = Path(temp) / 'cache'
        django.setup()
        from django.db import connections
        cleanup.callback(connections.close_all)
        call_command('migrate','dx_layer1',verbosity=0,interactive=False,skip_checks=True)
        from apps.common.query_profile import QueryProfileMiddleware
        from apps.dx.dx_layer1.dashboard import dashboard_api
        from apps.dx.dx_layer1.column_statistics import api as column_api
        factory = RequestFactory()
        log = logging.getLogger('dx.query_profile')
        from apps.common import query_profile
        plan_lock = threading.Lock()
        slow = {}
        timed = query_profile._timed
        def collect_plan(method, query, arguments, keywords):
            start = time.perf_counter()
            result = timed(method, query, arguments, keywords)
            ms = (time.perf_counter() - start) * 1000
            bound = method.__self__.query
            if isinstance(bound, bytes) and bound.lstrip().upper().startswith((b'SELECT ', b'WITH ')):
                key = hashlib.sha256(str(query).encode('utf-8')).hexdigest()[:16]
                with plan_lock:
                    if (key not in slow or slow[key]['ms'] < ms) and (len(slow)<20 or ms>min(r['ms'] for r in slow.values())):
                        slow[key] = {'fingerprint':key,'ms':ms,'scope':name,'sql':bound.decode('utf-8')}
                        if len(slow)>20:
                            del slow[min(slow,key=lambda k:slow[k]['ms'])]
            return result
        if args.plan_inputs:
            cleanup.enter_context(patch.object(query_profile, '_timed', collect_plan))
        records = []
        endpoints = [('daily', dashboard_api.layer_stats, {'dashboard':'1','dashboard_scope':'daily'}),
                     ('periodic',dashboard_api.layer_stats,{'dashboard':'1','dashboard_scope':'periodic'}),
                     ('D-DAY',dashboard_api.collection_status,{'reuse_normal':'1'})]
        endpoints += [('columns:'+country,column_api.overview,{'dashboard':'1','country':country})
                      for country in ('SEA','SEDA','SEG','SEM','SEUK','SEIB','SIEL','TSE')]
        from django.urls import resolve
        extra = [
            ('l2:null', '/dx/layer2/api/stats/', {'section':'null_validation'}),
            ('l2:duplicate', '/dx/layer2/api/stats/', {'section':'anomaly_validation'}),
            ('l2:screen-size', '/dx/layer2/api/null-detail/', {'table':'tv_retail','retailer':'Amazon','column':'screen_size'}),
            ('l3:cross', '/dx/layer3/api/stats/', {'section':'cross_field'}),
            ('l3:category', '/dx/layer3/api/stats/', {'section':'category_spec'}),
            ('l3:offer', '/dx/layer3/api/field-missing-detail-by-field/', {'product_line':'tv','retailer':'Bestbuy','field':'offer'}),
        ]
        extra.extend(('l3:missing:'+retailer, '/dx/layer3/api/field-missing/',
                      {'type':'tv','retailer':retailer}) for retailer in ('Amazon','Bestbuy','Walmart'))
        urls = {name: path for name, path, _ in extra}
        for name, path, params in extra:
            if not args.scope or name in args.scope:
                endpoints.append((name, resolve(path).func, params))
        unknown = set(args.scope or ()) - {name for name, _, _ in endpoints}
        if unknown:
            parser.error('Unknown scope: ' + ', '.join(sorted(unknown)))
        # Reserve both paths before writing any measurements; never replace an earlier capture.
        args.out.touch(exist_ok=False)
        if args.plan_inputs:
            args.plan_inputs.touch(exist_ok=False)
        for name, view, params in endpoints:
            if args.scope and name not in args.scope:
                continue
            for visit in (('first',) if args.first_only else ('first','immediate-revisit','refresh')):
                query = {'date':args.date, **params}
                if visit == 'refresh': query['refresh'] = '1'
                url = ('/dx/layer1/api/column-statistics/overview/' if name.startswith('columns:') else
                       '/dx/layer1/api/collection-status/' if name == 'D-DAY' else '/dx/layer1/api/stats/')
                url = urls.get(name, url)
                request = factory.get(url,query)
                request.user = SimpleNamespace(is_authenticated=True, username='local_fixture', pk=1, id=1)
                request.resolver_match = SimpleNamespace(view_name=name)
                start = time.perf_counter()
                with TestCase().assertLogs(log,level='WARNING') as logs:
                    response = QueryProfileMiddleware(view).profile_request(request)
                elapsed = round((time.perf_counter()-start)*1000,3)
                line = logs.records[-1].getMessage()
                body = json.loads(response.content)
                def statuses(data):
                    if isinstance(data, list):
                        for item in data:
                            yield from statuses(item)
                    if isinstance(data, dict):
                        if isinstance(data.get('status'), str):
                            yield data['status']
                        for value in data.values():
                            yield from statuses(value)
                record = {'scope':name,'visit':visit,'path':url,'query':query,'status':response.status_code,
                          'request_ms':elapsed,'bytes':len(response.content),
                          'query_count':int(line.split(' count=')[1].split()[0]),
                          'sql_ms':float(line.split(' total_ms=')[1].split()[0]),
                          'top20':ast.literal_eval(line.split(' top20=')[1]),
                          'response_keys':list(body),'error':body.get('error'),
                          'partial':body.get('partial'), 'checks':len(body.get('checks',[])),
                          'nested_status_counts':dict(Counter(statuses(body)))}
                records.append(record)
                args.out.write_text(json.dumps({'mode':'local Django view, production PostgreSQL read-only; local SQLite/cache; no browser','date':args.date,'seed':seed.name,'records':records},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print(name,visit,elapsed,record['query_count'],response.status_code,flush=True)
        if args.plan_inputs:
            args.plan_inputs.write_text(json.dumps(list(slow.values()),ensure_ascii=False),encoding='utf-8')


if __name__ == '__main__':
    main()

