"""Run six isolated local UI measurements; never targets a remote server."""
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

REPO = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--fixture', type=Path, required=True)
parser.add_argument('--ego', type=Path, required=True)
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
output = root/'comparison.json'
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
    files += [REPO/'scripts/pool_ui_server.py', REPO/'scripts/pool_ui_capture.mjs']
    for path in sorted(files):
        digest.update(path.relative_to(REPO).as_posix().encode('utf8') + b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()

def fixture_hash():
    names = ['monitoring_retail_columns', 'monitoring_missing_exclude_rules', 'monitoring_corrections',
             'tv_retail_com', 'test_monitoring_null_category', 'test_monitoring_null_group',
             'test_monitoring_null_column', 'fixture_null_products']
    data = {}
    with closing(psycopg2.connect(host='127.0.0.1', port=pg_port, user='fixture', dbname='postgres',
                                  options='-c default_transaction_read_only=on')) as conn:
        with conn.cursor() as cursor:
            cursor.execute('SHOW server_encoding')
            encoding = cursor.fetchone()[0]
            cursor.execute('SHOW data_directory')
            if Path(cursor.fetchone()[0]).resolve() != (root/'pg').resolve():
                raise RuntimeError('PostgreSQL data directory is not the isolated fixture')
            for name in names:
                cursor.execute('SELECT row_to_json(t)::text FROM '+name+' t ORDER BY 1')
                data[name] = [row[0] for row in cursor.fetchall()]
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

def run_server(mode, label, port):
    log = (root/('server-'+label+'.log')).open('wb')
    process = subprocess.Popen([sys.executable, str(REPO/'scripts/pool_ui_server.py'),
        '--fixture', str(root), '--pool', str(mode), '--http-port', str(port), '--run', label],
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
           'conditions':'fresh Django process, local app cache, browser cache disabled, PostgreSQL restart; OS cache uncontrolled',
           'runs':[]}

def save_summary():
    pending = root/'comparison.next'
    pending.write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    os.replace(pending, output)

try:
    for index in range(1, 4):
        for mode in (0, 4):
            label = f'off{index}' if mode == 0 else f'on{index}'
            if source_hash() != baseline_source:
                raise RuntimeError('Source changed during comparison')
            if fixture_hash() != baseline_fixture:
                raise RuntimeError('Fixture changed during comparison')
            pg_control('stop')
            pg_control('start')
            port = free_port()
            process, log = run_server(mode, label, port)
            try:
                module = (REPO/'scripts/pool_ui_capture.mjs').as_uri() + '?' + urlencode(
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
            records = [json.loads(line) for line in (root/('run-'+label)/'browser.jsonl').read_text(encoding='utf8').splitlines()]
            if len(records) != 3:
                raise RuntimeError(f'Incomplete browser result: {label}')
            summary['runs'].append({'run':label, 'pool_size':mode, 'records':records})
            save_summary()
            print(label, 'complete', flush=True)
    if source_hash() != baseline_source or fixture_hash() != baseline_fixture:
        raise RuntimeError('Source or fixture changed during comparison')
    summary['status'] = 'complete'
    save_summary()
finally:
    pg_control('stop')
