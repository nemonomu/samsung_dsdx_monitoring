const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let date = '2026-09-23';
const requests = [], nodes = new Map();
const get = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent:'', innerHTML:'', querySelectorAll:() => []});
    return nodes.get(id);
};
const sandbox = {
    console, URLSearchParams, AbortSignal,
    window: {LAYER3:{section:'dashboard',phase2:true,crossFieldProducts:['sea_ref','sea_ldy']}, location:{search:''}},
    document:{addEventListener(){}, getElementById:get},
    getSelectedDate: () => date,
    esc: value => String(value),
    escJs: value => String(value),
    renderCountryFlagLabel: value => String(value),
    fetchAPI: url => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8'), sandbox);
sandbox.checkBackupStatus = () => {};
sandbox.loadAllRetailersMissing = () => {};
const complete = req => {
    const query = new URL(req.url, 'http://localhost').searchParams;
    const type = query.get('type');
    const products = type === 'all' ? sandbox.window.LAYER3.crossFieldProducts : [type];
    const checks = query.get('section') === 'cross_field'
        ? products.map(detail_code => ({category:'크로스 필드 검증',detail_code,checked:0,failed:0,status:'OK'})) : [];
    req.resolve({checks, summary:{}});
};
const tick = () => new Promise(resolve => setImmediate(resolve));
async function finishDashboard(start, load) {
    let done = false;
    load.then(() => { done = true; });
    while (!done) {
        for (const req of requests.slice(start)) {
            if (!req.done) { req.done = true; complete(req); }
        }
        await tick();
    }
    await load;
}
(async () => {
    let load = sandbox.loadData();
    assert.equal(requests.length, 3, 'two cross-field products and one category request run concurrently');
    assert.equal(requests.filter(req => req.url.includes('section=cross_field')).length, 2);
    assert(!requests.some(req => req.url.includes('type=all&section=cross_field')));
    assert(requests.every(req => !req.url.includes('section=time_series')),
        'dashboard does not run time-series queries in background');
    assert(get('categories-container').innerHTML.includes('시계열 검증 조회'));
    await finishDashboard(0, load);
    assert(get('categories-container').innerHTML.includes('현재 합계에서 제외'));

    let before = requests.length;
    let manual = sandbox.loadDashboardTimeSeries();
    assert.equal(requests.length, before + 1, 'explicit click starts exactly one time-series request');
    assert(requests.at(-1).url.includes('section=time_series'));
    assert(!requests.at(-1).url.includes('refresh=1'), 'initial explicit selection uses the usual cache');
    assert(get('categories-container').innerHTML.includes('disabled'));
    await sandbox.loadDashboardTimeSeries();
    assert.equal(requests.length, before + 1, 'double-click does not duplicate work');
    requests.at(-1).resolve({checks:[{category:'시계열 이상치',name:'가격 이상',checked:10,failed:2,status:'WARNING'}]});
    await manual;
    assert.equal(Number(get('total-checked').textContent), 10);
    assert.equal(Number(get('total-failed').textContent), 2);
    assert(!get('categories-container').innerHTML.includes('시계열 검증 조회'));

    before = requests.length;
    load = sandbox.loadData();
    await finishDashboard(before, load);
    manual = sandbox.loadDashboardTimeSeries();
    const stale = requests.at(-1);
    date = '2026-09-24';
    before = requests.length;
    load = sandbox.loadData();
    await finishDashboard(before, load);
    stale.resolve({checks:[{category:'시계열 이상치',checked:999,failed:999}]}); await manual;
    assert.equal(Number(get('total-checked').textContent), 0, 'old date cannot overwrite the new dashboard');
    assert(get('categories-container').innerHTML.includes('시계열 검증 조회'));

    manual = sandbox.loadDashboardTimeSeries();
    requests.at(-1).reject(Error('query failed')); await manual;
    assert(get('categories-container').innerHTML.includes('데이터 로딩 실패'));
    assert.equal(get('total-failed').textContent, '부분 0', 'valid zero-count product checks must still show the time-series failure as partial');
    assert(get('categories-container').innerHTML.includes('다시 조회'), 'transport errors offer a retry');
    before = requests.length;
    manual = sandbox.loadDashboardTimeSeries();
    assert(requests.at(-1).url.includes('refresh=1'), 'retry bypasses cached timeouts');
    await sandbox.loadDashboardTimeSeries();
    assert.equal(requests.length, before + 1, 'retry double-click does not duplicate work');
    requests.at(-1).resolve({checks:[{category:'시계열 이상치',name:'가격 이상',status:'ERROR'}]});
    await manual;
    assert(get('categories-container').innerHTML.includes('다시 조회'), 'individual rule errors offer a retry');
    manual = sandbox.loadDashboardTimeSeries();
    assert(requests.at(-1).url.includes('refresh=1'));
    requests.at(-1).resolve({checks:[{category:'시계열 이상치',name:'가격 이상',checked:10,failed:0,status:'OK'}]});
    await manual;
    assert(!get('categories-container').innerHTML.includes('다시 조회'));
    assert.equal(Number(get('total-checked').textContent), 10);
    sandbox.window.LAYER3.section = 'cross_field';
    load = sandbox.loadData(); complete(requests.at(-1)); await load;
    before = requests.length;
    await sandbox.loadDashboardTimeSeries(); await tick();
    assert.equal(requests.length, before, 'other sections do not run time-series queries');
    console.log('Layer3 lazy time-series: no background query, explicit click, duplicates, dates, failures and other sections passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
