// Render fixed saved rows and labelled synthetic boundaries with shipped L1 code.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const root = path.resolve(__dirname, '../..');
const input = JSON.parse(fs.readFileSync(path.join(__dirname, 'l1_saved_inputs.json'), 'utf8'));
const expectedPath = path.join(__dirname, 'l1_render_expected.json');
const sandbox = {console, document: {}, getSelectedDate: () => '2026-12-02',
    esc: v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;')};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const name of ['layer1-common.js', 'retail-status.js']) {
    vm.runInContext(fs.readFileSync(path.join(root, 'apps/dx/dx_layer1/static/dx_layer1/js', name), 'utf8'), sandbox);
}
const status = sandbox.L1.retailStatus;
function results() {
    const observed = {};
    for (const [key, rows] of Object.entries(input.sources)) {
        observed[key] = rows.map(row => ({retailer:row.retailer, badge:status.rowBadge(row)}));
    }
    const examples = [
        {retailer:'Walmart', status:'PENDING', raw_count:0},
        {retailer:"Sam's Club", status:'CRITICAL', raw_count:0},
        {retailer:'Example', status:'CRITICAL', raw_count:0, preview_mode:true},
        {retailer:'Example 2', status:'VERIFYING', raw_count:15, preview_mode:true},
    ];
    const check = {inspection_date:'2026-12-02', categories:[{name:'TV',retailers:examples}]};
    return {observed_badges:observed,
        synthetic_badges:examples.map(row => ({retailer:row.retailer,badge:status.rowBadge(row)})),
        synthetic_summary:status.render(check,0,'sem_retail')};
}
const actual = results();
if (process.argv.includes('--write')) {
    fs.writeFileSync(expectedPath, JSON.stringify(actual, null, 2) + '\n');
} else {
    assert.deepStrictEqual(actual, JSON.parse(fs.readFileSync(expectedPath, 'utf8')));
    const changed = JSON.parse(JSON.stringify(actual));
    changed.synthetic_badges.reverse();
    assert.notDeepStrictEqual(changed, actual, 'order change must fail comparison');
    changed.synthetic_badges = JSON.parse(JSON.stringify(actual.synthetic_badges));
    changed.synthetic_badges[0].badge += 'changed';
    assert.notDeepStrictEqual(changed, actual, 'label change must fail comparison');
    console.log('L1 rendered badges and order: OK');
}
