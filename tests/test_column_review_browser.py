"""Real templates and review API, isolated in-memory DB, synthetic clipboard image."""
import base64
import copy
import os
import sys
from pathlib import Path
from urllib.parse import urlparse
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests import test_column_review_backend as fixture
from django.conf import settings
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.test import Client
from django.template import Engine, Context
from playwright.sync_api import sync_playwright, expect
from apps.dx.dx_layer1.column_statistics import reviews as api
from apps.dx.dx_layer1.models import ColumnNormalReview, ColumnReviewImage

settings.ROOT_URLCONF = fixture.__name__
settings.DEBUG = False
settings.DATABASES['default']['NAME'] = 'file:column-review-' + uuid4().hex + '?mode=memory&cache=shared'
settings.DATABASES['default']['OPTIONS'] = {'uri':True}
call_command('migrate', verbosity=0)
client = Client()
client.force_login(get_user_model().objects.create_user(username='browser-reviewer', is_staff=True))
STATIC = ROOT / 'apps/dx/dx_layer1/static/dx_layer1'
base = '''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:14px sans-serif;background:#f7f9fc;padding:20px}*{box-sizing:border-box}</style>
<link rel="stylesheet" href="/static/dx_layer1/css/collection-statistics.css">
{% block layer1_css %}{% endblock %}</head><body>{% block layer1_content %}{% endblock %}
<script>window.LAYER1={username:'browser-reviewer'};window.setSidebarIssueBadge=()=>{};</script>
<script src="/static/dx_layer1/js/column-alert-cache.js"></script>
{% block layer1_js %}{% endblock %}</body></html>'''
engine = Engine(dirs=[str(ROOT/'apps/dx/dx_layer1/templates')],
    loaders=[('django.template.loaders.locmem.Loader', {'base_layer1.html':base}), 'django.template.loaders.filesystem.Loader'],
    libraries={'static':'django.templatetags.static'})
html = engine.get_template('dx_layer1_column_alerts.html').render(Context(dict(
    column_catalog=[dict(country='SEA', product='TV', retailers=['Amazon'])], csrf_token='test-token')))
failed_save = False
errors = []


def inspect(target):
    return ({**fixture.CONTEXT, 'column':target['column']}, {**fixture.ROW, 'column':target['column']})


def route_request(route):
    path = urlparse(route.request.url).path
    if path.startswith('/static/dx_layer1/'):
        file = STATIC / path.removeprefix('/static/dx_layer1/')
        route.fulfill(path=str(file), content_type='text/javascript' if file.suffix=='.js' else 'text/css')
    elif path == '/dx/layer1/api/column-statistics/':
        data = dict(country='SEA', product='TV', retailer='Amazon', inspection_date=fixture.TARGET['inspection_date'],
            comparison_date=fixture.TARGET['source_date'], daily=[dict(date=fixture.TARGET['source_date'],total=300,raw_total=300)],
            comparisons=[copy.deepcopy(fixture.ROW), {**fixture.ROW,'column':'sku'}])
        route.fulfill(json=api.attach_reviews(data))
    elif path.startswith((fixture.PREFIX, fixture.NOTES)):
        target_url = path + ('?' + urlparse(route.request.url).query if route.request.method=='GET' else '')
        if route.request.method == 'POST':
            if failed_save and path == fixture.NOTES:
                route.fulfill(status=503,json={'error':'테스트 저장 실패: 다시 시도하세요.'})
                return
            response = client.generic('POST', target_url, data=route.request.post_data_buffer,
                content_type=route.request.headers['content-type'])
        else:
            response = client.get(target_url)
        route.fulfill(status=response.status_code, body=response.content, content_type=response['Content-Type'])
    elif path == '/dx/layer1/api/column-manual-guides/':
        route.fulfill(json={'guides':{}, 'manual_error':False})
    else:
        route.fulfill(body=html, content_type='text/html; charset=utf-8')


# Requests run serially in Playwright's callback greenlet against this test-only DB.
with patch.dict(os.environ, {'DJANGO_ALLOW_ASYNC_UNSAFE':'true'}), patch.object(api,'inspect',side_effect=inspect), sync_playwright() as p:
    token = client.get(fixture.PREFIX, fixture.TARGET).json()['token']
    approved = client.post(fixture.PREFIX, {**fixture.TARGET, 'token': token, 'action': 'confirm',
                                           'memo': '기존 검수 메모', 'images': fixture.image_file()})
    assert approved.status_code == 200
    browser = p.chromium.launch(channel='msedge',headless=True)
    page = browser.new_page(viewport={'width':1440,'height':1000})
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.route('**/*',route_request)
    page.goto('http://column-review.test/?date=2026-10-15')
    expect(page.locator('#cca-body .ccs-note-cell')).to_have_count(1)
    expect(page.locator('#cca-body [data-column-review]')).to_have_count(0)
    page.locator('#cca-body .ccs-note-cell').click()
    dialog = page.locator('#ccs-note-dialog')
    expect(dialog.locator('#ccs-note-text')).to_be_visible()
    expect(dialog.locator('#ccs-note-paste')).to_contain_text('이미지 첨부 (선택)')
    encoded = base64.b64encode(fixture.image_file().read()).decode()

    def paste():
        dialog.locator('#ccs-note-paste').focus()
        page.evaluate('''encoded => {
            const bytes=Uint8Array.from(atob(encoded), c=>c.charCodeAt(0));
            const clipboard=new DataTransfer();
            clipboard.items.add(new File([bytes],'clipboard.png',{type:'image/png'}));
            document.activeElement.dispatchEvent(new ClipboardEvent('paste',{clipboardData:clipboard,bubbles:true,cancelable:true}));
        }''',encoded)

    paste()
    paste()
    expect(dialog.locator('#ccs-note-attachments img')).to_have_count(2)
    dialog.locator('#ccs-note-attachments button').first.click()
    expect(dialog.locator('#ccs-note-attachments img')).to_have_count(1)
    dialog.locator('#ccs-note-text').fill('실제 페이지 확인: <b>수정 예정</b>')
    failed_save = True
    dialog.locator('#ccs-note-save').click()
    expect(dialog.locator('#ccs-note-error')).to_contain_text('테스트 저장 실패')
    expect(dialog.locator('#ccs-note-attachments img')).to_have_count(1)
    expect(dialog.locator('#ccs-note-text')).to_have_value('실제 페이지 확인: <b>수정 예정</b>')
    failed_save = False
    dialog.locator('#ccs-note-save').click()
    expect(dialog.locator('#ccs-note-history img')).to_have_count(1)
    expect(dialog.locator('#ccs-note-history p')).to_have_text('실제 페이지 확인: <b>수정 예정</b>')
    expect(dialog.locator('#ccs-note-history p b')).to_have_count(0)
    assert not ColumnNormalReview.objects.filter(context__column='sku').exists()
    assert ColumnReviewImage.objects.filter(note__isnull=False).count() == 1
    expect(page.locator('#cca-body .ccs-badge')).to_have_text('이상')
    dialog.get_by_role('button', name='수정', exact=True).click()
    expect(dialog.locator('#ccs-note-text')).to_have_value('실제 페이지 확인: <b>수정 예정</b>')
    expect(dialog.locator('#ccs-note-existing-photos img')).to_be_visible()
    dialog.locator('#ccs-note-text').fill('다시 확인한 메모')
    dialog.get_by_role('button', name='수정 저장', exact=True).click()
    expect(dialog.locator('#ccs-note-history p')).to_have_text('다시 확인한 메모')
    expect(dialog.locator('#ccs-note-history img')).to_be_visible()
    page.once('dialog', lambda prompt: prompt.dismiss())
    dialog.get_by_role('button', name='삭제', exact=True).click()
    expect(dialog.locator('#ccs-note-history p')).to_have_text('다시 확인한 메모')
    page.once('dialog', lambda prompt: prompt.accept())
    dialog.get_by_role('button', name='삭제', exact=True).click()
    expect(dialog.locator('#ccs-note-history')).not_to_contain_text('다시 확인한 메모')
    assert ColumnReviewImage.objects.filter(note__isnull=False).count() == 1
    dialog.locator('#ccs-note-review summary').click()
    dialog.get_by_role('button', name='보류', exact=True).click()
    expect(dialog.locator('#ccs-note-review-status')).to_contain_text('보류')
    assert not ColumnNormalReview.objects.get(context__column='sku').active
    dialog.locator('#ccs-note-cancel').click()
    page.reload()
    expect(page.locator('[data-status=confirmed]')).to_contain_text('1')
    page.locator('[data-status=confirmed]').click()
    page.locator('#cca-body .ccs-note-cell').click()
    expect(dialog.locator('#ccs-note-history img')).to_have_count(1)
    dialog.locator('#ccs-note-archive-view').click()
    dialog.locator('#ccs-note-decisions summary').first.click()
    expect(dialog.locator('#ccs-note-decisions')).to_contain_text('기준 건수 100건')
    expect(dialog.locator('#ccs-note-decisions img')).to_be_visible()
    expect(dialog.locator('#ccs-note-decisions img')).to_have_js_property('complete', True)
    page.set_viewport_size({'width':390,'height':844})
    assert dialog.evaluate('(el)=>el.scrollWidth <= el.clientWidth')
    dialog.locator('#ccs-note-day-view').click()
    dialog.locator('#ccs-note-review summary').click()
    expect(dialog.locator('textarea')).to_have_count(1)
    dialog.locator('#ccs-note-text').fill('다시 확인 필요')
    dialog.get_by_role('button',name='정상 확인 취소',exact=True).click()
    expect(dialog.locator('#ccs-note-review-status')).to_contain_text('자동 판정')
    expect(dialog.locator('#ccs-note-history')).to_contain_text('다시 확인 필요')
    assert not ColumnNormalReview.objects.get(context__column='offer').active
    assert ColumnReviewImage.objects.filter(review__isnull=False).count()==1
    assert len(ColumnNormalReview.objects.get(context__column='offer').history)==2
    dialog.get_by_role('button',name='정상 확인',exact=True).click()
    expect(dialog.locator('#ccs-note-review-status')).to_have_text('현재 정상 확인')
    review = ColumnNormalReview.objects.get(context__column='offer')
    assert review.active and review.history[-1]['images']==[]
    assert ColumnReviewImage.objects.filter(review__isnull=False).count()==1
    assert not errors, errors
    browser.close()
print('PASS: image-optional confirmation, paste, preview/remove, retry, persistence, history, cancellation and mobile layout.')
