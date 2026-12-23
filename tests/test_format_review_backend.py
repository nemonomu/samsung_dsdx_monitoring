"""Isolated metadata DB tests; no collector database connections."""
import copy
import base64
import io
import json
import sqlite3
import sys
from contextlib import closing, contextmanager, ExitStack
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from django.conf import settings
if not settings.configured:
    settings.configure(INSTALLED_APPS=['apps.dx.dx_layer2'],
                       DATABASES={'default': {'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}},
                       USE_TZ=True, TIME_ZONE='Asia/Seoul', SECRET_KEY='format-review-tests', DEBUG=False)
import django
django.setup()
from django.test import TestCase, RequestFactory
from django.test.runner import DiscoverRunner
from apps.dx.dx_layer2.format_validation import review_service as service, review_repository as repo
from apps.dx.dx_layer2.format_validation import services, review_api
from apps.dx.dx_layer2.models import FormatReviewScope, FormatReviewEvent

DAY = date(2026, 10, 11)


def sample():
    rows = []
    for i, value in enumerate(['Pickup Ready by 9am Tomorrow'] * 3 + ['Pickup Ready Today', '<div>'], 1):
        errors = {} if i == 4 else {'pick_up_availability': {'rule':'pickup','reason':'미등록 문구'}}
        if i == 1:
            errors['final_sku_price'] = {'rule':'money','reason':'잘못된 가격'}
        rows.append({'id':i,'item':str(100+i),'product_url':f'https://www.lowes.com/pd/{i}',
                     'retailer_sku_name':f'Fridge {i}', 'crawl_strdatetime':'2026-10-10 10:00:00',
                     'pick_up_availability':value, 'final_sku_price':'bad' if i == 1 else '$100',
                     'error_fields':[f for f in errors if not (i == 3 and f == 'pick_up_availability')],
                     'error_details':errors})
    return {'date':str(DAY),'source_date':'2026-10-10','table':'sea_ref_retail',
            'retailer':'Lowes','actual_table':'public.ref_retail_com','date_column':'crawl_strdatetime',
            'validation_fields':['pick_up_availability','final_sku_price'],
            'target_ids':[1,2,3,4,5], 'results':rows,
            'normal_reviews':{'3_pick_up_availability':{'reason':'과거 정상 확인'}},
            'total_format_count':4,'field_counts':{'pick_up_availability':3,'final_sku_price':1}}


@contextmanager
def connection_stub():
    yield None, None


class FormatReviewTests(TestCase):
    def capture_payload(self):
        from PIL import Image
        buffer = io.BytesIO()
        Image.new('RGB', (8, 8), 'blue').save(buffer, format='PNG')
        return {'checked_urls': ['https://www.lowes.com/pd/1'],
                'captures': [{'name': '확인.png', 'data': base64.b64encode(buffer.getvalue()).decode()}]}

    def setUp(self):
        self.raw = sample()
        self.loader = patch.object(services, '_get_format_detail_raw', side_effect=lambda *a, **k: copy.deepcopy(self.raw))
        self.loader.start()
        self.addCleanup(self.loader.stop)

    def inventory(self):
        return service.inventory(None, date.fromisoformat(self.raw['date']), 'sea_ref_retail','Lowes')

    def apply(self, value='Pickup Ready by 9am Tomorrow', action='normal'):
        data = self.inventory()
        key = service.group_key('pick_up_availability', value)
        preview = service.preview(data, [key], action, '상품 URL에서 정상 문구 확인' if action=='normal' else 'HTML 수집 오류')
        service.commit(self.inventory(), preview['token'], 'reviewer')
        return preview

    def test_grouping_legacy_baseline_url_and_current_only(self):
        history = dict(self.raw['results'][0], id=90)
        self.raw['results'].append(history)
        data = self.inventory()
        g = next(g for g in data['groups'] if g['value']=='Pickup Ready by 9am Tomorrow')
        self.assertEqual(3, g['count'])
        self.assertEqual({'pending':2,'legacy_normal':1},g['states'])
        self.assertEqual('https://www.lowes.com/pd/1',g['records'][0]['url'])
        self.assertEqual(5,data['record_count'])
        self.assertEqual(5,data['counts']['baseline_normal'])
        self.assertEqual(1,data['counts']['legacy_normal'])

    def test_direct_review_queries_and_audit(self):
        data = self.inventory()
        group = next(g for g in data['groups'] if g['value'] == 'Pickup Ready by 9am Tomorrow')
        self.assertIn('WHERE id IN (1, 2, 3)', group['queries']['targets'])
        self.assertIn("WHERE account_name = 'Lowes'\n  AND item IN ('101', '102', '103')",
                      group['queries']['item_history'])
        self.assertEqual(['미등록 문구'], group['reasons'])
        event_id = service.apply_direct(data, [group['key']], 'normal', '상품 페이지와 허용 문구 확인',
                                        'reviewer', expected_snapshots={group['key']: group['snapshot']})
        self.assertTrue(event_id)
        self.assertTrue(any(p['value'] == group['value'] for p in self.inventory()['registrations']))

    def test_item_history_includes_normal_values_for_only_the_selected_items_and_retailer(self):
        data = {**self.raw, 'actual_table': 'products'}
        group = dict(field='pick_up_availability', value='unexpected', records=[
            {'id': 1, 'item': "00'2"}, {'id': 5, 'item': "00'2"}, {'id': 6, 'item': '  '},
        ])
        queries = service._review_queries(data, group)
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute("""CREATE TABLE products (id INTEGER, item TEXT, account_name TEXT,
                          crawl_strdatetime TEXT, pick_up_availability TEXT)""")
            db.executemany('INSERT INTO products VALUES (?, ?, ?, ?, ?)', [
                (1, "00'2", 'Lowes', '2026-10-10', 'unexpected'),
                (2, "00'2", 'Lowes', '2026-10-08', 'Pickup Ready Today'),
                (3, "00'2", 'Amazon', '2026-10-09', 'Pickup Ready Today'),
                (4, '003', 'Lowes', '2026-10-09', 'unexpected'),
                (5, "00'2", 'Lowes', '2026-10-09', 'unexpected'),
                (6, '  ', 'Lowes', '2026-10-09', 'unexpected'),
            ])
            self.assertEqual([1, 5, 2], [row[0] for row in db.execute(queries['item_history'])])
            self.assertEqual([1, 5, 6], [row[0] for row in db.execute(queries['targets'])])
        self.assertIn("item IN ('00''2')", queries['item_history'])
        self.assertEqual('', service._review_queries(
            data, {**group, 'records': [{'id': 6, 'item': ''}]},
        )['item_history'])

    def test_sem_tv_item_history_uses_the_source_account_alias(self):
        data = {**self.raw, 'table': 'sem_tv_retail', 'retailer': "Sam's Club"}
        queries = service._review_queries(data, {
            'field': 'pick_up_availability', 'records': [{'id': 1, 'item': '0001'}],
        })
        self.assertIn("WHEN LOWER(BTRIM(account_name)) = 'samsclub'", queries['item_history'])
        self.assertIn("END = 'sam''s club'\n  AND item IN ('0001')", queries['item_history'])

    def test_direct_review_rejects_changed_source(self):
        group = next(g for g in self.inventory()['groups'] if g['value'] == 'Pickup Ready by 9am Tomorrow')
        self.raw['results'][0]['product_url'] = 'https://www.lowes.com/pd/changed'
        with self.assertRaises(repo.ReviewConflict):
            service.apply_direct(self.inventory(), [group['key']], 'normal', '상품 확인', 'reviewer',
                                 expected_snapshots={group['key']: group['snapshot']})

    def test_review_rule_payload_uses_actual_registered_rule(self):
        rule = {'field': 'pick_up_availability', 'pattern': 'Pickup Ready Today',
                'description': '허용된 수령 문구', 'examples': ['Pickup Ready Today']}
        with patch.object(services, 'get_format_rules', return_value={'rules': [rule]}):
            data = service.inventory(object(), DAY, 'sea_ref_retail', 'Lowes')
        group = next(g for g in data['groups'] if g['value'] == 'Pickup Ready by 9am Tomorrow')
        self.assertEqual(rule['pattern'], group['rule']['pattern'])
        self.assertEqual(rule['description'], group['rule']['description'])
        self.assertEqual(rule['examples'], group['rule']['examples'])

    def test_baseline_exclusions_do_not_change_validation_or_inventory(self):
        data = self.inventory()
        self.assertIn('final_sku_price', data['baseline_excluded_fields'])
        self.assertIn('count_of_star_ratings', data['baseline_excluded_fields'])
        self.assertNotIn('sku_popularity', data['baseline_excluded_fields'])
        prices = [g for g in data['groups'] if g['field']=='final_sku_price']
        self.assertEqual({'issues', 'baseline'}, {g['tab'] for g in prices})
        result = service.apply_detail(self.raw, repo.scopes(), errors_only=True)
        self.assertEqual(1, result['field_counts']['final_sku_price'])

    def test_evidence_saved_atomically_and_preserved_after_undo(self):
        from apps.dx.dx_layer2.models import FormatReviewCapture
        data = self.inventory()
        key = service.group_key('pick_up_availability', 'Pickup Ready by 9am Tomorrow')
        evidence = self.capture_payload()
        preview = service.preview(data, [key], 'normal', '실제 페이지 확인', evidence)
        tampered = copy.deepcopy(evidence)
        tampered['captures'][0]['name'] = '다른근거.png'
        with self.assertRaises(repo.ReviewConflict):
            service.commit(data, preview['token'], 'reviewer', tampered)
        self.assertEqual(0, FormatReviewEvent.objects.count())
        self.assertEqual(0, FormatReviewCapture.objects.count())
        event_id = service.commit(data, preview['token'], 'reviewer', evidence)
        detail = repo.evidence_detail(data['fingerprint'], event_id)
        self.assertEqual(evidence['checked_urls'], detail['checked_urls'])
        self.assertEqual('reviewer', detail['actor'])
        self.assertEqual('확인.png', detail['captures'][0]['name'])
        self.assertEqual(3, detail['targets'][0]['count'])
        self.assertEqual(1, self.inventory()['history'][0]['capture_count'])
        with self.assertRaises(ValueError): repo.evidence_detail('other-scope', event_id)
        repo.undo(data['fingerprint'], 1, event_id, 'other-reviewer', '취소 사유')
        self.assertTrue(repo.evidence_detail(data['fingerprint'], event_id)['is_del'])
        self.assertEqual(1, FormatReviewCapture.objects.count())

    def test_existing_policies_still_apply_before_evidence_migration(self):
        self.apply()
        with patch.object(repo, 'ready', side_effect=lambda evidence=False: not evidence):
            data = self.inventory()
            self.assertFalse(data['available'])
            self.assertEqual([], data['history'])
            self.assertEqual('registered', next(g for g in data['groups'] if g['value']=='Pickup Ready by 9am Tomorrow')['tab'])

    def test_invalid_evidence_and_capture_access(self):
        from apps.dx.dx_layer2.models import FormatReviewCapture
        data = self.inventory()
        key = service.group_key('pick_up_availability', 'Pickup Ready by 9am Tomorrow')
        valid = self.capture_payload()
        cases = [
            {'checked_urls': ['https://unrelated.test']},
            {'checked_urls': ['javascript:alert(1)']},
            {'captures': valid['captures']*4},
            {'captures': [{'name':'x.png', 'data':'invalid base64!'}]},
            {'captures': [{'name':'x.png', 'data':base64.b64encode(b'<svg></svg>').decode()}]},
            {'captures': [{'name':'x.png', 'data':'A'*600000}]},
        ]
        for evidence in cases:
            with self.subTest(evidence=str(evidence)[:90]), self.assertRaises(ValueError):
                service.preview(data, [key], 'normal', '확인', evidence)
        preview = service.preview(data, [key], 'normal', '확인', valid)
        service.commit(data, preview['token'], 'reviewer', valid)
        capture = FormatReviewCapture.objects.get()
        request = RequestFactory().get('/capture/')
        request.user = SimpleNamespace(is_authenticated=False)
        self.assertEqual(401, review_api.capture(request, capture.pk).status_code)
        request.user.is_authenticated = True
        response = review_api.capture(request, capture.pk)
        self.assertEqual(200, response.status_code)
        self.assertEqual('image/png', response['Content-Type'])
        self.assertEqual('private, no-store', response['Cache-Control'])
        with self.settings(DEBUG=True):
            self.assertEqual(404, review_api.capture(request, capture.pk).status_code)

    def test_batch_normal_future_and_other_field_preserved(self):
        preview = self.apply()
        self.assertEqual(3,preview['count'])
        result=service.apply_detail(self.raw,repo.scopes(),errors_only=True)
        self.assertEqual({'final_sku_price':1,'pick_up_availability':1},result['field_counts'])
        self.assertEqual('bad',self.raw['results'][0]['final_sku_price'])
        self.raw['date']='2026-10-12'
        self.raw['results'][0]['id']=11
        self.raw['target_ids'][0]=11
        result=service.apply_detail(self.raw,repo.scopes())
        self.assertEqual('registered_normal',result['results'][0]['review_states']['pick_up_availability'])
        self.raw['results'][0]['pick_up_availability']='Pickup Ready by 10am Tomorrow'
        result=service.apply_detail(self.raw,repo.scopes())
        self.assertEqual('pending',result['results'][0]['review_states']['pick_up_availability'])

    def test_scope_and_exact_text_boundaries(self):
        self.apply()
        for changes in [{'retailer':'Amazon'}, {'table':'seg_ref_retail'}, {'actual_table':'test_ref_retail_com'}]:
            data={**self.raw,**changes}
            self.assertIn('pick_up_availability',service.apply_detail(data,repo.scopes())['results'][0]['error_fields'])
        for value in ['Pickup Ready by 9am Tomorrow ', 'pickup ready by 9am tomorrow']:
            self.raw['results'][0]['pick_up_availability']=value
            self.assertIn('pick_up_availability',service.apply_detail(self.raw,repo.scopes())['results'][0]['error_fields'])
        with self.settings(DEBUG=True):
            self.assertFalse(service.has_scope(repo.scopes(),'sea_ref_retail','Lowes'))

    def test_false_normal_error_rechecked_next_day_and_new_value_resolves(self):
        self.apply('Pickup Ready Today','error')
        result=service.apply_detail(self.raw,repo.scopes())
        self.assertEqual('error',result['results'][3]['review_states']['pick_up_availability'])
        self.raw['date']='2026-10-12'
        result=service.apply_detail(self.raw,repo.scopes())
        self.assertEqual('pending',result['results'][3]['review_states']['pick_up_availability'])
        self.raw['results'][3]['pick_up_availability']='Valid new value'
        self.assertEqual('baseline_normal',service.apply_detail(self.raw,repo.scopes())['results'][3]['review_states']['pick_up_availability'])

    def test_preview_staleness_tamper_and_revision(self):
        data=self.inventory();key=data['groups'][0]['key']
        preview=service.preview(data,[key],'normal','원본 확인')
        with self.assertRaises(repo.ReviewConflict):service.commit(data,preview['token']+'x','user')
        self.raw['results'][0]['product_url']='https://www.lowes.com/pd/changed'
        with self.assertRaises(repo.ReviewConflict):service.commit(self.inventory(),preview['token'],'user')
        self.apply()
        with self.assertRaises(repo.ReviewConflict):service.commit(self.inventory(),preview['token'],'user')
        self.assertEqual(1,FormatReviewEvent.objects.count())

    def test_revoke_undo_and_audit_actor(self):
        self.apply()
        scope=FormatReviewScope.objects.get()
        event=FormatReviewEvent.objects.get()
        self.assertEqual('reviewer',event.actor)
        repo.undo(scope.fingerprint,scope.revision,event.pk,'reviewer2','잘못 등록해서 취소')
        self.assertEqual('issues',next(g for g in self.inventory()['groups'] if g['value']=='Pickup Ready by 9am Tomorrow')['tab'])
        event.refresh_from_db();self.assertTrue(event.is_del)
        self.apply()
        self.apply(action='revoke')
        self.assertEqual([],self.inventory()['registrations'])

    def test_carrefour_value_review_lifecycle_and_history(self):
        from apps.dx.dx_layer4.corrections import format_reviews as audit

        day = date(2026, 12, 4)
        table = 'seib_tv_retail'
        field, value = 'screen_size', '65 pulg.'
        key = service.group_key(field, value)
        self.raw = {
            'date': str(day), 'source_date': str(day), 'table': table,
            'retailer': 'Carrefour', 'actual_table': 'dx_seib.dx_seib_tv_retail_com',
            'validation_fields': [field], 'target_ids': [81], 'results': [{
                'id': 81, 'item': 'A12345', 'retailer_sku_name': 'TV 65',
                'product_url': 'https://www.carrefour.es/tv/A12345/p',
                'crawl_datetime': '2026-12-04T01:00:00+01:00', field: value,
                'error_fields': [field],
            }],
        }

        def inventory():
            return service.inventory(None, day, table, 'Carrefour')

        def apply(action):
            data = inventory()
            preview = service.preview(data, [key], action, f'Test {action}')
            return service.commit(inventory(), preview['token'], 'reviewer')

        normal_event = apply('normal')
        self.assertEqual('registered', inventory()['groups'][0]['tab'])
        other_seller = service.apply_detail({**self.raw, 'retailer': 'MediaMarkt'}, repo.scopes())
        self.assertEqual({field: 1}, other_seller['field_counts'])

        revoke_event = apply('revoke')
        self.assertEqual('issues', inventory()['groups'][0]['tab'])
        error_event = apply('error')
        self.assertEqual({'error': 1}, inventory()['groups'][0]['states'])
        self.assertEqual([error_event, revoke_event, normal_event],
                         [event['id'] for event in inventory()['history']])
        history_rows = {row['review_event_id']: row for row in audit.list_rows(day)}
        self.assertEqual('reverted', history_rows[normal_event]['status'])
        error_row = history_rows[error_event]
        self.assertEqual(('SEIB', 'TV', 'Carrefour', 81, 'error'),
                         tuple(error_row[name] for name in ('country', 'product', 'retailer', 'record_id', 'status')))
        self.assertEqual([error_event, normal_event],
                         [row['review_event_id'] for row in audit.record_history(error_row)])

    def test_older_undo_cannot_clobber_later_policy(self):
        self.apply()
        event=FormatReviewEvent.objects.get()
        self.apply(action='error')
        scope=FormatReviewScope.objects.get()
        with self.assertRaises(repo.ReviewConflict):repo.undo(scope.fingerprint,scope.revision,event.pk,'x','취소')
        self.assertEqual('error',self.inventory()['registrations'][0]['action'])

    def test_stats_and_detail_consistency(self):
        self.apply()
        base={'type':'format','tables':[{'table':'sea_ref_retail','retailers':[{'retailer':'Lowes','total':5,'issue_count':4}], 'total_issues':4}]}
        with patch.object(services,'_get_format_stats_raw',return_value=(base,4)):
            stats,total=services.get_format_stats(None,DAY)
        detail=services.get_format_detail(None,DAY,'sea_ref_retail','Lowes',1)
        self.assertEqual(2,total)
        self.assertEqual(total,detail['total_format_count'])
        self.assertEqual(total,stats['tables'][0]['retailers'][0]['issue_count'])

    def change_product(self, product, country='sea'):
        self.raw['table'] = 'tv_retail' if country == 'sea' and product == 'tv' else f'{country}_{product}_retail'
        self.raw['actual_table'] = f'public.{product}_retail_com' if country == 'sea' else f'public.{country}_{product}_retail'

    def test_existing_normal_shared_across_all_products_and_country_isolated(self):
        self.apply()
        original = FormatReviewEvent.objects.get()
        for product in ('tv', 'ref', 'ldy', 'ldy_dryer'):
            self.change_product(product)
            with self.subTest(product=product):
                self.assertTrue(service.has_scope(repo.scopes(), self.raw['table'], 'Lowes', DAY))
                data = self.inventory()
                group = next(g for g in data['groups'] if g['value'] == 'Pickup Ready by 9am Tomorrow')
                self.assertEqual({'registered_normal': 3}, group['states'])
                self.assertEqual('REF', data['registrations'][0]['origin_product'])
                self.assertEqual(original.pk, data['history'][0]['id'])
                origin = service.event_origin(data, original.pk)
                self.assertEqual('REF', repo.evidence_detail(origin, original.pk)['context']['product'])
        self.change_product('ref', 'seg')
        self.assertFalse(service.has_scope(repo.scopes(), self.raw['table'], 'Lowes', DAY))
        self.assertEqual([], self.inventory()['registrations'])
        self.assertEqual([], self.inventory()['history'])
        self.assertEqual(1, FormatReviewEvent.objects.count())

    def test_german_dryer_normal_shared_with_tv_same_column_only(self):
        self.change_product('ldy_dryer', 'seg')
        self.raw['retailer'] = 'Expert'
        data = service.inventory(None, DAY, self.raw['table'], 'Expert')
        key = service.group_key('pick_up_availability', 'Pickup Ready Today')
        preview = service.preview(data, [key], 'normal', 'Confirmed on retailer page')
        service.commit(data, preview['token'], 'reviewer')
        self.change_product('tv', 'seg')
        self.raw['results'][0]['pick_up_availability'] = 'Pickup Ready Today'
        self.raw['results'][0]['final_sku_price'] = 'Pickup Ready Today'
        result = service.apply_detail(self.raw, repo.scopes())
        self.assertEqual('registered_normal', result['results'][0]['review_states']['pick_up_availability'])
        self.assertIn('final_sku_price', result['results'][0]['error_fields'])

    def test_shared_revoke_and_undo_restore_all_products(self):
        self.apply()
        self.change_product('ldy')
        self.apply(action='revoke')
        revocation = FormatReviewEvent.objects.latest('pk')
        for product in ('tv', 'ref', 'ldy', 'ldy_dryer'):
            self.change_product(product)
            self.assertEqual([], self.inventory()['registrations'])
            self.assertIn('pick_up_availability', service.apply_detail(self.raw, repo.scopes())['results'][0]['error_fields'])
        repo.undo(revocation.scope.fingerprint, revocation.scope.revision, revocation.pk, 'reviewer', 'Restore approval')
        self.assertEqual('registered_normal', service.apply_detail(self.raw, repo.scopes())['results'][0]['review_states']['pick_up_availability'])

    def test_other_product_changes_invalidate_preview_and_old_undo(self):
        self.apply()
        first = FormatReviewEvent.objects.get()
        self.change_product('ldy')
        data = self.inventory()
        key = service.group_key('pick_up_availability', 'Pickup Ready Today')
        preview = service.preview(data, [key], 'normal', 'Confirm')
        self.change_product('ref')
        self.apply()
        self.change_product('ldy')
        with self.assertRaises(repo.ReviewConflict):
            service.commit(self.inventory(), preview['token'], 'reviewer')
        with self.assertRaises(repo.ReviewConflict):
            service.commit(data, preview['token'], 'reviewer')
        scope = FormatReviewScope.objects.get(pk=first.scope_id)
        with self.assertRaises(repo.ReviewConflict):
            repo.undo(scope.fingerprint, scope.revision, first.pk, 'reviewer', 'Undo old approval')

    def test_error_is_local_and_shared_revoke_does_not_clear_it(self):
        self.apply()
        self.change_product('ldy')
        self.apply(action='error')
        self.change_product('ref')
        self.assertEqual('registered_normal', service.apply_detail(self.raw, repo.scopes())['results'][0]['review_states']['pick_up_availability'])
        self.apply(action='revoke')
        self.change_product('ldy')
        self.assertEqual('error', service.apply_detail(self.raw, repo.scopes())['results'][0]['review_states']['pick_up_availability'])
        self.apply(action='revoke')
        self.assertEqual([], self.inventory()['registrations'])

    def test_future_approval_and_missing_field_do_not_apply(self):
        self.apply()
        self.change_product('ldy')
        self.raw['date'] = '2026-10-10'
        self.assertIn('pick_up_availability', service.apply_detail(self.raw, repo.scopes())['results'][0]['error_fields'])
        self.raw['date'] = str(DAY)
        self.raw['validation_fields'] = ['final_sku_price']
        self.assertNotIn('pick_up_availability', service.apply_detail(self.raw, repo.scopes())['results'][0]['review_states'])

    def test_shared_evidence_and_undo_api(self):
        self.apply()
        event = FormatReviewEvent.objects.get()
        self.change_product('ldy')
        data = self.inventory()
        factory = RequestFactory()
        params = {'date': str(DAY), 'table': self.raw['table'], 'retailer': 'Lowes'}
        with patch.object(review_api, 'dx_connection', connection_stub), patch.object(review_api.timezone, 'localdate', return_value=DAY):
            req = factory.get('/reviews/', {**params, 'event_id': event.pk})
            req.user = SimpleNamespace(is_authenticated=True, get_username=lambda: 'reviewer')
            response = review_api.reviews(req)
            self.assertEqual(200, response.status_code)
            self.assertEqual('REF', json.loads(response.content)['context']['product'])
            body = {**params, 'action': 'undo', 'event_id': event.pk, 'revision': data['revision'],
                    'shared_revision': 'stale', 'reason': 'Undo from another product'}
            req = factory.post('/reviews/', data=json.dumps(body), content_type='application/json')
            req.user = SimpleNamespace(is_authenticated=True, get_username=lambda: 'reviewer')
            self.assertEqual(409, review_api.reviews(req).status_code)
            body['shared_revision'] = data['shared_revision']
            req = factory.post('/reviews/', data=json.dumps(body), content_type='application/json')
            req.user = SimpleNamespace(is_authenticated=True, get_username=lambda: 'reviewer')
            self.assertEqual(200, review_api.reviews(req).status_code)
        self.assertEqual([], self.inventory()['registrations'])
        event.refresh_from_db()
        self.assertTrue(event.is_del)

    def test_api_authentication_and_invalid_request(self):
        factory=RequestFactory()
        with patch.object(review_api,'dx_connection',connection_stub),patch.object(review_api.timezone,'localdate',return_value=DAY):
            req=factory.get('/reviews/',{'date':str(DAY),'table':'sea_ref_retail','retailer':'Lowes'})
            req.user=SimpleNamespace(is_authenticated=False)
            self.assertEqual(401,review_api.reviews(req).status_code)
            req.user=SimpleNamespace(is_authenticated=True,get_username=lambda:'reviewer')
            self.assertEqual(200,review_api.reviews(req).status_code)
            req=factory.post('/reviews/',data=json.dumps({'date':str(DAY),'table':'sea_ref_retail','retailer':'Lowes','action':'preview','decision':'normal','keys':['forged'],'reason':'확인'}),content_type='application/json')
            req.user=SimpleNamespace(is_authenticated=True,get_username=lambda:'reviewer')
            self.assertEqual(409,review_api.reviews(req).status_code)

    def test_real_collector_loaders_keep_baseline_normal_rows(self):
        self.loader.stop()
        mapping={'inspection_date':str(DAY),'source_date':str(DAY),'offset_days':0}
        cases=[
            ('sea_ref_retail','Lowes',services,'_fetch_sea_format_rows','_load_sea_format_normal_reviews','pick_up_availability','Pickup Ready Today'),
            ('siel_tv_retail','Amazon',services,'_fetch_siel_format_rows','_load_siel_format_normal_reviews','discount_type','Limited time deal'),
            ('tse_tv_retail','Homepro',services,'_fetch_tse_format_rows','_load_tse_format_normal_reviews','final_sku_price','฿10,000'),
            ('seda_tv_retail','Magalu',services.seda_format_validation,'load_rows','normal_reviews','star_rating','5.0'),
            ('seg_ldy_dryer_retail','Expert',services.seg_validation,'_latest_rows','_load_normal_reviews','capacity','8 kg'),
            ('seg_ldy_dryer_retail','Mediamarkt',services.seg_validation,'_latest_rows','_load_normal_reviews','capacity','8 kg'),
            ('sem_tv_retail','Liverpool',services.sem_validation,'_latest_rows','_load_normal_reviews','star_rating','4.5'),
            ('sem_tv_retail','Walmart',services.sem_validation,'_latest_rows','_load_normal_reviews','screen_size','65inch'),
            ('sem_tv_retail',"Sam's Club",services.sem_validation,'_latest_rows','_load_normal_reviews','screen_size','65 inches'),
        ]
        for table,retailer,module,fetch,reviews,field,value in cases:
            row={'id':1,field:value,'product_url':'https://example.test/product/1'}
            fetched=([row],mapping) if fetch=='_latest_rows' else [row]
            with self.subTest(table=table), ExitStack() as stack:
                stack.enter_context(patch.object(module,fetch,return_value=fetched))
                stack.enter_context(patch.object(module,reviews,return_value={}))
                if table.startswith('sea_'):
                    stack.enter_context(patch.object(services,'validate_field',return_value=None))
                    stack.enter_context(patch.object(services, 'get_editable_columns', return_value=[]))
                if table == 'tse_tv_retail':
                    stack.enter_context(patch.object(services, 'get_tse_retailer_columns', return_value={
                        'Homepro': {'retailer': 'homepro', 'editable_columns': []},
                    }))
                if table == 'seg_ldy_dryer_retail' and retailer == 'Mediamarkt':
                    inventory_day = date(2026, 10, 25)
                elif table == 'sem_tv_retail' and retailer != 'Liverpool':
                    inventory_day = date(2026, 11, 27)
                else:
                    inventory_day = DAY
                data=service.inventory(None,inventory_day,table,retailer)
                group=next(g for g in data['groups'] if g['field']==field)
                self.assertEqual({'baseline_normal':1},group['states'])
                self.assertEqual(1,data['record_count'])
                self.assertEqual('https://example.test/product/1',group['records'][0]['url'])

    def test_tv_reference_failures_and_history_are_preserved(self):
        self.loader.stop()
        from tests.unit.support import ScriptedCursor
        fields=['item','page_type','product_url','main_rank','bsr_rank','final_sku_price',
                'original_sku_price','count_of_reviews','star_rating','count_of_star_ratings',
                'detailed_review_content','number_of_units_purchased_past_month',
                'available_quantity_for_purchase','sku_popularity','retailer_membership_discounts',
                'rank_1','rank_2','summarized_review_content','savings','offer','retailer_sku_name_similar',
                'recommendation_intent','number_of_ppl_purchased_yesterday','number_of_ppl_added_to_carts','discount_type']
        values={'item':'unlisted','final_sku_price':'bad'}
        current=(2,'2026-10-11','Amazon',*(values.get(f) for f in fields))
        history=(1,'2026-10-10','Amazon',*(values.get(f) for f in fields))
        cursor=ScriptedCursor([{'fetchall':[]},{'fetchall':[current]},
                               {'fetchall':[history,current]},{'fetchall':[]}])
        with patch.object(services,'build_per_field_error_sql',return_value=[{'field':'final_sku_price'}]), \
             patch.object(services,'build_format_error_sql',return_value='TRUE'), \
             patch.object(services,'get_editable_columns',return_value=[]), \
             patch.object(services,'validate_tv_field',side_effect=lambda f,v,r:'bad price' if f=='final_sku_price' else None):
            data=services._get_format_detail_raw(cursor,DAY,'tv_retail','Amazon',3,include_normal=True)
        self.assertEqual([2],data['target_ids'])
        context=service.context_for(data)
        scopes={service.digest(context):SimpleNamespace(context=context,revision=1,policies={
            service.group_key('final_sku_price','bad'):{'action':'normal','date':str(DAY)}})}
        result=service.apply_detail(data,scopes,errors_only=True)
        self.assertEqual({'item (참조 무결성)':1},result['field_counts'])
        self.assertEqual([1,2],[r['id'] for r in result['results']])


class FormatAuditTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        self.now = timezone.now()
        self.context = service.context_for(sample())
        self.key = service.group_key('pick_up_availability', 'Ready')
        self.target = dict(key=self.key, field='pick_up_availability', value='Ready',
                           source_date='2026-10-10', count=1, records=[dict(
                               id=9, item='REF-9', name='Saved name', url='https://example.test/item/9',
                               collected_at='2026-10-10T23:58:00-04:00')])

    def add(self, action='normal', product='REF', environment='production', **kwargs):
        context = {**self.context, 'product': product, 'environment': environment,
                   'source_table': 'public.' + product.lower() + '_retail_com'}
        scope, _ = FormatReviewScope.objects.get_or_create(
            fingerprint=service.digest(context), defaults={'context':context})
        return FormatReviewEvent.objects.create(scope=scope, inspection_date=DAY,
            action=action, actor='reviewer', reason='Checked original', created_at=self.now,
            targets=[copy.deepcopy(self.target)], **kwargs)

    def test_saved_snapshot_only_origin_product_and_environment(self):
        from apps.dx.dx_layer4.corrections import format_reviews as audit
        normal = self.add()
        self.add('error', product='TV')
        self.add(environment='test')
        with patch('apps.common.db.get_dx_connection', side_effect=AssertionError('source DB must not be queried')):
            rows = audit.list_rows(DAY)
            self.assertEqual(2, len(rows))
            row = next(r for r in rows if r['review_event_id'] == normal.pk)
            self.assertEqual('normal', row['status'])
            self.assertEqual('REF', row['origin_product'])
            self.assertEqual('Ready', row['new_value'])
            self.assertEqual('2026-10-10T23:58:00-04:00', row['crawl_time'])
            self.assertEqual('2026-10-10', row['source_date'])
            self.assertEqual([], audit.list_rows(date(2026,10,12)))
            data = audit.detail(normal.pk, 0, 0)
            self.assertEqual('Saved name', data['records'][0]['name'])
            self.assertEqual([normal.pk], [e['id'] for e in data['history']])
            self.assertNotIn('queries', data)
            history = audit.record_history(row)
            self.assertEqual([normal.pk], [r['review_event_id'] for r in history])
            self.assertEqual([], audit.record_history({**row,'record_id':999}))

    def test_shared_normal_revocation_crosses_products_but_error_stays_local(self):
        from apps.dx.dx_layer4.corrections import format_reviews as audit
        normal = self.add()
        error = self.add('error', product='TV')
        revoked = self.add('revoke', product='LDY_DRYER')
        revoked.targets[0]['shared_normal'] = True
        revoked.targets[0]['records'] = []
        revoked.save()
        rows = {row['review_event_id']:row for row in audit.list_rows(DAY)}
        self.assertEqual('reverted', rows[normal.pk]['status'])
        self.assertEqual('normal', rows[normal.pk]['review_action'])
        self.assertEqual('error', rows[error.pk]['status'])
        self.assertEqual(2, len(rows))  # shared policy does not invent inspected dryer items
        revoked.targets[0]['shared_normal'] = False
        revoked.scope = error.scope
        revoked.previous = {self.key:{'event_id':error.pk}}
        revoked.save()
        rows = {row['review_event_id']:row for row in audit.list_rows(DAY)}
        self.assertEqual('normal', rows[normal.pk]['status'])
        self.assertEqual('reverted', rows[error.pk]['status'])
        revoked.is_del = True  # Undoing a revocation restores the original approval.
        revoked.save()
        rows = {row['review_event_id']:row for row in audit.list_rows(DAY)}
        self.assertEqual('error', rows[error.pk]['status'])

    def test_undo_evidence_and_authorized_detail_without_raw_rows(self):
        from apps.dx.dx_layer4.corrections import format_reviews as audit, api
        from apps.dx.dx_layer2.models import FormatReviewCapture
        event = self.add(is_del=True, checked_urls=['https://example.test/checked'])
        undo = self.add('undo')
        FormatReviewCapture.objects.create(event=event, name='proof.png', content_type='image/png', content=b'saved-proof')
        data = audit.detail(event.pk,0,0)
        self.assertEqual('reverted', data['correction']['status'])
        self.assertEqual('reviewer', data['correction']['updated_id'])
        self.assertEqual([undo.pk,event.pk], [e['id'] for e in data['history']])
        self.assertEqual(['https://example.test/checked'], data['checked_urls'])
        self.assertEqual(1,len(data['captures']))
        self.assertNotIn('content',data['captures'][0])
        request = RequestFactory().get('/', {'review_event_id':event.pk,'target':0,'record':0})
        request.user = SimpleNamespace(is_authenticated=False)
        self.assertEqual(403,api.correction_detail(request).status_code)
        request.user.is_authenticated=True
        with patch.object(audit,'correction_history',return_value=[]) as saved_corrections:
            response=api.correction_detail(request)
            self.assertEqual(9,saved_corrections.call_args.args[0]['record_id'])
        self.assertEqual(200,response.status_code)
        self.assertEqual('private, no-store',response['Cache-Control'])
        foreign=self.add(environment='test')
        with self.assertRaises(LookupError): audit.detail(foreign.pk,0,0)
        for ti,ri in [(-1,0),(0,-1),(1,0),(0,1)]:
            with self.assertRaises(ValueError): audit.detail(event.pk,ti,ri)


if __name__=='__main__':
    failures=DiscoverRunner(verbosity=2).run_tests(['__main__'])
    raise SystemExit(bool(failures))
