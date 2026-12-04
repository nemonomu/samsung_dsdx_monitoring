"""The field detail must return the same ordered records for both HTTP encodings."""
import gzip
import json
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import patch

from django.test import RequestFactory
from apps.dx.dx_layer2.null_validation import api


class NullFieldDetailResponseTests(TestCase):
    def test_gzip_and_plain_keep_records_and_review_metadata(self):
        data = {
            'results': [{'id': i, 'item': 'example', 'sku': None, 'null_fields': ['sku']}
                        for i in range(150, 0, -1)],
            'normal_reviews': {'11_sku': {'auto_applied': True, 'reason': '확인'}},
        }
        factory = RequestFactory()
        with patch.object(api, 'get_all_categories', return_value=['tv_retail']), \
             patch.object(api, 'dx_connection', side_effect=lambda: nullcontext((None, object()))), \
             patch.object(api.services, 'get_null_detail', return_value=data):
            path = '/dx/layer2/api/null-detail/?date=2026-12-02&table=tv_retail&column=sku'
            plain = api.null_detail(factory.get(path))
            compressed = api.null_detail(factory.get(path, HTTP_ACCEPT_ENCODING='gzip'))
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(compressed['Content-Encoding'], 'gzip')
        self.assertIn('Accept-Encoding', compressed['Vary'])
        self.assertEqual(json.loads(plain.content), data)
        self.assertEqual(gzip.decompress(compressed.content), plain.content)
        self.assertLess(len(compressed.content), len(plain.content))
