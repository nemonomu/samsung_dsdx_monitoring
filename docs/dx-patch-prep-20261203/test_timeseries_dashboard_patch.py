import ast, unittest
from pathlib import Path
from datetime import datetime,date,timedelta
from contextlib import contextmanager
from types import SimpleNamespace
path=Path(__file__).parent/'baseline/apps/dx/dx_layer3/dashboard/api.py'
tree=ast.parse(path.read_text(encoding='utf8'));fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='layer_stats');fn.decorator_list=[]
class Cursor:
 def __init__(self,fail=False):self.fail=fail;self.calls=[]
 def execute(self,sql,*args):
  self.calls.append(sql)
  if self.fail and 'SELECT COUNT(*) FROM safe' in sql: raise RuntimeError('count failed')
 def fetchone(self):return (4,)
class Tests(unittest.TestCase):
 def setUp(self):
  self.cursor=Cursor();self.rollbacks=0
  @contextmanager
  def connection():
   yield SimpleNamespace(rollback=lambda: setattr(self,'rollbacks',self.rollbacks+1)), self.cursor
  self.rules=[];self.count_calls=[]
  self.env={'date':date,'datetime':datetime,'timedelta':timedelta,'JsonResponse':lambda x:x,'dx_connection':connection,'log_error':lambda e:None,'_validate_table_name':lambda x:None,'apply_tv_retail_am_filter':lambda q,*args:q,'load_timeseries_rules':lambda **kwargs:self.rules,'_count_timeseries_anomalies':lambda *args:self.count_calls.append(args) or 0,'get_status':lambda *args,**kwargs:'OK'}
  exec(compile(ast.Module(body=[fn],type_ignores=[]),'<isolated>','exec'),self.env)
 def call(self):return self.env['layer_stats'](SimpleNamespace(GET={'date':'2026-11-30','type':'all','section':'time_series'}))
 def rule(self,product='tv',query='SELECT 1'):
  return {'table_name':'safe','date_column':'created_at','check_type':'price','product_line':product,'detail_name':'test','detail_code':'test','error_message':'','query':query}
 def test_rule_loading_failure_is_error(self):
  def fail(**kwargs): raise RuntimeError('load failed')
  self.env['load_timeseries_rules']=fail
  result=self.call();self.assertEqual(result['checks'][0]['status'],'ERROR');self.assertFalse(self.count_calls)
 def test_count_failure_is_error_on_both_paths(self):
  for product in ('tv','hhp'):
   with self.subTest(product=product):
    self.cursor=Cursor(fail=True);self.rules=[self.rule(product)];self.count_calls=[]
    result=self.call();self.assertEqual(result['checks'][0]['status'],'ERROR');self.assertFalse(self.count_calls)
  self.assertEqual(self.rollbacks,2)
 def test_empty_query_is_error_on_both_paths(self):
  for product in ('tv','hhp'):
   with self.subTest(product=product):
    self.cursor=Cursor();self.rules=[self.rule(product,query='')];self.count_calls=[]
    result=self.call();self.assertEqual(result['checks'][0]['status'],'ERROR');self.assertFalse(self.count_calls)
 def test_loader_keeps_default_and_raises_in_strict_mode(self):
  path=Path(__file__).parent/'baseline/apps/dx/dx_layer3/dashboard/services.py'
  tree=ast.parse(path.read_text(encoding='utf8'))
  loader=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='load_timeseries_rules')
  def fail(): raise RuntimeError('unavailable')
  env={'dx_table':lambda table:table,'get_dx_connection':fail,'log_error':lambda exc:None}
  exec(compile(ast.Module(body=[loader],type_ignores=[]),'<isolated>','exec'),env)
  self.assertEqual(env['load_timeseries_rules'](),[])
  with self.assertRaises(RuntimeError):env['load_timeseries_rules'](strict=True)
 def test_loader_closes_cursor_and_connection_on_errors(self):
  path=Path(__file__).parent/'baseline/apps/dx/dx_layer3/dashboard/services.py'
  loader=next(n for n in ast.parse(path.read_text(encoding='utf8')).body if isinstance(n,ast.FunctionDef) and n.name=='load_timeseries_rules')
  for stage in ('cursor','execute','fetch','cursor_close','success'):
   with self.subTest(stage=stage):
    calls=[]
    class FakeCursor:
     def execute(self,*args):
      if stage=='execute': raise RuntimeError('execute')
     def fetchall(self):
      if stage=='fetch': raise RuntimeError('fetch')
      return []
     def close(self):
      calls.append('cursor.close')
      if stage=='cursor_close': raise RuntimeError('close')
    class FakeConnection:
     def cursor(self):
      if stage=='cursor': raise RuntimeError('cursor')
      return FakeCursor()
     def close(self): calls.append('connection.close')
    env={'dx_table':lambda table:table,'get_dx_connection':lambda:FakeConnection(),'log_error':lambda exc:None}
    exec(compile(ast.Module(body=[loader],type_ignores=[]),'<isolated>','exec'),env)
    if stage in ('cursor','execute','fetch'):
     with self.assertRaises(RuntimeError): env['load_timeseries_rules'](strict=True)
    else: self.assertEqual(env['load_timeseries_rules'](strict=True),[])
    self.assertEqual(calls,['connection.close'] if stage=='cursor' else ['cursor.close','connection.close'])
if __name__=='__main__':unittest.main()
