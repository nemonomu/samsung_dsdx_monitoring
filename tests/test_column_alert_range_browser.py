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
linked_excerpt = '첫 날짜의 메모'
archived_text = linked_excerpt + '\n\n12/3 먼저 입력한 기록\n\n12/9 아래에 추가한 기록'
archive_fixture = {
    'text': archived_text, 'excerpt_text': linked_excerpt, 'has_excerpt': True,
    'created_at': '2026-12-03T08:00:00Z', 'updated_at': '2026-12-09T09:00:00Z', 'revision': 2,
}
saved_notes = {('amazon', '2026-10-01'): [{
    'text': linked_excerpt, 'created_at': '2026-10-02T08:00:00Z', 'created_by': 'tester',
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
                    counts.append(['SEA', 'TV', 'amazon', 'sku_status', None, 1])
                    request.fulfill(json={'counts': counts})
                else:
                    retailer = query['retailer'][0].lower()
                    notes = saved_notes.get((retailer, query['source_date'][0]), [])
                    unassigned = {'sku_status': archive_fixture} if retailer == 'amazon' else {}
                    request.fulfill(json={'notes': {'sku_status': notes}, 'unassigned': unassigned})
                return
            if '/api/column-manual-guides/' in url:
                request.fulfill(json={'manual_error': False, 'guides': {
                    f'SEA|TV|{retailer.lower()}|sku_status': '/dx/documents/manual/?country=SEA&product=TV&retailer=' + retailer.lower() + '&column=sku_status'
                    for retailer in ('Amazon', 'Bestbuy')}})
                return
            assert '/api/column-statistics/' in url, url
            requests.append(query)
            inspection = query['date'][0]
            source_day = date.fromisoformat(inspection) - timedelta(days=1)
            source = source_day.isoformat()
            daily = [{'date': (source_day - timedelta(days=offset)).isoformat(),
                      'total': total, 'counts': {'sku_status': count}}
                     for offset, total, count in [(5, 100, 93), (4, 100, 22), (3, 0, 0),
                                                  (2, 100, 0), (1, 100, 55), (0, 100, 20)]]
            request.fulfill(json={
                'country': 'SEA', 'product': 'TV', 'retailer': query['retailer'][0],
                'inspection_date': inspection, 'comparison_date': source,
                'dates': [row['date'] for row in daily], 'columns': ['sku_status'], 'daily': daily,
                'comparisons': [{'column': 'sku_status', 'status': 'abnormal',
                                 'history_days': 28, 'baseline': 100, 'current': 20,
                                 'ratio': 20, 'delta': -80,
                                 'count_range': {'min': 0, 'max': 178},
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
    assert all(query['days'] == ['7'] for query in requests)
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
    headings = page.locator('.cca-table thead th').all_text_contents()
    assert headings[4:8] == [
        '기준 건수이전 28일 중앙값', '건수 범위이전 28일', '비교일 건수국가별 D-1/D0', '최근 5일 수집 건수비교일 직전 5일',
    ]
    assert '기준 대비' not in ' '.join(headings) and '증감 건수' not in ' '.join(headings)
    assert first.locator('.cca-range-line strong').all_inner_texts() == ['0건', '178건']
    assert first.locator('.cca-recent-days time').all_text_contents() == ['09-26', '09-27', '09-28', '09-29', '09-30']
    assert first.locator('.cca-recent-days li').all_inner_texts() == [
        '09-26\n93건', '09-27\n22건', '09-28\n—', '09-29\n0건', '09-30\n55건',
    ]
    assert first.locator('.ccs-target strong').inner_text() == '20'
    assert first.locator('.ccs-volatility-link').count() == 0
    assert first.locator('[data-column-review]').count() == 0
    assert page.locator('.cca-table thead th.ccs-target').bounding_box()['width'] <= 122
    assert '메모 1건' in first.locator('.ccs-note-cell').inner_text()
    first.locator('.ccs-note-cell').click()
    page.locator('#ccs-note-history li').first.wait_for()
    assert linked_excerpt in page.locator('#ccs-note-history li p').first.text_content()
    page.locator('#ccs-note-text').fill('같은 날 두 번째 기록')
    page.locator('#ccs-note-form').evaluate(
        """form => { if (!form.querySelector('[name=csrfmiddlewaretoken]')) {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = 'csrfmiddlewaretoken';
            form.append(input);
        }}""")
    page.locator('#ccs-note-save').click()
    page.wait_for_function("document.querySelector('#ccs-note-history').textContent.includes('같은 날 두 번째 기록')")
    assert page.locator('#ccs-note-history li p').first.inner_text() == '같은 날 두 번째 기록'
    assert page.locator('#ccs-note-history li p').last.text_content() == linked_excerpt
    page.locator('#ccs-note-cancel').click()
    assert '메모 2건' in first.locator('.ccs-note-cell').inner_text()
    assert '메모 보기' in page.locator('#cca-body tr').nth(2).locator('.ccs-note-cell').inner_text()
    assert first.locator('td.ccs-note-col button').count() == 1
    first.locator('.ccs-note-cell').click()
    page.locator('#ccs-note-archive-view').click()
    page.locator('#ccs-note-archive-panel').wait_for()
    assert page.locator('#ccs-note-archive-list strong').all_inner_texts() == ['12/9', '12/3']
    assert linked_excerpt not in page.locator('#ccs-note-archive-list').text_content()
    assert not page.locator('#ccs-note-history').is_visible()
    assert not page.locator('#ccs-note-text').is_visible()
    page.locator('#ccs-note-original-toggle').click()
    assert page.locator('#ccs-note-legacy-text').text_content() == archived_text
    assert not page.locator('#ccs-note-archive-list').is_visible()
    page.locator('#ccs-note-day-view').click()
    assert page.locator('#ccs-note-text').is_visible()
    page.locator('#ccs-note-cancel').click()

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

    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.goto('http://column-alerts.test/statistics/?country=SEA&product=TV&retailer=Amazon&date=2026-10-02&column=sku_status')
    for script in ['column-comparison.js', 'column-statistics-notes.js', 'column-statistics.js']:
        page.add_script_tag(path=str(STATIC / 'js' / script))
    page.locator('#ccs-body .ccs-note-cell').first.wait_for()
    assert '메모 2건' in page.locator('#ccs-body .ccs-note-cell').first.inner_text()
    assert page.locator('#ccs-body .ccs-volatility').count() == 0
    page.locator('#ccs-body .ccs-note-cell').first.click()
    page.locator('#ccs-note-history li').first.wait_for()
    assert page.locator('#ccs-note-history li').count() == 2
    assert page.locator('#ccs-note-history li p').first.inner_text() == '같은 날 두 번째 기록'
    assert not errors, errors
    browser.close()
print('PASS: range boundaries, source dates, manual links, backlog removal, invalid-range recovery, search, desktop and mobile layout.')
