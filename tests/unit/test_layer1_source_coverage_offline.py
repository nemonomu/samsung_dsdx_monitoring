"""Offline L1 source/backup and batch registry contract; no database access."""
import sys
import types
import unittest
from unittest.mock import patch
from django.conf import settings

if not settings.configured:
    settings.configure(DEBUG=False, BASE_DIR='.', SECRET_KEY='offline', INSTALLED_APPS=[])
if 'config.config' not in sys.modules:
    local = types.ModuleType('config.config')
    local.DB_CONFIG = {}
    local.DB_CONFIG_V2 = {}
    sys.modules['config.config'] = local

from apps.common import backup
from apps.common.subsidiaries import RETAIL_SOURCES
from apps.common.backup import _BACKUP_SOURCES, _resolve_date_mappings, _backup_date_condition
from apps.dx.dx_layer1.common.retail_batches import _source, _scope
from apps.dx.dx_layer1.seg_retail.sources import active_retailers as seg_active
from apps.dx.dx_layer1.seuk_retail.sources import retailer_start_date as seuk_start
from apps.common.seuk_retail import SEUK_SOURCE_CONFIG
from apps.dx.dx_layer1.retail import costco, bestbuy_dryer, homedepot_dryer, lowes_dryer
from apps.common.seib_retail import ECI_APPLIANCE_START, ECI_APPLIANCE_PREVIEW_FROM

EXPECTED = {'sea_tv': ('public.tv_retail_com', 'public.tv_retail_com_backup_all', 'a.crawl_datetime', 'timestamp'),
 'sea_ref': ('public.ref_retail_com', 'public.ref_retail_com_backup', 'a.crawl_strdatetime', 'sea_appliance'),
 'sea_ldy': ('public.ldy_retail_com', 'public.ldy_retail_com_backup', 'a.crawl_strdatetime', 'sea_appliance'),
 'sea_ldy_dryer': ('public.ldy_dryer_retail', 'public.ldy_dryer_retail_backup', 'a.crawl_datetime', 'raw_source_text'),
 'seda_tv': ('dx_seda.dx_seda_tv_retail_com',
             'dx_seda.dx_seda_tv_retail_com_backup',
             'a.crawl_strdatetime',
             'text_prefix'),
 'seda_ref': ('dx_seda.dx_seda_ref_retail_com',
              'dx_seda.dx_seda_ref_retail_com_backup',
              'a.crawl_strdatetime',
              'text_prefix'),
 'seda_ldy': ('dx_seda.dx_seda_ldy_retail_com',
              'dx_seda.dx_seda_ldy_retail_com_backup',
              'a.crawl_strdatetime',
              'text_prefix'),
 'tse_tv': ('dx_tse.dx_tse_tv_retail_com', 'dx_tse.dx_tse_tv_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'tse_ref': ('dx_tse.dx_tse_ref_retail_com', 'dx_tse.dx_tse_ref_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'tse_ldy': ('dx_tse.dx_tse_ldy_retail_com', 'dx_tse.dx_tse_ldy_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'siel_tv': ('dx_siel.dx_siel_tv_retail_com',
             'dx_siel.dx_siel_tv_retail_com_backup',
             'a.crawl_datetime',
             'siel_kst_timestamp'),
 'siel_ref': ('dx_siel.dx_siel_ref_retail_com',
              'dx_siel.dx_siel_ref_retail_com_backup',
              'a.crawl_datetime',
              'siel_kst_timestamp'),
 'siel_ldy': ('dx_siel.dx_siel_ldy_retail_com',
              'dx_siel.dx_siel_ldy_retail_com_backup',
              'a.crawl_datetime',
              'siel_kst_timestamp'),
 'sem_tv': ('dx_sem.dx_sem_tv_retail_com', 'dx_sem.dx_sem_tv_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'sem_ref': ('dx_sem.dx_sem_ref_retail_com', 'dx_sem.dx_sem_ref_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'sem_ldy': ('dx_sem.dx_sem_ldy_retail_com', 'dx_sem.dx_sem_ldy_retail_com_backup', 'a.crawl_datetime', 'text_prefix'),
 'sem_ldy_dryer': ('dx_sem.dx_sem_ldy_dryer_retail_com',
                   'dx_sem.dx_sem_ldy_dryer_retail_com_backup',
                   'a.crawl_datetime',
                   'raw_source_text'),
 'seg_tv': ('dx_seg.dx_seg_tv_retail_com', 'dx_seg.dx_seg_tv_retail_com_backup', 'a.crawl_strdatetime', 'text_prefix'),
 'seg_ref': ('dx_seg.dx_seg_ref_retail_com',
             'dx_seg.dx_seg_ref_retail_com_backup',
             'a.crawl_strdatetime',
             'text_prefix'),
 'seg_ldy': ('dx_seg.dx_seg_ldy_retail_com',
             'dx_seg.dx_seg_ldy_retail_com_backup',
             'a.crawl_strdatetime',
             'text_prefix'),
 'seg_ldy_dryer': ('dx_seg.dx_seg_ldy_dryer_retail',
                   'dx_seg.dx_seg_ldy_dryer_retail_backup',
                   'a.crawl_datetime',
                   'raw_source_text'),
 'seib_tv': ('dx_seib.dx_seib_tv_retail_com',
             'dx_seib.dx_seib_tv_retail_com_backup',
             'a.crawl_datetime',
             'raw_source_text'),
 'seib_ref': ('dx_seib.dx_seib_ref_retail_com',
              'dx_seib.dx_seib_ref_retail_com_backup',
              'a.crawl_datetime',
              'raw_source_text'),
 'seib_ldy': ('dx_seib.dx_seib_ldy_retail_com',
              'dx_seib.dx_seib_ldy_retail_com_backup',
              'a.crawl_datetime',
              'raw_source_text'),
 'seib_ldy_dryer': ('dx_seib.dx_seib_ldy_dryer_retail_com',
                    'dx_seib.dx_seib_ldy_dryer_retail_com_backup',
                    'a.crawl_datetime',
                    'raw_source_text'),
 'seuk_tv': ('dx_seuk.dx_seuk_tv_retail_com',
             'dx_seuk.dx_seuk_tv_retail_com_backup',
             'a.crawl_datetime',
             'raw_source_text'),
 'seuk_ref': ('dx_seuk.dx_seuk_ref_retail_com',
              'dx_seuk.dx_seuk_ref_retail_com_backup',
              'a.crawl_datetime',
              'raw_source_text'),
 'seuk_ldy': ('dx_seuk.dx_seuk_ldy_retail_com',
              'dx_seuk.dx_seuk_ldy_retail_com_backup',
              'a.crawl_datetime',
              'raw_source_text'),
 'seuk_ldy_dryer': ('dx_seuk.dx_seuk_ldy_dryer_retail_com',
                    'dx_seuk.dx_seuk_ldy_dryer_retail_com_backup',
                    'a.crawl_datetime',
                    'raw_source_text')}


class SourceRegistryTests(unittest.TestCase):
    def test_independent_registry_matches_source_and_retailer_policies(self):
        from apps.dx.dx_layer1.rank_monitoring.sources import _rank_sources, catalog, COUNTRIES

        physical = {key: (s.source_table, s.backup_table, 'a.' + s.date_column, s.date_mode)
                    for key, s in RETAIL_SOURCES.items()}
        self.assertEqual(physical, EXPECTED)
        policies = {(s['country'], s['product']): [r['name'] for r in s['retailers']]
                    for s in _rank_sources()}
        actual = {(code, s['product']): s['retailers'] for code in COUNTRIES for s in catalog(code)}
        self.assertEqual(actual, policies)

    def test_all_sources_keep_physical_and_backup_metadata(self):
        actual = {s['source_key']: (s['source_table'], s['backup_table'], s['date_column'], s['date_mode'])
                  for s in _BACKUP_SOURCES}
        self.assertEqual(actual, EXPECTED)
        self.assertEqual(len(_BACKUP_SOURCES), len(EXPECTED))
        for source in _BACKUP_SOURCES:
            with self.subTest(source=source['source_key']):
                check = 'retail' if source['country'] == 'SEA' else source['country'].lower() + '_retail'
                product = source['source_key']
                registered = _source(check, product)
                self.assertEqual(registered['table_name'], source['source_table'])
                self.assertEqual('a.' + registered.get('date_column', 'crawl_datetime'), source['date_column'])
                scoped, _account, condition, params = _scope(check, product, '2026-11-30')
                self.assertEqual(scoped['table_name'], source['source_table'])
                self.assertTrue(condition)
                self.assertTrue(params)

    def test_backups_read_source_registry_but_keep_fixed_destinations(self):
        cases = (
            (backup.SEA_DRYER_SOURCE, backup._sea_dryer_backup_source, ()),
            (backup.SEG_LAYER1_SOURCES['seg_ldy_dryer'], backup._seg_dryer_backup_source, ()),
            (backup.TSE_SOURCE_CONFIG['tse_tv'], backup._tse_backup_source, ('tse_tv',)),
        )
        for registry, build, args in cases:
            before = build(*args)
            with patch.dict(registry, {'table_name': 'fixture.changed_source'}):
                changed = build(*args)
            self.assertEqual(changed['source_table'], 'fixture.changed_source')
            self.assertEqual(changed['backup_table'], before['backup_table'])
        for registry, build, key in ((backup.SEIB_SOURCE_CONFIG, backup._seib_backup_source, 'seib_tv'),
                                     (backup.SEUK_SOURCE_CONFIG, backup._seuk_backup_source, 'seuk_tv')):
            with patch.dict(registry[key], {'date_column': 'fixture_date'}):
                self.assertEqual(build(key)['date_column'], 'a.fixture_date')

    def test_inspection_offsets_and_distinct_activation_dates(self):
        mappings = _resolve_date_mappings('2026-12-02')
        for source in _BACKUP_SOURCES:
            expected = '2026-12-01' if source['country'] in ('SEA', 'SEDA') else '2026-12-02'
            self.assertEqual(mappings[source['key']]['source_date'], expected)
        seg = _source('seg_retail', 'seg_ldy_dryer')
        self.assertNotIn('Mediamarkt', seg_active(seg, '2026-10-24'))
        self.assertIn('Mediamarkt', seg_active(seg, '2026-10-25'))
        self.assertEqual(str(seuk_start(SEUK_SOURCE_CONFIG['seuk_tv'], 'Amazon')), '2026-11-22')
        self.assertEqual(str(costco.DRYER_FIRST_SOURCE_DATE), '2026-10-09')
        self.assertEqual(str(bestbuy_dryer.FIRST_SOURCE_DATE), '2026-10-12')
        self.assertEqual(str(homedepot_dryer.FIRST_SOURCE_DATE), '2026-10-15')
        self.assertEqual(str(lowes_dryer.FIRST_SOURCE_DATE), '2026-10-17')
        self.assertEqual(str(ECI_APPLIANCE_PREVIEW_FROM), '2026-11-20')
        self.assertEqual(str(ECI_APPLIANCE_START), '2026-11-22')
        source = next(s for s in _BACKUP_SOURCES if s['source_key'] == 'seib_ref')
        self.assertIn('IS DISTINCT FROM', _backup_date_condition(source, '2026-11-21')[0])
        self.assertNotIn('IS DISTINCT FROM', _backup_date_condition(source, '2026-11-22')[0])


if __name__ == '__main__':
    unittest.main()
