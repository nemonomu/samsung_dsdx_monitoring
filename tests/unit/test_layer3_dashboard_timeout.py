import unittest
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apps.common import inspection_dates
from apps.common.db_timeout import cap_statement_timeout


def package_stub(name):
    module = ModuleType(name)
    module.__path__ = []
    return module


def module_stub(name, **attributes):
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def load_module(relative_path, module_name, stubs):
    path = Path(__file__).resolve().parents[2] / relative_path
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


class TimeoutCursor:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def execute(self, sql, params=None):
        normalized = ' '.join(sql.split())
        self.calls.append((normalized, params))
        if self.fail and normalized.startswith('SELECT COUNT(*)'):
            raise TimeoutError('statement timeout')

    def fetchone(self):
        return (4,)


class Layer3DashboardTimeoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        service_attrs = {
            'validate_table_name': lambda _name: None,
            'load_timeseries_rules': lambda: [],
            'validate_all_category_specs': lambda *_args: [],
            'validate_crossfield': lambda *_args: 0,
            'get_crossfield_normal_counts': lambda *_args: {},
            'restrict_tv_current_finding_normal_counts': lambda *_args: None,
            'get_status': lambda *_args, **_kwargs: 'OK',
            'dashboard_error_reason': lambda _error: 'timeout',
        }
        cls.api = load_module(
            'apps/dx/dx_layer3/dashboard/api.py',
            'apps.dx.dx_layer3.dashboard.api',
            stubs={
                'django': package_stub('django'),
                'django.http': module_stub('django.http', JsonResponse=dict),
                'apps': package_stub('apps'),
                'apps.common': package_stub('apps.common'),
                'apps.common.monitoring_cache': module_stub(
                    'apps.common.monitoring_cache', cached_monitoring_stats=lambda **_kwargs: lambda view: view,
                    monitoring_cache_generation=lambda: 'test'),
                'apps.common.cache_read_scopes': module_stub('apps.common.cache_read_scopes', layer3_request=lambda request: None),
                'apps.common.dx_performance': module_stub('apps.common.dx_performance', phase2_enabled=lambda: False, rule_cache_enabled=lambda: False),
                'apps.common.db': module_stub(
                    'apps.common.db', dx_connection=lambda: None
                ),
                'apps.common.db_timeout': module_stub(
                    'apps.common.db_timeout', cap_statement_timeout=cap_statement_timeout),
                'apps.common.inspection_dates': inspection_dates,
                'apps.common.monitoring_exclusions': module_stub(
                    'apps.common.monitoring_exclusions',
                    DISABLED_SOURCE_TABLES=set(),
                ),
                'apps.common.response': module_stub(
                    'apps.common.response', log_error=lambda error: str(error)
                ),
                'apps.common.retail_validation': module_stub(
                    'apps.common.retail_validation',
                    get_tv_validation_condition=lambda: 'TRUE',
                    apply_tv_validation_scope=lambda query, *_args, **_kwargs: query,
                ),
                'apps.common.siel_retail': module_stub(
                    'apps.common.siel_retail', SIEL_SOURCE_CONFIG={}
                ),
                'apps.common.seg_retail': module_stub(
                    'apps.common.seg_retail', SEG_SOURCE_CONFIG={}
                ),
                'apps.common.seda_retail': module_stub('apps.common.seda_retail', SEDA_SOURCE_CONFIG={'seda_tv': {}}),
                'apps.common.seib_retail': module_stub('apps.common.seib_retail', SEIB_SOURCE_CONFIG={}),
                'apps.common.seuk_retail': module_stub('apps.common.seuk_retail', SEUK_SOURCE_CONFIG={}),
                'apps.dx.dx_layer3.cross_field.seg_sources': module_stub('apps.dx.dx_layer3.cross_field.seg_sources', SEG_SOURCE_CONFIG={}),
                'apps.common.sem_retail': module_stub(
                    'apps.common.sem_retail', SEM_SOURCE_CONFIG={}
                ),
                'apps.common.tse_retail': module_stub(
                    'apps.common.tse_retail', TSE_SOURCE_CONFIG={}
                ),
                'apps.dx': package_stub('apps.dx'),
                'apps.dx.dx_layer3': package_stub('apps.dx.dx_layer3'),
                'apps.dx.dx_layer3.cross_field': package_stub(
                    'apps.dx.dx_layer3.cross_field'
                ),
                'apps.dx.dx_layer3.cross_field.seib_services': module_stub('apps.dx.dx_layer3.cross_field.seib_services'),
                'apps.dx.dx_layer3.cross_field.seuk_services': module_stub('apps.dx.dx_layer3.cross_field.seuk_services'),
                'apps.dx.dx_layer3.cross_field.tse_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.tse_services'
                ),
                'apps.dx.dx_layer3.cross_field.sea_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.sea_services'
                ),
                'apps.dx.dx_layer3.cross_field.siel_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.siel_services'
                ),
                'apps.dx.dx_layer3.cross_field.seg_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.seg_services'
                ),
                'apps.dx.dx_layer3.cross_field.seda_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.seda_services', get_seda_cross_field_summary=lambda *_: {}),
                'apps.dx.dx_layer3.cross_field.sem_services': module_stub(
                    'apps.dx.dx_layer3.cross_field.sem_services'
                ),
                'apps.dx.dx_layer3.dashboard': package_stub(
                    'apps.dx.dx_layer3.dashboard'
                ),
                'apps.dx.dx_layer3.dashboard.services': module_stub(
                    'apps.dx.dx_layer3.dashboard.services', **service_attrs
                ),
            },
        )

    def test_rule_timeout_is_scoped_and_restored_after_success(self):
        cursor = TimeoutCursor()

        count = self.api._count_timeseries_anomalies(
            cursor, 'SELECT COUNT(*) FROM source', ('2026-08-23',)
        )

        self.assertEqual(4, count)
        self.assertEqual([
            'SAVEPOINT layer3_timeseries_rule',
            "SELECT set_config('statement_timeout', %s, %s) FROM pg_settings WHERE name = 'statement_timeout' AND (setting::int = 0 OR setting::int > %s)",
            'SELECT COUNT(*) FROM source',
            'ROLLBACK TO SAVEPOINT layer3_timeseries_rule',
            'RELEASE SAVEPOINT layer3_timeseries_rule',
        ], [sql for sql, _params in cursor.calls])
        self.assertEqual(('12000', True, 12000), cursor.calls[1][1])

    def test_timeout_rolls_back_rule_without_poisoning_transaction(self):
        cursor = TimeoutCursor(fail=True)

        with self.assertRaises(TimeoutError):
            self.api._count_timeseries_anomalies(
                cursor, 'SELECT COUNT(*) FROM source', ()
            )

        self.assertEqual(
            'ROLLBACK TO SAVEPOINT layer3_timeseries_rule',
            cursor.calls[-2][0],
        )
        self.assertEqual(
            'RELEASE SAVEPOINT layer3_timeseries_rule',
            cursor.calls[-1][0],
        )

    def test_seda_review_candidates_are_not_counted_as_passed(self):
        request = SimpleNamespace(GET={'date': '2026-09-21', 'type': 'seda_tv', 'section': 'cross_field'})
        for failed, reviews, expected_status in ((0, 2, 'REVIEW_NEEDED'), (1, 2, 'CRITICAL'), (0, 0, 'OK')):
            summary = {
                'configured': True, 'label': 'SEDA TV', 'total_checked': 10,
                'failed_records': failed, 'review_needed_records': reviews,
                'total_anomalies': failed, 'passed_records': 10 - failed - reviews,
            }
            with patch.object(self.api, 'dx_connection', return_value=nullcontext((Mock(), Mock()))), \
                    patch.object(self.api.seda_services, 'get_seda_cross_field_summary', return_value=summary):
                result = self.api.layer_stats(request)
            self.assertNotIn('error', result)
            self.assertEqual(10 - failed - reviews, result['summary']['passed'])
            self.assertEqual(reviews, result['summary']['review_needed'])
            self.assertEqual(expected_status, result['summary']['status'])


if __name__ == '__main__':
    unittest.main()
