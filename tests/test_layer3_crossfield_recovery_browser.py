from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / 'apps/dx/dx_layer3/static/dx_layer3/js/common.js'
CSS = ROOT / 'apps/dx/dx_layer3/static/dx_layer3/css/layer3.css'


def test_crossfield_recovery_updates_cards_without_replacing_open_view():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(error))
        page.set_content('<main id="categories-container"></main>')
        page.add_style_tag(path=CSS)
        page.add_script_tag(path=JS)
        page.evaluate("""() => {
            window.LAYER3 = {section: 'cross_field', crossFieldProducts: ['tv', 'sea_ref', 'seg_tv', 'siel_tv']};
            window.esc = window.escJs = window.renderCountryFlagLabel = String;
            window.getSelectedDate = () => '2026-12-03';
            window.AppModal = {getTitle: () => ''};
            window.result = (name, detail_code, checked) => ({
                category: '크로스 필드 검증', name, detail_code, checked,
                failed: checked ? 1 : 0, passed: checked ? checked - 1 : 0,
                status: checked ? 'WARNING' : 'ERROR',
                load_error: !checked, error: checked ? undefined : 'timeout'
            });
            window.resolveRecovery = {};
            window.fetchAPI = url => {
                const type = new URL(url, 'http://localhost/').searchParams.get('type');
                return new Promise(resolve => { resolveRecovery[type] = resolve; });
            };
            currentData = {
                checks: [
                    result('SEA Retail', 'tv', 12),
                    result('SEA REF 논리적 일관성', 'sea_ref', 0),
                    result('SEG TV 논리적 일관성', 'seg_tv', 0),
                    result('SIEL TV 논리적 일관성', 'siel_tv', 11),
                    result('TV Sentiment↔리뷰 일관성', '', 8),
                    result('TV Sentiment↔리뷰 일관성', '', 9)
                ],
                summary: {}
            };
            window.recovery = recoverCrossFieldProducts(currentData, '2026-12-03', layer3StatsRequestId);
            window.seaGroup = document.querySelector('[aria-controls="crossfield-region-0-sea"]');
            window.sielGroup = document.querySelector('[aria-controls="crossfield-region-0-siel"]');
            seaGroup.click();
            sielGroup.click();
            window.sielRow = document.querySelector('#crossfield-region-0-siel .check-item');
            seaGroup.focus();
        }""")
        page.evaluate("""() => resolveRecovery.sea_ref({
            checks: [result('SEA REF 논리적 일관성', 'sea_ref', 17)]
        })""")
        page.wait_for_selector('#crossfield-region-0-sea .check-item:nth-child(2)', state='attached')
        assert page.evaluate("""() =>
            seaGroup.isConnected && sielRow.isConnected &&
            seaGroup.getAttribute('aria-expanded') === 'true' &&
            sielGroup.getAttribute('aria-expanded') === 'true' &&
            document.activeElement === seaGroup
        """)
        page.locator('#crossfield-region-0-sea .check-item').first.click()
        page.wait_for_selector('.inline-detail')
        page.evaluate("""async () => {
            resolveRecovery.seg_tv({checks: [result('SEG TV 논리적 일관성', 'seg_tv', 0)]});
            await recovery;
            renderData(currentData);
        }""")
        assert page.locator('.inline-detail').is_visible()
        page.evaluate('ViewStack.pop()')
        assert page.locator('#crossfield-region-0-sea .check-item:nth-child(2) .value').first.inner_text() == '17'
        assert page.locator('[aria-controls="crossfield-region-0-sea"]').get_attribute('aria-expanded') == 'true'
        assert page.locator('[aria-controls="crossfield-region-0-seg"] .status-badge').inner_text() == '조회 실패'
        assert page.get_by_text('TV Sentiment↔리뷰 일관성', exact=False).count() == 2
        assert page.locator('[data-layer3-unchanged]').count() == 0
        assert page.get_by_role('button', name='크로스필드 다시 조회').is_visible()
        assert errors == []
        assert page.get_by_role('button', name='크로스필드 다시 조회').is_visible()
        browser.close()
