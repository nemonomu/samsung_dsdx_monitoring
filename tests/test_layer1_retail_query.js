const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const base = 'apps/dx/dx_layer1/static/dx_layer1/js/';
const nodes = {};
let summary = null;
let body = '';
let copied = '';
let fallbackRemoved = false;
const context = {
    L1: {renderers: {}},
    esc: value => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'),
    getSelectedDate: () => '2026-03-01',
    getRetailSummaryData: () => summary,
    getStatusBadge: status => '<status>' + status + '</status>',
    renderCountryFlagLabel: value => value,
    showToast: () => {},
    navigator: {},
    URLSearchParams,
    document: {
        getElementById: id => nodes[id],
        createElement: () => ({style: {}, select() {copied = this.value;}, remove() {fallbackRemoved = true;}}),
        execCommand: command => command === 'copy',
    },
    AppModal: {
        create() {}, setTitle() {}, open() {},
        setBody(id, html) {
            body = html;
            const options = [...html.matchAll(/<option value="[^"]*">([^<]*)<\/option>/g)]
                .map(match => ({textContent: match[1]}));
            nodes['l1-query-retailer'] = {value: '0', options};
            nodes['l1-query-date'] = {value: html.match(/id="l1-query-date" value="([^"]*)"/)[1]};
            nodes['l1-query-sql'] = {};
            nodes['l1-query-copy'] = {};
        },
        getBody: () => ({appendChild() {}}),
    },
};
context.window = context;
vm.runInNewContext(fs.readFileSync(base + 'retail-query.js', 'utf8'), context);
vm.runInNewContext(fs.readFileSync(base + 'retail-status.js', 'utf8'), context);
const query = context.L1.retailQuery;
const samsSql = query.buildQuery('SEM', 'TV', "Sam's Club", 's1', '2026-11-30');
assert(samsSql.includes("AND account_name = 'samsclub'"));
assert(!samsSql.includes("sam''s club"));
assert(samsSql.includes("batch_id = 's1'"));
const walmartSql = query.buildQuery('SEM', 'TV', 'Walmart', '', '2026-11-30');
assert(walmartSql.includes('SELECT batch_id FROM dx_sem.dx_sem_tv_retail_com'));
assert(walmartSql.includes("NULLIF(BTRIM(batch_id), '') IS NOT NULL ORDER BY id DESC LIMIT 1"));
query.button('SEM', {name: 'TV', source_date: '2026-11-30', retailers: [
    {retailer: 'Walmart', batch_id: null}, {retailer: "Sam's Club", batch_id: 's1'}
]}, 9, 0);
query.open('SEM-9-0');
assert(nodes['l1-query-sql'].textContent.includes('SELECT batch_id FROM dx_sem.dx_sem_tv_retail_com'));
assert(!nodes['l1-query-copy'].disabled);
nodes['l1-query-retailer'].value = '1';
query.update();
assert(nodes['l1-query-sql'].textContent.includes("AND account_name = 'samsclub'"));
nodes['l1-query-date'].value = '2026-11-29';
query.update();
assert(nodes['l1-query-sql'].textContent.includes('SELECT batch_id FROM dx_sem.dx_sem_tv_retail_com'));
assert.strictEqual((nodes['l1-query-sql'].textContent.match(/account_name = 'samsclub'/g) || []).length, 2);
const dryerSql = query.buildQuery('SEG', 'LDY_DRYER', 'Expert', 'e20261011_105243', '2026-10-11');
assert(dryerSql.includes('FROM dx_seg.dx_seg_ldy_dryer_retail\n'));
assert(dryerSql.includes("account_name = 'expert'"));
assert(dryerSql.includes("LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10) = '2026-10-11'"));
const mediamarktDryerSql = query.buildQuery('SEG', 'LDY_DRYER', 'Mediamarkt', 'm_20261025_092117', '2026-10-25');
assert(mediamarktDryerSql.includes("account_name = 'Mediamarkt'"));
assert(mediamarktDryerSql.includes("LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10) = '2026-10-25'"));
assert(!mediamarktDryerSql.includes('page_type'));
assert(!dryerSql.includes('page_type'));
const semDryerSql = query.buildQuery('SEM', 'LDY_DRYER', 'HomeDepot', 'h20261019_010046', '2026-10-19');
assert(semDryerSql.includes('FROM dx_sem.dx_sem_ldy_dryer_retail_com'));
assert(semDryerSql.includes("LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10) = '2026-10-19'"));
assert(semDryerSql.includes("account_name = 'HomeDepot'"));
assert.strictEqual(query.buildQuery('SEA', 'LDY_DRYER', 'Expert', 'e1', '2026-10-11'), '');
const costcoDryerSql = query.buildQuery('SEA', 'LDY_DRYER', 'Costco', 'c11', '2026-10-11');
assert(costcoDryerSql.includes('FROM public.ldy_dryer_retail'));
assert(costcoDryerSql.includes("AT TIME ZONE 'Asia/Seoul'"));
assert(!costcoDryerSql.includes('page_type'));
const bestbuyDryerSql = query.buildQuery('SEA', 'LDY_DRYER', 'Bestbuy', 'b_20261012_190628', '2026-10-12');
assert(bestbuyDryerSql.includes('FROM public.ldy_dryer_retail'));
assert(bestbuyDryerSql.includes("LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10) = '2026-10-12'"));
assert(bestbuyDryerSql.includes("account_name = 'Bestbuy'"));
assert(bestbuyDryerSql.includes("batch_id = 'b_20261012_190628'"));
assert(!bestbuyDryerSql.includes('page_type'));
assert(!bestbuyDryerSql.includes('Asia/Seoul'));
const seukTvSql = query.buildQuery('SEUK', 'TV', 'Currys', 'c20261130_012506', '2026-11-30');
assert(seukTvSql.includes("WHERE crawl_datetime >= '2026-11-30'\n  AND crawl_datetime < '2026-12-01'\n"));
assert(seukTvSql.includes("AND account_name = 'Currys'\n  AND batch_id = 'c20261130_012506'"));
assert.strictEqual(query.buildQuery('SEA', 'REF', 'Lowes', 'l_260921_184541', '2026-09-21'),
    "SELECT *\nFROM public.ref_retail_com\nWHERE crawl_strdatetime >= '2026-09-21'\n" +
    "  AND account_name = 'Lowes'\n  AND batch_id = 'l_260921_184541'\nORDER BY item, crawl_strdatetime;");

// Every country/product routes to its real table and date type.
for (const country of ['SEA', 'SEDA', 'SIEL', 'SEG', 'TSE', 'SEM']) {
    for (const product of ['TV', 'REF', 'LDY']) {
        const sql = query.buildQuery(country, product, 'Amazon', 'a_batch', '2026-09-09');
        const prefix = country.toLowerCase();
        const table = country === 'SEA' ? 'public.' + product.toLowerCase() + '_retail_com'
            : `dx_${prefix}.dx_${prefix}_${product.toLowerCase()}_retail_com`;
        const date = country === 'SEG' || country === 'SEDA' ||
            (country === 'SEA' && product !== 'TV') ? 'crawl_strdatetime' : 'crawl_datetime';
        assert(sql.startsWith('SELECT *\nFROM ' + table + '\n'));
        assert(sql.includes("AND batch_id = 'a_batch'"));
        assert(sql.endsWith('ORDER BY item, ' + date + ';'));
        assert(sql.includes(`WHERE ${date} >= '2026-09-09'\n`));
        assert(sql.includes("AND account_name = 'Amazon'"));
        assert(!/LOWER|UPPER|TRIM|CAST|AT TIME ZONE|CASE/.test(sql));
        assert(!sql.includes('redirect') && !sql.includes('sku,'));
    }
}
assert(query.buildQuery('SEA', 'TV', "A'B", "b'1, b2, b2", '2026-09-09').includes("IN ('b''1', 'b2')"));
assert(query.buildQuery('SEA', 'TV', "A'B", 'b1', '2026-09-09').includes("= 'A''B'"));
for (const product of ['TV', 'REF', 'LDY']) {
    for (const name of ['Casas Bahia', 'CasasBahia', ' CASAS BAHIA ']) {
        const sql = query.buildQuery('SEDA', product, name, 'c_batch', '2026-09-13');
        assert(sql.includes("AND account_name = '" + (name === 'Casas Bahia' ? 'CasasBahia' : name) + "'\n"));
    }
    assert(query.buildQuery('SEDA', product, 'Magalu', 'm_batch', '2026-09-13')
        .includes("AND account_name = 'Magalu'\n"));
}
assert(query.buildQuery('SEA', 'TV', 'A B', 'batch', '2026-09-13')
    .includes("AND account_name = 'A B'\n"));
for (const args of [
    ['SEA', 'TV', 'Amazon', '', '2026-09-09'],
    ['SEA', 'TV', 'Amazon', ' , ', '2026-09-09'],
    ['SEA', 'TV', 'Amazon', 'b1', 'bad-date'],
    ['OTHER', 'TV', 'Amazon', 'b1', '2026-09-09'],
]) assert.strictEqual(query.buildQuery(...args), '');

const cat = {name: 'TV', time_slots: [{retailers: [{retailer: 'Amazon', batch_id: 'old-batch'}]}]};
const button = query.button('SEA', cat, 0, 0);
assert(button.includes('event.stopPropagation();'));
query.open('SEA-0-0');
assert(nodes['l1-query-sql'].textContent.includes("AND batch_id = 'old-batch'"));
assert.strictEqual(nodes['l1-query-date'].value, '2026-02-28');
// Resolve async SEA summaries on click; use the source date, not inspection day.
summary = {source_date: '2026-09-09', summary: [
    {retailer: 'Amazon', batch_id: 'fallback', rows: [{batch_id: 'a_20260909_170012'}]},
    {retailer: 'Bestbuy', rows: [{batch_id: 'b1, b2'}]},
    {retailer: 'Walmart', batch_id: ''},
]};
query.open('SEA-0-0');
assert(body.includes('전체 조회 SQL') && body.includes('복사'));
assert.strictEqual(nodes['l1-query-date'].value, '2026-09-09');
assert(nodes['l1-query-sql'].textContent.includes("batch_id = 'a_20260909_170012'"));
nodes['l1-query-retailer'].value = '1';
query.update();
assert(nodes['l1-query-sql'].textContent.includes("batch_id IN ('b1', 'b2')"));
nodes['l1-query-retailer'].value = '2';
query.update();
assert(nodes['l1-query-copy'].disabled);
assert(!nodes['l1-query-sql'].textContent.includes('SELECT'));

// SEM shares the TSE renderer but must use its own source table.
vm.runInNewContext(fs.readFileSync(base + 'tse_retail.js', 'utf8'), context);
vm.runInNewContext(fs.readFileSync(base + 'sem_retail.js', 'utf8'), context);
const html = context.L1.renderers.sem_retail({check_type: 'sem_retail', name: 'SEM Retail',
    categories: [{name: 'TV', actual: 300, retailers: [{retailer: 'Liverpool', batch_id: 'liv1'}]}]}, 1);
assert(html.includes("L1.retailQuery.open('SEM-1-0')"));
assert(html.includes('toggleSemCategory'));
assert(/l1-retail-query-button[\s\S]*?<span class="sentiment-category-count">300\/0건<\/span>/.test(html));
query.open('SEM-1-0');
assert(nodes['l1-query-sql'].textContent.includes('FROM dx_sem.dx_sem_tv_retail_com'));
assert.strictEqual(nodes['l1-query-date'].value, '2026-03-01');

(async () => {
    const todaySql = "SELECT *\nFROM dx_siel.dx_siel_tv_retail_com\n" +
        "WHERE crawl_datetime >= TIMESTAMPTZ '2026-11-23 00:00:00+09'\n" +
        "  AND crawl_datetime <  TIMESTAMPTZ '2026-11-24 00:00:00+09'\n" +
        "  AND account_name = 'Jiomart'\n  AND batch_id = 'j20261123_0004'\nORDER BY item, crawl_datetime;";
    const previousSql = todaySql.replace('2026-11-23 00:00', '2026-11-22 00:00')
        .replace('2026-11-24 00:00', '2026-11-23 00:00').replace('j20261123_0004', 'j20261122_0100');
    query.button('SIEL', {name: 'TV', source_date: '2026-11-23', retailers: [
        {retailer: 'Jiomart', batch_id: 'j20261123_0004', copy_query: todaySql}
    ]}, 2, 0);
    query.open('SIEL-2-0');
    assert.strictEqual(nodes['l1-query-sql'].textContent, todaySql);
    let finishRequest;
    context.fetch = url => {
        const params = new URLSearchParams(url.split('?')[1]);
        assert.strictEqual(params.get('retailer'), 'Jiomart');
        assert.strictEqual(params.get('product_line'), 'siel_tv');
        assert.strictEqual(params.get('source_date'), '2026-11-22');
        return new Promise(resolve => {finishRequest = resolve;});
    };
    const batchResponse = () => ({ok: true, json: async () => ({batches: [
        {applied: false, batch_id: 'earlier', sql: 'earlier SQL'},
        {applied: true, batch_id: 'j20261122_0100', sql: previousSql},
    ]})});
    nodes['l1-query-date'].value = '2026-11-22';
    const stale = query.update();
    assert(nodes['l1-query-copy'].disabled);
    nodes['l1-query-date'].value = '2026-11-23';
    query.update();
    finishRequest(batchResponse());
    await stale;
    assert.strictEqual(nodes['l1-query-sql'].textContent, todaySql);
    nodes['l1-query-date'].value = '2026-11-22';
    const loaded = query.update();
    finishRequest(batchResponse());
    await loaded;
    assert.strictEqual(nodes['l1-query-sql'].textContent, previousSql);
    assert.strictEqual(nodes['l1-query-retailer'].options[0].textContent, 'Jiomart / j20261122_0100');

    // The SQL shown and copied from a Casas Bahia card must use the DB account.
    query.button('SEDA', {name: 'TV', source_date: '2026-09-13',
        retailers: [{retailer: 'Casas Bahia', batch_id: 'c_20260913_200300'}]}, 9, 0);
    query.open('SEDA-9-0');
    assert(body.includes('Casas Bahia / c_20260913_200300'));
    const expectedSedaSql = "SELECT *\nFROM dx_seda.dx_seda_tv_retail_com\n" +
        "WHERE crawl_strdatetime >= '2026-09-13'\n" +
        "  AND account_name = 'CasasBahia'\n" +
        "  AND batch_id = 'c_20260913_200300'\nORDER BY item, crawl_strdatetime;";
    assert.strictEqual(nodes['l1-query-sql'].textContent, expectedSedaSql);
    // HTTP production pages need the legacy copy fallback inside the modal.
    await query.copy();
    assert.strictEqual(copied, expectedSedaSql);
    assert.strictEqual(copied, nodes['l1-query-sql'].textContent);
    assert(fallbackRemoved);
    context.isSecureContext = true;
    context.navigator.clipboard = {writeText: async value => {copied = value;}};
    nodes['l1-query-date'].value = '2026-02-28';
    query.update();
    await query.copy();
    assert.strictEqual(copied, nodes['l1-query-sql'].textContent);
    assert(copied.includes(">= '2026-02-28'"));
    console.log('Layer1 retail query tests passed (18 sources, batch/date selection, SEDA/SEM routing, copy).');
})().catch(error => {console.error(error); process.exitCode = 1;});
