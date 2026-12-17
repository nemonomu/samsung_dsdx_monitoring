const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

function read(path) {
    return fs.readFileSync(path, 'utf8');
}

const common = read(
    'apps/dx/dx_layer2/static/dx_layer2/js/layer2-common.js'
);
const nullUi = read(
    'apps/dx/dx_layer2/static/dx_layer2/js/null_validation.js'
);
const format = read(
    'apps/dx/dx_layer2/static/dx_layer2/js/format_validation.js'
);
const anomaly = read(
    'apps/dx/dx_layer2/static/dx_layer2/js/anomaly_validation.js'
);
const dashboard = read(
    'apps/dx/dx_layer2/static/dx_layer2/js/dashboard.js'
);
const formatTemplate = read(
    'apps/dx/dx_layer2/templates/layer2_format_validation.html'
);

assert(common.includes('dup_siel_retail'));
assert(common.includes('/^siel_(tv|ref|ldy)_retail$/'));
assert(common.includes("'SIEL TV': 'siel_tv'"));
assert(common.includes("'SIEL REF': 'siel_ref'"));
assert(common.includes("'SIEL LDY': 'siel_ldy'"));
assert(common.includes("'siel_tv_retail': 'siel_tv'"));
assert(common.includes("'siel_ref_retail': 'siel_ref'"));
assert(common.includes("'siel_ldy_retail': 'siel_ldy'"));
assert(common.includes("'SEM TV': 'sem_tv'"));
assert(common.includes("'SEM REF': 'sem_ref'"));
assert(common.includes("'SEM LDY': 'sem_ldy'"));
assert(common.includes("'sem_tv_retail': 'sem_tv'"));
assert(common.includes("'sem_ref_retail': 'sem_ref'"));
assert(common.includes("'sem_ldy_retail': 'sem_ldy'"));
assert(common.includes('tableNameMap[tableName] || tableName'));
assert(!common.includes("tableNameMap[tableName] || 'tv_retail_com'"));
assert(common.includes('function isReadOnlyDuplicateTable(tableParam)'));

assert(nullUi.includes('SIEL_NULL_HISTORY_TABLES.has(tableCode)'));
assert(format.includes(
    'const isSielRetail = /^siel_(tv|ref|ldy)_retail$/.test(tableParam)'
));
assert(format.includes(
    'const isSemRetail = /^sem_(tv|ref|ldy|ldy_dryer)_retail$/.test(tableParam)'
));
assert(format.includes('isSielRetail || isSegRetail'));
assert(format.includes('isSemRetail || isSeibRetail || isTseRetail'));
assert(format.includes('(isSemRetail || isSedaRetail) && Array.isArray(data.select_cols)'));
assert(format.includes('return isSemRetail || key === fieldName || !contextOnlyKeys.has(key)'));
assert(format.includes("tableName: 'dx_sem.dx_sem_tv_retail_com'"));
assert(format.includes("tableName: 'dx_sem.dx_sem_ref_retail_com'"));
assert(format.includes("tableName: 'dx_sem.dx_sem_ldy_retail_com'"));
assert(format.includes("tableName: 'dx_siel.dx_siel_tv_retail_com'"));
assert(format.includes("tableName: 'dx_siel.dx_siel_ref_retail_com'"));
assert(format.includes("tableName: 'dx_siel.dx_siel_ldy_retail_com'"));
assert(format.includes("tableName: 'public.ref_retail_com'"));
assert(format.includes("tableName: 'public.ldy_retail_com'"));
assert(format.includes('const dateCol = querySource.dateColumn'));
assert(format.includes(
    "new Set(['country', 'account_name', 'page_type'])"
));
assert(format.includes('selectCols = selectableColumns.filter'));
assert(common.includes('var sielUrlEditAttr'));
assert(common.includes("/^siel_(tv|ref|ldy)_retail$/.test("));

assert(anomaly.includes('data.readonly_message'));
assert(dashboard.includes(
    '당일 최신 배치의 Page Type + Item 중복 및 상품 매핑 충돌'
));
assert(dashboard.includes('retailerCardAttributes(tableCode, retailer.retailer)'));
assert(dashboard.includes('openRuleModal(this.dataset.table, this.dataset.retailer)'));
for (const script of ['layer2-common', 'format_validation', 'dashboard']) {
    assert(formatTemplate.includes(`dx_layer2/js/${script}.js' %}?v=`));
}

const sandbox = {esc: String};
vm.createContext(sandbox);
vm.runInContext(dashboard, sandbox);
const card = sandbox.renderDXTableDetail({type: 'duplicate'}, {
    table: 'siel_tv_retail', table_name: 'SIEL TV',
    retailers: [{retailer: 'Jiomart', status: 'WARNING', duplicate_groups: 0, mapping_groups: 2}]
});
assert(card.includes('상품 매핑 확인 필요 2건'));
assert(card.includes('data-table="SIEL TV" data-retailer="Jiomart" data-count="2"'));
assert(card.includes("openDetailModal('duplicate', this.dataset.table, this.dataset.retailer, Number(this.dataset.count))"));
assert(card.includes('>0건</span>'));
assert(!card.includes('Page Type'));

let detailHtml;
Object.assign(sandbox, {
    window: {},
    console,
    getDetailBody: () => ({}),
    getSelectedDate: () => '2026-11-23',
    renderCountryFlagLabel: String,
    isInlineMode: () => true,
    ViewStack: {push(value) { detailHtml = value; }},
    buildDetailContainerHtml: options => options.itemQueryHtml,
    renderDetailWithTable() {},
});
vm.runInContext(read('static/js/retail-review-columns.js'), sandbox);
vm.runInContext(nullUi, sandbox);
vm.runInContext(format, sandbox);
sandbox.input = {
    date: '2026-11-23', source_date: '2026-11-23', active_from: '2026-11-22',
    actual_table: 'dx_siel.dx_siel_ldy_retail_com', date_column: 'crawl_datetime',
    column_names: ['id', 'item', 'retailer_sku_name', 'crawl_datetime', 'ldy_capacity', 'product_url'],
    results: [{
        id: 42, item: 'item42', ldy_capacity: '1.5 L', crawl_datetime: '2026-11-23 09:04:40',
        error_fields: ['ldy_capacity'],
    }],
};
vm.runInContext(`
    modalState.tableParam = 'siel_ldy_retail';
    modalState.retailer = 'Jiomart';
    modalState.tableName = 'SIEL LDY';
    modalState.days = 3;
    modalState.formatFieldsData = input;
    showFormatFieldDetail('ldy_capacity');
`, sandbox);
assert(detailHtml.includes('SELECT id, item, retailer_sku_name, crawl_datetime, ldy_capacity, product_url'));
assert(detailHtml.includes('::date BETWEEN &#039;2026-11-22&#039; AND &#039;2026-11-23&#039;'));
assert(!detailHtml.includes('TIMESTAMPTZ'));

console.log('Layer 2 SIEL format/duplicate UI tests passed.');
