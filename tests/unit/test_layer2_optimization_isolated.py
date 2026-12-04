import ast
import sys
import time
import types
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch


def load_functions(path, names, env):
    env.setdefault('phase2_enabled', lambda: True)
    env.setdefault('rule_cache_enabled', lambda: True)
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec'), env)
    return env

class L2OptimizationsTests(unittest.TestCase):
    def test_null_config_cache_observes_generation_and_does_not_cache_racing_read(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        generation = Mock(side_effect=['a','a', 'a', 'b','c', 'c','c'])
        cache_module = types.ModuleType('apps.common.monitoring_cache')
        cache_module.monitoring_cache_generation = generation
        query = Mock(return_value=[])
        env = {'_null_check_config_cache':None, '_null_check_config_cache_time':None,
               '_null_check_config_cache_generation':None, '_CACHE_TTL':60, 'time':time,
               'dx_table':lambda name:name, 'execute_dx_query':query,
               'SIEL_SOURCE_CONFIG':{}, 'SIEL_NULL_COLUMNS':{},
               'raise_if_read_timeout':lambda error:None, 'log_error':lambda *args:None}
        fn = load_functions(path, {'load_null_check_config'}, env)['load_null_check_config']
        with patch.dict(sys.modules, {'apps.common.monitoring_cache': cache_module}):
            self.assertEqual(fn(), {})
            self.assertEqual(fn(), {})
            self.assertEqual(query.call_count, 1)
            self.assertEqual(fn(), {})
            self.assertEqual(query.call_count, 2)
            self.assertEqual(fn(), {})
            self.assertEqual(query.call_count, 3)
            self.assertEqual(env['_null_check_config_cache_generation'], 'c')

    def test_rule_cache_opt_out_preserves_existing_ttl_without_generation_lookup(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        query = Mock(return_value=[])
        env = {'_null_check_config_cache':None, '_null_check_config_cache_time':None,
               '_null_check_config_cache_generation':None, '_CACHE_TTL':60, 'time':time,
               'dx_table':lambda name:name, 'execute_dx_query':query,
               'SIEL_SOURCE_CONFIG':{}, 'SIEL_NULL_COLUMNS':{},
               'rule_cache_enabled':lambda:False, 'raise_if_read_timeout':lambda error:None,
               'log_error':lambda *args:None}
        fn = load_functions(path, {'load_null_check_config'}, env)['load_null_check_config']
        self.assertEqual(fn(), {})
        self.assertEqual(fn(), {})
        self.assertEqual(query.call_count, 1)

    def test_legacy_count_opt_out_uses_previous_two_queries(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        fn = load_functions(path, {'_legacy_null_counts'}, {})['_legacy_null_counts']
        query = {'table_name':'source_table', 'column_names':['item','sku'],
                 'count_parts':['COUNT(item)', 'COUNT(sku)']}
        cursor = Mock(); cursor.fetchone.return_value = (9,2,3)
        cursor.fetchall.return_value = [('item',3),('sku',1),('other',9)]
        self.assertEqual(fn(cursor, query, 'batch_id = %s', ['batch'], '2026-12-02', 'Retailer', True, True),
                         (9, {'item':0,'sku':2}, 1))
        self.assertEqual(cursor.execute.call_count, 2)
        sql, params = cursor.execute.call_args.args
        self.assertIn('record_id IN (SELECT id FROM source_table WHERE batch_id = %s)', sql)
        self.assertEqual(params, ['source_table','2026-12-02','Retailer','batch'])

    def test_null_config_failure_is_not_cached(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        cache_module = types.ModuleType('apps.common.monitoring_cache')
        cache_module.monitoring_cache_generation = lambda: 'same'
        query = Mock(side_effect=[TimeoutError('timeout'), []])
        env = {'_null_check_config_cache':None, '_null_check_config_cache_time':None,
               '_null_check_config_cache_generation':None, '_CACHE_TTL':60, 'time':time,
               'dx_table':lambda name:name, 'execute_dx_query':query,
               'SIEL_SOURCE_CONFIG':{}, 'SIEL_NULL_COLUMNS':{},
               'raise_if_read_timeout':lambda error:None, 'log_error':lambda *args:None}
        fn = load_functions(path, {'load_null_check_config'}, env)['load_null_check_config']
        with patch.dict(sys.modules, {'apps.common.monitoring_cache': cache_module}):
            with self.assertRaises(TimeoutError): fn(cursor=Mock())
            self.assertEqual(fn(cursor=Mock()), {})
            self.assertEqual(query.call_count, 2)

    def test_legacy_counts_keep_scoped_ids_and_duplicate_subtraction(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        fn = load_functions(path, {'_legacy_null_counts'}, {})['_legacy_null_counts']
        query = {'table_name':'source_table', 'column_names':['item','sku'],
                 'count_parts':['COUNT(CASE WHEN item IS NULL THEN 1 END) AS null_item',
                                'COUNT(CASE WHEN sku IS NULL THEN 1 END) AS null_sku']}
        cursor = Mock(); cursor.fetchone.return_value = (9, 2, 3, {'item':3,'sku':1,'other':9})
        total, fields, issues = fn(cursor, query, 'batch_id = %s', ['batch'], '2026-12-02', 'Retailer', True, True, optimized=True)
        self.assertEqual((total, fields, issues), (9, {'item':0,'sku':2}, 1))
        sql, params = cursor.execute.call_args.args
        self.assertEqual(sql.count('FROM source_table'), 1)
        self.assertIn('record_id IN (SELECT id FROM scoped)', sql)
        self.assertIn('COUNT(*) AS amount', sql)
        self.assertEqual(params, ['batch','source_table','2026-12-02','Retailer'])
        cursor.fetchone.return_value = (0, 0, 0, {})
        fn(cursor, query, 'day = %s', ['day'], '2026-12-02', None, False, None, optimized=True)
        self.assertNotIn('record_id IN', cursor.execute.call_args.args[0])

    def test_seg_reviews_loaded_once_and_copied_per_retailer(self):
        path = 'apps/dx/dx_layer2/seg_validation.py'
        reviews = Mock(return_value={'shared': {'memo':'ok'}})
        seen = []
        def review_state(cursor, day, rows, fields, normal, **kwargs):
            seen.append(dict(normal))
            normal[kwargs['retailer']] = True
            return normal, {}, []
        env = {'SEG_SOURCE_CONFIG':{'seg_tv':{'section_code':'seg_tv_retail','table_name':'tbl','display_name':'SEG TV'}},
               'active_retailers':lambda *args:['A','B'], '_mapping':lambda *args:{},
               '_latest_rows':lambda cursor, day, source, retailer, **kwargs:([{'id':1,'item':None}],{}),
               'projection_for_request':lambda *args:lambda fields:['id','item'],
               '_load_normal_reviews':reviews, 'get_seg_null_columns':lambda *args:['item'],
               'uses_new_policy':lambda *args:True, 'SEG_COUNTRY':'SEG', 'review_state':review_state,
               '_missing':lambda value:value is None, 'add_review_totals':lambda *args:None}
        fn = load_functions(path, {'append_null_stats'}, env)['append_null_stats']
        result = {'tables':[]}
        self.assertEqual(fn(Mock(), date(2026,12,2), result), 2)
        self.assertEqual(reviews.call_count, 1)
        self.assertEqual(seen, [{'shared':{'memo':'ok'}}, {'shared':{'memo':'ok'}}])
        self.assertEqual([r['total_null_count'] for r in result['tables'][0]['retailers']], [1,1])

    def test_projected_null_rows_preserve_review_stats_and_auto_history(self):
        from apps.dx.dx_layer2.null_validation.projection import select_columns
        from apps.dx.dx_layer2 import null_review_state
        evidence = null_review_state.null_review_evidence
        rows = [{'id': 7, 'item': 'item', 'retailer_sku_name': 'name', 'account_name': 'Shop',
                 'batch_id': 'b', 'price': None, 'unused': 'data'}]
        selected = select_columns(set(rows[0]), ['price', 'new_missing'])
        projected = [{key: row[key] for key in selected} for row in rows]
        def match(record, column, *args, **kwargs):
            return {'reason':'확인', 'auto_applied':True} if column in record else None
        with patch.object(evidence, 'load_evidence', return_value=[{}]), \
             patch.object(evidence, 'match_review', side_effect=match), \
             patch.object(evidence, 'linked_null_review', return_value=None):
            def run(data):
                return null_review_state.review_state(None, '2026-12-02', data, ['price','new_missing'], {},
                    table_name='sample', country='SEG', product_line='TV', retailer='Shop',
                    is_null=lambda value, field:value is None)
            self.assertEqual(run(rows), run(projected))
            self.assertEqual(len(run(projected)[2]), 1)

    def test_fast_null_guard_rejects_uncertain_types_and_mismatched_arrays(self):
        from apps.dx.dx_layer2.null_validation.fast_rows import null_batch_rows, _PYTHON_WHITESPACE
        self.assertEqual(_PYTHON_WHITESPACE, ''.join(chr(i) for i in range(0x110000) if chr(i).isspace()))
        cursor = Mock(); cursor.description = [('id',23), ('item',25), ('retailer_sku_name',25), ('price',1700)]
        self.assertIsNone(null_batch_rows(cursor, 'source', 'TRUE', [], ['price'], {'price':{'check_type':'both'}}))
        self.assertEqual(cursor.execute.call_count, 1)
        cursor.reset_mock(); cursor.description = [('id',23), ('item',25), ('retailer_sku_name',25), ('price',25)]
        cursor.fetchall.return_value = [(2,False,[1],['item'],['name'],None,None,None,None,None)]
        with self.assertRaises(ValueError):
            null_batch_rows(cursor, 'source', 'TRUE', [], ['price'], {'price':{'check_type':'both'}})
        self.assertIn('OCTET_LENGTH(BTRIM(', cursor.execute.call_args.args[0])
        self.assertIn('10000', cursor.execute.call_args.args[0])
        self.assertIn('4194304', cursor.execute.call_args.args[0])

    def test_fast_null_rows_preserve_evidence_scope_and_failures(self):
        from apps.dx.dx_layer2.null_validation.fast_rows import null_batch_rows
        from apps.dx.dx_layer2.null_review_state import review_state
        from apps.common import null_review_evidence as evidence
        metadata = [('id',23), ('item',25), ('retailer_sku_name',25), ('price',25)]
        cursor = Mock(); cursor.description = metadata
        cursor.fetchall.return_value = [(1, False, [7], ['item'], ['name'], None, None, None, None, None)]
        fast, identities, total = null_batch_rows(cursor, 'source', 'TRUE', [], ['price'], {'price':{'check_type':'both'}})
        self.assertEqual((fast, total), ([], 1))
        full = [{'id':7, 'item':'item', 'retailer_sku_name':'name', 'price':'10'}]
        self.assertEqual(identities, [{'id':7,'item':'item','retailer_sku_name':'name'}])
        def run(rows, **kwargs):
            source = Mock(); source.fetchall.return_value = []
            result = review_state(source, '2026-12-02', rows, ['price'], {}, table_name='source',
                                  country='SEA', product_line='TV', retailer='Shop',
                                  is_null=lambda value, field:value is None or str(value).strip() == '', **kwargs)
            return result, source.execute.call_args
        old, old_query = run(full)
        new, new_query = run(fast, evidence_records=identities)
        self.assertEqual(old, new)
        self.assertEqual(old_query, new_query)
        with patch.object(evidence, 'load_evidence', side_effect=TimeoutError('evidence failure')):
            with self.assertRaises(TimeoutError): run(full)
            with self.assertRaises(TimeoutError): run(fast, evidence_records=identities)

    def test_fast_null_mixed_rows_keep_complete_values_and_auto_history(self):
        from apps.dx.dx_layer2.null_validation.fast_rows import null_batch_rows
        from apps.dx.dx_layer2.null_review_state import review_state
        from apps.common import null_review_evidence as evidence
        cursor = Mock(); cursor.description = [('id',23), ('item',25), ('retailer_sku_name',25), ('price',25)]
        cursor.fetchall.return_value = [(2,True,None,None,None,7,'item','name',None,1), (2,True,None,None,None,8,'item2','name2','10',2)]
        rows, identities, total = null_batch_rows(cursor,'source','TRUE',[],['price'],{'price':{'check_type':'both'}})
        self.assertEqual(total, 2)
        self.assertIsNone(identities)
        full = [{'id':7,'item':'item','retailer_sku_name':'name','price':None},
                {'id':8,'item':'item2','retailer_sku_name':'name2','price':'10'}]
        self.assertEqual(rows, full)
        with patch.object(evidence, 'load_evidence', return_value=[{}]), \
             patch.object(evidence, 'match_review', return_value={'auto_applied':True,'reason':'확인'}), \
             patch.object(evidence, 'linked_null_review', return_value=None):
            def run(data):
                return review_state(None, '2026-12-02', data, ['price'], {}, table_name='source',
                    country='SEA', product_line='TV', retailer='Shop',
                    is_null=lambda value, field:value is None or str(value).strip() == '')
            self.assertEqual(run(full), run(rows))
            self.assertEqual(len(run(rows)[2]), 1)

    def test_null_projection_metadata_is_lazy_and_reused(self):
        from apps.dx.dx_layer2.null_validation.projection import projection_for_request
        cursor = Mock()
        cursor.description = [('id',), ('item',), ('new_rule',)]
        project = projection_for_request(cursor, 'safe_table')
        cursor.execute.assert_not_called()
        self.assertEqual(project(['new_rule']), ['id', 'item', 'new_rule'])
        self.assertEqual(project(['item']), ['id', 'item'])
        self.assertEqual(cursor.execute.call_count, 1)

    def test_seg_projection_is_not_loaded_without_batch(self):
        path = 'apps/dx/dx_layer2/seg_validation.py'
        project = Mock(side_effect=AssertionError('no batch must not load metadata'))
        env = {'_mapping':lambda *a:{'source_date':'2026-12-02'}, 'retailer_start_date':lambda *a:None,
               '_redirect_scope':lambda *a:'', 'source_date_sql':lambda *a:'day',
               'country_scope':lambda *a:'TRUE', 'page_scope':lambda *a, **kw:'',
               'SEG_COUNTRY':'SEG', 'selection_sql':lambda value:'source.*'}
        fn = load_functions(path, {'_latest_rows'}, env)['_latest_rows']
        cursor = Mock(); cursor.fetchone.return_value = None
        rows, mapping = fn(cursor, date(2026,12,2), {'table_name':'tbl','date_column':'day'}, 'A', projection=project)
        self.assertEqual(rows, [])
        self.assertIsNone(mapping['batch_id'])
        project.assert_not_called()

    def test_null_projection_keeps_configured_and_identity_columns(self):
        from apps.dx.dx_layer2.null_validation.projection import select_columns, selection_sql
        available = {'id','item','retailer_sku_name','account_name','batch_id','new_rule','unused'}
        selected = select_columns(available, ['new_rule','absent'])
        self.assertEqual(selected, ['id','item','retailer_sku_name','account_name','batch_id','new_rule'])
        self.assertNotIn('unused', selected)
        self.assertNotIn('absent', selected)
        self.assertIn('source."new_rule"', selection_sql(selected))
        self.assertEqual(selection_sql(None), 'source.*')
        self.assertEqual(selection_sql(['quote"column']), 'source."quote""column"')

    def test_seg_opt_out_retains_per_retailer_review_reads(self):
        path = 'apps/dx/dx_layer2/seg_validation.py'
        reviews = Mock(side_effect=lambda *args: {})
        fetch = Mock(side_effect=lambda *args, **kwargs: ([{'id':1,'item':None}],{}))
        env = {'phase2_enabled':lambda:False,
               'SEG_SOURCE_CONFIG':{'seg_tv':{'section_code':'seg_tv_retail','table_name':'tbl','display_name':'SEG TV'}},
               'active_retailers':lambda *args:['A','B'], '_mapping':lambda *args:{},
               '_latest_rows':fetch, '_load_normal_reviews':reviews,
               'get_seg_null_columns':lambda *args:['item'], 'uses_new_policy':lambda *args:False,
               'SEG_COUNTRY':'SEG', '_missing':lambda value:value is None,
               'add_review_totals':lambda *args:None}
        fn = load_functions(path, {'append_null_stats'}, env)['append_null_stats']
        result = {'tables':[]}
        self.assertEqual(fn(Mock(), date(2026,12,2), result), 2)
        self.assertEqual(reviews.call_count, 2)
        self.assertTrue(all(not call.kwargs for call in fetch.call_args_list))

    def test_sem_opt_in_projection_preserves_summary(self):
        path = 'apps/dx/dx_layer2/sem_validation.py'
        enabled = [False]
        fetch = Mock(side_effect=lambda *args, **kwargs: ([{'id':1,'item':None}], {'source_date':'2026-12-02'}))
        env = {'phase2_enabled':lambda:enabled[0],
               'SEM_SOURCE_CONFIG':{'sem_tv':{'section_code':'sem_tv_retail','table_name':'tbl',
                                             'display_name':'SEM TV','retailers':['Shop']}},
               'SEM_DRYER_FIRST_SOURCE_DATE':'2026-01-01', '_load_normal_reviews':lambda *a:{},
               'get_sem_required_columns':lambda *a:['item'], '_mapping':lambda *a:{'source_date':'2026-12-02'},
               '_validation_retailers':lambda *a:['Shop'], '_validation_required_columns':lambda *a:['item'],
               'projection_for_request':lambda *a:lambda fields:['id','item'], '_latest_rows':fetch,
               'uses_new_policy':lambda *a:False, 'SEM_COUNTRY':'SEM', '_missing':lambda value:value is None,
               '_new_tv_card_state':lambda *a:{}, 'add_review_totals':lambda *a:None}
        fn = load_functions(path, {'append_null_stats'}, env)['append_null_stats']
        old = {'tables':[]}; self.assertEqual(fn(Mock(), date(2026,12,2), old), 1)
        self.assertNotIn('projection', fetch.call_args.kwargs)
        enabled[0] = True
        new = {'tables':[]}; self.assertEqual(fn(Mock(), date(2026,12,2), new), 1)
        self.assertTrue(callable(fetch.call_args.kwargs['projection']))
        self.assertEqual(old, new)

    def test_sea_stats_query_projects_only_group_keys(self):
        path = 'apps/dx/dx_layer2/anomaly_validation/services.py'
        from types import SimpleNamespace
        disabled = SimpleNamespace(matches=lambda *args:False, enabled=lambda *args:True)
        env = {'costco_layer2':SimpleNamespace(homedepot_dryer=disabled, bestbuy_dryer=disabled, costco=disabled),
               'is_homedepot':lambda value:False, 'is_costco':lambda value:False,
               'homedepot_source_enabled':lambda day:True,
               'source_date_sql':lambda *args, **kwargs:'source.crawl_datetime',
               'page_scope_sql':lambda *args, **kwargs:'TRUE'}
        fn = load_functions(path, {'_fetch_sea_duplicate_rows'}, env)['_fetch_sea_duplicate_rows']
        source = {'product_key':'ref', 'table_name':'public.ref_retail_com', 'date_column':'crawl_datetime'}
        cursor = Mock(); cursor.fetchall.return_value = []
        fn(cursor, date(2026,12,1), source, 'Bestbuy', keys_only=True)
        sql = cursor.execute.call_args.args[0]
        self.assertIn('source.account_name, source.page_type, source.item', sql)
        self.assertNotIn('source.sku', sql)
        self.assertNotIn('source.product_url', sql)
        fn(cursor, date(2026,12,1), source, 'Bestbuy')
        self.assertIn('source.sku', cursor.execute.call_args.args[0])
        self.assertIn('source.product_url', cursor.execute.call_args.args[0])

    def test_sea_duplicate_group_counts_match_for_key_only_rows(self):
        path = 'apps/dx/dx_layer2/anomaly_validation/services.py'
        env = {'_duplicate_key':lambda v: str(v or '').strip().casefold(),
               '_duplicate_text':lambda v: str(v or '').strip(),
               'is_homedepot':lambda v: str(v or '').casefold() == 'homedepot',
               'is_costco':lambda v: str(v or '').casefold() == 'costco',
               '_serialize_sea_duplicate_row':lambda r:r}
        fn = load_functions(path, {'build_sea_duplicate_groups'}, env)['build_sea_duplicate_groups']
        rows = [{'id':1,'batch_id':'b','account_name':None,'page_type':' MAIN ','item':'Straße','sku':'a','retailer_sku_name':'a'},
                {'id':2,'batch_id':'b','account_name':'Bestbuy','page_type':'main','item':'STRASSE','sku':'b','retailer_sku_name':'b'},
                {'id':3,'batch_id':'b','account_name':'Bestbuy','page_type':'main','item':'   ','sku':'c'},
                {'id':4,'batch_id':'b','account_name':'Bestbuy','page_type':'other','item':'STRASSE','sku':'d'}]
        keys = ('id','batch_id','account_name','page_type','item')
        slim = [{k:r.get(k) for k in keys} for r in rows]
        for retailer, product in [('Bestbuy','ref'), ('HomeDepot','ldy'), ('Costco','tv'), ('Bestbuy','ldy_dryer')]:
            data = [dict(r, account_name=None) for r in rows]
            projected = [{k:r.get(k) for k in keys} for r in data]
            self.assertEqual(len(fn(data, retailer, product)), len(fn(projected, retailer, product)))
        self.assertEqual(len(fn(rows, 'Bestbuy', 'ref')), len(fn(slim, 'Bestbuy', 'ref')))

if __name__ == '__main__': unittest.main()
