"""Exercise the actual Layer 4 HTML export with no network or database access."""
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright


BASE = Path(__file__).resolve().parents[1] / 'apps/dx/dx_layer4'
JS = BASE / 'static/dx_layer4/js'
DAY = '2026-12-17'
CORRECTION_TEXT = '<script>alert(1)</script>'


def check_column_reviews(page):
    items = page.locator('#dr-column-review .dr-column-review-item')
    assert items.count() == 2
    unapplied = items.filter(has_text='sku_status')
    applied = items.filter(has_text='discount_type')
    assert unapplied.locator('.dr-column-review-field strong').inner_text() == '현재 판정 미반영'
    assert not unapplied.locator('.dr-column-review-normal').count()
    assert applied.locator('.dr-column-review-field strong').inner_text() == '정상'
    assert applied.locator('.dr-column-review-normal').is_visible()
    assert '등록 당시 판정 이상' in applied.inner_text()
    assert applied.locator('.dr-column-review-memo').inner_text() == '할인 표시 확인'
    assert '14:01:17 KST' in unapplied.inner_text()
    assert '정상 확인 <script>COLLECTION_MEMO</script>' in unapplied.inner_text()


def check_reason_breakdown(page):
    cases = [
        ('크로스필드 검수', '수동 정상 확인', '7건', '검증 규칙',
         ['별점과 카운트의 0값 일치5건', '리뷰 수 존재 시 리뷰본문 확인2건']),
        ('NULL 검수', '수동 정상 확인', '1건', '컬럼', ['star_rating1건']),
        ('NULL 검수', '자동 정상 확인', '9건', '컬럼', ['sku5건', 'screen_size4건']),
    ]
    for review_type, mode, total, heading, rows in cases:
        reason = page.locator('#dr-summary .dr-normal-reason').filter(
            has_text=f'{review_type} › 해당 값 정상 확인',
        ).filter(has=page.locator('table th', has_text=mode))
        assert reason.count() == 1
        title = reason.locator(':scope > summary')
        assert total in title.inner_text()
        assert not reason.locator('table').is_visible()
        title.click()
        assert reason.locator('th').first.inner_text() == heading
        assert reason.locator('tbody tr').all_text_contents() == rows
        targets = reason.locator('.dr-reason-targets')
        assert not targets.locator('a').first.is_visible()
        targets.locator('summary').click()
        assert targets.locator('a').first.is_visible()


def check_value_changes(page):
    field = page.locator('#dr-null_check-SEM .dr-shop')
    values = field.locator('.dr-value-changes')
    assert values.count() == 1
    assert '21건' in values.locator('summary').inner_text()
    assert not values.locator('table').is_visible()
    values.locator('summary').click()
    rows = [row.locator('td').all_text_contents() for row in values.locator('tbody > tr').all()]
    assert rows == [
        [CORRECTION_TEXT, '→', '27inch', '13건'],
        ['NULL', '→', '24inch', '5건'],
        ['빈 문자열 ("")', '→', '24inch', '1건'],
        ['NULL', '→', '24inch', '1건'],
        ['32inch', '→', 'NULL', '1건'],
    ]
    assert sum(int(row[-1][:-1]) for row in rows) == 21
    assert values.locator('code.dr-null-value').count() == 2
    assert not values.locator('script').count()


def check_export():
    with TemporaryDirectory() as directory, sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(accept_downloads=True)
        page.set_default_timeout(4000)
        style = (BASE / 'templates/layer4/daily_style.html').read_text(encoding='utf-8')
        template = (BASE / 'templates/layer4/report.html').read_text(encoding='utf-8')
        screen = template.split('{% block layer4_content %}')[1].split('{% endblock %}')[0]
        page.set_content(style + screen)
        page.add_script_tag(content="window.L4 = {CHECK_SECTION_NAMES: {}, _sectionHandler: {}};")
        for file in ('report_content.js', 'report_export.js', 'report.js'):
            page.add_script_tag(path=JS / file)

        source = {
            'date': DAY,
            'collection_status': [{'section': 'retail', 'memo': 'INTERNAL_MEMO'}],
            'collection_issues': [{'title': 'PRIVATE_ISSUE', 'action': 'PRIVATE_ACTION'}],
            'column_reviews': [
                dict(country='SIEL', product='REF', retailer='Amazon', column='sku_status',
                     source_date=DAY, registered_at=DAY + 'T14:01:17+09:00', current=0, baseline=6,
                     status='abnormal', state='not_applied', memo='정상 확인 <script>COLLECTION_MEMO</script>'),
                dict(country='SEG', product='TV', retailer='Amazon', column='discount_type',
                     source_date=DAY, registered_at=DAY + 'T14:02:02+09:00', current=7, baseline=38,
                     status='abnormal', state='applied', memo='할인 표시 확인'),
            ],
            'sem_tv_observation': {'source_date': DAY, 'rule_count': 8, 'retailers': []},
            'grouped_details': {'null_check': {'dx_sem.dx_sem_ldy_retail_com': [
                dict(retailer='Coppel', column_name='ldy_capacity', status='corrected', count=18,
                     item='PRIVATE_ITEM', new_value='PRIVATE_VALUE', changes=[
                         dict(old_value=None, new_value='24inch', count=2),
                         dict(old_value='', new_value='24inch', count=1),
                         dict(old_value='NULL', new_value='24inch', count=1),
                         dict(old_value='32inch', new_value=None, count=1),
                         dict(old_value=CORRECTION_TEXT, new_value='27inch', count=13),
                     ]),
                dict(retailer='coppel', column_name='ldy_capacity', status='corrected', count=3,
                     changes=[dict(old_value=None, new_value='24inch', count=3)]),
                dict(retailer='Coppel', column_name='ldy_capacity', status='normal', count=18,
                     auto_applied=True, reason='상품페이지 내 항목 부재'),
                dict(retailer='Coppel', column_name='star_rating', status='normal', count=1,
                     reason='해당 값 정상 확인'),
                dict(retailer='Coppel', column_name='sku', status='normal', count=3,
                     auto_applied=True, reason='해당 값 정상 확인'),
            ], 'dx_seib.dx_seib_tv_retail_com': [
                dict(retailer='Carrefour', column_name='sku', status='normal', count=2,
                     auto_applied=True, reason='해당값 정상 확인'),
                dict(retailer='Carrefour', column_name='screen_size', status='normal', count=4,
                     auto_applied=True, reason='해당 값 정상 확인'),
            ]}, 'cross_field': {'dx_sem.dx_sem_ldy_retail_com': [
                dict(retailer='Coppel', column_name='star_rating', status='normal', count=5,
                     reason='해당 값 정상 확인', rule_name='별점과 카운트의 0값 일치'),
                dict(retailer='Coppel', column_name='count_of_reviews', status='normal', count=2,
                     reason='해당값 정상확인', rule_name='리뷰 수 존재 시 리뷰본문 확인'),
            ]}},
        }
        content = page.evaluate('data => DXDailyContent.snapshot(data).content', source)
        assert 'INTERNAL_MEMO' in content and 'PRIVATE_ISSUE' in content
        assert '판매처별 추가 검증 현황' not in content and 'dr-observations' not in content
        page.evaluate("""data => {
            window.getSelectedDate = () => data.date;
            window.fetch = async () => ({ok: true, json: async () => data});
            return L4._sectionHandler.report();
        }""", dict(source, success=True))
        check_column_reviews(page)
        check_reason_breakdown(page)
        page.locator('#dr-summary a[href="#dr-null_check"]').click()
        page.locator('#dailySearch').fill('ldy_capacity')
        assert '39건' in page.locator('#dailyMatches').inner_text()
        check_value_changes(page)
        page.locator('#dailySearch').fill('sku')
        assert not page.locator('#dr-null_check-SEM .dr-value-changes').is_visible()
        assert page.evaluate('value => DXDailyFile.supports(value)', content)
        assert not page.evaluate('DXDailyFile.supports("<p>Legacy document</p>")')
        # Only static content and local fragment links may survive a stored document edit.
        page.evaluate('''() => {
            const download = DXDailyFile.download;
            DXDailyFile.download = html => download(html.replace(
                '<h2>', '<img src="https://example.invalid/x"><h2 onclick="alert(1)">'));
        }''')
        with page.expect_download() as download:
            page.get_by_role('button', name='발송용 HTML 다운로드').click()
        file = Path(directory) / download.value.suggested_filename
        assert DAY in file.name
        download.value.save_as(file)
        html = file.read_text(encoding='utf-8')
        for private in ('PRIVATE_', 'INTERNAL_', 'onclick', '/dx/', 'example.invalid', 'dx-share'):
            assert private not in html
        page.context.set_offline(True)
        page.goto(file.as_uri())
        assert not page.locator('script,link,img,iframe,form,[src],a:not([href^="#"])').count()
        check_column_reviews(page)
        assert page.evaluate('Array.from(document.links).every(a => document.getElementById(a.hash.slice(1)))')
        check_reason_breakdown(page)
        check_value_changes(page)
        assert '자동 정상 확인 사유 27건' in page.locator('#dr-summary').inner_text()
        for width in (320, 390, 768):
            page.set_viewport_size({'width': width, 'height': 850})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('#dr-summary a[href="#dr-detail"]').click()
            page.locator('#dr-detail .dr-index a[href="#dr-null_check"]').first.click()
            assert page.url.endswith('#dr-null_check')
            assert '자동 정상 확인 사유 18건' in page.locator('#dr-null_check').inner_text()
            assert 'SEM · Coppel LDY' in page.locator('#dr-null_check').inner_text()
            assert '멕시코' in page.locator('#dr-compare').inner_text()
        browser.close()


if __name__ == '__main__':
    check_export()
    print('PASS: standalone Layer 4 report, offline navigation and mobile layout')
