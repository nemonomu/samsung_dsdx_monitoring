const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/field-missing.js', 'utf8');
const elements = {};
for (const id of ['field-missing-total', 'field-missing-fields', 'field-missing-status', 'badge-tv-Amazon', 'badge-tv-Bestbuy', 'badge-tv-Walmart']) elements[id] = {};
let fail = false, pending = false;
const context = {window: {}, console, document: {addEventListener: () => {}, getElementById: id => elements[id] || null}, getSelectedDate: () => '2026-11-01',
 fetchAPI: async url => { if (fail && url.includes('Amazon')) throw Error('timeout'); return {summary: {status: pending ? 'PENDING' : 'OK', total_missing_cases: 0, fields_with_issues: 0}, missing_fields: []}; }};
context.layer3FetchAPI = context.fetchAPI;
vm.createContext(context); vm.runInContext(source, context);
(async () => {
 await vm.runInContext('loadAllRetailersMissing()', context);
 assert.equal(elements['field-missing-status'].textContent, 'OK');
 fail = true; await vm.runInContext('loadAllRetailersMissing()', context);
 assert.equal(elements['field-missing-status'].textContent, '일부 조회 실패');
 assert.equal(elements['field-missing-total'].textContent, '0 (일부)');
 assert.equal(elements['field-missing-fields'].textContent, '0 (일부)');
 pending = true; await vm.runInContext('loadAllRetailersMissing()', context);
 assert.equal(elements['field-missing-status'].textContent, '비교 대기 · 조회 실패');
 assert.equal(elements['field-missing-total'].textContent, '-');
 pending = false;
 assert.equal(vm.runInContext("retailerMissingCache['tv-Amazon']", context), undefined);
 fail = false; await vm.runInContext('loadAllRetailersMissing()', context);
 assert.equal(elements['field-missing-status'].textContent, 'OK');
 pending = true; await vm.runInContext('loadAllRetailersMissing()', context);
 assert.equal(elements['field-missing-status'].textContent, '비교 대기');
 console.log('field missing failure and retry passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
