import unittest
from unittest.mock import MagicMock, patch

from tests.unit.support import load_module, module_stub, package_stub


class Layer3StoppedMarketMonitoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stubs = {
            'apps': package_stub('apps'),
            'apps.common': package_stub('apps.common'),
            'apps.common.monitoring_cache': module_stub('apps.common.monitoring_cache', monitoring_cached_value=lambda namespace, identity, loader, **kwargs: loader()),
            'apps.common.db_timeout': module_stub('apps.common.db_timeout', raise_if_read_timeout=lambda error: None),
            'apps.common.null_review_evidence': module_stub('apps.common.null_review_evidence', load_page_exclusions=lambda *args, **kwargs: set()),
            'apps.dx.dx_layer3.category_spec': package_stub('apps.dx.dx_layer3.category_spec'),
            'apps.dx.dx_layer3.category_spec.dates': module_stub('apps.dx.dx_layer3.category_spec.dates', rule_source_date=lambda target, table: target),
            'apps.common.dx_performance': module_stub('apps.common.dx_performance', phase2_enabled=lambda: False, rule_cache_enabled=lambda: False),
            'apps.common.db': module_stub(
                'apps.common.db',
                get_dx_connection=lambda: None,
                dx_table=lambda table: table,
            ),
            'apps.common.monitoring_exclusions': module_stub(
                'apps.common.monitoring_exclusions',
                DISABLED_SOURCE_TABLES=frozenset({
                    'market_trend',
                    'openai_forecast_results',
                    'openai_retailer_promotions',
                    'market_comp_product',
                    'market_comp_event',
                }),
            ),
            'apps.common.response': module_stub(
                'apps.common.response', log_error=lambda *_: None
            ),
            'apps.common.retail_validation': module_stub(
                'apps.common.retail_validation',
                apply_tv_validation_scope=lambda query, _table: query,
                get_tv_validation_condition=lambda: 'TRUE',
            ),
            'apps.dx': package_stub('apps.dx'),
            'apps.dx.dx_layer3': package_stub('apps.dx.dx_layer3'),
            'apps.dx.dx_layer3.dashboard': package_stub(
                'apps.dx.dx_layer3.dashboard'
            ),
        }
        cls.service = load_module(
            'apps/dx/dx_layer3/dashboard/services.py',
            'layer3_dashboard_service_under_test',
            stubs,
        )

    def test_stopped_market_rules_are_excluded(self):
        for table_name in (
            'market_trend',
            'openai_forecast_results',
            'openai_retailer_promotions',
            'market_comp_product',
            'market_comp_event',
        ):
            self.assertTrue(self.service.is_excluded_retail_rule({
                'table_name': table_name,
                'section_code': 'market',
            }))

    def test_tv_and_youtube_tables_remain_enabled(self):
        self.assertFalse(self.service.is_excluded_retail_rule({
            'table_name': 'tv_retail_com',
            'section_code': 'tv',
        }))
        self.assertNotIn(
            'openai_forecast_results', self.service._ALLOWED_TABLES
        )

    def test_retired_hhp_sentiment_is_absent_from_loaded_sidebar_rules(self):
        columns = (
            'rule_id', 'detail_code', 'detail_name', 'section_code', 'section_name',
            'table_name', 'date_column', 'product_line', 'retailer',
            'field1', 'field2', 'validation_type', 'error_message',
            'select_fields', 'query', 'sort_order',
        )
        rules = [
            dict(rule_id=27, section_code='tv_sentiment',
                 section_name='TV Sentiment', table_name='tv_retail_sentiment'),
            dict(rule_id=28, section_code='hhp_sentiment',
                 section_name='HHP Sentiment', table_name='hhp_retail_sentiment'),
        ]
        connection = MagicMock()
        connection.cursor.return_value.fetchall.return_value = [
            tuple(rule.get(column) for column in columns) for rule in rules
        ]
        with patch.object(self.service, 'get_dx_connection', return_value=connection):
            loaded = self.service.load_crossfield_rules()
        self.assertEqual([27], [rule['rule_id'] for rule in loaded])
        self.assertEqual(['TV Sentiment'], [rule['section_name'] for rule in loaded])


if __name__ == '__main__':
    unittest.main()
