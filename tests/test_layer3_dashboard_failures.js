const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const nodes = new Map();
const get = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', innerHTML: '', querySelectorAll: () => []});
    return nodes.get(id);
};
const sandbox = {
    console, URLSearchParams,
    window: {LAYER3: {section: 'dashboard', phase2: true}, location: {search: ''}},
    document: {addEventListener() {}, getElementById: get},
    esc: value => String(value), escJs: value => String(value),
    renderCountryFlagLabel: value => String(value)
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8'), sandbox);

const products = Array.from(vm.runInContext('LAYER3_CROSSFIELD_SIDEBAR_REGIONS.flatMap(region => region.detailCodes)', sandbox));
sandbox.window.LAYER3.crossFieldProducts = products;
const sentiment = {name: 'TV Sentiment↔리뷰 일관성', category: '크로스 필드 검증', checked: 0, failed: 0, status: 'OK'};
const category = '카테고리별 특성';
const healthy = {category, name: '정상', checked: 0, failed: 0, status: 'OK'};
const failure = {category, name: '실패', checked: 0, failed: 0, status: 'ERROR', load_error: true};
function render(checks, pending = 0) {
    const data = {checks, pending_sections: pending};
    sandbox.refreshLayer3Summary(data);
    sandbox.renderData(data);
    const html = get('categories-container').innerHTML;
    const start = html.indexOf('<span>' + category + '</span>');
    const end = html.indexOf('<div class="category-content"', start);
    assert(start >= 0 && end > start, 'category and collapsed header exist');
    return {header: html.slice(start, end), summary: data.summary};
}

let result = render([healthy]);
assert.match(result.header, />OK</);
assert.doesNotMatch(result.header, /조회 실패|부분/);
assert.equal(get('total-checked').textContent, '0');
assert.equal(get('total-failed').textContent, '0');

result = render([failure]);
assert.match(result.header, /조회 실패/);
assert.doesNotMatch(result.header, />OK</);
assert.equal(get('total-checked').textContent, '-');
assert.equal(get('total-failed').textContent, '-');

result = render([{...healthy, checked: 10, failed: 2}, failure]);
assert.match(result.header, /조회 실패/);
assert.match(result.header, /부분/);
assert.match(result.header, />부분 10</);
assert.match(result.header, />부분 2</);
assert.equal(get('total-checked').textContent, '부분 10');
assert.equal(get('total-failed').textContent, '부분 2');

result = render([{...healthy, checked: 10, failed: 2}, {...failure, load_error: false, checked: 999, failed: 999}]);
assert.match(result.header, /조회 실패/);
assert.match(result.header, /부분/);
assert.equal(get('total-checked').textContent, '부분 10');
assert.equal(get('total-failed').textContent, '부분 2');
render([{...healthy, checked: 10, failed: 2}], 1);
assert.equal(get('total-checked').textContent, '부분 10');
const empty = {checks: [], pending_sections: 1};
sandbox.refreshLayer3Summary(empty);
sandbox.renderData(empty);
assert.equal(get('total-checked').textContent, '-');

const cross = '크로스 필드 검증';
const group = [{...healthy, category: cross, detail_code: 'sea_ldy', checked: 10, failed: 2},
    {...failure, category: cross, detail_code: 'sea_ref'}];
const data = {checks: group};
sandbox.refreshLayer3Summary(data);
sandbox.renderData(data);
const html = get('categories-container').innerHTML;
const start = html.indexOf('class="crossfield-region-header"');
const end = html.indexOf('</button>', start);
const groupHeader = html.slice(start, end);
assert.match(groupHeader, /aria-expanded="false"/);
assert.match(groupHeader, /조회 실패/);
assert.match(groupHeader, /부분 10/);
assert.match(groupHeader, /부분 2/);

(async () => {
    const requests = [];
    const date = '2026-12-04';
    const timers = [];
    sandbox.getSelectedDate = () => date;
    sandbox.checkBackupStatus = () => {};
    sandbox.loadAllRetailersMissing = () => {};
    sandbox.AbortSignal = {timeout(ms) {
        const controller = new AbortController();
        timers.push({ms, controller});
        return controller.signal;
    }};
    sandbox.fetchAPI = (url, options) => new Promise((resolve, reject) => {
        requests.push({url, resolve, reject});
        options?.signal?.addEventListener('abort', () => reject(options.signal.reason));
    });

    const crossOK = (product, checked) => ({...healthy, category: cross, detail_code: product, checked});
    const crossError = (product, error) => ({...failure, category: cross, detail_code: product, error});
    const load = sandbox.loadData();
    const tick = () => new Promise(resolve => setImmediate(resolve));
    assert.equal(requests.length, 3, 'two product reads and one category read');
    requests.find(request => request.url.includes('section=category_spec')).resolve({
        checks: [{...healthy, checked: 12}],
    });
    for (const product of products) {
        const request = requests.find(r => r.url.includes('type=' + product + '&'));
        const check = ['seib_tv', 'seuk_tv', 'sem_tv'].includes(product) ? crossError(product, 'timeout')
            : product === 'siel_tv' ? crossError(product, 'query_failed') : crossOK(product, product === 'tv' ? 10 : 0);
        request.resolve({checks: product === 'tv' ? [check, sentiment] : [check]});
        await tick();
    }
    const initial = products.length + 1;
    const recovery = requests.slice(initial);
    assert.equal(recovery.length, 2, 'only two product queries run at a time');
    assert.match(recovery[0].url, /type=seib_tv&section=cross_field&refresh=1/);
    assert.match(recovery[1].url, /type=seuk_tv&section=cross_field&refresh=1/);
    assert.equal(get('total-checked').textContent, '부분 22');
    assert.match(get('categories-container').innerHTML, /항목을 다시 조회하고 있습니다/);
    assert.deepEqual(timers.map(timer => timer.ms), [45000, 30000]);

    recovery[0].resolve({checks: [crossOK('seib_tv', 7)]});
    await tick();
    assert.equal(get('total-checked').textContent, '부분 29');
    assert.equal(requests.length, initial + 3);
    assert.match(requests.at(-1).url, /type=sem_tv&section=cross_field&refresh=1/);

    timers[1].controller.abort(Object.assign(new Error('deadline'), {name: 'TimeoutError'}));
    await load;
    assert.equal(get('total-checked').textContent, '부분 29', 'recovered and original results survive a later timeout');
    assert.equal(requests.length, initial + 3, 'no repeat of completed, timed-out, or genuine-error requests');
    assert.doesNotMatch(get('categories-container').innerHTML, /항목을 다시 조회하고 있습니다/);
    assert.match(get('categories-container').innerHTML, /크로스필드 다시 조회/);
    await testGatewayRecovery();
    await testIncompleteProducts();
    console.log('Cross-field isolation: targeted retries recover values, preserve other results and end at the shared deadline.');
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

async function testGatewayRecovery() {
    const calls = [];
    let active = 0;
    let peak = 0;
    sandbox.AbortSignal = AbortSignal;
    sandbox.fetchAPI = async url => {
        const type = new URL(url, 'http://localhost').searchParams.get('type');
        calls.push(type);
        if (type === 'all' || type === 'seg_tv') {
            throw Object.assign(new Error('gateway unavailable'), {status: 502});
        }
        peak = Math.max(peak, ++active);
        await new Promise(resolve => setImmediate(resolve));
        active--;
        const row = {...healthy, category: cross, detail_code: type};
        return {checks: type === 'tv' ? [row, sentiment] : [row]};
    };
    const response = await sandbox.loadCrossFieldStats('2026-12-03');
    assert.deepEqual(calls, ['all', ...products]);
    assert(peak <= 2);
    assert.deepEqual(Array.from(response.checks, check => check.detail_code).filter(Boolean), products);
    assert.deepEqual(Array.from(response.checks).filter(check => check.status === 'ERROR').map(check => check.detail_code), ['seg_tv']);
}

async function testIncompleteProducts() {
    const date = '2026-12-17';
    const seg = {...healthy, category: cross, detail_code: 'seg_tv', checked: 1231,
        passed: 1166, review_needed: 62, failed: 3};
    const zero = {...healthy, category: cross, detail_code: 'sea_ref'};
    sandbox.window.LAYER3.crossFieldProducts = ['seg_tv', 'sea_ref'];
    const invalid = checks => sandbox.checkedCrossFieldRows({checks}, date, 'seg_tv');
    for (const checks of [[], [zero], [seg, seg], [{...seg, checked: null}]]) {
        assert.equal(invalid(checks)[0].error, 'incomplete');
    }
    assert.throws(() => sandbox.checkedCrossFieldRows({date: '2026-12-16', checks: [seg]}, date, 'seg_tv'));
    assert.equal(sandbox.checkedCrossFieldRows({checks: [zero]}, date, 'all')[0].error, 'incomplete');
    assert.equal(sandbox.checkedCrossFieldRows({checks: [zero]}, date, 'sea_ref')[0].status, 'OK');
    const calls = [];
    let restore = false;
    sandbox.fetchAPI = async url => {
        const params = new URL(url, 'http://localhost').searchParams;
        const type = params.get('type');
        if (type === 'all') return {checks: [{...healthy, checked: 100, review_needed: 1}]};
        calls.push(type);
        return {checks: type === 'sea_ref' ? [zero] : restore && params.has('refresh') ? [seg] : []};
    };
    await sandbox.loadData();
    assert.deepEqual(calls, ['seg_tv', 'sea_ref', 'seg_tv']);
    assert.equal(get('total-checked').textContent, '부분 100');
    assert.equal(get('total-passed').textContent, '부분 99');
    assert.match(get('categories-container').innerHTML, /크로스필드 다시 조회/);
    restore = true;
    await sandbox.loadData();
    assert.equal(get('total-checked').textContent, (1331).toLocaleString());
    assert.equal(get('total-passed').textContent, (1265).toLocaleString());
    assert.equal(get('total-review-needed').textContent, '63');
    assert.equal(get('total-failed').textContent, '3');
    assert.equal(get('pass-rate').textContent, '95.04%');
}
