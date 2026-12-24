const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const base = 'apps/dx/dx_layer2/static/dx_layer2/js/';
let html, options;
const context = {
    console, renderCountryFlagLabel: String,
    renderNullFieldsDetail: fields => Object.keys(fields).join(','),
    getDetailBody: () => ({innerHTML: ''}), getSelectedDate: () => '2026-10-18',
    isInlineMode: () => true, buildDetailContainerHtml: data => data.itemQueryHtml,
    renderDetailWithTable: data => {options=data;},
    ViewStack: {push: value => {html=value;}},
};
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync('static/js/retail-review-columns.js','utf8'),context);
vm.runInContext(fs.readFileSync(base+'dashboard.js','utf8'),context);
vm.runInContext(fs.readFileSync(base+'null_validation.js','utf8'),context);
const products=['tv','ref','ldy','ldy_dryer'];
const groups=context.buildLayer2NullGroups(products.map(product=>({
    table:'seib_'+product+'_retail',table_name:'SEIB '+product.toUpperCase(),
    total_records:74,total_issues:8,status:'CRITICAL',retailers:[],
})),'null');
assert.equal(groups.length,1);
assert.equal(groups[0].name,'SEIB Retail');
assert.equal(groups[0].total_records,296);
for(const product of products){
    const code='seib_'+product+'_retail';
    vm.runInContext(`modalState.tableParam=${JSON.stringify(code)}; modalState.retailer='MediaMarkt';`,context);
    const field=product==='tv'?'screen_size':product==='ref'?'ref_capacity':'capacity';
    const data={date:'2026-10-18',inspection_date:'2026-10-18',source_date:'2026-10-18',
        actual_table:'dx_seib.dx_seib_'+product+'_retail_com',date_column:'crawl_datetime',
        supports_day_history:true,history_days:3,editable_cols:[field],
        results:[{id:42,item:"sku'1",[field]:null,crawl_datetime:'2026-10-18T23:59:00-04:00'}],
        display_config:{[field]:{select_columns:['id','item',field,'crawl_datetime']}},
    };
    context.renderNullFieldDetailView(field,data,true);
    assert.equal(context.getDefaultNullHistoryDays(code),3);
    assert.equal(options.crawlDate,'2026-10-18');
    assert.equal(options.editableDate,'2026-10-18');
    assert(!options.editableCols.includes('loading_type'));
    assert(html.includes('3일치 Item 조회 SQL'));
    const sql=context._buildNullRetailDisplayQuery(field,data,data.results,data.date,3,'MediaMarkt',false);
    assert(sql.includes("LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10) >= '2026-10-18'"));
    assert(sql.includes("< '2026-10-19'"));
    assert(sql.includes("'sku''1'"));
    assert(!sql.includes('AT TIME ZONE'));
}
const carrefour = {
    actual_table: 'dx_seib.dx_seib_tv_retail_com',
    date_column: 'crawl_datetime',
    source_date: '2026-11-24',
    query_retailer: 'Carrefour',
    copy_sql_start_date: '2026-11-23',
};
context.esc = String;
const card = context.renderDXTableDetail({type: 'null'}, {
    table: 'seib_tv_retail', table_name: 'SEIB TV',
    fields: ['sku', 'star_rating', 'count_of_star_ratings', 'count_of_reviews'],
    retailers: [{retailer: 'Carrefour', total: 2, fields_detail: {sku: 1},
        raw_fields_detail: {sku: 1}, total_null_count: 1, supports_null_auto_review: true}],
});
assert(card.includes('sku: 확인 필요 1건'));
assert(!card.includes('star_rating'));
assert(!card.includes('count_of_reviews'));
for (const reviewCopy of [false, true]) {
    const dateKey = 'LEFT(BTRIM(CAST(crawl_datetime AS TEXT)), 10)';
    const sql = context._buildNullRetailDisplayQuery('sku', carrefour,
        [{id: 42, item: 'same-item'}, {id: 43, item: 'other'}, {id: 44, item: 'same-item'}],
        '2026-11-24', 3, 'Carrefour', false, reviewCopy);
    assert(sql.includes("LOWER(BTRIM(account_name)) = 'carrefour'"));
    assert(sql.includes("item IN ('other', 'same-item')"));
    assert(sql.includes(`${dateKey} >= '2026-11-23'`));
    assert(sql.includes(`${dateKey} < '2026-11-25'`));
    assert(!sql.includes('id IN'));
}

vm.runInContext("modalState.tableParam='seib_tv_retail'; modalState.retailer='Carrefour';", context);
const visibleColumns = ['id', 'crawl_datetime', 'item', 'retailer_sku_name', 'sku', 'product_url'];
context.renderNullFieldDetailView('sku', {
    ...carrefour,
    date: '2026-12-24', source_date: '2026-12-24', supports_day_history: true, history_days: 10,
    results: [{id: 42, item: '123'}],
    display_config: {sku: {select_columns: visibleColumns}}, copy_sql_columns: visibleColumns,
}, true);
assert(html.includes('10일치 Item 조회 SQL'));
assert(html.includes(`SELECT ${visibleColumns.join(', ')}`));
assert(html.includes('item IN (&#039;123&#039;)'));
assert(html.includes('10) &gt;= &#039;2026-12-15&#039;'));
assert(html.includes('10) &lt; &#039;2026-12-25&#039;'));
assert(!html.includes('id IN'));

console.log('SEIB NULL: four-product grouping, same-day edits, bounded history and raw-date SQL passed.');
