const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function verify() {
    const pending = [];
    const completed = [];
    const state = {LAYER2: {section: 'null_validation', parallelSidebar: true}};
    const context = vm.createContext({
        window: state, document: {getElementById: () => ({})}, console,
        URLSearchParams, Map, Date, getSelectedDate: () => '2026-12-02'
    });
    vm.runInContext(fs.readFileSync('apps/dx/dx_layer2/static/dx_layer2/js/dashboard.js', 'utf8'), context);
    context.restoreLayer2SidebarStats = () => {};
    context.renderLayer2Stats = () => {};
    context.freshLayer2SidebarData = () => ({});
    context.fetchLayer2StatsSection = async () => ({scoped_table: 'sea_tv'});
    context.updateLayer2SidebarIssueBadges = data => completed.push(data);
    context.fetchLayer2SidebarStats = (_, name) => new Promise(resolve => pending.push({name, resolve}));
    const visit = context.fetchDXStats('sea_tv');
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(pending.map(job => job.name), ['null_validation', 'anomaly_validation']);
    pending[1].resolve({type: 'duplicate', count: 7});
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(completed, [{type: 'duplicate', count: 7}]);
    pending[0].resolve({type: 'null', count: 3});
    await visit;
    assert.equal(completed.length, 2);
}
verify().catch(error => { console.error(error); process.exitCode = 1; });
