"""Render the actual alert template and exercise range queries with API fixtures."""
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import django
from django.conf import settings
from django.template import Context, Engine
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'apps/dx/dx_layer1/static/dx_layer1'
settings.configure(SECRET_KEY='test-only', INSTALLED_APPS=[], STATIC_URL='/static/')
django.setup()
base = '''{% block layer1_css %}{% endblock %}
<div id="collection-issues-container" hidden></div>
{% block layer1_content %}{% endblock %}'''
engine = Engine(
    dirs=[str(ROOT / 'apps/dx/dx_layer1/templates')],
    loaders=[('django.template.loaders.locmem.Loader', {'base_layer1.html': base}),
             'django.template.loaders.filesystem.Loader'],
    libraries={'static': 'django.templatetags.static'},
)
catalog = [{'country': 'SEA', 'product': 'TV', 'retailers': ['Amazon', 'Bestbuy']}]
html = engine.get_template('dx_layer1_column_alerts.html').render(Context({'column_catalog': catalog}))
stats_html = engine.get_template('dx_layer1_column_statistics.html').render(Context({'column_catalog': catalog}))
styles = '\n'.join((STATIC / 'css' / name).read_text(encoding='utf-8') for name in [
    'collection-statistics.css', 'column-statistics.css', 'collection-issues.css',
])
document = f'''<!doctype html><html lang="ko"><meta charset="utf-8"><style>
body{{font:14px 'Malgun Gothic',sans-serif;background:#f7f9fc;margin:0;padding:20px}}
*{{box-sizing:border-box}}{styles}</style><body>{html}</body></html>'''
requests, errors = [], []
summary_requests = []
saved_notes = {('amazon', '2026-10-01'): [{
    'text': '첫 날짜의 메모', 'created_at': '2026-10-02T08:00:00Z', 'created_by': 'tester',
}]}

with sync_playwright() as p:
    browser = p.chromium.launch(channel='msedge', headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.on('pageerror', lambda error: errors.append(str(error)))

    def route(request):
        url = request.request.url
        query = parse_qs(urlparse(url).query)
        if '/api/' in url:
            if '/api/column-statistics/notes/' in url:
                if request.request.method == 'POST':
                    payload = request.request.post_data_json
                    key = (payload['retailer'].lower(), payload['source_date'])
                    note = {'text': payload['text'], 'created_at': '2026-10-02T09:00:00Z', 'created_by': 'tester'}
                    saved_notes.setdefault(key, []).insert(0, note)
                    request.fulfill(status=201, json={'note': note})
                elif 'summary' in query:
                    summary_requests.append(query)
                    counts = [['SEA', 'TV', retailer, 'sku_status', day, len(notes)]
                              for (retailer, day), notes in saved_notes.items()]
                    request.fulfill(json={'counts': counts})
                else:
                    notes = saved_notes.get((query['retailer'][0].lower(), query['source_date'][0]), [])
                    request.fulfill(json={'notes': {'sku_status': notes}, 'unassigned': {}})
                return
            if '/api/column-manual-guides/' in url:
                request.fulfill(json={'manual_error': False, 'guides': {
                    f'SEA|TV|{retailer.lower()}|sku_status': '/dx/documents/manual/?country=SEA&product=TV&retailer=' + retailer.lower() + '&column=sku_status'
                    for retailer in ('Amazon', 'Bestbuy')}})
                return
            assert '/api/column-statistics/' in url, url
            requests.append(query)
            inspection = query['date'][0]
            source = (date.fromisoformat(inspection) - timedelta(days=1)).isoformat()
            request.fulfill(json={
                'country': 'SEA', 'product': 'TV', 'retailer': query['retailer'][0],
                'inspection_date': inspection, 'comparison_date': source,
                'dates': [source], 'columns': ['sku_status'],
                'daily': [{'date': source, 'total': 100, 'counts': {'sku_status': 20}}],
                'comparisons': [{'column': 'sku_status', 'status': 'abnormal',
                                 'history_days': 28, 'baseline': 100, 'current': 20,
                                 'ratio': 20, 'delta': -80,
                                 'volatility': {'count_low': 36, 'count_high': 93,
                                                'p10': 36, 'p90': 93, 'current_pct': 20}}],
            })
        elif '/static/' in url:
            request.fulfill(body='', content_type='text/css')
        else:
            body = document.replace(html, stats_html) if urlparse(url).path == '/statistics/' else document
            request.fulfill(body=body, content_type='text/html')

    page.route('**/*', route)
    page.goto('http://column-alerts.test/?start_date=2026-09-30&end_date=2026-10-02')
    page.evaluate("window.LAYER1={section:'column_alerts'}; window.setSidebarIssueBadge=()=>{}")
    for script in ['collection-issues.js', 'column-alert-cache.js', 'column-comparison.js',
                   'column-manual-guides.js', 'column-statistics-notes.js', 'column-alerts.js']:
        page.add_script_tag(path=str(STATIC / 'js' / script))
    page.wait_for_function("document.querySelector('#cca-progress').textContent.includes('확인 완료')")
    assert len(requests) == 6
    assert page.locator('#cca-body tr').count() == 6
    assert page.locator('#cca-body tr').first.locator('td').first.inner_text() == '2026-10-02'
    manual_link = page.locator('#cca-body a[href^="/dx/documents/manual/"]').first
    assert 'column=sku_status' in manual_link.get_attribute('href')
    assert manual_link.get_attribute('target') == '_blank'
    assert page.locator('.ci-panel').count() == 0
    assert '미해결' not in page.locator('body').inner_text()
    assert page.locator('#cca-start-date').input_value() == '2026-09-30'
    assert page.locator('#cca-end-date').input_value() == '2026-10-02'
    page.wait_for_function("document.querySelectorAll('#cca-body .ccs-note-cell').length === 6")
    assert len(summary_requests) == 1, 'batch memo summaries by inspection range'
    first = page.locator('#cca-body tr').first
    assert first.locator('.ccs-volatility-link').inner_text() == '평소 36~93건'
    assert 'column=sku_status' in first.locator('.ccs-volatility-link').get_attribute('href')
    assert page.locator('.cca-table thead th.ccs-target').bounding_box()['width'] <= 122
    assert '메모 1건' in first.locator('.ccs-note-cell').inner_text()
    first.locator('.ccs-note-cell').click()
    page.locator('#ccs-note-history li').first.wait_for()
    assert '첫 날짜의 메모' in page.locator('#ccs-note-history').inner_text()
    page.locator('#ccs-note-text').fill('같은 날 두 번째 기록')
    page.locator('#ccs-note-form').evaluate(
        """form => { if (!form.querySelector('[name=csrfmiddlewaretoken]')) {
            const input = document.createElement('input');
            input.name = 'csrfmiddlewaretoken';
            form.append(input);
        }}""")
    page.locator('#ccs-note-save').click()
    page.wait_for_function("document.querySelector('#ccs-note-history').textContent.includes('같은 날 두 번째 기록')")
    page.locator('#ccs-note-cancel').click()
    assert '메모 2건' in first.locator('.ccs-note-cell').inner_text()
    assert '메모 추가' in page.locator('#cca-body tr').nth(2).locator('.ccs-note-cell').inner_text()
    page.screenshot(path=str(ROOT / 'output/column-alert-range-desktop.png'), full_page=True)

    page.locator('#cca-end-date').fill('2026-09-29')
    page.locator('#cca-filters button').click()
    assert len(requests) == 6, 'invalid range must not request data'
    assert not page.locator('#cca-end-date').evaluate('(el)=>el.checkValidity()')
    page.locator('#cca-end-date').fill('2026-09-30')
    page.locator('#cca-filters button').click()
    page.wait_for_function("document.querySelector('#cca-progress').textContent.includes('확인 완료')")
    assert len(requests) == 8
    assert page.locator('#cca-body tr').count() == 2
    page.locator('#cca-search').fill('nonexistent')
    assert page.locator('#cca-body .ccs-badge').count() == 0
    page.locator('#cca-search').fill('sku_status')
    assert page.locator('#cca-body tr').count() == 2
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=str(ROOT / 'output/column-alert-range-mobile.png'), full_page=True)

    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.goto('http://column-alerts.test/statistics/?country=SEA&product=TV&retailer=Amazon&date=2026-10-02&column=sku_status')
    for script in ['column-comparison.js', 'column-statistics-notes.js', 'column-statistics.js']:
        page.add_script_tag(path=str(STATIC / 'js' / script))
    page.locator('#ccs-body .ccs-note-cell').first.wait_for()
    assert '메모 2건' in page.locator('#ccs-body .ccs-note-cell').first.inner_text()
    assert page.locator('#ccs-body .ccs-volatility').inner_text() == '평소 36~93건'
    assert '수집률 평소 36~93%' in page.locator('#ccs-body .ccs-volatility').get_attribute('title')
    page.locator('#ccs-body .ccs-note-cell').first.click()
    page.locator('#ccs-note-history li').first.wait_for()
    assert page.locator('#ccs-note-history li').count() == 2
    assert not errors, errors
    browser.close()
print('PASS: range boundaries, source dates, manual links, backlog removal, invalid-range recovery, search, desktop and mobile layout.')
