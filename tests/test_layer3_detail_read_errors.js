const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadScript(name, globals) {
    const context = vm.createContext({console: {error() {}}, esc: String, ...globals});
    const file = path.join(__dirname, '../apps/dx/dx_layer3/static/dx_layer3/js', name);
    vm.runInContext(fs.readFileSync(file, 'utf8'), context);
    return context;
}

function response(data, ok = true) {
    return {ok, json: async () => data};
}

test('time-series detail preserves a newer empty result and distinguishes read failure', async () => {
    const body = {innerHTML: ''};
    let finishPrevious;
    const earlier = new Promise(resolve => { finishPrevious = resolve; });
    const context = loadScript('time-series.js', {
        document: {getElementById: () => body},
        fetch: url => url.includes('2026-12-15') ? earlier
            : response({anomaly_count: 0, items: []})
    });
    const previous = context.loadTimeSeriesPage('2026-12-15', 'TV', 'tv_price_median');
    await context.loadTimeSeriesPage('2026-12-16', 'TV', 'tv_price_median');
    finishPrevious(response({error: '조회 실패'}, false));
    await previous;
    assert.match(body.innerHTML, /2026-12-16/);
    assert.match(body.innerHTML, /이상치 데이터가 없습니다/);
    context.fetch = () => response({error: '조회 실패'}, false);
    await context.loadTimeSeriesPage('2026-12-16', 'TV', 'tv_price_median');
    assert.doesNotMatch(body.innerHTML, /이상치 데이터가 없습니다|0건/);
});

test('category detail preserves latest date and displays invalid-query errors', async () => {
    const body = {innerHTML: ''};
    let finishPrevious;
    const earlier = new Promise(resolve => { finishPrevious = resolve; });
    const context = loadScript('category-spec.js', {
        isCatSpecInline: () => true,
        document: {querySelector: () => body},
        ViewStack: {push() {}},
        renderCatSpecSummaryContent: (_, data) => { body.innerHTML = data.date; },
        layer3FetchAPI: url => url.includes('2026-12-15') ? earlier
            : Promise.resolve({date: '2026-12-16', rule_summary: []})
    });
    const previous = context.reloadCategorySpecData('2026-12-15', 'TV', 'TV');
    await context.reloadCategorySpecData('2026-12-16', 'TV', 'TV');
    finishPrevious({date: '2026-12-15', rule_summary: []});
    await previous;
    assert.equal(body.innerHTML, '2026-12-16');
    context.layer3FetchAPI = async () => ({status: 'error', message: '허용되지 않은 쿼리 유형'});
    context.renderCategorySpecDetail = () => assert.fail('invalid query was rendered as a result');
    await context.loadCategorySpecRuleDetail('TV', 'rule', '2026-12-16', 'rule');
    assert.match(body.innerHTML, /허용되지 않은 쿼리 유형/);
});

test('cross-field detail retains the latest selection and shows standalone sentiment rows', async () => {
    const body = {innerHTML: ''};
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const context = loadScript('common.js', {
        window: {LAYER3: {section: 'cross_field'}},
        getSelectedDate: () => '2026-12-17',
        document: {querySelector: sel => sel === '.inline-detail-body' ? body : null,
            getElementById: () => null, addEventListener() {}},
        fetchAPI: url => url.includes('sentiment-cross-detail')
            ? Promise.resolve({total_anomalies: 1, anomalies: [{item: 'sample', errors: [{error: 'rating'}]}]})
            : pending,
    });
    const old = context.showDetail('크로스 필드 검증', 'SEA Retail', 'tv');
    await context.showDetail('크로스 필드 검증', 'TV Sentiment 논리적 일관성', '');
    assert.match(body.innerHTML, /sample/);
    assert.match(body.innerHTML, /rating/);
    finish({error: 'old error'});
    await old;
    assert.match(body.innerHTML, /sample/);
    context.fetchAPI = async () => ({error: 'query failed'});
    await context.showDetail('크로스 필드 검증', 'SEA Retail', 'tv');
    assert.match(body.innerHTML, /로드 실패/);
});

test('category summary marks a partial total and identifies the failed rule', () => {
    const modal = {};
    const context = loadScript('common.js', {
        window: {LAYER3: {section: 'dashboard'}}, document: {addEventListener() {}},
        AppModal: {setTitle: (_, title) => modal.title = title, setBody: (_, html) => modal.html = html, open() {}},
        escJs: String
    });
    context.renderCatSpecSummaryContent('TV', {
        date: '2026-12-17', partial: true, total_anomalies: 0,
        rule_summary: [{detail_name: 'completed rule', rule_id: 3, error_count: 0}],
        failed_rules: [{detail_name: 'failed rule'}]
    });
    assert.match(modal.title, /부분 0건/);
    assert.match(modal.html, /조회 실패 규칙 failed rule/);
    assert.match(modal.html, /completed rule/);
});
