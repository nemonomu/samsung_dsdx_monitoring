const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const nodes = new Map(), storage = new Map(), badges = new Map();
const get = id => { if (!nodes.has(id)) nodes.set(id, {textContent:'', innerHTML:'', className:''}); return nodes.get(id); };
const sandbox = {console, URL, URLSearchParams,
    window: {LAYER2: {section:'dashboard', username:'test'}, location:{search:''}, sessionStorage: {
        getItem: key => storage.get(key), setItem: (key,value) => storage.set(key,value)}},
    document: {addEventListener(){}, getElementById:get},
    updateSidebarIssueBadges: (group, count) => badges.set(group, count),
    clearSidebarIssueBadges: groups => groups.forEach(group => badges.delete(group)),
    isInlineMode: () => false, renderCountryFlagLabel: x => x, getStatusClass: n => n ? 'critical' : 'ok', esc: x => x};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer2/static/dx_layer2/js/dashboard.js', 'utf8'), sandbox);
const state = sandbox.createLayer2StatsState('2026-12-02');
const ok = {type:'null', type_name:'NULL', type_name_en:'Null', icon:'', status:'OK', total_issues:0,
    tables:[{table:'sea_ref_retail', table_name:'SEA REF', status:'OK', total_issues:0}]};
sandbox.mergeLayer2Stats(state, {validation_types:[ok]});
sandbox.renderDXSummary(state);
assert.equal(get('dx-totalIssues').textContent, '0');
assert.equal(get('dx-nullIssues').textContent, '0');
sandbox.markLayer2SectionError(state, 'anomaly_validation');
sandbox.renderDXSummary(state);
sandbox.renderDXValidationTypes(state);
assert.equal(get('dx-totalIssues').textContent, '부분 0');
assert.equal(get('dx-duplicateIssues').textContent, '-');
assert.match(get('dx-validation-container').innerHTML, /조회 실패/);
assert.equal(state.summary.overall_status, 'ERROR');
const partial = {type:'duplicate', type_name:'중복', type_name_en:'Duplicate', icon:'', status:'ERROR', total_issues:3,
    tables:[{table:'sea_ref_retail', table_name:'SEA REF', status:'CRITICAL', total_issues:3}], failed_sources:['SEA']};
sandbox.mergeLayer2Stats(state, {validation_types:[partial]});
sandbox.renderDXSummary(state);
assert.equal(get('dx-totalIssues').textContent, '부분 3');
assert.equal(get('dx-duplicateIssues').textContent, '부분 3');
sandbox.updateLayer2SidebarIssueBadges({validation_types:[ok]});
assert.equal(badges.get('null_validation'), 0);
sandbox.rememberLayer2SidebarStats('2026-12-02', {validation_types:[{...ok, status:'ERROR'}]});
sandbox.updateLayer2SidebarIssueBadges({validation_types:[{...ok, status:'ERROR'}]});
assert.equal(badges.has('null_validation'), false);
const saved = JSON.parse([...storage.values()][0]);
assert.equal(saved.sections.null_validation.data.validation_types[0].status, 'ERROR');
state.pending_sections = 1;
sandbox.renderDXSummary(state);
assert.equal(get('dx-totalIssues').textContent, '부분 3');
const formatFailure = sandbox.createLayer2StatsState('2026-12-02');
sandbox.markLayer2SectionError(formatFailure, 'format_validation');
sandbox.renderDXSummary(formatFailure);
assert.equal(get('dx-totalIssues').textContent, '-');
assert.equal(get('dx-formatIssues').textContent, '-');
sandbox.mergeLayer2Stats(formatFailure, {validation_types:[ok]});
sandbox.renderDXSummary(formatFailure);
sandbox.renderDXValidationTypes(formatFailure);
assert.equal(formatFailure.summary.overall_status, 'ERROR');
assert.equal(get('dx-totalIssues').textContent, '부분 0');
assert.equal(get('dx-formatIssues').className, 'value error');
assert.match(get('dx-validation-container').innerHTML, /조회 실패/);
sandbox.mergeLayer2Stats(formatFailure, {validation_types:[{...ok, type:'format'}]});
sandbox.renderDXSummary(formatFailure);
assert.equal(formatFailure.summary.overall_status, 'OK');
assert.equal(get('dx-totalIssues').textContent, '0');
assert.equal(get('dx-formatIssues').textContent, '0');
console.log('L2 synthetic dashboard error, partial, zero and sidebar cache passed.');

(async () => {
    let calls = 0;
    sandbox.fetch = async () => {
        calls++;
        return {ok:true, json:async () => ({validation_types:[ok]})};
    };
    const recovered = await sandbox.fetchLayer2SidebarStats('2026-12-02', 'null_validation');
    assert.equal(calls, 1, 'a failed cached result does not block immediate retry');
    assert.equal(recovered.validation_types[0].status, 'OK');
    sandbox.updateLayer2SidebarIssueBadges(recovered);
    assert.equal(badges.get('null_validation'), 0);
    const failedTable = {table:'sea_ref_retail', table_name:'SEA REF', status:'ERROR', total_issues:0, retailers:[]};
    assert.match(sandbox.renderDXTableDetail({type:'null'}, failedTable), /조회 실패/);
    assert.match(sandbox.renderInlineTableRow({table:failedTable,index:0}, '', {type:'null'}), /조회 실패/);
    console.log('L2 failed cache retries immediately and failed detail is visible.');
})().catch(error => {console.error(error); process.exitCode = 1;});
