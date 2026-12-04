const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const calls = [];
let date = '2026-12-02';
let release;
let amazonCount = 1;
const sandbox = {
    URLSearchParams, Map, console,
    window: { LAYER3:{phase2:true}, location: { search: '', pathname: '/' } },
    document: { addEventListener() {}, getElementById() { return null; }, querySelectorAll() { return []; } },
    fetchAPI: url => {
        calls.push(url);
        return new Promise(resolve => { release = () => resolve({retailers: {
            Amazon:{summary:{total_missing_cases:amazonCount},missing_fields:[]},
            Bestbuy:{summary:{total_missing_cases:0},missing_fields:[]},
            Walmart:{summary:{total_missing_cases:0},missing_fields:[]},
        }}); });
    },
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8'), sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/field-missing.js', 'utf8'), sandbox);
sandbox.getSelectedDate = () => date;
(async () => {
    const a = sandbox.loadAllRetailersMissing();
    const b = sandbox.loadAllRetailersMissing();
    assert.equal(calls.length, 1, 'same in-flight date and product are coalesced');
    release(); await Promise.all([a,b]);
    amazonCount = 0; // Another user saved after the first response.
    const revisit = sandbox.loadAllRetailersMissing();
    assert.equal(calls.length, 2, 'same-date revisit reloads after another user may have saved');
    release(); await revisit;
    assert.equal(vm.runInContext("retailerMissingCache['tv-Amazon'].summary.total_missing_cases", sandbox), 0, 'same-date revisit shows updated server value');
    sandbox.markLayer3Changed();
    const c = sandbox.loadAllRetailersMissing();
    assert.equal(calls.length, 3, 'successful write invalidates local result');
    assert(calls.at(-1).endsWith('&refresh=1'));
    release(); await c;
    date = '2026-12-03';
    const d = sandbox.loadAllRetailersMissing();
    assert.equal(calls.length, 4, 'date change reloads results');
    release(); await d;
    console.log('L3 field missing: coalescing, date and write invalidation passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
