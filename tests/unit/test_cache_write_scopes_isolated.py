import json
import unittest
from types import SimpleNamespace
from apps.common.cache_scopes import write_scopes
from apps.common.subsidiaries import region_of


def request(path, payload=None, *, method='POST', form=None):
    return SimpleNamespace(path_info=path, method=method,
        body=json.dumps(payload if payload is not None else {}).encode(), POST=form or {})


def scopes(country, *layers):
    return tuple((region_of(country), layer) for layer in layers)


class CacheWriteScopeTests(unittest.TestCase):
    def test_null_review_uses_real_table_not_ignored_country_and_alias(self):
        data = {'table_name': 'public.ref_retail_com', 'correction_type': 'null', 'country': 'SEG'}
        for prefix in ('/dx/layer2/', '/layer2/'):
            self.assertEqual(write_scopes(request(prefix + 'api/null-review/', data)), scopes('SEA', 2, 3, 4))
        data['table_name'] = 'dx_seg.dx_seg_ref_retail_com'
        self.assertEqual(write_scopes(request('/dx/layer2/api/null-review/', data)), scopes('SEG', 2, 3, 4))
        data['table_name'] = 'public.unknown'
        self.assertEqual(write_scopes(request('/dx/layer2/api/null-review/', data)), ())

    def test_l1_review_uses_handler_selected_form_or_json_target(self):
        self.assertEqual(write_scopes(request('/dx/layer1/api/column-review/', {'country':'SEG'}, form={'country':'SEA'})), scopes('SEA', 1, 4))
        self.assertEqual(write_scopes(request('/layer1/api/retail-reviews/', {'country':'SEA', 'context':{'country':'SEG'}})), scopes('SEG', 1, 4))
        self.assertEqual(write_scopes(request('/dx/layer1/api/volume-review/', {'country':'SEUK'})), scopes('SEUK', 1, 4))
        self.assertEqual(write_scopes(request('/layer1/api/column-review/', {'country':'SEA'})), ())
        self.assertEqual(write_scopes(request('/layer1/api/retail-reviews/', {'country':'SEA'})), ())

    def test_original_mutations_and_l3_decision_have_distinct_dependencies(self):
        body = {'table_name':'dx_siel.dx_siel_tv_retail_com'}
        self.assertEqual(write_scopes(request('/dx/layer2/api/update-cell/', body)), scopes('SIEL', 1, 2, 3, 4))
        self.assertEqual(write_scopes(request('/layer3/api/update-cell/', body)), scopes('SIEL', 1, 2, 3, 4))
        self.assertEqual(write_scopes(request('/dx/layer3/api/review/', body)), scopes('SIEL', 3, 4))
        self.assertEqual(write_scopes(request('/layer2/api/duplicate-cleanup/', {'table':'costco_tv_retail'})), scopes('SEA', 1, 2, 3, 4))

    def test_real_django_request_body_and_form(self):
        from django.conf import settings
        if not settings.configured:
            settings.configure(DEFAULT_CHARSET='utf-8', SECRET_KEY='isolated-test')
        from django.test import RequestFactory
        factory = RequestFactory()
        post = factory.post('/dx/layer2/api/null-review/', data=json.dumps({
            'table_name':'public.ref_retail_com', 'country':'SEG'}), content_type='application/json')
        self.assertEqual(write_scopes(post), scopes('SEA', 2, 3, 4))
        self.assertEqual(json.loads(post.body)['country'], 'SEG')
        form = factory.post('/dx/layer1/api/column-review/', data={'country':'SEUK'})
        self.assertEqual(write_scopes(form), scopes('SEUK', 1, 4))
        self.assertEqual(form.POST['country'], 'SEUK')

    def test_unknown_write_method_and_bad_body_always_global(self):
        for path in ('/dx/layer4/api/corrections/cancel/', '/dx/data/api/item-master/save/',
                     '/layer1/api/check/save/', '/layer2/api/duplicate-cleanup/'):
            self.assertEqual(write_scopes(request(path, {'country':'SEA'})), ())
        self.assertEqual(write_scopes(request('/layer2/api/null-review/', {'table_name':'public.ref_retail_com'}, method='PUT')), ())
        invalid = request('/layer2/api/null-review/'); invalid.body = b'{bad'
        self.assertEqual(write_scopes(invalid), ())
        body = {'table_name': ['public.ref_retail_com']}
        self.assertEqual(write_scopes(request('/layer3/api/review/', body)), ())
        self.assertEqual(write_scopes(request('/layer2/api/null-review/', {'table_name':'public.ref_retail_com', 'correction_type':['null']})), ())

if __name__ == '__main__': unittest.main()
