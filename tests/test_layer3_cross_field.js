const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const reviewColumnsSource = fs.readFileSync('static/js/retail-review-columns.js', 'utf8');

const source = fs.readFileSync(
    path.join(
        __dirname,
        '..',
        'apps',
        'dx',
        'dx_layer3',
        'static',
        'dx_layer3',
        'js',
        'cross-field.js'
    ),
    'utf8'
);
const commonSource = fs.readFileSync(
    path.join(
        __dirname,
        '..',
        'apps',
        'dx',
        'dx_layer3',
        'static',
        'dx_layer3',
        'js',
        'common.js'
    ),
    'utf8'
);
const baseTemplate = fs.readFileSync(
    path.join(
        __dirname,
        '..',
        'apps',
        'dx',
        'dx_layer3',
        'templates',
        'base_layer3.html'
    ),
    'utf8'
);
const layer3Css = fs.readFileSync(
    path.join(
        __dirname,
        '..',
        'apps',
        'dx',
        'dx_layer3',
        'static',
        'dx_layer3',
        'css',
        'layer3.css'
    ),
    'utf8'
);

assert(commonSource.includes('/dx/layer1/retail/api/backup-status/'));
for (const label of [
    'SEA TV:', 'SEA REF:', 'SEA LDY:',
    'TSE TV:', 'TSE REF:', 'TSE LDY:'
]) {
    assert(commonSource.includes(label));
}
assert(commonSource.includes('검수 기준 안내'));
assert(commonSource.includes('SEA REF/LDY 크로스필드 검수 기준'));
assert(commonSource.includes('function showCrossfieldGuide()'));
assert(commonSource.includes('새 대상도 등록 규칙을 자동 표시'));
assert(!commonSource.includes('D-1 (offset_days='));
assert(baseTemplate.includes("AppModal.create('crossfield-guide'"));
assert(baseTemplate.includes('dx_layer3/css/layer3.css\' %}?v=13'));
assert(layer3Css.includes('.btn-crossfield-guide'));
assert(layer3Css.includes('margin-left: auto'));
assert(commonSource.includes("{ key: 'sea', title: 'SEA Retail'"));
assert(commonSource.includes("{ key: 'siel', title: 'SIEL Retail'"));
assert(commonSource.includes("{ key: 'seg', title: 'SEG Retail'"));
assert(commonSource.includes("{ key: 'tse', title: 'TSE Retail'"));
assert(commonSource.includes("detailCode === 'siel_tv' || checkName.includes('SIEL TV')"));
assert(commonSource.includes("category = 'siel_ref_retail'"));
assert(commonSource.includes("detailCode === 'seg_tv' || checkName.includes('SEG TV')"));
assert(commonSource.includes("category = 'seg_ref_retail'"));
assert(commonSource.includes("toggleCrossfieldRegion('${groupId}', this)"));
assert(layer3Css.includes('.crossfield-region-children.show'));

function testCrossfieldRetailChecksRenderAsRegionAccordions() {
    const container = {
        innerHTML: '',
        querySelectorAll() { return []; },
    };
    const renderSandbox = {
        console,
        window: { LAYER3: { section: 'cross_field' } },
        document: {
            addEventListener() {},
            querySelector() { return null; },
            getElementById(id) {
                return id === 'categories-container' ? container : null;
            },
        },
        esc(value) { return String(value == null ? '' : value); },
        escJs(value) { return String(value == null ? '' : value); },
        renderCountryFlagLabel(value) {
            const codes = { SEA: 'us', SIEL: 'in', SEG: 'de', TSE: 'th' };
            const text = String(value || '');
            const code = codes[text.split(' ')[0]];
            return code ? `<img src="/static/img/flags/${code}.svg"><span>${text}</span>` : text;
        },
        AppModal: { getTitle() { return ''; } },
    };
    vm.createContext(renderSandbox);
    vm.runInContext(commonSource, renderSandbox);

    renderSandbox.esc = value => String(value).replace(/&/g, '&amp;')
        .replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const exclusion = renderSandbox.renderPageExclusions([{
        record_id: 42, item: 'A-1', retailer: 'Lowes', source_column: 'sku',
        created_id: 'reviewer', memo: '<script>404 확인</script>',
        original_created_at: '2026-09-15 10:00',
    }]);
    assert(exclusion.includes('상품페이지 없음 · 검증 제외 1건'));
    assert(exclusion.includes('Lowes · A-1 · sku · reviewer · 2026-09-15 10:00'));
    assert(exclusion.includes('&lt;script&gt;404 확인&lt;/script&gt;'));
    assert(!exclusion.includes('<script>'));
    assert.strictEqual(renderSandbox.renderPageExclusions([]), '');
    renderSandbox.esc = value => String(value == null ? '' : value);

    const check = (name, detailCode, checked, failed, reviewNeeded = 0) => ({
        category: '크로스 필드 검증',
        name,
        detail_code: detailCode,
        description: `${detailCode} 설명`,
        checked,
        passed: checked - failed - reviewNeeded,
        failed,
        review_needed: reviewNeeded,
        status: failed ? 'WARNING' : (reviewNeeded ? 'REVIEW_NEEDED' : 'OK'),
    });
    renderSandbox.renderData({
        checks: [
            check('SEA Retail', 'tv', 10, 1),
            check('SEA REF 논리적 일관성', 'sea_ref', 20, 0, 4),
            check('SEA LDY 논리적 일관성', 'sea_ldy', 30, 2),
            check('SIEL TV 논리적 일관성', 'siel_tv', 35, 0),
            check('SIEL REF 논리적 일관성', 'siel_ref', 36, 1),
            check('SIEL LDY 논리적 일관성', 'siel_ldy', 37, 0),
            check('SEG TV 논리적 일관성', 'seg_tv', 31, 2),
            check('SEG REF 논리적 일관성', 'seg_ref', 32, 3),
            check('SEG LDY 논리적 일관성', 'seg_ldy', 33, 4),
            check('TSE TV 논리적 일관성', 'tse_tv', 40, 0),
            check('TSE REF 논리적 일관성', 'tse_ref', 50, 0),
            check('TSE LDY 논리적 일관성', 'tse_ldy', 60, 0),
            check('TV Sentiment↔리뷰 일관성', '', 0, 0),
        ],
        summary: {},
    });

    const html = container.innerHTML;
    assert(html.includes('crossfield-region-0-sea'));
    assert(html.includes('crossfield-region-0-siel'));
    assert(html.includes('crossfield-region-0-seg'));
    assert(html.includes('crossfield-region-0-tse'));
    assert(html.includes('SEA TV/REF/LDY 크로스필드 검증'));
    assert(html.includes('SIEL TV/REF/LDY 크로스필드 검증'));
    assert(html.includes('SEG TV/REF/LDY 크로스필드 검증'));
    assert(html.includes('TSE TV/REF/LDY 크로스필드 검증'));
    assert(html.includes('/static/img/flags/us.svg'));
    assert(html.includes('/static/img/flags/in.svg'));
    assert(html.includes('/static/img/flags/de.svg'));
    assert(html.includes('/static/img/flags/th.svg'));
    assert(html.includes('TV Sentiment↔리뷰 일관성'));
    assert(html.includes('확인 필요'));
    assert(html.includes('review-needed-value'));
    assert(html.indexOf('SEA Retail') < html.indexOf('TSE Retail'));
    assert(html.indexOf('SEA Retail') < html.indexOf('SIEL Retail'));
    assert(html.indexOf('SIEL Retail') < html.indexOf('SEG Retail'));
    assert(html.indexOf('SEG Retail') < html.indexOf('TSE Retail'));
    assert(html.indexOf('SIEL Retail') < html.indexOf('TSE Retail'));
    assert(html.indexOf('TSE Retail') < html.indexOf('TV Sentiment↔리뷰 일관성'));
    assert.strictEqual((html.match(/\bcrossfield-region-child\b/g) || []).length, 12);
}

testCrossfieldRetailChecksRenderAsRegionAccordions();

let inlineHtml = '';
const modal = { title: '', body: '', opened: false };
const sandbox = {
    console,
    document: {
        addEventListener() {},
        getElementById() { return null; },
        querySelector() { return null; },
    },
    window: { crossfieldRetailerData: null },
    esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    },
    renderProductUrl(value) { return value || ''; },
    FilterBar: function FilterBar() {
        this.render = function render() { return this; };
    },
    setTimeout() {},
    isCrossFieldInline: () => true,
    ViewStack: {
        push(html) { inlineHtml = html; },
    },
    AppModal: {
        setTitle(_name, title) { modal.title = title; },
        setBody(_name, body) { modal.body = body; },
        open() { modal.opened = true; },
        getTitle() { return ''; },
    },
};

vm.createContext(sandbox);
vm.runInContext(reviewColumnsSource, sandbox);
vm.runInContext(source, sandbox);

const decreaseKeys = sandbox._cfDetailKeys([
    { id: 1, review_body_count: 20 },
    { id: 2, review_body_count: 15, previous_review_body_count: 20,
      previous_source_date: '2026-09-08' },
], ['id']);
assert.deepStrictEqual(Array.from(decreaseKeys), [
    'review_body_count', 'previous_review_body_count', 'previous_source_date',
]);
assert.strictEqual(sandbox._cfColumnDefinition('previous_review_body_count').label, '비교일 리뷰본문 수');

sandbox.showRetailerDetail('Homepro');
assert(inlineHtml.includes('상세 데이터를 찾을 수 없습니다'));
assert(inlineHtml.includes('ViewStack.pop()'));

sandbox.isCrossFieldInline = () => false;
sandbox.window.crossfieldRetailerData = {};
sandbox.showRetailerDetail('Homepro');
assert.strictEqual(modal.title, 'Homepro - 상세 조회');
assert(modal.body.includes('다시 조회해 주세요'));
assert.strictEqual(modal.opened, true);

function testTseCorrectionQueryRendersInInlineAndModalDetail() {
    const displayQuery = "SELECT <unsafe> FROM source WHERE item = 'TV''1';";
    sandbox.window.crossfieldRetailerData = {
        Homepro: {
            rows: [{
                id: 7,
                item: "TV'1",
                retailer_sku_name: 'Example TV',
                account_name: 'Homepro',
                crawl_datetime: '2026-08-10T09:10:00+09:00',
            }],
        },
    };
    sandbox.window.crossfieldRetailerSummary = {
        Homepro: { count: 1, items: ["TV'1"] },
    };
    sandbox.window.crossfieldProductLine = 'TSE_TV';
    sandbox.window.crossfieldDate = '2026-08-10';
    sandbox.window.crossfieldDateCol = 'crawl_datetime';
    sandbox.window.crossfieldRuleName = '가격 검증';
    sandbox.window.crossfieldDisplayQueries = { Homepro: displayQuery };
    sandbox.window.crossfieldDays = 3;
    sandbox.window.crossfieldRetailerColumns = {};

    inlineHtml = '';
    sandbox.isCrossFieldInline = () => true;
    sandbox.showRetailerDetail('Homepro');
    assert(inlineHtml.includes('3일치 Item 조회 SQL'));
    assert(inlineHtml.includes('cf-display-query-Homepro'));
    assert(inlineHtml.includes('&lt;unsafe&gt;'));
    assert(!inlineHtml.includes('<unsafe>'));

    sandbox.isCrossFieldInline = () => false;
    sandbox.showRetailerDetail('Homepro');
    assert(modal.body.includes('3일치 Item 조회 SQL'));
    assert(modal.body.includes('&lt;unsafe&gt;'));
    assert(modal.body.includes('id="item-list-Homepro"'));

    sandbox.window.crossfieldRetailerData.Homepro.rows[0].item = null;
    sandbox.window.crossfieldRetailerSummary.Homepro.items = [];
    sandbox.showRetailerDetail('Homepro');
    assert(modal.body.includes('ID 목록 (1개)'));
    assert(modal.body.includes('id="item-list-Homepro"'));
}

testTseCorrectionQueryRendersInInlineAndModalDetail();

function testSeaCorrectionQueryUsesInspectionAndSourceDates() {
    sandbox.window.crossfieldProductLine = 'SEA_REF';
    sandbox.window.crossfieldDate = '2026-08-31';
    sandbox.window.crossfieldSourceDate = '2026-08-30';
    sandbox.window.crossfieldDateCol = 'crawl_strdatetime';
    sandbox.window.crossfieldDisplayQueries = {
        Homepro: 'SELECT product_url FROM public.ref_retail_com;'
    };

    inlineHtml = '';
    sandbox.isCrossFieldInline = () => true;
    sandbox.showRetailerDetail('Homepro');

    assert(inlineHtml.includes('검수일 2026-08-31'));
    assert(inlineHtml.includes('데이터일 2026-08-30'));
    assert(inlineHtml.includes('SELECT product_url FROM public.ref_retail_com;'));
}

testSeaCorrectionQueryUsesInspectionAndSourceDates();

function testAmazonHistoryMetadataHiddenWithPreviouslyRegisteredRule() {
    for (const product of ['SEG_TV', 'SIEL_TV']) {
        const metadata = ['review_history_days', 'review_history_start', 'review_history_end'];
        sandbox.window.crossfieldProductLine = product;
        sandbox.window.crossfieldSelectFields = ['detailed_review_content', 'previous_source_date', ...metadata].join('|');
        sandbox.window.crossfieldRetailerData = { Amazon: { rows: [{
            id: 1, item: 'A-1', account_name: 'Amazon', detailed_review_content: null,
            previous_source_date: null, review_history_days: 0,
            review_history_start: '2026-09-20', review_history_end: '2026-09-29',
        }] } };
        sandbox.window.crossfieldRetailerSummary = { Amazon: {count: 1, items: ['A-1']} };
        sandbox.window.crossfieldEditableCols = new Set(['detailed_review_content']);
        sandbox.isCrossFieldInline = () => true;
        sandbox.showRetailerDetail('Amazon');
        const state = sandbox.window._cfDetailState;
        for (const key of metadata) {
            assert(!state.visibleKeys.includes(key));
            assert(!state.allColumns.some(column => column.key === key));
        }
        assert(state.visibleKeys.includes('detailed_review_content'));
        assert(state.editableCols.has('detailed_review_content'));
        assert(state.visibleKeys.includes('previous_source_date'));
    }
}
testAmazonHistoryMetadataHiddenWithPreviouslyRegisteredRule();

function testAmazonBodyFields() {
    const fields = ['star_rating', 'count_of_star_ratings', 'detailed_review_content'];
    for (const type of ['amazon_review_body_missing', 'amazon_review_body_unexpected', 'amazon_review_body_history']) {
        for (const product of ['TV', 'SEG_TV', 'SEG_REF', 'SIEL_TV', 'SIEL_REF', 'SIEL_LDY']) {
            const w = sandbox.window;
            w.crossfieldProductLine = product;
            w.crossfieldValidationType = type;
            w.crossfieldSelectFields = ['count_of_reviews', ...fields, 'previous_source_date'].join('|');
            w.crossfieldRetailerColumns = {Amazon: ['count_of_reviews', ...fields]};
            w.crossfieldRetailerData = {Amazon: {rows: [{
                id: 1, item: 'A-1', account_name: 'Amazon', star_rating: '4.5',
                count_of_star_ratings: '5', detailed_review_content: null,
                count_of_reviews: '123', previous_source_date: null, review_body_count: 0,
            }]}};
            sandbox.showRetailerDetail('Amazon');
            const state = w._cfDetailState;
            const start = state.visibleKeys.indexOf('star_rating');
            assert.deepStrictEqual(Array.from(state.visibleKeys.slice(start, start + 3)), fields);
            assert(!state.allColumns.some(c => ['count_of_reviews', 'review_body_count'].includes(c.key)));
            const sql = sandbox._cfBuildSeaTvItemQuery('tv_retail_com', 'crawl_datetime', 'Amazon',
                ['A-1'], w.crossfieldSelectFields, 3, '2026-12-17');
            assert(sql.includes(fields.join(',\n    ')));
            assert(!sql.includes('count_of_reviews'));
        }
    }
    delete sandbox.window.crossfieldValidationType;
    delete sandbox.window.crossfieldRetailerColumns;
}
testAmazonBodyFields();

function testEqualReviewCountsAreVisibleTogetherInOtherRuleDetails() {
    for (const [product, retailer, expected] of [
        ['TV', 'Bestbuy', true], ['SEA_REF', 'Bestbuy', true],
        ['SEA_LDY', 'Lowes', true], ['SEG_TV', 'Mediamarkt', true],
        ['SEG_REF', 'OTTO', true], ['TSE_TV', 'Homepro', true],
        ['SEM_LDY', 'Liverpool', true], ['TV', 'Walmart', false],
        ['SEG_TV', 'Amazon', false], ['SIEL_TV', 'Flipkart', false],
    ]) {
        sandbox.window.crossfieldProductLine = product;
        sandbox.window.crossfieldSelectFields = 'final_sku_price';
        sandbox.window.crossfieldRetailerData = { [retailer]: { rows: [{
            id: 1, item: 'test', account_name: retailer, final_sku_price: '100',
            count_of_reviews: '0', count_of_star_ratings: '50',
            crawl_datetime: '2026-09-09',
        }] } };
        sandbox.window.crossfieldRetailerSummary = { [retailer]: { count: 1, items: ['test'] } };
        sandbox.isCrossFieldInline = () => true;
        sandbox.showRetailerDetail(retailer);
        const state = sandbox.window._cfDetailState;
        assert(state.visibleKeys.includes('count_of_reviews'));
        assert.strictEqual(state.visibleKeys.includes('count_of_star_ratings'), expected);
        assert.strictEqual(state.allData[0].count_of_star_ratings, '50');
        if (expected) {
            assert.strictEqual(state.visibleKeys.indexOf('count_of_star_ratings'),
                state.visibleKeys.indexOf('count_of_reviews') - 1);
        }
    }
}

testEqualReviewCountsAreVisibleTogetherInOtherRuleDetails();

function testReviewMetricsVisibleForEveryReviewRuleInInlineAndModal() {
    const metrics = ['star_rating', 'count_of_star_ratings', 'count_of_reviews', 'review_body_count'];
    for (const product of ['TV', 'SEA_REF', 'SIEL_TV', 'SEG_REF', 'SEM_LDY', 'TSE_TV']) {
        for (const field of metrics.concat(['detailed_review_content', 'previous_review_body_count'])) {
            for (const inline of [true, false]) {
                sandbox.window.crossfieldProductLine = product;
                sandbox.window.crossfieldSelectFields = field;
                sandbox.window.crossfieldRuleFields = [field];
                sandbox.window.crossfieldRetailerData = { Amazon: { rows: [{
                    id: 1, item: 'A', account_name: 'Amazon', star_rating: null,
                    count_of_star_ratings: '20', count_of_reviews: '10', review_body_count: 5,
                    previous_review_body_count: 10, detailed_review_content: 'review1 - text',
                    crawl_datetime: '2026-09-14',
                }] } };
                sandbox.window.crossfieldRetailerSummary = { Amazon: { count: 1, items: ['A'] } };
                sandbox.isCrossFieldInline = () => inline;
                sandbox.showRetailerDetail('Amazon');
                const state = sandbox.window._cfDetailState;
                assert.deepStrictEqual(Array.from(state.visibleKeys).filter(key => metrics.includes(key)),
                    metrics, product + ':' + field + ':' + inline);
                assert.strictEqual(new Set(state.visibleKeys).size, state.visibleKeys.length);
                assert.strictEqual(state.allData[0].star_rating, '-');
                assert.strictEqual(state.allData[0].count_of_star_ratings, '20');
            }
        }
    }
    // A sparse display configuration must still honor the rule's fields.
    sandbox.window.crossfieldSelectFields = 'item';
    sandbox.window.crossfieldRuleFields = ['star_rating', 'count_of_star_ratings'];
    sandbox.showRetailerDetail('Amazon');
    assert(sandbox.window._cfDetailState.visibleKeys.includes('count_of_reviews'));
    assert(sandbox.window._cfDetailState.visibleKeys.includes('star_rating'));
    sandbox.window.crossfieldSelectFields = 'final_sku_price';
    sandbox.window.crossfieldRuleFields = ['final_sku_price', 'original_sku_price'];
    sandbox.showRetailerDetail('Amazon');
    assert(!sandbox.window._cfDetailState.visibleKeys.includes('star_rating'));
    assert(!sandbox.window._cfDetailState.visibleKeys.includes('count_of_star_ratings'));
    sandbox.window.crossfieldRuleFields = [];
}

testReviewMetricsVisibleForEveryReviewRuleInInlineAndModal();

function testPriceFieldsAreAlwaysVisibleTogetherInCrossfieldDetails() {
    const priceFields = ['original_sku_price', 'final_sku_price', 'savings'];
    for (const product of ['TV', 'SEA_REF', 'SEDA_TV', 'SIEL_TV', 'SEG_REF', 'SEM_LDY', 'TSE_TV']) {
        for (const field of priceFields) {
            sandbox.window.crossfieldProductLine = product;
            sandbox.window.crossfieldSelectFields = field;
            sandbox.window.crossfieldRuleFields = [field];
            sandbox.window.crossfieldRetailerColumns = {};
            sandbox.window.crossfieldRetailerData = { Amazon: { rows: [{
                id: 1, item: 'A', account_name: 'Amazon', [field]: '100',
                crawl_datetime: '2026-09-14',
            }] } };
            sandbox.window.crossfieldRetailerSummary = {
                Amazon: { count: 1, items: ['A'] }
            };
            sandbox.isCrossFieldInline = () => true;
            sandbox.showRetailerDetail('Amazon');
            const state = sandbox.window._cfDetailState;
            assert.deepStrictEqual(
                Array.from(state.visibleKeys).filter(key => priceFields.includes(key)),
                priceFields,
                product + ':' + field
            );
            for (const priceField of priceFields) {
                assert(state.allColumns.some(column => column.key === priceField));
                assert(state.editableCols.has(priceField));
                assert.strictEqual(
                    state.allData[0][priceField],
                    priceField === field ? '100' : '-'
                );
            }
        }
    }

    const query = sandbox._cfBuildSeaTvItemQuery(
        'tv_retail_com', 'crawl_datetime', 'Amazon', ['A'],
        'final_sku_price', 3, '2026-09-14'
    );
    for (const field of priceFields) assert(query.includes(field));
}

testPriceFieldsAreAlwaysVisibleTogetherInCrossfieldDetails();

function testSeaTvUsesSourceDateWithoutMasterSku() {
    sandbox.window.crossfieldRetailerData = {
        Amazon: {
            rows: [{
                id: 9,
                item: "TV'ITEM",
                retailer_sku_name: 'Example TV',
                account_name: 'Amazon',
                final_sku_price: '$900',
                original_sku_price: '$1,000',
                savings: '$100',
                crawl_datetime: '2026-09-02T08:00:00+09:00',
                product_url: 'https://example.com/tv',
            }],
        },
    };
    sandbox.window.crossfieldRetailerSummary = {
        Amazon: { count: 1, items: ["TV'ITEM"] },
    };
    sandbox.window.crossfieldProductLine = 'TV';
    sandbox.window.crossfieldTableName = 'public.tv_retail_com';
    sandbox.window.crossfieldDateCol = 'crawl_datetime';
    sandbox.window.crossfieldDate = '2026-09-03';
    sandbox.window.crossfieldSourceDate = '2026-09-02';
    sandbox.window.crossfieldRuleName = '가격 검증';
    sandbox.window.crossfieldSelectFields =
        'sku|final_sku_price|original_sku_price|savings';
    sandbox.window.crossfieldDisplayQuery = '';
    sandbox.window.crossfieldDisplayQueries = {};
    sandbox.window.crossfieldDays = 3;
    sandbox.window.crossfieldEditableCols = new Set();
    sandbox.window.crossfieldNormalReviews = {};
    sandbox.window.crossfieldRetailerColumns = {};

    inlineHtml = '';
    sandbox.isCrossFieldInline = () => true;
    sandbox.showRetailerDetail('Amazon');

    assert(inlineHtml.includes('3일치 Item 조회 SQL'));
    assert(inlineHtml.includes('FROM public.tv_retail_com'));
    assert(inlineHtml.includes('final_sku_price'));
    assert(inlineHtml.includes('original_sku_price'));
    assert(inlineHtml.includes('savings'));
    assert(inlineHtml.includes("item IN (&#039;TV&#039;&#039;ITEM&#039;)"));
    assert(inlineHtml.includes(
        "crawl_datetime &gt;= &#039;2026-08-31&#039;"
    ));
    assert(inlineHtml.includes("crawl_datetime &lt; &#039;2026-09-03&#039;"));
    const query = sandbox._cfBuildSeaTvItemQuery('tv_retail_com', 'crawl_datetime',
        'Walmart', ['WALMART-ITEM'], 'sku|final_sku_price', 3, '2026-09-09');
    assert(!/\bsku\b/i.test(query));
    assert(!query.includes('CURRENT_DATE'));
    assert(query.includes(">= '2026-09-07'"));
    assert(query.includes("< '2026-09-10'"));
    const oneDay = sandbox._cfBuildSeaTvItemQuery('tv_retail_com', 'crawl_datetime',
        'Walmart', ['1'], 'SKU|savings', 1, '2026-09-09');
    assert(oneDay.includes(">= '2026-09-09'"));
    assert(oneDay.includes("< '2026-09-10'"));
    assert(!/\bsku\b/i.test(oneDay));
    assert(!inlineHtml.includes('WITH main_batches'));
}

testSeaTvUsesSourceDateWithoutMasterSku();
assert(commonSource.includes('window.crossfieldDisplayQuery = data.query ||'));
assert(commonSource.includes('window.crossfieldDisplayQueries = data.queries ||'));
assert(commonSource.includes('placeholder="메모 입력 (선택사항)"'));
assert(!commonSource.includes("memoRequired = checkType === 'cross_field'"));
assert(commonSource.includes("? (rule.query || '쿼리 없음')"));
assert(commonSource.includes('preserveRaw === true ? text : formatSQL(text)'));
assert(source.includes("itemTitle.textContent = listLabel + ' 목록 ('"));
assert(source.includes("document.getElementById('${queryId}'), true"));
assert(source.includes("if (!isCrossFieldInline())"));
assert(source.includes("review_body_count: { label: '리뷰본문 수'"));
assert(source.includes("count_of_reviews: { label: 'count_of_reviews'"));
assert(source.includes("detailed_review_content: { label: 'detailed_review_content'"));
assert(source.includes("crawl_datetime: { label: 'crawl_datetime', width: 190"));
assert(source.includes("crawl_strdatetime: { label: 'crawl_strdatetime', width: 190"));
assert(!source.includes("max_review_number: { label:"));
assert(!source.includes("review_body_criterion: { label:"));
assert(source.includes("'cf-target-date-row' : 'cf-history-date-row'"));
assert(source.includes('수정 대상'));
assert(source.includes('비교 이력'));
assert(source.includes('더블클릭해 수정'));
assert(source.includes("td.dataset.col === 'detailed_review_content'"));
assert(source.includes("r._findingLevel = row.finding_level || 'anomaly'"));
assert(source.includes("r._rowRole = row.row_role || ''"));
assert(source.includes('r._rowDate = row.row_source_date'));
assert(source.includes("'row_role', 'row_source_date'"));
assert(source.includes("&& nextRole === itemRole"));
assert(source.includes("var isTargetDate = rowRole === 'target'"));
assert(source.includes("else if (rowRole === 'comparison_history')"));
assert(!source.includes('과거 확인 항목'));
assert(layer3Css.includes('.cf-target-date-row > td'));
assert(layer3Css.includes('background: #ecfdf5'));
assert(source.includes("if (urlKey) defaultVisibleSet.add('product_url')"));
assert(source.includes("r['product_url'] = renderProductUrl(row[urlKey])"));
assert(source.includes('window.crossfieldSourceDate'));
assert(source.includes("/^(SEA_|SEDA_|SEIB_|SEUK_|SIEL_|SEG_|SEM_|TSE_)/.test(productLineDisplay)"));
assert(source.includes('Shift+클릭으로 범위 선택'));
assert(source.includes("showToast(successCount + '건 확인 처리 완료'"));
assert(sandbox._cfBuildDisplayQueryBox('SELECT 1', 'fixture', 3).includes('3일치 Item 조회 SQL'));
assert(sandbox._cfBuildDisplayQueryBox('SELECT 1', 'fixture', 5, true).includes('5일치 ID 조회 SQL'));

function makeReviewCell(rowId, col) {
    const classes = new Set();
    return {
        dataset: { rowId: String(rowId), col },
        isConnected: true,
        classList: {
            add(value) { classes.add(value); },
            remove(value) { classes.delete(value); },
            contains(value) { return classes.has(value); },
        },
        classes,
    };
}

function testCrossfieldShiftRangeUsesOneColumnAndSkipsCompletedCells() {
    const first = makeReviewCell(1, 'star_rating');
    const second = makeReviewCell(2, 'star_rating');
    const completed = makeReviewCell(3, 'star_rating');
    completed.classList.add('cell-normal');
    const fourth = makeReviewCell(4, 'star_rating');
    const otherColumn = makeReviewCell(5, 'count_of_reviews');
    const cells = [first, second, completed, fourth, otherColumn];
    const table = { querySelectorAll() { return cells; } };

    assert.deepStrictEqual(
        Array.from(sandbox._cfGetReviewRangeCells(table, first, fourth)),
        [first, second, fourth]
    );
    assert.deepStrictEqual(
        Array.from(sandbox._cfGetReviewRangeCells(
            table, first, otherColumn
        )),
        []
    );

    sandbox._cfSetReviewSelection([first, second], true);
    assert.strictEqual(sandbox.window._cfReviewAnchorCell, first);
    assert.strictEqual(sandbox.window._cfReviewSelectedCells.length, 2);
    assert(first.classList.contains('cell-review-selected'));
    assert(second.classList.contains('cell-review-selected'));
}

testCrossfieldShiftRangeUsesOneColumnAndSkipsCompletedCells();

async function testSeaRetailDisplayKeepsCanonicalTvRoute() {
    let requestedUrl = '';
    const detailModal = { title: '', body: '', opened: false };
    const commonSandbox = {
        console,
        window: { LAYER3: { section: 'dashboard' } },
        document: {
            addEventListener() {},
            querySelector() { return null; },
            getElementById() { return null; },
        },
        getSelectedDate: () => '2026-08-11',
        escJs: value => String(value || ''),
        esc: value => String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;'),
        fetchAPI: async url => {
            requestedUrl = url;
            return {
                date: '2026-08-11',
                product_line: 'tv',
                total_anomalies: 0,
                anomalies: [],
                rule_summary: [],
            };
        },
        AppModal: {
            setTitle(_name, title) { detailModal.title = title; },
            setBody(_name, body) { detailModal.body = body; },
            open() { detailModal.opened = true; },
            getTitle() { return ''; },
        },
    };

    vm.createContext(commonSandbox);
    vm.runInContext(commonSource, commonSandbox);
    vm.runInContext(source, commonSandbox);

    assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('tv'), 3);
    assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('sea_ref'), 3);
    assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('siel_tv'), 3);
    for (const product of ['tv', 'ref', 'ldy']) {
        assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('sem_' + product), 3);
    }
    assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('tse_ldy'), 3);
    assert.strictEqual(commonSandbox.getDefaultCrossfieldHistoryDays('hhp'), 3);
    assert.ok(source.includes('pageSize: 100'));
    assert.ok(source.includes('getPageSize() : 100'));

    let copiedSql = '';
    commonSandbox.navigator = {
        clipboard: {
            writeText(value) {
                copiedSql = value;
                return Promise.resolve();
            },
        },
    };
    commonSandbox.window.isSecureContext = true;
    commonSandbox.copyQueryToClipboard({
        textContent: "SELECT * FROM x WHERE item = 'A AND B';",
        previousElementSibling: null,
        nextElementSibling: null,
    }, true);
    assert.strictEqual(copiedSql, "SELECT * FROM x WHERE item = 'A AND B';");

    assert.strictEqual(
        commonSandbox.getLayer3DisplayName('TV 논리적 일관성', ''),
        'SEA Retail'
    );
    await commonSandbox.showDetail('크로스 필드 검증', 'SEA Retail', 'tv');

    assert.strictEqual(
        requestedUrl,
        '/layer3/api/cross-field-detail/?date=2026-08-11&type=tv'
    );
    assert.strictEqual(detailModal.title, 'SEA Retail (0건)');
    assert(detailModal.body.includes('논리 오류 데이터가 없습니다'));
    assert(detailModal.body.includes('onclick="showCrossfieldGuide()"'));
    assert.strictEqual(detailModal.opened, true);

    commonSandbox.renderCrossfieldSummaryContent(
        'SEA LDY 논리적 일관성', '크로스 필드 검증', {
            date: '2026-08-11',
            source_date: '2026-08-10',
            product_line: 'SEA_LDY',
            total_anomalies: 0,
            total_review_needed: 4,
            rule_summary: [{
                rule_id: 7,
                field1: 'count_of_reviews',
                field2: 'detailed_review_content',
                error_message: 'Lowes 확인 필요 항목',
                error_count: 0,
                review_count: 4,
                review_type_summary: {
                    '리뷰 수 있음 · 리뷰본문 없음': 2,
                    '리뷰 수 0 · 리뷰본문 있음': 2,
                },
                query: 'SELECT 1',
            }],
        }
    );
    assert.strictEqual(
        detailModal.title,
        'SEA LDY 논리적 일관성 (이상 0건 · 확인 필요 4건)'
    );
    assert(detailModal.body.includes('rule-count review-needed'));
    assert(detailModal.body.includes('리뷰 수 있음 · 리뷰본문 없음'));

    commonSandbox.renderCrossfieldSummaryContent('SEG TV', '크로스 필드 검증', {
        date: '2026-09-10', source_date: '2026-09-10', product_line: 'SEG_TV',
        total_anomalies: 0, total_review_needed: 0,
        rule_summary: [{rule_id: 130, field1: 'detailed_review_content',
            error_message: '최근 5일 내 직전 수집 대비 리뷰본문 감소',
            error_count: 0, review_count: 0, missing_comparison_count: 2, query: 'SELECT 1'}],
    });
    assert(detailModal.body.includes('이전 5일 내 비교 기록 없음 2건'));

    await commonSandbox.loadCrossfieldRuleDetail(
        'tse_tv', 'rule-1', '2026-08-11', 'TSE 규칙'
    );
    assert.strictEqual(
        requestedUrl,
        '/layer3/api/cross-field-detail/?date=2026-08-11&type=tse_tv&rule_id=rule-1&days=3'
    );

    commonSandbox.window.crossfieldSummaryData = {
        product_line: 'TSE_TV',
        date: '2026-08-11',
        source_date: '2026-08-11',
        rule_summary: [{
            detail_name: '리뷰 수 일치',
            detail_code: 'review_count_match',
            field1: 'count_of_reviews',
            field2: 'count_of_star_ratings',
            error_message: '두 값이 다르면 이상입니다.',
            guide_description: '숫자 두 값이 다르면 이상입니다.',
            retailers: ['Homepro'],
        }],
    };
    commonSandbox.window.crossfieldTitle = 'TSE TV 논리적 일관성';
    commonSandbox.showCrossfieldGuide();

    assert.strictEqual(detailModal.title, 'TSE TV 논리적 일관성 검수 기준 안내');
    assert(detailModal.body.includes('리뷰 수 일치'));
    assert(detailModal.body.includes('count_of_reviews ↔ count_of_star_ratings'));
    assert(detailModal.body.includes('현재 등록된 규칙 1개'));
    assert(detailModal.body.includes('새 대상도 등록 규칙을 자동 표시'));
    assert(detailModal.body.includes('적용 대상: Homepro'));
    assert(detailModal.body.includes('숫자 두 값이 다르면 이상입니다.'));

    const priceRules = ['savings_missing', 'original_missing', 'savings_amount_match', 'final_missing'];
    commonSandbox.window.crossfieldSummaryData = {
        product_line: 'SEA_REF',
        rule_summary: [
            ...priceRules.map(key => ({detail_name: key, guide_description: `condition ${key}`,
                retailers: ['Bestbuy', 'Lowes']})),
            {detail_name: '페이지 유형과 순위 일치', retailers: ['Lowes'],
                guide_description: 'MAIN → main_rank / BSR → bsr_rank'},
        ],
    };
    commonSandbox.showCrossfieldGuide();
    assert(detailModal.body.includes('<h3>Bestbuy</h3><span>4개</span>'));
    assert(detailModal.body.includes('<h3>Lowes</h3><span>5개</span>'));
    for (const key of priceRules) {
        assert.strictEqual(detailModal.body.split(`condition ${key}`).length - 1, 2);
    }
    assert.strictEqual(detailModal.body.split('MAIN → main_rank').length - 1, 1);
    commonSandbox.window.crossfieldSummaryData.rule_summary = [];
    commonSandbox.showCrossfieldGuide();
    assert(detailModal.body.includes('등록된 검수 규칙 설명이 없습니다.'));
    assert(!detailModal.body.includes('<h3>Lowes</h3>'));
    assert(commonSandbox.renderCrossfieldGuideRule({guide_description: '<script>alert(1)</script>'})
        .includes('&lt;script&gt;'));
    assert(commonSandbox.renderCrossfieldGuideRule({guide_description: 'both',
        guide_descriptions: {Lowes: '확인 필요', Bestbuy: '이상'}}, false, 'Lowes').includes('확인 필요'));

    for (const [name, product] of [
        ['TV 논리적 일관성', 'tv'], ['SEA REF 논리적 일관성', 'sea_ref'],
        ['SIEL LDY 논리적 일관성', 'siel_ldy'], ['SEG TV 논리적 일관성', 'seg_tv'],
        ['TSE REF 논리적 일관성', 'tse_ref'], ['SEM REF 논리적 일관성', 'sem_ref'],
    ]) {
        await commonSandbox.showRulesModal(name);
        assert.strictEqual(requestedUrl, `/layer3/api/cross-field-detail/?date=2026-08-11&type=${product}`);
        assert(detailModal.body.includes('등록된 검수 규칙 설명이 없습니다.'));
    }
    commonSandbox.fetchAPI = async () => ({rule_summary: [{detail_name: 'rule',
        guide_description: 'actual condition', error_message: 'stale message', retailers: ['Homepro']}],
        guide_notes: ['retailer exception']});
    await commonSandbox.showRulesModal('TSE TV 논리적 일관성');
    assert(detailModal.body.includes('actual condition'));
    assert(detailModal.body.includes('retailer exception'));
    assert(detailModal.body.includes('적용 대상: Homepro'));
    assert(!detailModal.body.includes('stale message'));
}

testSeaRetailDisplayKeepsCanonicalTvRoute().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
