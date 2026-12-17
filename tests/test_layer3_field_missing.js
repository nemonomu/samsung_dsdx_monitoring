const assert = require('assert');
const fs = require('fs');

const source = fs.readFileSync(
    'apps/dx/dx_layer3/static/dx_layer3/js/field-missing.js', 'utf8'
);
const shared = fs.readFileSync('apps/dx/dx_layer3/templates/_layer3_field_missing_section.html', 'utf8');
const include = "{% include '_layer3_field_missing_section.html' %}";
const template = fs.readFileSync(
    'apps/dx/dx_layer3/templates/layer3_field_missing.html', 'utf8'
).replace(include, shared);
const dashboardTemplate = fs.readFileSync(
    'apps/dx/dx_layer3/templates/layer3_dashboard.html', 'utf8'
).replace(include, shared);
const commonSource = fs.readFileSync(
    'apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8'
);

assert(source.includes('data.inspection_date || date'));
assert(source.includes('data.source_date || data.date || date'));
assert(source.includes("inspectionDate === sourceDate ? 'D' : 'D-1'"));
assert(source.includes("data.summary?.status === 'PENDING'"));
assert(source.includes('st.sourceDate || window._fmSourceDate'));
assert(source.includes('window._fmDate = inspectionDate'));
assert(source.includes('window._fmSourceDate = sourceDate'));
assert(source.includes('crawl_date: window._fmDate'));
assert(source.includes('pageSize: 100'));
assert(source.includes('getPageSize() : 100'));
assert(source.includes("sea_ref: ['Bestbuy', 'Lowes']"));
assert(source.includes("sea_ldy: ['Bestbuy', 'Lowes']"));
assert(source.includes("r._findingType = row.finding_type || ''"));
assert(source.includes("row._findingType === 'new'"));
assert(source.includes('function _fmGetReviewRangeCells'));
assert(source.includes('e.shiftKey && window._fmReviewAnchorCell'));
assert(source.includes('function _fmSubmitReviews'));
assert(source.includes("cell.classList.add('cell-review-selected')"));
assert(source.includes('return Promise.all(requests)'));
assert(commonSource.includes('switchFieldMissingTab(detailCodeParam || focusParam.toLowerCase())'));
assert(!source.includes('setTimeout(loadAllRetailersMissing'));
for (const html of [template, dashboardTemplate]) {
    assert.deepStrictEqual([...html.matchAll(/data-pl="([^"]+)"/g)].map(m => m[1]), ['tv','sea_ref','sea_ldy']);
    assert(!/Carrefour|Sam's Club|SEM TV|SEIB TV/.test(html));
}
assert(/common\.js' %}\?v=[\w-]+/.test(template));
assert(template.includes('id="field-missing-date-scope"'));
assert(template.includes('data-pl="sea_ref"'));
assert(template.includes('data-pl="sea_ldy"'));
assert(template.includes('data-retailer="Lowes"'));
assert(/field-missing\.js' %\}\?v=[\w-]+/.test(template));
assert(dashboardTemplate.includes('data-pl="sea_ref"'));
assert(dashboardTemplate.includes('data-pl="sea_ldy"'));
assert(dashboardTemplate.includes('data-retailer="Lowes"'));
assert(/field-missing\.js' %\}\?v=[\w-]+/.test(dashboardTemplate));

console.log('Layer3 SEA field-missing date tests passed.');

// Editable columns from the API activate only the selected source date's cells.
const vm = require('vm');
const retired = {innerHTML: ''};
const checkRetired = {document: {getElementById: () => retired}};
vm.runInNewContext(source.slice(0, source.indexOf('// 리테일러별 누락 데이터 캐시')), checkRetired);
for (const code of ['sem_tv', 'seib_tv']) {
    retired.innerHTML = '';
    checkRetired.switchFieldMissingTab(code);
    assert(retired.innerHTML.includes('미국 SEA'));
}
const renderPage = source.slice(source.indexOf('function _fmRenderPage(page)'), source.indexOf('function _fmApplyFilter()'));
for (const field of ['ref_capacity', 'ref_refrigerator_type', 'sku', 'recommendation_intent', 'ldy_capacity', 'ldy_loading_type']) {
    const rows = [
        {_rowId: 31, _rowDate: '2026-09-21', item: 'new-item', _findingType: 'new', [field]: null},
        {_rowId: 30, _rowDate: '2026-09-20', item: 'historical-item', [field]: 'previous'},
    ];
    const html = [];
    const sandbox = {
        window: {_fmDetailState: {
            allData: rows, sourceDate: '2026-09-21', fieldName: field,
            allColumns: [{key: 'item'}, {key: field}], editableCols: new Set([field]), normalReviews: {},
            table: {getPageSize: () => 100, renderBody(data, render) {data.forEach((row, index) => html.push(render(row, index)));}},
        }},
        document: {querySelector: () => null}, setTimeout() {}, esc: String,
    };
    vm.runInNewContext(renderPage + '\n_fmRenderPage(1);', sandbox);
    assert(html[0].includes('data-editable="true" data-row-id="31"'), field + ' must be editable');
    assert(!html[1].includes('data-editable'), field + ' history must remain read-only');
    assert(html[0].includes('>신규</span>'), field + ' new finding must be labeled');
    assert(!html[1].includes('>신규</span>'), field + ' historical row must not be labeled new');
}
console.log('SEA REF/LDY missing fields are editable only on the selected source date.');

async function verifyFieldMissingResponses() {
    const requests = [], rendered = [], toasts = [];
    const badges = Object.fromEntries(['Amazon', 'Bestbuy', 'Walmart'].map(retailer =>
        ['badge-tv-' + retailer, {}]));
    let selectedDate = '2026-12-16';
    const sandbox = {
        LAYER3: {phase2: true}, URLSearchParams, console: {error() {}},
        getSelectedDate: () => selectedDate,
        document: {getElementById: id => badges[id]},
        showToast: (...args) => toasts.push(args),
        layer3FetchAPI: url => new Promise(resolve => requests.push({url, resolve})),
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);
    sandbox._fmRenderInlineView = (...args) => rendered.push(args);
    const summary = sandbox.loadAllRetailersMissing();
    requests.shift().resolve({retailers: {
        Amazon: {},
        Bestbuy: {summary: {status:'OK', total_missing_cases:0, fields_with_issues:0}, missing_fields: []},
        Walmart: {error:'조회 실패'},
    }});
    await summary;

    const stale = sandbox.showFieldMissingDetailInline('Amazon', 'price');
    const staleRequest = requests.shift();
    selectedDate = '2026-12-17';
    const current = sandbox.showFieldMissingDetailInline('Bestbuy', 'price');
    requests.shift().resolve({status:'success', data:[]});
    await current;
    staleRequest.resolve({status:'success', data:[{id:123}]});
    await stale;

    assert.equal(badges['badge-tv-Amazon'].textContent, '조회 실패', 'missing summary is not zero');
    assert.equal(badges['badge-tv-Bestbuy'].textContent, '정상', 'successful zero remains normal');
    assert.equal(badges['badge-tv-Walmart'].textContent, '조회 실패');
    assert.equal(rendered.length, 1, 'an older detail cannot replace the newly selected date');
    assert.equal(rendered[0][1], 'Bestbuy');
    assert.equal(toasts.length, 0);
}
verifyFieldMissingResponses().catch(error => { console.error(error); process.exitCode = 1; });
