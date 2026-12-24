"""Isolated SQLite lifecycle tests; no production DB queries."""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from django.conf import settings
if not settings.configured:
    settings.configure(INSTALLED_APPS=['apps.dx.dx_layer1'],
        DATABASES={'default': {'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}},
        USE_TZ=True,TIME_ZONE='Asia/Seoul',SECRET_KEY='isolated-issues',DEBUG=False)
import django
django.setup()
from django.test import TestCase, TransactionTestCase, RequestFactory, override_settings
from django.test.runner import DiscoverRunner
from django.db import OperationalError
from apps.dx.dx_layer1.collection_issues import services as s, api
from apps.dx.dx_layer1.collection_issues import volume
from apps.dx.dx_layer1.collection_issues.queries import sql_queries
from apps.dx.dx_layer1.column_statistics.dates import day_sql
from apps.dx.dx_layer1.column_statistics.services import select_source
from apps.dx.dx_layer1.column_statistics.comparison import KST, compare_columns
from apps.dx.dx_layer1.models import CollectionIssue as Issue, CollectionIssueScan as Scan

TARGET=date(2026,10,14)
NOW=datetime(2026,10,20,15,tzinfo=KST)

def sample(target=TARGET,count=0,total=300,history=100):
    daily=[{'date':str(target-timedelta(days=i)), 'total':300,'counts':{'offer':history}} for i in range(1,29)]
    daily.append({'date':str(target),'total':total,'counts':{'offer':count}})
    data={'country':'SEA','product':'TV','retailer':'Walmart','columns':['offer'],'daily':daily}
    return data,{d['date']:True for d in daily}

class IssueTests(TestCase):
    def test_costco_optional_price_alerts_are_hidden_but_original_evidence_remains(self):
        rows = [self.create_past_issue('SEA', TARGET, retailer='Costco', column=column, severity='abnormal')
                for column in ('original_sku_price', 'savings', 'final_sku_price')]
        other = self.create_past_issue('SEA', TARGET, column='savings', severity='abnormal')
        response = self.past_listing(country='SEA', inspection_date='2026-11-13')
        shown = {row['id'] for row in json.loads(response.content)['issues']}
        self.assertEqual({rows[2].id, other.id}, shown)
        self.assertEqual(4, Issue.objects.count())
        response = self.past_listing(country='SEA', inspection_date='2026-11-13', status='all')
        self.assertEqual(4, len(json.loads(response.content)['issues']))

    def test_past_review_page_uses_separate_section(self):
        req = RequestFactory().get('/dx/layer1/past-review/')
        req.user = SimpleNamespace(is_authenticated=True)
        with patch('apps.dx.dx_layer1.common.context.build_context', return_value={'section': 'past_review'}) as context, \
             patch.object(api, 'render') as render:
            api.page(req)
        context.assert_called_once_with('past_review', req)
        render.assert_called_once_with(req, 'dx_layer1_past_review.html', {'section': 'past_review'})

    def test_past_review_menu_follows_column_alerts_and_is_independent(self):
        from apps.dx.dx_layer1.common.context import _build_sidebar_groups
        with patch('apps.dx.dx_layer1.common.context.load_collection_schedules', return_value=[]):
            groups = _build_sidebar_groups('past_review')
        keys = [group['key'] for group in groups]
        self.assertEqual(keys.index('past_review'), keys.index('column_alerts') + 1)
        selected = [group for group in groups if group['active']]
        self.assertEqual([group['key'] for group in selected], ['past_review'])
        self.assertEqual(selected[0]['href'], '/dx/layer1/past-review/')

    def test_listing_identifies_schema_and_lock_errors_without_exposing_sql(self):
        req = RequestFactory().get('/')
        req.user = SimpleNamespace(is_authenticated=True)
        for error, code in (
            ('no such table: dx_layer1_collectionissue', 'issue_storage_schema'),
            ('database is locked', 'issue_storage_busy'),
            ('private connection detail', 'issue_storage_error'),
        ):
            with patch.object(Issue.objects, 'filter', side_effect=OperationalError(error)):
                with self.assertLogs('apps.dx.dx_layer1.collection_issues.errors', level='ERROR'):
                    response = api.listing(req)
            payload = json.loads(response.content)
            self.assertEqual(503, response.status_code)
            self.assertEqual(code, payload['code'])
            self.assertTrue(payload['action'])
            self.assertNotIn(error, response.content.decode())

    def observe(self,*,target=TARGET,count=0,total=300,raw=300,history=100):
        data,complete=sample(target,count,total,history)
        s.reconcile_day(data,target,complete,raw,now=NOW)
        return Issue.objects.filter(source_date=target).first()

    def request(self,record,action,reason='확인 근거',revision=None,user='reviewer'):
        req=RequestFactory().post('/',json.dumps({'action':action,'reason':reason,
            'revision':record.revision if revision is None else revision}),content_type='application/json')
        req.user=SimpleNamespace(is_authenticated=bool(user),get_username=lambda:user)
        response=api.action(req,record.pk)
        return response.status_code,json.loads(response.content)

    def test_next_day_normal_and_collapsed_median_cannot_resolve_original(self):
        row=self.observe()
        self.observe(target=TARGET+timedelta(days=1),count=100)
        self.observe(history=0)
        row.refresh_from_db()
        self.assertEqual(row.status,'open')
        self.assertEqual(row.baseline,100)
        self.assertEqual(row.evidence['history_days'],28)
        self.assertEqual(row.events.count(),1)
        self.observe(count=61,history=0)
        row.refresh_from_db()
        self.assertEqual(row.status,'resolved')
        self.assertEqual(list(row.events.values_list('action',flat=True)),['detected','recovered'])
        self.observe(count=0,history=0)
        row.refresh_from_db()
        self.assertEqual(row.status,'open')
        self.assertEqual(row.baseline,100)

    def test_whole_collection_one_incident_without_minimum_history(self):
        data,complete=sample(total=0)
        data['daily']=data['daily'][-1:]
        data['columns']=['offer','other']
        data['daily'][0]['counts']['other']=0
        s.reconcile_day(data,TARGET,complete,0,now=NOW)
        row=Issue.objects.get()
        self.assertEqual(row.column,'')
        self.assertEqual(row.severity,'uncollected')
        # Raw rows outside the column-count scope are still a collection.
        self.observe(total=0,raw=20)
        row.refresh_from_db()
        self.assertEqual(row.status,'resolved')

    def test_older_cached_observation_cannot_undo_verified_recovery(self):
        row=self.observe()
        data,complete=sample(count=100)
        s.reconcile_day(data,TARGET,complete,300,now=NOW+timedelta(minutes=10))
        self.observe()
        row.refresh_from_db()
        self.assertEqual(row.status,'resolved')
        self.assertEqual(row.current_count,100)

    def test_listing_collapses_columns_under_whole_missing_and_separates_history(self):
        self.observe()
        self.observe(total=0,raw=0)
        req=RequestFactory().get('/',{'country':'SEA','status':'open'})
        req.user=SimpleNamespace(is_authenticated=True)
        payload=json.loads(api.listing(req).content)
        self.assertEqual(len(payload['issues']),1)
        self.assertEqual(payload['issues'][0]['column'],'')
        self.assertEqual(payload['start_date'],'2026-10-01')
        self.assertEqual(payload['scans'],[])  # not a claim of complete coverage
        bad=RequestFactory().get('/',{'country':'UNKNOWN'})
        bad.user=req.user
        self.assertEqual(api.listing(bad).status_code,400)

    def test_pending_and_before_october_never_create_incident(self):
        data,complete=sample()
        complete[str(TARGET)]=False
        s.reconcile_day(data,TARGET,complete,0,now=NOW)
        self.observe(target=date(2026,9,30),total=0,raw=0)
        self.assertFalse(Issue.objects.exists())

    def past_listing(self, **params):
        req = RequestFactory().get('/', params)
        req.user = SimpleNamespace(is_authenticated=True)
        return api.listing(req)

    def create_past_issue(self, country, day, **overrides):
        values = dict(environment='production', country=country, product='TV',
            retailer={'SEA':'Walmart', 'SEDA':'Casas Bahia', 'SEG':'OTTO', 'SIEL':'Amazon'}[country],
            source_date=day, column='', severity='uncollected', observed_count=0,
            current_count=0, first_detected_at=NOW, last_checked_at=NOW)
        values.update(overrides)
        return Issue.objects.create(**values)

    def test_past_listing_excludes_current_us_brazil_day_and_rolls_forward(self):
        for country in ('SEA', 'SEDA', 'SEG', 'SIEL'):
            for day in (21, 22, 23):
                self.create_past_issue(country, date(2026, 10, day))
        # Column incidents and all products obey the same source-day boundary.
        self.create_past_issue('SEA', date(2026, 10, 22), product='LDY_DRYER', column='offer')
        for inspection_day, latest in ((23, '2026-10-21'), (24, '2026-10-22')):
            payload = json.loads(self.past_listing(inspection_date=f'2026-10-{inspection_day}').content)
            for country in ('SEA', 'SEDA'):
                rows = [r for r in payload['issues'] if r['country'] == country]
                self.assertEqual(max(r['source_date'] for r in rows), latest)
            for country in ('SEG', 'SIEL'):
                self.assertEqual(max(r['source_date'] for r in payload['issues'] if r['country'] == country), f'2026-10-{inspection_day-1}')
        self.assertEqual(Issue.objects.count(), 13)  # Listing never deletes evidence.
        self.assertEqual(Issue.objects.filter(status='open').count(), 13)

    def test_past_listing_cutoff_applies_to_country_filters_and_history(self):
        for country in ('SEA', 'SEDA'):
            for status in ('open', 'resolved', 'excepted'):
                for day in (21, 22):
                    self.create_past_issue(country, date(2026, 10, day), column=status, status=status)
            for status in ('open', 'resolved', 'excepted', 'all'):
                payload = json.loads(self.past_listing(country=country, status=status,
                    inspection_date='2026-10-23').content)
                self.assertEqual(len(payload['issues']), 3 if status == 'all' else 1)
                self.assertTrue(all(r['source_date'] == '2026-10-21' for r in payload['issues']))

    def test_every_registered_retailer_obeys_daily_boundary_and_october_start(self):
        from apps.dx.dx_layer1.column_statistics.dates import active_from
        from apps.dx.dx_layer1.collection_issues.queries import selection
        expected=set()
        for source in api.catalog():
            for retailer in source['retailers']:
                country,product=source['country'],source['product']
                config,_=selection(country,product,retailer)
                start=active_from(config,retailer)
                last_day=24 if country in ('SEA','SEDA') else 25
                for day in (date(2026,9,30),date(2026,10,24),date(2026,10,25),date(2026,10,26)):
                    row=Issue.objects.create(**s.identity(country,product,retailer),source_date=day,
                        column='',severity='uncollected',observed_count=0,current_count=0,
                        first_detected_at=NOW,last_checked_at=NOW)
                    if day.month==10 and day.day<=last_day and (not start or day>=start):
                        expected.add(row.id)
        response=self.past_listing(inspection_date='2026-10-26')
        self.assertEqual(response.status_code,200)
        self.assertEqual({r['id'] for r in json.loads(response.content)['issues']},expected)

    def test_incomplete_coverage_is_reported_as_pending(self):
        Scan.objects.create(**s.identity('SEG','TV','Amazon'),coverage_start=date(2026,10,1),
            scanned_through=date(2026,10,24),last_checked_at=NOW)
        payload=json.loads(self.past_listing(country='SEG',product='TV',retailer='Amazon',
            inspection_date='2026-10-26').content)
        self.assertTrue(payload['scans'][0]['pending'])

    def test_legacy_completed_scan_cannot_claim_new_volume_policy_is_complete(self):
        scan=Scan.objects.create(**s.identity('SEG','TV','Amazon'),coverage_start=date(2026,9,1),
            scanned_through=date(2026,10,25),last_checked_at=NOW,error=False)
        params=dict(country='SEG',product='TV',retailer='Amazon',inspection_date='2026-10-26')
        payload=json.loads(self.past_listing(**params).content)
        self.assertEqual(payload['policy_version'],s.POLICY_VERSION)
        self.assertTrue(payload['scans'][0]['pending'])
        self.assertIsNone(payload['scans'][0]['scanned_through'])
        self.assertIsNone(payload['scans'][0]['last_checked_at'])
        scan.refresh_from_db()
        self.assertEqual(scan.scanned_through,date(2026,10,25))  # Read path preserves audit metadata.
        scan.policy_version=s.POLICY_VERSION
        scan.save()
        self.assertFalse(json.loads(self.past_listing(**params).content)['scans'][0]['pending'])

    def test_past_listing_defaults_to_kst_inspection_day_and_validates_dates(self):
        self.create_past_issue('SEA', date(2026, 10, 22))
        with patch.object(api.timezone, 'now', return_value=datetime.fromisoformat('2026-10-23T15:01:00+00:00')):
            payload = json.loads(self.past_listing(country='SEA').content)
        self.assertEqual(payload['inspection_date'], '2026-10-24')
        self.assertEqual(len(payload['issues']), 1)
        for invalid in ('', '2026-02-30', '20261023', '2026-10-23T00:00:00'):
            self.assertEqual(self.past_listing(inspection_date=invalid).status_code, 400)

    def test_past_listing_month_year_and_leap_boundaries(self):
        for inspection_day in (date(2026, 11, 1), date(2027, 1, 1), date(2028, 3, 1)):
            for country in ('SEA', 'SEDA'):
                past = self.create_past_issue(country, inspection_day-timedelta(days=2))
                current = self.create_past_issue(country, inspection_day-timedelta(days=1))
                payload = json.loads(self.past_listing(country=country, inspection_date=str(inspection_day)).content)
                ids = {r['id'] for r in payload['issues']}
                self.assertIn(past.id, ids)
                self.assertNotIn(current.id, ids)

    def test_acknowledgement_exception_and_revision_history(self):
        row=self.observe()
        self.assertEqual(self.request(row,'acknowledge')[0],200)
        row.refresh_from_db()
        self.assertEqual(row.status,'open')
        self.assertEqual(self.request(row,'except',reason='')[0],400)
        self.assertEqual(self.request(row,'except',revision=0)[0],409)
        self.assertEqual(self.request(row,'except',user='')[0],401)
        self.assertEqual(self.request(row,'except')[0],200)
        self.observe()
        row.refresh_from_db()
        self.assertEqual(row.status,'excepted')
        self.assertEqual(self.request(row,'reopen')[0],200)
        row.refresh_from_db()
        self.assertEqual(row.status,'open')
        self.assertEqual(row.events.last().username,'reviewer')

    def test_failed_recheck_keeps_incident_and_timestamp(self):
        row=self.observe()
        with patch.object(api,'daily_counts',side_effect=RuntimeError('private detail')):
            code,payload=self.request(row,'recheck')
        self.assertEqual(code,503)
        self.assertNotIn('private',str(payload))
        row.refresh_from_db()
        self.assertEqual(row.status,'open')
        self.assertEqual(row.last_checked_at,NOW)

    def test_environment_isolation(self):
        production=self.observe()
        with override_settings(DEBUG=True):
            self.observe()
            self.assertEqual(Issue.objects.count(),2)
            self.assertEqual(self.request(production,'except')[0],404)

    def test_uncollected_scope_and_new_launch(self):
        data,complete=sample(total=0)
        data['daily'][-1]['raw_total']=20
        self.assertEqual(compare_columns(data,TARGET,complete)[0]['status'],'no_scoped_rows')
        data['active_from']='2026-10-15'
        self.assertEqual(compare_columns(data,TARGET,complete)[0]['status'],'not_scheduled')

    def test_sql_uses_original_dates_and_siel_exception(self):
        for country,retailer in [('SEA','Walmart'),('SEDA','Casas Bahia'),('SEG','OTTO'),('SIEL','Amazon')]:
            source=select_source(country,'TV',retailer)
            sql=sql_queries(country,'TV',retailer,TARGET)
            self.assertIn("'2026-10-14'",sql['count'])
            self.assertNotIn('WHERE source.batch_id',sql['count'])
            if country=='SIEL':
                self.assertIn("AT TIME ZONE 'Asia/Seoul'",sql['count'])
            else:
                self.assertIn('LEFT(BTRIM(CAST(source.crawl_',sql['count'])
                self.assertNotIn('AT TIME ZONE',day_sql(source))
            if country=='SEDA':
                self.assertIn("'casasbahia'",sql['count'])
                self.assertIn("'casas bahia'",sql['count'])
        with self.assertRaises(ValueError):
            sql_queries('SEA','TV',"Walmart';DROP TABLE x",TARGET)

    def test_sams_club_issue_copy_queries_use_source_account(self):
        queries = sql_queries('SEM', 'TV', "Sam's Club", date(2026, 12, 24))
        for sql in queries.values():
            self.assertIn("WHERE account_name = 'samsclub'", sql)
            self.assertIn("'2026-12-24'", sql)
            self.assertNotIn("sam''s club", sql)

    def test_scan_from_october_incremental_new_launch_and_failure_retains_coverage(self):
        def counts(country,product,retailer,end,days):
            return {'country':country,'product':product,'retailer':retailer,'columns':['offer'],
                'daily':[{'date':str(end-timedelta(days=i)), 'total':100,'counts':{'offer':100}} for i in range(days)]}
        def raw(country,product,retailer,start,end):
            return {str(start+timedelta(days=i)):100 for i in range((end-start).days+1)}
        Scan.objects.create(**s.identity('SEA','TV','Walmart'),coverage_start=date(2026,9,1),
            scanned_through=date(2026,10,25),last_checked_at=NOW,error=False)
        with patch.object(s,'daily_counts',side_effect=counts), patch.object(s,'raw_counts',side_effect=raw), \
                patch.object(s,'first_observed',return_value=date(2026,6,1)), \
                patch.object(s,'collection_complete',return_value=True),patch.object(s.timezone,'now',return_value=NOW), \
                patch.object(s,'daily_batch_ids',return_value={}), patch.object(s.volume,'load_days',return_value={}):
            s.refresh_target('SEA','TV','Walmart',now=NOW)
            scan=Scan.objects.get()
            self.assertEqual(scan.scanned_through,date(2026,10,18))
            self.assertEqual(scan.policy_version,s.POLICY_VERSION)
            self.assertEqual(scan.coverage_start,date(2026,10,1))
            scanned_days=s.volume.load_days.call_args.args[3]
            self.assertIn(date(2026,10,1),scanned_days)
            s.refresh_target('SEA','TV','Walmart',now=NOW)
            scan.refresh_from_db()
            self.assertEqual(scan.scanned_through,date(2026,10,18))
            s.refresh_target('SEA','LDY_DRYER','Lowes',now=NOW)
            self.assertEqual(Scan.objects.get(retailer='Lowes').scanned_through,date(2026,10,18))
            with patch.object(s.volume,'load_days',return_value={'2026-10-18':None}), \
                    patch.object(s,'daily_batch_ids',return_value={'2026-10-18':['a1','a2']}):
                with self.assertRaises(ValueError):
                    s.refresh_target('SEA','TV','Walmart',now=NOW)
            scan.refresh_from_db()
            self.assertTrue(scan.error)
            self.assertTrue(Issue.objects.filter(column=volume.BATCH_COLUMN,status='open').exists())
            with patch.object(s,'raw_counts',side_effect=RuntimeError('outage')):
                with self.assertRaises(RuntimeError):
                    s.refresh_target('SEA','TV','Walmart',now=NOW)
            scan.refresh_from_db()
            self.assertTrue(scan.error)
            self.assertEqual(scan.scanned_through,date(2026,10,18))
        self.assertEqual(set(Issue.objects.values_list('column',flat=True)),{volume.BATCH_COLUMN})

    def test_daily_full_scan_rechecks_older_columns_and_retries_failed_reads(self):
        scope = ('SEA', 'TV', 'Walmart')
        scan = Scan.objects.create(**s.identity(*scope), policy_version=s.POLICY_VERSION,
            coverage_start=date(2026, 10, 1), scanned_through=date(2026, 10, 18))
        old_day = date(2026, 10, 7)
        changes = {old_day: 0}

        def counts(country, product, retailer, end, days):
            dates = [end - timedelta(days=i) for i in range(days)]
            return {'country': country, 'product': product, 'retailer': retailer, 'columns': ['offer'],
                    'daily': [{'date': str(day), 'total': 100, 'counts': {'offer': changes.get(day, 100)}}
                              for day in dates]}

        def totals(country, product, retailer, start, end):
            return {str(start + timedelta(days=i)): 100 for i in range((end - start).days + 1)}

        def fail_only_older_counts(country, product, retailer, start, end):
            if start <= old_day:
                raise RuntimeError('temporary outage')
            return totals(country, product, retailer, start, end)

        with patch.object(s, 'daily_counts', side_effect=counts), \
                patch.object(s, 'raw_counts', side_effect=totals), \
                patch.object(s, 'first_observed', return_value=date(2026, 6, 1)), \
                patch.object(s, 'collection_complete', return_value=True), \
                patch.object(s, 'daily_batch_ids', return_value={}), \
                patch.object(s.volume, 'load_days', return_value={}), \
                patch.object(s.volume, 'reconcile'), \
                patch.object(s.timezone, 'now', return_value=NOW):
            with patch.object(s, 'raw_counts', side_effect=fail_only_older_counts):
                with self.assertRaises(RuntimeError):
                    s.refresh_target(*scope, now=NOW)
            scan.refresh_from_db()
            self.assertEqual(scan.last_checked_at, NOW)
            self.assertIsNone(scan.last_full_source_date)
            self.assertFalse(Issue.objects.exists())
            result = s.refresh_target(*scope, now=NOW)
            self.assertGreater(result['days'], 3)
            self.assertEqual(Issue.objects.get(column='offer').source_date, old_day)
            scan.refresh_from_db()
            self.assertEqual(scan.last_full_source_date, date(2026, 10, 18))

            other_old_day = old_day + timedelta(days=1)
            changes[other_old_day] = 0
            s.refresh_target(*scope, now=NOW)
            self.assertFalse(Issue.objects.filter(source_date=other_old_day).exists())
            tomorrow = NOW + timedelta(days=1)
            with patch.object(s.timezone, 'now', return_value=tomorrow):
                s.refresh_target(*scope, now=tomorrow)
            self.assertTrue(Issue.objects.filter(source_date=other_old_day, column='offer').exists())

    def test_first_observed_start_does_not_move_forward_on_later_deletion(self):
        with patch.object(s,'first_observed',return_value=date(2026,10,6)):
            start,basis=s.coverage_start('SEM','TV','Liverpool')
        self.assertEqual(start,date(2026,10,6))
        self.assertEqual(basis,'first_observed')
        Scan.objects.create(**s.identity('SEM','TV','Liverpool'),coverage_start=start,start_basis=basis)
        with patch.object(s,'first_observed',return_value=date(2026,10,10)):
            self.assertEqual(s.coverage_start('SEM','TV','Liverpool')[0],date(2026,10,6))
        with patch.object(s,'first_observed',return_value=None):
            self.assertEqual(s.coverage_start('SEM','TV','Liverpool')[0],date(2026,10,6))

class VolumeIssueTests(TestCase):
    def test_costco_laundry_rechecks_obsolete_fixed_basis_without_erasing_evidence(self):
        for product, baseline, normal, low, high in [('LDY',72,74,50,94), ('LDY_DRYER',100,97,70,130)]:
            original = {'value':100, 'days':0, 'rule':'fixed_100'}
            issue = Issue.objects.create(**s.identity('SEA',product,'Costco'),source_date=TARGET,
                column=volume.metric_column('bsr','daily'),severity='review',baseline=100,
                observed_count=normal,current_count=normal,first_detected_at=NOW,last_checked_at=NOW,
                evidence={'kind':'volume','metric':'bsr','slot':'daily','basis':original,
                          'alert':{'metric':'bsr','status':'VOLUME_LOW','exact':True,'rule':'fixed_100'}})
            original_alert = dict(issue.evidence['alert'])
            row = self.row(product=product,retailer='Costco',main=300,total=300,bsr=normal,
                           baselines={'bsr': {'value':baseline,'days':4,'rule':'median_28d'}})
            volume.reconcile('SEA',product,'Costco',TARGET,[row],['a1'],now=NOW)
            issue.refresh_from_db()
            self.assertEqual('open',issue.status, 'Insufficient history cannot resolve an old incident')
            row['baselines']['bsr']['days'] = 28
            for count, expected in [(normal,'resolved'),(low,'open'),(normal,'resolved'),(high,'open')]:
                volume.reconcile('SEA',product,'Costco',TARGET,[dict(row,bsr=count)],['a1'],now=NOW)
                issue.refresh_from_db()
                self.assertEqual(expected,issue.status)
                self.assertEqual(original,issue.evidence['basis'])
                self.assertEqual(original_alert,issue.evidence['alert'])
                self.assertEqual((100,normal),(issue.baseline,issue.observed_count))
            self.assertEqual('BSR 수집량 증가',volume.label(issue))
            self.assertEqual('increase',issue.evidence['current_alert']['direction'])
            self.assertEqual(['recovered','reopened','recovered','reopened'],
                             list(issue.events.values_list('action',flat=True)))

    def row(self, **changes):
        row = dict(product='TV', retailer='Amazon', slot='daily', main=131, bsr=55,
            total=131, collected_count=131, batch_id='a1', date=str(TARGET),
            state='complete', complete=True, base_status='PASS', verification_state='ready',
            observation_state='ready', baselines={'main': {'value':293, 'days':28},
                'bsr': {'value':100,'days':28,'rule':'median_28d'}}, alerts=[])
        return {**row, **changes}

    def reconcile(self, row=None, batches=None):
        volume.reconcile('SEG','TV','Amazon',TARGET,[self.row() if row is None else row],
            ['a1'] if batches is None else batches,now=NOW)

    def test_volume_and_batches_are_independent_and_keep_original_basis(self):
        self.reconcile(batches=['a1','a2'])
        self.assertEqual(Issue.objects.count(),3)
        main=Issue.objects.get(column=volume.metric_column('main','daily'))
        self.reconcile(self.row(main=140,baselines={'main':{'value':140,'days':28}}))
        main.refresh_from_db()
        self.assertEqual((main.status,main.baseline,main.current_count),('open',293,140))
        self.assertEqual(Issue.objects.get(column=volume.BATCH_COLUMN).status,'resolved')
        self.reconcile(self.row(main=293,bsr=100,total=300))
        self.assertEqual(Issue.objects.filter(status='open').count(),0)
        self.reconcile()
        main.refresh_from_db()
        self.assertEqual(main.status,'open')
        self.assertEqual(list(main.events.values_list('action',flat=True)),['detected','recovered','reopened'])

    def test_confirmation_hides_only_matching_metrics_and_cancel_restores(self):
        from apps.dx.dx_layer1.models import RetailNormalReview
        self.reconcile(batches=['a1','a2'])
        main=Issue.objects.get(column=volume.metric_column('main','daily'))
        row=main.evidence['current_row']
        context=dict(country='SEG',product='TV',retailer='Amazon',slot='daily',
            source_date=str(TARGET),date=str(TARGET),batch_id='a1',counts=[131,55,131,2],
            basis=json.dumps({'alerts':row['alerts']}))
        review=RetailNormalReview.objects.create(fingerprint='approval',inspection_date=TARGET,
            context=context,active=True,history=[{'action':'confirm','at':NOW.isoformat()}])
        self.assertEqual([r.column for r in volume.hide_confirmed(list(Issue.objects.all()))],[volume.BATCH_COLUMN])
        req=RequestFactory().get('/',{'country':'SEG','inspection_date':'2026-10-26'})
        req.user=SimpleNamespace(is_authenticated=True)
        with patch.object(api, 'daily_batch_ids', return_value={str(TARGET): ['a1', 'a2']}):
            self.assertEqual([r['kind'] for r in json.loads(api.listing(req).content)['issues']],['batches'])
        review.active=False
        review.history.append({'action':'cancel','at':(NOW+timedelta(hours=1)).isoformat()})
        review.save()
        self.assertEqual(len(volume.hide_confirmed(list(Issue.objects.all()))),3)
        review.active=True
        review.history.append({'action':'confirm','at':(NOW+timedelta(hours=2)).isoformat()})
        review.save()
        self.reconcile(self.row(main=130),batches=['a1','a2'])
        self.assertEqual(len(volume.hide_confirmed(list(Issue.objects.all()))),3)
        self.assertEqual(review.history[0]['action'],'confirm')

    def test_past_listing_resolves_siel_duplicate_batch_after_one_remains(self):
        day = date(2026, 12, 23)
        detected = datetime(2026, 12, 24, 9, 8, tzinfo=KST)
        product = 'TV'
        volume.reconcile('SIEL', product, 'Amazon', day, [], ['remaining', 'deleted'], now=detected)
        issue = Issue.objects.get(column=volume.BATCH_COLUMN)
        req = RequestFactory().get('/', {'country': 'SIEL', 'inspection_date': '2026-12-24'})
        req.user = SimpleNamespace(is_authenticated=True)

        with patch.object(api.timezone, 'now', return_value=detected + timedelta(minutes=30)), \
                patch.object(api, 'daily_batch_ids', return_value={}) as batches:
            response = api.listing(req)
            self.assertEqual([issue.pk], [row['id'] for row in json.loads(response.content)['issues']])
            with self.assertLogs(api.logger, level='ERROR'):
                batches.side_effect = RuntimeError('source unavailable')
                response = api.listing(req)
            self.assertEqual([issue.pk], [row['id'] for row in json.loads(response.content)['issues']])
            batches.reset_mock(side_effect=True)
            batches.return_value = {str(day): ['remaining']}
            for _ in range(2):
                response = api.listing(req)
                self.assertEqual([], json.loads(response.content)['issues'])
            batches.assert_called_once_with('SIEL', product, 'Amazon', day, day)

        issue.refresh_from_db()
        self.assertEqual(('resolved', 2, 1), (issue.status, issue.observed_count, issue.current_count))
        self.assertEqual(['remaining'], issue.evidence['batch_ids'])
        events = list(issue.events.order_by('id'))
        self.assertEqual(['detected', 'recovered'], [event.action for event in events])
        self.assertEqual(['remaining', 'deleted'], events[0].evidence['batch_ids'])

    def test_uncertain_observation_cannot_resolve_and_column_scan_leaves_volume_alone(self):
        self.reconcile()
        self.reconcile(self.row(complete=False,main=293,bsr=100))
        self.assertEqual(Issue.objects.filter(status='open').count(),2)
        data,complete=sample(count=100)
        data.update(country='SEG',retailer='Amazon')
        s.reconcile_day(data,TARGET,complete,300,now=NOW)
        self.assertEqual(Issue.objects.filter(status='open').count(),2)

    def test_live_reads_shared_per_country_day_and_d1_inspection_mapping(self):
        cache={}
        rows=[self.row(),self.row(retailer='Costco',product='LDY_DRYER')]
        with patch.object(volume,'current_snapshot',return_value={'rows':rows}) as live:
            volume.load_days('SEA','TV','Amazon',[TARGET],cache=cache)
            volume.load_days('SEA','LDY_DRYER','Costco',[TARGET],cache=cache)
        live.assert_called_once_with('SEA',TARGET+timedelta(days=1))
        with patch.object(volume,'current_snapshot',side_effect=RuntimeError('unavailable')):
            self.assertEqual(volume.load_days('SEG','TV','Amazon',[TARGET],strict=False),{str(TARGET):None})
            with self.assertRaises(RuntimeError):
                volume.load_days('SEG','TV','Amazon',[TARGET])

    def test_mediamarkt_catalog_alias_matches_counts_and_normal_approval(self):
        from apps.dx.dx_layer1.models import RetailNormalReview
        row=self.row(retailer='Mediamarkt')
        with patch.object(volume,'current_snapshot',return_value={'rows':[row]}):
            rows=volume.load_days('SEG','TV','MediaMarkt',[TARGET])[str(TARGET)]
        volume.reconcile('SEG','TV','MediaMarkt',TARGET,rows,['a1'],now=NOW)
        issue=Issue.objects.get(column=volume.metric_column('main','daily'))
        context=dict(country='SEG',product='TV',retailer='Mediamarkt',slot='daily',
            source_date=str(TARGET),date=str(TARGET),batch_id='a1',counts=[131,55,131,1],
            basis=json.dumps({'alerts':issue.evidence['current_row']['alerts']}))
        RetailNormalReview.objects.create(fingerprint='mmkt',inspection_date=TARGET,
            context=context,active=True,history=[{'action':'confirm','at':NOW.isoformat()}])
        self.assertEqual(volume.hide_confirmed(list(Issue.objects.all())),[])

    def test_recheck_uses_original_source_day_and_fresh_volume(self):
        self.reconcile()
        main=Issue.objects.get(column=volume.metric_column('main','daily'))
        req=RequestFactory().post('/',json.dumps({'action':'recheck','revision':main.revision}),content_type='application/json')
        req.user=SimpleNamespace(is_authenticated=True)
        data,_=sample(count=100)
        data.update(country='SEG',retailer='Amazon')
        with patch.object(api,'daily_counts',return_value=data), \
                patch.object(api,'raw_counts',return_value={str(TARGET):300}), \
                patch.object(api,'daily_batch_ids',return_value={str(TARGET):['a1']}), \
                patch.object(api,'collection_complete',return_value=True), \
                patch.object(volume,'current_snapshot',return_value={'rows':[self.row(main=293,bsr=100)]}) as live:
            response=api.action(req,main.id)
        self.assertEqual(response.status_code,200)
        main.refresh_from_db()
        self.assertEqual(main.status,'resolved')
        live.assert_called_once_with('SEG',TARGET)


class HistoryWriteRetryTests(TransactionTestCase):
    def test_lock_retries_whole_transaction_without_duplicate_issue_or_event(self):
        from apps.dx.dx_layer1.collection_issues import retry
        data,complete=sample()
        original_event=s.event
        attempts=[]
        def flaky_event(*args,**kwargs):
            attempts.append(Issue.objects.count())
            if len(attempts)==1:
                raise OperationalError('database is locked')
            return original_event(*args,**kwargs)
        with patch.object(s,'event',side_effect=flaky_event),patch.object(retry,'sleep') as sleep:
            s.reconcile_day(data,TARGET,complete,300,now=NOW)
        self.assertEqual(attempts,[1,1])
        self.assertEqual(Issue.objects.count(),1)
        self.assertEqual(s.Event.objects.count(),1)
        sleep.assert_called_once_with(0.05)

    def test_permanent_error_and_outer_transaction_are_not_retried(self):
        from apps.dx.dx_layer1.collection_issues import retry
        from django.db import transaction
        from unittest.mock import Mock
        operation=Mock(side_effect=OperationalError('no such column: policy_version'))
        with patch.object(retry,'sleep') as sleep:
            with self.assertRaises(OperationalError):
                retry.retry_locked_write(operation)
            operation.assert_called_once()
            sleep.assert_not_called()
        locked=Mock(side_effect=OperationalError('database is locked'))
        with transaction.atomic(),patch.object(retry,'sleep') as sleep:
            with self.assertRaises(OperationalError):
                retry.retry_locked_write(locked)
            locked.assert_called_once()
            sleep.assert_not_called()

    def test_exhausted_lock_remains_an_error(self):
        from apps.dx.dx_layer1.collection_issues import retry
        from unittest.mock import Mock
        operation=Mock(side_effect=OperationalError('database table is locked'))
        with patch.object(retry,'sleep') as sleep:
            with self.assertRaises(OperationalError):
                retry.retry_locked_write(operation)
        self.assertEqual(operation.call_count,4)
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[0.05,0.15,0.3])

    def test_same_cached_observation_does_not_write_again(self):
        data,complete=sample()
        s.reconcile_day(data,TARGET,complete,300,now=NOW)
        with patch.object(Issue,'save',side_effect=AssertionError('unexpected duplicate write')):
            s.reconcile_day(data,TARGET,complete,300,now=NOW)


if __name__=='__main__':
    sys.exit(bool(DiscoverRunner(verbosity=1).run_tests([__name__])))
