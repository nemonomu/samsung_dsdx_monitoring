import argparse, json, socket, subprocess, tempfile
from pathlib import Path
import psycopg2

parser = argparse.ArgumentParser(description='Create an isolated loopback PostgreSQL fixture for local UI measurement.')
parser.add_argument('--pg-bin', type=Path, required=True)
bin_path = parser.parse_args().pg_bin.resolve()
root = Path(tempfile.mkdtemp(prefix='dx-pool-ui-'))
with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
subprocess.run([str(bin_path/'initdb.exe'), '-D', str(root/'pg'), '-U', 'fixture',
                '-A', 'trust', '--no-locale', '--encoding=UTF8'], check=True, capture_output=True)
subprocess.run([str(bin_path/'pg_ctl.exe'), '-D', str(root/'pg'), '-l', str(root/'pg.log'),
                '-o', f'-h 127.0.0.1 -p {port}', '-w', 'start'], check=True,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
info={'root':str(root),'port':port,'bin':str(bin_path)}
(root/'info.json').write_text(json.dumps(info),encoding='utf-8')
try:
    with psycopg2.connect(host='127.0.0.1',port=port,user='fixture',dbname='postgres') as c:
        with c.cursor() as cur:
            cur.execute("""
CREATE TABLE monitoring_retail_columns (id serial, product_line text, retailer text, column_name text, skip_missing_check boolean, is_active boolean, is_editable boolean, is_del boolean);
CREATE TABLE monitoring_missing_exclude_rules (id serial, retailer text, table_name text, field_name text, exclude_condition text, is_active boolean);
CREATE TABLE monitoring_corrections (layer integer, correction_type text, table_name text, crawl_date text, retailer text, status text, column_name text, item text);
CREATE TABLE tv_retail_com (item text, account_name text, crawl_datetime text, redirect boolean, sku text);
INSERT INTO monitoring_retail_columns (product_line,retailer,column_name,skip_missing_check,is_active) VALUES ('tv','amazon','sku',false,true);
INSERT INTO tv_retail_com VALUES ('fixture-product','Amazon','2026-11-30 12:00:00',false,'fixture-sku'),('fixture-product','Amazon','2026-12-01 12:00:00',false,NULL);
CREATE TABLE test_monitoring_null_category (id integer, category_name text, display_name text, display_order integer, has_retailer boolean, is_active boolean, is_del boolean);
CREATE TABLE test_monitoring_null_group (id integer, category_id integer, check_name text, display_name text, table_name text, date_column text, display_order integer, is_active boolean, is_del boolean);
CREATE TABLE test_monitoring_null_column (id integer, group_id integer, check_column text, check_type text, display_columns text, query_columns text, query_days integer, is_active boolean, is_del boolean);
CREATE TABLE fixture_null_products (crawl_datetime timestamp, sku text);
INSERT INTO test_monitoring_null_category VALUES (1,'fixture','Fixture',1,false,true,false);
INSERT INTO test_monitoring_null_group VALUES (1,1,'fixture','Fixture','fixture_null_products','crawl_datetime',1,true,false);
INSERT INTO test_monitoring_null_column VALUES (1,1,'sku','both','','',1,true,false);
INSERT INTO fixture_null_products VALUES ('2026-12-02 12:00:00',NULL),('2026-12-02 13:00:00','example');
""")
except BaseException:
    subprocess.run([str(bin_path/'pg_ctl.exe'),'-D',str(root/'pg'),'-m','fast','-w','stop'],capture_output=True)
    raise
print(json.dumps(info))
