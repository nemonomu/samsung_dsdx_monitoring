from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.dx.dx_layer1.models import ColumnStatisticsNote, ColumnStatisticsNoteEntry


@override_settings(DEBUG=False)
class ColumnStatisticsNoteTests(TestCase):
    scope = {'country': 'SEA', 'product': 'REF', 'retailer': 'Lowes'}
    data_date = '2026-11-24'
    other_day = '2026-11-25'
    column = 'discount_type'

    def setUp(self):
        self.url = reverse('dx_layer1:api_column_statistics_notes')
        self.user = get_user_model().objects.create_user(username='note-editor', is_staff=True)
        self.client.force_login(self.user)

    def post(self, client=None, **changes):
        data = {**self.scope, 'source_date': self.data_date, 'column': self.column,
                'text': '확인 메모', 'request_id': str(uuid4()), **changes}
        return (client or self.client).post(self.url, data, content_type='application/json')

    def read(self, day=None, **changes):
        response = self.client.get(self.url, {**self.scope, 'source_date': day or self.data_date, **changes})
        self.assertEqual(200, response.status_code)
        return response.json()

    def legacy_note(self, text='날짜 미확인', column=None):
        return ColumnStatisticsNote.objects.create(
            **{**self.scope, 'retailer': 'lowes'}, environment='production', column=column or self.column,
            text=text, revision=3)

    def test_append_and_reload_keep_each_data_day_and_same_day_history(self):
        with patch('apps.common.monitoring_cache.invalidate_monitoring_cache') as invalidate:
            first = self.post(text='첫날 A')
            invalidate.assert_not_called()
        self.assertEqual(201, first.status_code)
        self.assertEqual('note-editor', first.json()['note']['created_by'])
        self.assertEqual(201, self.post(source_date=self.other_day, text='둘째 날 B').status_code)
        self.assertEqual(201, self.post(source_date=self.other_day, text='둘째 날 C', retailer='LOWES').status_code)
        self.assertEqual(['첫날 A'], [n['text'] for n in self.read()['notes'][self.column]])
        self.assertEqual(['둘째 날 C', '둘째 날 B'], [n['text'] for n in self.read(self.other_day)['notes'][self.column]])
        self.assertEqual(3, ColumnStatisticsNoteEntry.objects.count())

    def test_summary_counts_dated_entries_and_keeps_archive_separate(self):
        self.legacy_note()
        self.assertEqual(201, self.post().status_code)
        self.assertEqual(201, self.post().status_code)
        self.assertEqual(201, self.post(source_date=self.other_day).status_code)
        self.assertEqual(201, self.post(source_date='2026-11-26').status_code)
        ColumnStatisticsNoteEntry.objects.create(
            country='SEA', product='REF', retailer='lowes', column=self.column,
            environment='test', source_date=self.data_date, text='테스트 메모',
            request_id=uuid4(),
        )
        response = self.read(
            country='SEA', retailer='', summary='1', inspection_range='1',
            start_date='2026-11-25', end_date='2026-11-26',
        )
        self.assertCountEqual([
            ['SEA', 'REF', 'lowes', self.column, self.data_date, 2],
            ['SEA', 'REF', 'lowes', self.column, self.other_day, 1],
            ['SEA', 'REF', 'lowes', self.column, None, 1],
        ], response['counts'])

    def test_retransmission_does_not_duplicate_or_overwrite_an_entry(self):
        key = str(uuid4())
        first = self.post(request_id=key)
        self.assertEqual(201, first.status_code)
        retry = self.post(request_id=key)
        self.assertEqual(200, retry.status_code)
        self.assertEqual(first.json(), retry.json())
        self.assertEqual(409, self.post(request_id=key, text='다른 메모').status_code)
        self.assertEqual(409, self.post(request_id=key, source_date=self.other_day).status_code)
        self.assertEqual(1, ColumnStatisticsNoteEntry.objects.count())

    def test_legacy_assignment_preserves_text_and_rejects_a_second_date(self):
        original = self.legacy_note()
        self.assertEqual({}, self.read()['notes'])
        self.assertEqual(original.pk, self.read(self.other_day)['unassigned'][self.column]['legacy_id'])
        self.assertEqual(409, self.post(legacy_id=original.pk, revision=2).status_code)
        self.assertEqual(200, self.post(legacy_id=original.pk, revision=3).status_code)
        self.assertEqual(200, self.post(legacy_id=original.pk, revision=3).status_code)
        self.assertEqual(409, self.post(legacy_id=original.pk, revision=3, source_date=self.other_day).status_code)
        original.refresh_from_db()
        self.assertEqual('날짜 미확인', original.text)
        self.assertEqual(self.data_date, original.source_date.isoformat())
        self.assertEqual({}, self.read(self.other_day)['notes'])
        self.assertEqual({}, self.read(self.other_day)['unassigned'])
        self.post(text='날짜가 지정된 새 비고')
        self.assertEqual(['날짜가 지정된 새 비고', original.text],
                         [n['text'] for n in self.read()['notes'][self.column]])

    def test_legacy_backfill_uses_explicit_dates_and_screenshot_evidence(self):
        explicit = self.legacy_note('판정 데이터일: 2026년 11월 24일\n기존 본문', column='item')
        excerpt = '12월 17일에 확인한 할인 상품은 14개였습니다.'
        screenshot = self.legacy_note(excerpt + '\n\n12/9 discount_type 확인 안내')
        ambiguous = self.legacy_note('수집일: 2026-11-24\n판정 데이터일: 2026-11-25', column='sku')
        unknown = self.legacy_note('12월 17일 확인함', column='review_body')
        ColumnStatisticsNote.objects.all().update(
            updated_at=datetime(2026, 12, 16, 16, tzinfo=timezone.utc))
        backfill = import_module('apps.dx.dx_layer1.migrations.0013_dated_column_statistics_notes')
        editor = SimpleNamespace(connection=connection)
        backfill.backfill_source_dates(apps, editor)
        self.assertFalse(ColumnStatisticsNoteEntry.objects.exists())
        with patch.object(backfill, 'LOWES_ORIGINAL_DIGEST', sha256(screenshot.text.encode()).hexdigest()):
            backfill.backfill_source_dates(apps, editor)
            backfill.backfill_source_dates(apps, editor)
        for note, expected in ((explicit, self.data_date), (screenshot, None),
                               (ambiguous, None), (unknown, None)):
            before = (note.text, note.revision)
            note.refresh_from_db()
            self.assertEqual(expected, note.source_date and note.source_date.isoformat())
            self.assertEqual(before, (note.text, note.revision))
        entry = ColumnStatisticsNoteEntry.objects.get(legacy_source=screenshot)
        self.assertEqual(excerpt, entry.text)
        self.assertEqual(screenshot.updated_at, entry.created_at)
        data = self.read('2026-12-16')
        self.assertEqual(excerpt, data['notes'][self.column][0]['text'])
        self.assertTrue(data['unassigned'][self.column]['has_excerpt'])
        self.assertEqual(excerpt, data['unassigned'][self.column]['excerpt_text'])
        self.assertEqual(screenshot.text, data['unassigned'][self.column]['text'])
        self.assertEqual({}, self.read('2026-12-09')['notes'])
        self.assertEqual(409, self.post(legacy_id=screenshot.pk, revision=3).status_code)

    def test_notes_are_separated_by_scope_and_environment(self):
        self.assertEqual(201, self.post().status_code)
        self.assertEqual(201, self.post(column='item', text='다른 컬럼').status_code)
        self.assertEqual({self.column, 'item'}, set(self.read()['notes']))
        for scope in ({'retailer': 'Costco'}, {'product': 'LDY'}):
            self.assertEqual({}, self.read(**scope)['notes'])
        with override_settings(DEBUG=True):
            self.assertEqual({}, self.read()['notes'])
            self.assertEqual(201, self.post(text='테스트 메모').status_code)
        self.assertEqual('확인 메모', self.read()['notes'][self.column][0]['text'])

    def test_authentication_csrf_and_input_validation(self):
        self.assertEqual(302, Client().get(self.url, self.scope).status_code)
        denied = Client()
        denied.force_login(get_user_model().objects.create_user(username='no-dx'))
        self.assertEqual(403, denied.get(self.url, self.scope).status_code)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(403, self.post(client=csrf).status_code)
        self.assertEqual(400, self.client.get(self.url, self.scope).status_code)
        for changes in ({'retailer': 'all'}, {'column': ''}, {'column': 'main_rank'},
                        {'text': 'a' * 2001}, {'text': ' '}, {'source_date': '2026-02-31'},
                        {'source_date': None}, {'source_date': '9999-12-31'}, {'request_id': 'invalid'}):
            self.assertEqual(400, self.post(**changes).status_code)
        self.assertFalse(ColumnStatisticsNoteEntry.objects.exists())
