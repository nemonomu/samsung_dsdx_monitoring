import ast, os, unittest
from pathlib import Path
from threading import Lock
from unittest.mock import patch
path = Path(__file__).parent / 'baseline/apps/dx/dx_layer3/dashboard/api.py'
tree = ast.parse(path.read_text(encoding='utf8'))
fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_count_timeseries_anomalies')
env = {'Lock':Lock, 'os':os, 'monotonic':lambda:1, 'monitoring_cache_generation':lambda:'v1', '_TIMESERIES_QUERY_TIMEOUT':'12000ms', '_TIMESERIES_SAVEPOINT':'layer3_timeseries_rule', '_TIMESERIES_TIMEOUT_TTL':300, '_timeseries_timeouts':{}, '_timeseries_timeouts_lock':Lock()}
exec(compile(ast.Module(body=[fn], type_ignores=[]),'<isolated>', 'exec'),env)
class Cancelled(Exception): pgcode='57014'
class Cursor:
 def __init__(self): self.fail=True; self.calls=[]
 def execute(self, sql, params=None):
  self.calls.append(sql)
  if sql == 'SELECT count' and self.fail: raise Cancelled()
 def fetchone(self): return (7,)
class Tests(unittest.TestCase):
 def setUp(self): env['_timeseries_timeouts'].clear()
 @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS':'1'})
 def test_timeout_retry_success_and_failed_retry(self):
  c=Cursor();count=env['_count_timeseries_anomalies']
  with self.assertRaises(Cancelled):count(c,'SELECT count',('date',))
  with self.assertRaises(TimeoutError):count(c,'SELECT count',('date',))
  with self.assertRaises(Cancelled):count(c,'SELECT count',('date',),True)
  c.fail=False
  self.assertEqual(count(c,'SELECT count',('date',),True),7)
  self.assertEqual(count(c,'SELECT count',('date',)),7)
  self.assertEqual(c.calls.count('SELECT count'),4)
 def test_both_rule_paths_pass_refresh(self):
  layer=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='layer_stats')
  calls=[n for n in ast.walk(layer) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='_count_timeseries_anomalies']
  self.assertEqual(len(calls),2)
  for call in calls:
   self.assertEqual(len(call.args),4)
   self.assertEqual(ast.unparse(call.args[3]),"request.GET.get('refresh') == '1'")
if __name__=='__main__':unittest.main()
