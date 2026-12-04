const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const base = path.join(__dirname, 'full-base');
const source = fs.readFileSync(path.join(base, 'apps/dx/dx_layer3/static/dx_layer3/js/common.js'), 'utf8');
const nodes = new Map(), requests = [];
const element = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', innerHTML: '', querySelectorAll: () => []});
    return nodes.get(id);
};
const context = {
    console, URLSearchParams, window: {LAYER3: {section:'dashboard'}, location: {search:''}},
    document: {addEventListener(){}, getElementById: element},
    getSelectedDate: () => '2026-12-02', esc: String, escJs: String, renderCountryFlagLabel: String,
    fetchAPI: url => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
};
vm.createContext(context);
vm.runInContext(source, context);
vm.runInContext("currentData=createLayer3StatsState('2026-12-02'); refreshLayer3Summary(currentData)", context);
(async () => {
    let loading = context.loadDashboardTimeSeries();
    assert.equal(requests.length, 1);
    requests[0].resolve({summary:{status:'ERROR'}, checks:[{category:'시계열 이상치', name:'fixture', status:'ERROR'}]});
    await loading;
    assert.match(element('categories-container').innerHTML, /조회 실패/);
    assert.match(element('categories-container').innerHTML, /시계열 다시 조회/);
    assert.equal(element('total-checked').textContent, '-');
    loading = context.loadDashboardTimeSeries();
    assert.match(requests[1].url, /refresh=1/);
    assert.match(element('categories-container').innerHTML, /조회 중/);
    requests[1].resolve({summary:{status:'OK'}, checks:[{category:'시계열 이상치', name:'fixture', status:'OK', checked:5, failed:0}]});
    await loading;
    assert.equal(element('total-checked').textContent, '5');
    assert.doesNotMatch(element('categories-container').innerHTML, /시계열 다시 조회|조회 실패/);
    const dir = path.join(base, 'apps/dx/dx_layer3/templates');
    const templates = fs.readdirSync(dir).filter(name => name.endsWith('.html'));
    let count = 0;
    for (const template of templates) {
        for (const line of fs.readFileSync(path.join(dir, template), 'utf8').split('\n')) {
            if (!line.includes('dx_layer3/js/common.js')) continue;
            count++;
            assert.match(line, /\?v=20261203-timeseries-retry/);
        }
    }
    assert.equal(count, 6);
    console.log('Combined UI: failure, retry, recovery, summary and six template cache versions passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
