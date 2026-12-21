"""Exercise the actual Layer 4 HTML export with no network or database access."""
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright


BASE = Path(__file__).resolve().parents[1] / 'apps/dx/dx_layer4'
JS = BASE / 'static/dx_layer4/js'
DAY = '2026-12-17'


def check_export():
    with TemporaryDirectory() as directory, sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(accept_downloads=True)
        page.set_default_timeout(4000)
        page.set_content((BASE / 'templates/layer4/daily_style.html').read_text(encoding='utf-8'))
        page.add_script_tag(content="window.L4 = {CHECK_SECTION_NAMES: {}};")
        for file in ('report_content.js', 'report_export.js'):
            page.add_script_tag(path=JS / file)

        source = {
            'date': DAY,
            'collection_status': [{'section': 'retail', 'memo': 'INTERNAL_MEMO'}],
            'collection_issues': [{'title': 'PRIVATE_ISSUE', 'action': 'PRIVATE_ACTION'}],
            'sem_tv_observation': {'source_date': DAY, 'rule_count': 8, 'retailers': []},
            'grouped_details': {'null_check': {'dx_sem.dx_sem_ldy_retail_com': [
                dict(retailer='Coppel', column_name='ldy_capacity', status='corrected', count=21,
                     item='PRIVATE_ITEM', new_value='PRIVATE_VALUE'),
                dict(retailer='Coppel', column_name='ldy_capacity', status='normal', count=18,
                     auto_applied=True, reason='상품페이지 내 항목 부재'),
            ]}, 'cross_field': {'dx_sem.dx_sem_ldy_retail_com': [
                dict(retailer='Coppel', column_name='star_rating', status='normal', count=5,
                     reason='해당 값 정상 확인', rule_name='별점과 카운트의 0값 일치'),
                dict(retailer='Coppel', column_name='count_of_reviews', status='normal', count=2,
                     reason='해당값 정상확인', rule_name='리뷰 수 존재 시 리뷰본문 확인'),
            ]}},
        }
        content = page.evaluate('data => DXDailyContent.snapshot(data).content', source)
        assert 'INTERNAL_MEMO' in content and 'PRIVATE_ISSUE' in content
        assert page.evaluate('value => DXDailyFile.supports(value)', content)
        assert not page.evaluate('DXDailyFile.supports("<p>Legacy document</p>")')
        # Only static content and local fragment links may survive a stored document edit.
        dirty = content.replace('<h2>', '<img src="https://example.invalid/x"><h2 onclick="alert(1)">', 1)
        with page.expect_download() as download:
            page.evaluate('html => DXDailyFile.download(html)', dirty)
        file = Path(directory) / download.value.suggested_filename
        assert DAY in file.name
        download.value.save_as(file)
        html = file.read_text(encoding='utf-8')
        for private in ('PRIVATE_', 'INTERNAL_', 'onclick', '/dx/', 'example.invalid', 'dx-share'):
            assert private not in html
        page.context.set_offline(True)
        page.goto(file.as_uri())
        assert not page.locator('script,link,img,iframe,form,[src],a:not([href^="#"])').count()
        assert page.evaluate('Array.from(document.links).every(a => document.getElementById(a.hash.slice(1)))')
        reason = page.locator('#dr-summary details.dr-normal-reason').filter(has_text='해당 값 정상 확인')
        assert '7건' in reason.locator('summary').first.inner_text()
        assert not reason.locator('table').is_visible()
        reason.locator('summary').first.click()
        assert reason.locator('tbody tr').all_text_contents() == [
            '별점과 카운트의 0값 일치5건', '리뷰 수 존재 시 리뷰본문 확인2건',
        ]
        assert '자동 정상 확인 사유 18건' in page.locator('#dr-summary').inner_text()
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
