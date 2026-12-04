"""Run six isolated L2 before/after UI measurements; never targets a remote server."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

import psycopg2
from psycopg2 import sql

REPO = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--fixture', type=Path, required=True)
parser.add_argument('--ego', type=Path, required=True)
parser.add_argument('--baseline', type=Path, required=True)
parser.add_argument('--reverse', action='store_true', help='Run candidate before baseline in each pair.')
parser.add_argument('--trace-html', action='store_true', help='Profile initial HTML requests for diagnosis.')
args = parser.parse_args()
root = args.fixture.resolve()
if root.parent != Path(tempfile.gettempdir()).resolve() or not root.name.startswith('dx-pool-ui-'):
    parser.error('Expected a temporary dx-pool-ui fixture')
info = json.loads((root/'info.json').read_text(encoding='utf-8'))
if Path(info['root']).resolve() != root:
    parser.error('Fixture metadata does not match path')
pg_port = int(info['port'])
pg_ctl = Path(info['bin'])/'pg_ctl.exe'
if not pg_ctl.is_file():
    parser.error('Fixture PostgreSQL binary is missing')
baseline = args.baseline.resolve()
if baseline.parent != Path(tempfile.gettempdir()).resolve() or not baseline.name.startswith('dx-l2-before-'):
    parser.error('Expected a temporary preserved L2 baseline')
manifest_file = baseline/'manifest.json'
manifest_hash = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
output = root/'l2-before-after.json'
if output.exists():
    parser.error('Comparison output already exists')
flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

def pg_control(action):
    command = [str(pg_ctl), '-D', str(root/'pg')]
    if action == 'stop':
        command += ['-m', 'fast', '-w', 'stop']
    else:
        command += ['-l', str(root/'pg.log'), '-o', f'-h 127.0.0.1 -p {pg_port}', '-w', 'start']
    return subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def source_hash():
    digest = hashlib.sha256()
    files = []
    for folder in ('apps', 'config', 'templates', 'static'):
        files.extend(path for path in (REPO/folder).rglob('*')
                     if path.is_file() and path.suffix in ('.py', '.js', '.html', '.css')
                     and '__pycache__' not in path.parts and path != REPO/'config/config.py')
    files += [REPO/'scripts/pool_ui_server.py', REPO/'scripts/l2_null_ui_capture.mjs']
    for path in sorted(files):
        digest.update(path.relative_to(REPO).as_posix().encode('utf8') + b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()

def fixture_hash():
    data = {}
    with closing(psycopg2.connect(host='127.0.0.1', port=pg_port, user='fixture', dbname='postgres',
                                  options='-c default_transaction_read_only=on')) as conn:
        with conn.cursor() as cursor:
            cursor.execute('SHOW server_encoding')
            encoding = cursor.fetchone()[0]
            cursor.execute('SHOW data_directory')
            if Path(cursor.fetchone()[0]).resolve() != (root/'pg').resolve():
                raise RuntimeError('PostgreSQL data directory is not the isolated fixture')
            cursor.execute("SELECT schemaname, tablename FROM pg_tables WHERE schemaname NOT LIKE 'pg_%' AND schemaname <> 'information_schema' ORDER BY 1,2")
            tables = cursor.fetchall()
            for schema, name in tables:
                cursor.execute(sql.SQL('SELECT row_to_json(t)::text FROM {}.{} t ORDER BY 1').format(
                    sql.Identifier(schema), sql.Identifier(name)))
                data[schema+'.'+name] = [row[0] for row in cursor.fetchall()]
    if encoding != 'UTF8':
        raise RuntimeError('Fixture database must use UTF8')
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]

def stop_server(process):
    if process.poll() is None:
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

def run_server(variant, label, port):
    log = (root/('server-'+label+'.log')).open('wb')
    command = [sys.executable, str(REPO/'scripts/pool_ui_server.py'),
        '--fixture', str(root), '--pool', '0', '--http-port', str(port), '--run', label,
        '--verify-manifest', str(baseline)]
    if args.trace_html: command += ['--trace-html']
    if variant == 'before': command += ['--baseline', str(baseline)]
    process = subprocess.Popen(command,
        cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
    for _ in range(300):
        if process.poll() is not None:
            log.close()
            raise RuntimeError(f'Local Django server exited: {label}')
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=.2):
                return process, log
        except OSError:
            time.sleep(.1)
    stop_server(process)
    log.close()
    raise RuntimeError(f'Local Django server did not start: {label}')

try:
    baseline_source = source_hash()
    baseline_fixture = fixture_hash()
except BaseException:
    pg_control('stop')
    raise
summary = {'status':'in_progress', 'source_sha256':baseline_source, 'fixture_sha256':baseline_fixture,
           'baseline_manifest_sha256':manifest_hash, 'conditions':'pool size 0 for both; identical module/template/static verification preloads, fresh Django process, local app cache, browser cache disabled, PostgreSQL restart; OS cache uncontrolled',
           'runs':[]}

def save_summary():
    pending = root/'l2-before-after.next'
    pending.write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    os.replace(pending, output)

try:
    for index in range(1, 4):
        for variant in (('after', 'before') if args.reverse else ('before', 'after')):
            label = f'{variant}{"_reverse" if args.reverse else ""}{index}'
            if hashlib.sha256(manifest_file.read_bytes()).hexdigest() != manifest_hash:
                raise RuntimeError('Baseline manifest changed during comparison')
            if source_hash() != baseline_source:
                raise RuntimeError('Source changed during comparison')
            if fixture_hash() != baseline_fixture:
                raise RuntimeError('Fixture changed during comparison')
            pg_control('stop')
            pg_control('start')
            port = free_port()
            process, log = run_server(variant, label, port)
            try:
                module = (REPO/'scripts/l2_null_ui_capture.mjs').as_uri() + '?' + urlencode(
                    {'fixture':str(root), 'run':label, 'port':port})
                command = [str(args.ego.resolve()), 'nodejs', '-e', f"await import('{module}')"]
                with (root/('ego-'+label+'.log')).open('wb') as browser_log:
                    result = subprocess.run(command, cwd=REPO, stdin=subprocess.DEVNULL,
                        stdout=browser_log, stderr=subprocess.STDOUT, creationflags=flags)
            finally:
                stop_server(process)
                log.close()
            if result.returncode:
                raise RuntimeError(f'Ego measurement failed for {label}; inspect its log')
            records = [json.loads(line) for line in (root/('run-'+label)/'detail-browser.jsonl').read_text(encoding='utf8').splitlines()]
            if len(records) != 5 or [r.get('stage') for r in records] != ['summary','field_summary','detail','item_list','last_page']:
                raise RuntimeError(f'Incomplete browser result: {label}')
            result_run = {'run':label, 'variant':variant, 'pool_size':0, 'records':records}
            if args.trace_html:
                result_run['html_trace'] = json.loads((root/('run-'+label)/'html-trace.json').read_text(encoding='utf8'))
            summary['runs'].append(result_run)
            save_summary()
            print(label, 'complete', flush=True)
    if source_hash() != baseline_source or fixture_hash() != baseline_fixture:
        raise RuntimeError('Source or fixture changed during comparison')
    summary['status'] = 'complete'
    save_summary()
finally:
    pg_control('stop')
