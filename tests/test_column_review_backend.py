"""Column reviews in isolated SQLite databases with and without images."""
import copy
import io
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import test_dx_manual as config
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.urls import path
from django.core.management import call_command
from PIL import Image
from apps.dx.dx_layer1.column_statistics import notes, reviews as api
from apps.dx.dx_layer1.models import CollectionIssue, ColumnNormalReview, ColumnReviewImage, ColumnStatisticsNoteEntry
from uuid import uuid4
from apps.dx.dx_layer4.report.column_reviews import column_review_report

PREFIX = '/dx/layer1/api/column-review/'
NOTES = '/dx/layer1/api/column-statistics/notes/'
urlpatterns = [path(PREFIX.lstrip('/'), api.review),
               path((PREFIX+'images/<int:image_id>/').lstrip('/'), api.image),
               path(NOTES.lstrip('/'), notes.notes)]
TARGET = dict(country='SEA', product='TV', retailer='Amazon', column='offer',
              source_date='2026-10-14', inspection_date='2026-10-15')
CONTEXT = dict(environment='production', country='SEA', product='TV', retailer='Amazon',
               source_date='2026-10-14', column='offer', current=20, baseline=100,
               status='abnormal', total=300, raw_total=300)
ROW = dict(column='offer', current=20, baseline=100, history_days=28, ratio=20, delta=-80, status='abnormal')


def image_file():
    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), 'white').save(buffer, format='PNG')
    return SimpleUploadedFile('clipboard.png', buffer.getvalue(), content_type='image/png')


@override_settings(ROOT_URLCONF=__name__, DEBUG=False)
class ColumnReviewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='reviewer', is_staff=True)
        self.client.force_login(self.user)
        self.context, self.row = copy.deepcopy(CONTEXT), copy.deepcopy(ROW)
        self.inspector = patch.object(api, 'inspect', side_effect=lambda target:(copy.deepcopy(self.context), copy.deepcopy(self.row)))
        self.inspector.start()
        self.addCleanup(self.inspector.stop)

    def get_review(self):
        response = self.client.get(PREFIX, TARGET)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def save(self, token=None, action='confirm', memo='', files=True):
        payload = dict(TARGET, token=token or self.get_review()['token'], action=action, memo=memo)
        if files:
            payload['images'] = [image_file()]
        return self.client.post(PREFIX, payload)

    def test_note_projection_prefers_existing_memo_and_preserves_all_photos(self):
        first = self.save(memo='상품 페이지 정상 확인', files=True).json()['review']['history'][0]
        url = first['images'][0]['url']
        self.assertTrue(ColumnNormalReview.objects.get().active)
        self.assertEqual('상품 페이지 정상 확인', self.client.get(NOTES, TARGET).json()['notes']['offer'][0]['text'])
        request_id = str(uuid4())
        for code in (201, 200):
            response = self.client.post(NOTES, {
                **TARGET, 'text': '상품 페이지 정상 확인.', 'request_id': request_id, 'images': image_file(),
            })
            self.assertEqual(code, response.status_code, response.content)
        data = self.client.get(NOTES, TARGET).json()
        entry, = data['notes']['offer']
        self.assertEqual('상품 페이지 정상 확인.', entry['text'])
        self.assertEqual(2, len(entry['images']))
        self.assertEqual(url, entry['images'][1]['url'])
        for image in entry['images']:
            self.assertEqual(200, self.client.get(image['url']).status_code)
        self.assertEqual(url, data['decisions'][0]['images'][0]['url'])
        self.assertEqual(100, data['decisions'][0]['baseline'])
        self.assertEqual(20, data['decisions'][0]['current'])
        self.assertTrue(ColumnNormalReview.objects.get().active)
        self.assertEqual(1, ColumnStatisticsNoteEntry.objects.count())

        edit = {**TARGET, 'action': 'edit', 'memo_key': entry['memo_key'],
                'memo_revision': 0, 'text': '비교 후 메모 보완'}
        self.assertEqual(404, self.client.post(
            NOTES, {**edit, 'source_date': '2026-10-13'}, content_type='application/json',
        ).status_code)
        self.assertEqual(200, self.client.post(NOTES, edit, content_type='application/json').status_code)
        updated, = self.client.get(NOTES, TARGET).json()['notes']['offer']
        self.assertEqual(edit['text'], updated['text'])
        self.assertEqual(entry['images'], updated['images'])
        self.assertEqual(409, self.client.post(NOTES, edit, content_type='application/json').status_code)

        deletion = {**edit, 'action': 'delete', 'memo_revision': updated['memo_revision']}
        self.assertEqual(200, self.client.post(NOTES, deletion, content_type='application/json').status_code)
        data = self.client.get(NOTES, TARGET).json()
        self.assertEqual([], data['notes']['offer'])
        self.assertEqual('상품 페이지 정상 확인', data['decisions'][0]['memo'])
        self.assertTrue(ColumnNormalReview.objects.get().active)
        for image in entry['images']:
            self.assertEqual(200, self.client.get(image['url']).status_code)
        summary = self.client.get(NOTES, {'summary': '1', 'start_date': TARGET['source_date'],
                                          'end_date': TARGET['source_date']}).json()
        self.assertEqual([0], [row[-1] for row in summary['counts']])

    def test_december_23_deduplicates_notes_using_first_text_and_keeps_evidence(self):
        day = str(notes.MEMO_CLEANUP_DATE)
        older = '2026-12-22'
        earliest = ('2026-12-23 [정상] 냉장고 검색 결과 48개에서 브랜드·부속품 광고를 제외하고 '
                    '상품별 광고 표시를 확인함. 해당 표시가 없었고 당일 수집 상품과 일치한 37개의 광고값도 '
                    '비어 있어 화면과 일치함.')
        repeated = earliest.removeprefix(day + ' ').replace('37개의', '37개의 ').rstrip('.')
        today = {**TARGET, 'source_date': day, 'inspection_date': day}
        self.context['source_date'] = day
        with patch.object(notes.timezone, 'localdate', return_value=notes.MEMO_CLEANUP_DATE):
            key = str(uuid4())
            saved = self.client.post(NOTES, {**today, 'text': earliest,
                                            'request_id': key, 'images': image_file()})
            self.assertEqual(201, saved.status_code, saved.content)
            ColumnStatisticsNoteEntry.objects.filter(request_id=key).update(
                created_at=datetime(2026, 12, 23, 4, 53, tzinfo=timezone.utc),
            )
            token = self.client.get(PREFIX, today).json()['token']
            decided = self.client.post(PREFIX, {**today, 'token': token, 'action': 'hold',
                                                'memo': repeated, 'memo_in_notes': '1',
                                                'images': image_file()})
            self.assertEqual(200, decided.status_code, decided.content)
            self.assertFalse(decided.json()['review']['active'])
            history = ColumnNormalReview.objects.get().history
            history[0]['at'] = '2026-12-23T05:57:00+00:00'
            ColumnNormalReview.objects.update(history=history)
            for minute, text in enumerate(('별점 수 10개 값 점검', '별점 수 11개 값 점검')):
                key = str(uuid4())
                self.assertEqual(201, self.client.post(NOTES, {
                    **today, 'text': text, 'request_id': key,
                }).status_code)
                ColumnStatisticsNoteEntry.objects.filter(request_id=key).update(
                    created_at=datetime(2026, 12, 23, 6, minute, tzinfo=timezone.utc),
                )
            for _ in range(2):
                self.assertEqual(201, self.client.post(NOTES, {
                    **today, 'source_date': older, 'text': repeated, 'request_id': str(uuid4()),
                }).status_code)

            data = self.client.get(NOTES, today).json()
            entries = data['notes']['offer']
            self.assertEqual([earliest, '별점 수 10개 값 점검', '별점 수 11개 값 점검'],
                             [entry['text'] for entry in entries])
            self.assertEqual(2, len(entries[0]['images']))
            self.assertEqual(repeated, data['decisions'][0]['memo'])
            previous = self.client.get(NOTES, {**today, 'source_date': older}).json()
            self.assertEqual(2, len(previous['notes']['offer']))
            counts = self.client.get(NOTES, {
                'summary': '1', 'start_date': older, 'end_date': day,
            }).json()['counts']
            self.assertCountEqual([2, 3], [row[-1] for row in counts])
            self.assertEqual(5, ColumnStatisticsNoteEntry.objects.count())
            removed = self.client.post(NOTES, {**today, 'action': 'delete',
                'memo_key': entries[0]['memo_key'], 'memo_revision': 0}, content_type='application/json')
            self.assertEqual(200, removed.status_code, removed.content)
            data = self.client.get(NOTES, today).json()
            self.assertEqual(['별점 수 10개 값 점검', '별점 수 11개 값 점검'],
                             [entry['text'] for entry in data['notes']['offer']])
            self.assertEqual(repeated, data['decisions'][0]['memo'])

    def test_large_note_images_use_existing_storage_and_are_compressed_on_save(self):
        capture = io.BytesIO()
        Image.new('RGBA', (2700, 300), (20, 40, 60, 160)).save(capture, format='PNG', compress_level=0)
        original = capture.getvalue()
        request_id = str(uuid4())
        for code in (201, 200):
            result = self.client.post(NOTES, {
                **TARGET, 'text': '큰 화면 캡처', 'request_id': request_id,
                'images': SimpleUploadedFile('capture.png', original, content_type='image/png'),
            })
            self.assertEqual(code, result.status_code, result.content)
        saved = ColumnReviewImage.objects.get(note__isnull=False)
        self.assertIsNone(saved.review_id)
        self.assertFalse(ColumnNormalReview.objects.exists())
        self.assertLess(len(saved.content), len(original))
        url, = [item['url'] for item in result.json()['note']['images']]
        self.assertEqual(api.image_url(saved), url)
        response = self.client.get(url)
        self.assertEqual(saved.content_type, response['Content-Type'])
        with Image.open(io.BytesIO(response.content)) as img:
            self.assertEqual(2560, img.width)
            red, green, blue, alpha = img.convert('RGBA').getpixel((0, 0))
            self.assertEqual(160, alpha)
            self.assertTrue(all(abs(value - original) <= 1
                                for value, original in zip((red, green, blue), (20, 40, 60))))
        saved.note.environment = 'test'
        saved.note.save(update_fields=['environment'])
        self.assertEqual(404, self.client.get(url).status_code)

    def test_note_and_hold_keep_abnormal_status_and_batch_removal_invalidates_confirmation(self):
        self.context['batch_ids'] = ['a', 'b']
        for product in ('TV', 'REF', 'LDY'):
            response = self.client.post(NOTES, {
                **TARGET, 'country': 'SIEL', 'product': product, 'column': 'retailer_sku_name_similar',
                'text': '수정 예정', 'request_id': str(uuid4()),
            })
            self.assertEqual(201, response.status_code, response.content)
        self.assertFalse(ColumnNormalReview.objects.exists())
        held = self.save(action='hold', files=False).json()
        self.assertFalse(held['review']['active'])
        self.assertEqual('abnormal', held['comparison']['status'])
        approved = self.save(files=True).json()['review']
        self.assertTrue(approved['active'])
        self.context['batch_ids'] = ['a']
        live = self.get_review()
        self.assertFalse(live['review']['active'])
        self.assertEqual('abnormal', live['comparison']['status'])
        self.assertEqual(['a', 'b'], live['previous'][0]['context']['batch_ids'])
        data = dict(TARGET, comparison_date=TARGET['source_date'], daily=[
            {'date': TARGET['source_date'], 'total': 300, 'raw_total': 300, 'batch_ids': ['a']},
        ], comparisons=[dict(ROW)])
        self.assertIsNone(api.attach_reviews(data)['comparisons'][0]['review'])
        archive = self.client.get(NOTES, TARGET).json()['decisions']
        self.assertEqual('confirm', archive[0]['action'])
        self.assertTrue(archive[0]['images'])
        self.assertEqual('hold', archive[1]['action'])

    def test_earlier_note_uses_recorded_detection_counts_instead_of_later_counts(self):
        from django.utils import timezone

        previous = '2026-10-13'
        CollectionIssue.objects.create(
            environment='production', country='SEA', product='TV', retailer='Amazon',
            source_date=previous, column='offer', severity='abnormal', baseline=100,
            observed_count=20, current_count=90, first_detected_at=timezone.now(),
            last_checked_at=timezone.now(),
        )
        response = self.client.post(NOTES, {**TARGET, 'source_date': previous,
                                           'text': '과거에 본 값', 'request_id': str(uuid4())})
        self.assertEqual(201, response.status_code)
        earlier, = self.client.get(NOTES, TARGET).json()['earlier_notes']
        self.assertEqual((100, 20, 'abnormal'), (earlier['baseline'], earlier['current'], earlier['status']))

    def test_daily_report_uses_kst_registration_date_and_keeps_unapplied_memos(self):
        source_day = date(2026, 12, 22)
        report_day = date(2026, 12, 23)
        rows = [
            dict(ROW, column='sku_status', current=0, baseline=6),
            dict(ROW, column='sales_count', current=5, baseline=9, status='review'),
            dict(ROW, column='savings'),
        ]
        data = dict(CONTEXT, country='SIEL', product='REF', comparison_date=str(source_day),
                    daily=[{'date': str(source_day), 'total': 387, 'raw_total': 387}],
                    comparisons=rows)
        for row, registered_at in zip(rows, (
                '2026-12-22T15:00:00+00:00',
                '2026-12-23T14:59:59+00:00',
                '2026-12-23T15:00:00+00:00',
        )):
            context = api.context_for(data, row)
            if row['column'] == 'sku_status':
                context.update(total=393, raw_total=393)
            ColumnNormalReview.objects.create(
                fingerprint=api.fingerprint(context), context=context, source_date=source_day,
                environment=context['environment'], active=True,
                history=[{'action': 'confirm', 'at': registered_at, 'memo': row['column'],
                          'images': [{'url': '/private-attachment'}], 'username': 'operator'}],
            )
        other = dict(api.context_for(data, rows[0]), environment='test')
        ColumnNormalReview.objects.create(
            fingerprint=api.fingerprint(other), context=other, source_date=source_day,
            environment='test', active=True,
            history=[{'action': 'confirm', 'at': '2026-12-22T15:01:00+00:00'}],
        )

        with patch('apps.dx.dx_layer4.report.column_reviews.review_comparisons', return_value=data) as compare:
            entries = column_review_report(report_day)

        self.assertEqual(['sku_status', 'sales_count'], [row['memo'] for row in entries])
        self.assertEqual(['not_applied', 'applied'], [row['state'] for row in entries])
        self.assertEqual([str(source_day)] * 2, [row['source_date'] for row in entries])
        self.assertEqual('2026-12-23T00:00:00+09:00', entries[0]['registered_at'])
        self.assertNotIn('operator', str(entries))
        self.assertNotIn('/private-attachment', str(entries))
        compare.assert_called_once_with('SIEL', 'REF', 'Amazon', source_day)

    def test_daily_report_reads_separately_saved_memo_for_confirmed_source_date(self):
        source_day, report_day = date(2026, 12, 23), date(2026, 12, 24)
        row = dict(ROW, column='fastest_delivery')
        data = dict(CONTEXT, product='LDY', retailer='Lowes', comparison_date=str(source_day),
                    daily=[dict(date=str(source_day), total=300, raw_total=300)], comparisons=[row])
        self.context, self.row = api.context_for(data, row), row
        target = dict(country='SEA', product='LDY', retailer='Lowes', column='fastest_delivery',
                      source_date=str(source_day), inspection_date=str(report_day))
        with patch.object(api.timezone, 'now', return_value=datetime.fromisoformat('2026-12-24T04:10:00+00:00')):
            response = self.client.post(NOTES, {**target, 'text': '배송 문구 확인', 'request_id': str(uuid4())})
            self.assertEqual(201, response.status_code, response.content)
            memo_key = response.json()['note']['memo_key']
            unrelated = self.client.post(NOTES, {**target, 'source_date': '2026-12-22',
                                                 'text': '전날 수집 메모', 'request_id': str(uuid4())})
            self.assertEqual(201, unrelated.status_code, unrelated.content)
            token = self.client.get(PREFIX, target).json()['token']
            result = self.client.post(PREFIX, {**target, 'token': token, 'action': 'confirm',
                                               'memo': '', 'memo_in_notes': '1'})
            self.assertEqual(200, result.status_code, result.content)
        with patch.object(api.timezone, 'now', return_value=datetime.fromisoformat('2026-12-24T15:00:00+00:00')):
            future = self.client.post(NOTES, {**target, 'text': '다음 검수일 추가 메모', 'request_id': str(uuid4())})
            self.assertEqual(201, future.status_code, future.content)

        with patch('apps.dx.dx_layer4.report.column_reviews.review_comparisons', return_value=data):
            entry, = column_review_report(report_day)
            self.assertEqual(('applied', '2026-12-23', '배송 문구 확인'),
                             (entry['state'], entry['source_date'], entry['memo']))
            self.assertNotIn('_memo_key', entry)
            edit = {**target, 'action': 'edit', 'memo_key': memo_key, 'memo_revision': 0,
                    'text': '배송 문구 재확인'}
            self.assertEqual(200, self.client.post(NOTES, edit, content_type='application/json').status_code)
            self.assertEqual('배송 문구 재확인', column_review_report(report_day)[0]['memo'])
            deletion = {**edit, 'action': 'delete', 'memo_revision': 1}
            self.assertEqual(200, self.client.post(NOTES, deletion, content_type='application/json').status_code)
            entry, = column_review_report(report_day)
            self.assertEqual(('applied', ''), (entry['state'], entry['memo']))

    def test_daily_report_keeps_first_of_two_identical_approvals_without_batch_ids(self):
        day = date(2026, 12, 23)
        row = dict(ROW, column='sku_status', current=1, baseline=6)
        data = dict(CONTEXT, country='SIEL', product='REF', comparison_date=str(day),
                    daily=[dict(date=str(day), total=387, raw_total=387, batch_ids=['remaining'])],
                    comparisons=[row])
        context = api.context_for(data, row)
        context.pop('batch_ids')
        memo = '[정상] 냉장고 검색 결과 48개에서 상품별 광고 표시를 확인함.'
        confirmations = [
            ('14:57:51', 393, 0, memo),
            ('14:01:17', 392, 0, f'{day} {memo}'),
            ('15:00:00', 391, 2, memo),
        ]
        for at, total, observed, text in confirmations:
            snapshot = dict(context, current=observed, total=total, raw_total=total)
            ColumnNormalReview.objects.create(
                fingerprint=api.fingerprint(snapshot), context=snapshot, source_date=day,
                environment=snapshot['environment'], active=True,
                history=[dict(action='confirm', at=f'{day}T{at}+09:00', memo=text)],
            )

        with patch('apps.dx.dx_layer4.report.column_reviews.review_comparisons', return_value=data):
            entries = column_review_report(day)

        self.assertEqual([('14:01:17', 0, 'not_applied'), ('15:00:00', 2, 'not_applied')],
                         [(item['registered_at'][11:19], item['current'], item['state']) for item in entries])
        self.assertEqual(f'{day} {memo}', entries[0]['memo'])
        self.assertEqual(3, ColumnNormalReview.objects.count())

        row['current'] = 0
        current = api.context_for(data, row)
        ColumnNormalReview.objects.create(
            fingerprint=api.fingerprint(current), context=current, source_date=day,
            environment=current['environment'], active=True,
            history=[dict(action='confirm', at=f'{day}T17:37:24+09:00', memo='')],
        )
        with patch('apps.dx.dx_layer4.report.column_reviews.review_comparisons', return_value=data):
            entries = column_review_report(day)
        self.assertEqual(['15:00:00', '17:37:24'], [item['registered_at'][11:19] for item in entries])
        self.assertEqual('applied', entries[1]['state'])
        self.assertEqual('', entries[1]['memo'])
        self.assertEqual(4, ColumnNormalReview.objects.count())

    def test_daily_report_excludes_confirmations_that_included_a_deleted_batch(self):
        from django.test import RequestFactory
        from apps.dx.dx_layer4.report import api as report_api

        day = date(2026, 12, 23)
        row = dict(ROW, column='sku_status', current=5, baseline=6)
        data = dict(CONTEXT, country='SIEL', product='REF', comparison_date=str(day),
                    daily=[dict(date=str(day), total=380, raw_total=380, batch_ids=['remaining'])],
                    comparisons=[row])
        current = api.context_for(data, row)
        confirmations = [
            (dict(current, current=0, batch_ids=['deleted', 'remaining']), '삭제된 배치 포함'),
            (dict(current, current=1, batch_ids=['deleted', 'remaining']), '삭제된 배치 재확인'),
            (dict(current, batch_ids=['older']), 'DB에 남은 이전 배치'),
            (current, '남은 배치 정상 확인'),
        ]
        for minute, (context, memo) in enumerate(confirmations):
            ColumnNormalReview.objects.create(
                fingerprint=api.fingerprint(context), context=context, source_date=day,
                environment=context['environment'], active=True,
                history=[dict(action='confirm', at=f'{day}T05:{minute:02d}:00+00:00', memo=memo)],
            )
        request = RequestFactory().get('/dx/layer4/api/report/', {'date': day, 'view': 'daily', 'refresh': '1'})
        request.user = self.user
        with patch('apps.dx.dx_layer4.report.column_reviews.review_comparisons', return_value=data) as compare, \
                patch('apps.dx.dx_layer4.report.column_reviews.daily_batch_ids',
                      return_value={str(day): ['older', 'remaining']}) as batches, \
                patch.object(report_api, 'get_report_data', return_value={'success': True}):
            response = report_api.report_data(request)

        self.assertEqual(200, response.status_code, response.content)
        self.assertEqual([('DB에 남은 이전 배치', 'not_applied'), ('남은 배치 정상 확인', 'applied')],
                         [(item['memo'], item['state']) for item in json.loads(response.content)['column_reviews']])
        compare.assert_called_once_with('SIEL', 'REF', 'Amazon', day)
        batches.assert_called_once_with('SIEL', 'REF', 'Amazon', day, day)
        self.assertEqual(4, ColumnNormalReview.objects.count())

    def test_confirm_reload_image_cancel_and_history(self):
        response = self.save(memo='쇼핑몰에서도 해당 항목이 없는 것을 확인')
        self.assertEqual(response.status_code, 200, response.content)
        review = self.get_review()['review']
        self.assertTrue(review['active'])
        self.assertEqual(review['history'][0]['username'], 'reviewer')
        url = review['history'][0]['images'][0]['url']
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(url)['Content-Type'], 'image/png')
        self.assertIn('no-store', self.client.get(url)['Cache-Control'])
        response = self.save(action='cancel', memo='재검수 필요', files=False)
        self.assertEqual(response.status_code, 200)
        review = self.get_review()['review']
        self.assertFalse(review['active'])
        self.assertEqual(len(review['history']), 2)
        self.assertEqual(ColumnReviewImage.objects.count(), 1)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.row, ROW, 'manual confirmation does not overwrite automatic counts')

    def test_confirm_without_images_records_review_history(self):
        response = self.save(files=False)
        self.assertEqual(response.status_code, 200, response.content)
        review = self.get_review()['review']
        self.assertTrue(review['active'])
        self.assertEqual(review['history'][0]['images'], [])
        self.assertEqual(ColumnReviewImage.objects.count(), 0)

    def test_invalid_file_rejected_without_partial_save(self):
        payload = dict(TARGET, token=self.get_review()['token'], action='confirm', memo='',
                       images=[SimpleUploadedFile('fake.png', b'<script>bad</script>', content_type='image/png')])
        self.assertEqual(self.client.post(PREFIX, payload).status_code, 400)
        self.assertEqual(ColumnNormalReview.objects.count(), 0)
        self.assertEqual(ColumnReviewImage.objects.count(), 0)

    def test_changed_counts_and_stale_revision_rejected(self):
        token = self.get_review()['token']
        self.context['current'] = 21
        self.assertEqual(self.save(token=token).status_code, 409)
        self.context['current'] = 20
        self.assertEqual(self.save(token=token).status_code, 200)
        self.assertEqual(self.save(token=token).status_code, 409)
        self.assertEqual(ColumnReviewImage.objects.count(), 1)

    def test_storage_failure_rolls_back_decision_and_all_images(self):
        with patch.object(ColumnReviewImage.objects, 'create', side_effect=RuntimeError('test write failure')):
            self.assertEqual(self.save().status_code, 503)
        self.assertEqual(ColumnNormalReview.objects.count(), 0)
        self.assertEqual(ColumnReviewImage.objects.count(), 0)

    def test_scope_isolation_and_historical_evidence_after_counts_change(self):
        self.assertEqual(self.save().status_code, 200)
        self.context['current'] = 25
        result = self.get_review()
        self.assertFalse(result['review']['active'])
        self.assertEqual(len(result['previous']), 1)
        for key, value in [('product','REF'), ('country','SEG'), ('retailer','Walmart'),
                           ('column','sku'), ('source_date','2026-10-13')]:
            with self.subTest(key=key):
                self.context = {**CONTEXT, key:value}
                self.assertEqual(self.get_review()['previous'], [])

    def test_auth_csrf_and_environment_image_isolation(self):
        self.assertEqual(self.save().status_code, 200)
        url = self.get_review()['review']['history'][0]['images'][0]['url']
        with override_settings(DEBUG=True):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        non_dx = get_user_model().objects.create_user(username='no-dx')
        self.client.force_login(non_dx)
        self.assertEqual(self.client.get(url).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(PREFIX, TARGET).status_code, 403)

    def test_image_limits_and_unsupported_format(self):
        with self.assertRaises(ValueError):
            api.read_images([image_file() for _ in range(6)])
        with self.assertRaises(ValueError):
            api.read_images([SimpleUploadedFile('large.png', b'x'*(api.MAX_IMAGE+1))])
        buf=io.BytesIO()
        Image.new('RGB',(10,10)).save(buf,format='GIF')
        with self.assertRaises(ValueError):
            api.read_images([SimpleUploadedFile('capture.gif',buf.getvalue())])

    def test_uncollected_and_pending_cannot_be_confirmed(self):
        for status in ('pending','uncollected','normal','no_scoped_rows'):
            self.row['status'] = self.context['status'] = status
            self.assertEqual(self.save().status_code, 400)

    def test_overlay_keeps_auto_verdict_and_ignores_changed_result(self):
        self.save()
        data = dict(country='SEA', product='TV', retailer='Amazon', inspection_date='2026-10-15',
                    comparison_date='2026-10-14', daily=[dict(date='2026-10-14',total=300,raw_total=300)],
                    comparisons=[copy.deepcopy(ROW)])
        api.attach_reviews(data)
        self.assertTrue(data['comparisons'][0]['review']['active'])
        self.assertEqual(data['comparisons'][0]['status'],'abnormal')
        data['comparisons'][0]['current'] = 21
        api.attach_reviews(data)
        self.assertIsNone(data['comparisons'][0]['review'])
        self.assertTrue(data['comparisons'][0]['review_history'])

    def test_inspect_uses_existing_country_date_policy(self):
        self.inspector.stop()
        day = date(2026,10,14)
        for country, retailer, inspection in [('SEA','Amazon','2026-10-15'), ('SIEL','Amazon','2026-10-14')]:
            data = dict(country=country, product='TV', retailer=retailer, columns=['offer'],
                daily=[dict(date=str(day-timedelta(days=i)),total=300,counts={'offer':100 if i else 20}) for i in range(29)])
            with patch.object(api,'daily_counts',return_value=data), patch.object(api,'raw_counts',return_value={str(day):300}), \
                 patch('apps.dx.dx_layer1.column_statistics.comparison.collection_complete',return_value=True):
                context, row = api.inspect(dict(TARGET,country=country,retailer=retailer,inspection_date=inspection))
                self.assertEqual(context['source_date'],str(day))
                self.assertEqual(row['current'],20)
                with self.assertRaises(ValueError):
                    api.inspect(dict(TARGET,country=country,retailer=retailer,inspection_date=inspection,source_date='2026-10-13'))
        self.inspector.start()

    def test_model_migration_matches(self):
        call_command('makemigrations','dx_layer1',check=True,dry_run=True,verbosity=0)


if __name__ == '__main__':
    from django.test.runner import DiscoverRunner
    raise SystemExit(bool(DiscoverRunner(verbosity=1).run_tests([__name__])))
