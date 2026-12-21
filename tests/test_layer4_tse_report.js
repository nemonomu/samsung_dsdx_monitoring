const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const source = fs.readFileSync(
    path.join(
        __dirname, '..', 'apps', 'dx', 'dx_layer4', 'static',
        'dx_layer4', 'js', 'report_content.js'
    ),
    'utf8'
);
const reportData = {
    success: true,
    date: '2026-08-10',
    collection_status: [],
    collection_issues: [],
    missing_keywords: [],
    excluded_items: [],
    carrefour_tv: {
        source_date: '2026-12-04',
        observation_day: 1,
        retailers: [{name: 'Carrefour', collected: 10, checks: [
            {label: '크로스필드', pending: 2, normal: 1, corrected: 1},
            {label: '필드 누락', pending: null, normal: 0, corrected: 0}
        ]}]
    },
    sem_tv_observation: {
        source_date: '2026-11-27',
        rule_count: 8,
        retailers: [
            {retailer: 'Walmart', received: 3, checked: 2, failed: 1, review_count: 0},
            {retailer: "Sam's Club", received: 0, checked: 0, failed: 0}
        ]
    },
    type_summary: {
        null_check: { corrected: 4 },
        duplicate_check: { corrected: 1 },
        format_check: { normal: 1 },
        cross_field: { corrected: 2 }
    },
    grouped_details: {
        null_check: {
            'dx_tse.dx_tse_ldy_retail_com': [
                { retailer: 'Homepro', status: 'corrected', column_name: 'sku', item: 'A' },
                { retailer: 'Homepro', status: 'corrected', column_name: 'sku', item: 'B' },
                { retailer: 'Lazada', status: 'corrected', column_name: 'sku', item: 'B2' },
                { retailer: 'PowerBuy', status: 'corrected', column_name: 'sku', item: 'B3' }
            ],
            'public.ref_retail_com': [
                { retailer: 'Bestbuy', status: 'corrected', column_name: 'sku', item: 'R1' },
                { retailer: 'Lowes', status: 'corrected', column_name: 'sku', item: 'R2' }
            ],
            'dx_siel.dx_siel_ref_retail_com': [
                { retailer: 'Amazon', status: 'normal', column_name: 'sku', item: 'SR1' }
            ],
            'dx_seda.dx_seda_ldy_retail_com': [
                { retailer: 'Magalu', status: 'normal', column_name: 'sku', item: 'SD1' }
            ],
            'dx_seda.dx_seda_tv_retail_com': [
                { retailer: 'Casas Bahia', status: 'corrected', column_name: 'sku', item: 'ST1' }
            ],
            'dx_sem.dx_sem_tv_retail_com': [
                { retailer: 'Liverpool', status: 'corrected', column_name: 'sku', item: 'MT1' }
            ],
            'dx_sem.dx_sem_ref_retail_com': [
                { retailer: 'Liverpool', status: 'corrected', column_name: 'sku', item: 'MR1' }
            ],
            'dx_sem.dx_sem_ldy_retail_com': [
                { retailer: 'Liverpool', status: 'corrected', column_name: 'sku', item: 'ML1' }
            ],
            'dx_seg.dx_seg_ref_retail_com': [
                ...['ref_capacity', 'sku'].flatMap(column_name =>
                    ['R1', 'R2', 'R3', 'R4'].map(item => ({
                        retailer: 'OTTO', status: 'normal', column_name, item
                    }))
                )
            ],
            'dx_seg.dx_seg_ldy_retail_com': [
                { retailer: 'Mediamarkt', status: 'normal', column_name: 'ldy_capacity', item: 'L1' },
                ...['L2', 'L3', 'L4', 'L5', 'L6'].map(item => ({
                    retailer: 'Mediamarkt', status: 'normal', column_name: 'ldy_loading_type', item
                })),
                ...['O1', 'O2', 'O3'].map(item => ({
                    retailer: 'OTTO', status: 'normal', column_name: 'ldy_loading_type', item
                })),
                { retailer: 'OTTO', status: 'normal', column_name: 'sku', item: 'O3' }
            ]
        },
        duplicate_check: {
            'dx_tse.dx_tse_ref_retail_com': [
                { retailer: 'Homepro', status: 'corrected', item: 'C', memo: '확인' }
            ],
            'dx_seg_ref_retail_com': [
                { retailer: 'Mediamarkt', status: 'corrected', item: 'G1', memo: '중복 삭제' }
            ]
        },
        format_check: {
            'dx_tse.dx_tse_tv_retail_com': [
                { retailer: 'Homepro', status: 'normal', column_name: 'savings', item: 'D', reason: '확인' }
            ],
            'dx_seg_tv_retail_com': [
                { retailer: 'Amazon', status: 'corrected', column_name: 'sku', item: 'G2' }
            ]
        },
        cross_field: {
            'dx_tse.dx_tse_tv_retail_com': [
                { retailer: 'Homepro', status: 'corrected', item: 'E', detail_code: 'price', rule_name: '가격 일치' }
            ],
            'public.ldy_retail_com': [
                { retailer: 'Lowes', status: 'corrected', item: 'L1', detail_code: 'price', rule_name: '가격 일치' }
            ],
            'dx_siel.dx_siel_ldy_retail_com': [
                { retailer: 'Flipkart', status: 'normal', item: 'SL1', detail_code: 'price', rule_name: '가격 일치' }
            ],
            'dx_seg.dx_seg_ref_retail_com': [
                { retailer: 'OTTO', status: 'normal', item: 'R1', detail_code: 'price', rule_name: '가격 일치' }
            ]
        }
    }
};

// The same retailer/item in SEA and SEM must remain separate in every section.
for (const type of ['null_check', 'format_check', 'duplicate_check', 'cross_field']) {
    for (const product of ['ref', 'ldy']) {
        for (const table of [`public.${product}_retail_com`, `dx_sem.dx_sem_${product}_retail_com`]) {
            const rows = reportData.grouped_details[type][table] || [];
            rows.push({ retailer: 'HomeDepot', status: 'corrected', item: 'HD1',
                column_name: 'sku', detail_code: 'price', rule_name: '가격 일치', memo: '중복 삭제' });
            reportData.grouped_details[type][table] = rows;
        }
    }
}

reportData.grouped_details.format_check['public.ref_retail_com'] = [
    ...(reportData.grouped_details.format_check['public.ref_retail_com'] || []),
    {retailer:'Lowes',status:'error',column_name:'pick_up_availability',item:'ERROR-1',reason:'HTML 수집 오류'}
];
reportData.grouped_details.null_check['dx_seuk.dx_seuk_tv_retail_com'] = [
    {retailer: 'Amazon', status: 'normal', column_name: 'star_rating', item: 'UK1'}
];
reportData.grouped_details.cross_field['dx_seuk.dx_seuk_tv_retail_com'] = [
    {retailer: 'Argos', status: 'corrected', column_name: 'savings', item: 'UK2'}
];
reportData.grouped_details.cross_field['dx_seib.dx_seib_tv_retail_com'] = [
    {retailer: 'carrefour', status: 'corrected', column_name: 'final_sku_price', item: 'ES1'}
];

const sandbox = {window: {}, L4: {CHECK_SECTION_NAMES: {}}};
vm.runInNewContext(source, sandbox);
const snapshot = sandbox.window.DXDailyContent.snapshot;
const {report, content} = snapshot(reportData);
const sellers = [...report.shops.values()];
const section = kind => report.sections.find(s => s.type === kind);
function find(kind, code, shop, product) {
    return [...section(kind).regions.get(code).groups.values()].find(g =>
        g.shop === shop && g.product === product);
}
for (const kind of ['null_check', 'format_check', 'duplicate_check', 'cross_field']) {
    for (const p of ['REF', 'LDY']) {
        for (const country of ['SEA', 'SEM']) {
            assert.equal(find(kind, country, 'HomeDepot', p).corrected, 1);
        }
    }
}
assert.equal(report.error, 1);
assert.equal(find('format_check', 'SEA', 'Lowes', 'REF').error, 1);
for (const name of ['HTML 수집 오류', 'pick_up_availability', '오류 확정 1건', 'TSE · HomePro TV',
    'TSE · HomePro REF', 'TSE · HomePro LDY', 'SEA · Bestbuy REF', 'SEA · Lowes REF', 'SEA · Lowes LDY',
    'SIEL · Amazon REF', 'SIEL · Flipkart LDY', 'SEDA · Magalu LDY', 'SEDA · Casas Bahia TV',
    'SEM · Liverpool TV', 'SEM · Liverpool REF', 'SEM · Liverpool LDY',
    'SEG · OTTO REF', 'SEG · MediaMarkt LDY', 'SEG · Amazon TV', 'SEUK · Argos TV', 'SEIB · Carrefour TV',
    'Carrefour TV　크로스필드 미검수 2건', 'Walmart TV 크로스필드</b><p>이상 1건 · 확인 필요 0건']) {
    assert(content.includes(name), name);
}
assert(!/판매처별 추가 검증 현황|SEIB Carrefour TV 검수 현황|SEM TV 신규 판매처 크로스필드 현황|dr-observations/.test(content));
assert(!sellers.some(g => ['Lazada','PowerBuy',"Sam's Club",'Walmart'].includes(g.shop)));
assert(!/dx_seg|dx_tse|dx_seda|dx_siel|dx_seuk|dx_sem|public\.|ERROR-1|중복 삭제/.test(content));
assert.equal(find('null_check','SEG','OTTO','REF').normal,8);
assert.equal(find('null_check','SEG','MediaMarkt','LDY').normal,6);
assert.equal(find('null_check','SEG','OTTO','LDY').normal,4);
assert.equal(find('null_check','SEDA','Magalu','LDY').normal,1);
assert.equal(find('null_check','SEDA','Casas Bahia','TV').corrected,1);
assert.equal(find('null_check','SEUK','Amazon','TV').normal,1);
assert.equal(find('cross_field','SEG','OTTO','REF').normal,1);
assert.equal(find('cross_field','SEUK','Argos','TV').corrected,1);
assert.equal(find('cross_field','SEIB','Carrefour','TV').corrected,1);
assert.equal(find('format_check','SEG','Amazon','TV').corrected,1);
assert.equal(find('duplicate_check','SEG','MediaMarkt','REF').corrected,1);
assert.equal(snapshot({date: reportData.date}), null);
assert.equal(snapshot({
    date: reportData.date,
    sem_tv_observation: {retailers: [{retailer: 'Walmart', received: 3, checked: 3, failed: 0}]}
}), null);
const result = snapshot({
    date: reportData.date, source_dates: {SEM: '2026-08-10'},
    grouped_details: {null_check: {
        'dx_sem.dx_sem_ldy_retail_com': [
            {retailer: 'Coppel', column_name: 'ldy_capacity', status: 'corrected', count: 21},
            ...['수집 대상 제품 아님', '상품페이지 내 항목 부재'].map(reason => ({
                retailer: 'Coppel', column_name:'ldy_capacity', status: 'normal', reason, auto_applied: true, count: 9
            }))
        ],
        'public.ldy_dryer_retail': [
            {retailer:'Costco', column_name:'sku', status:'normal', reason:'<b>test</b>', count: 3, item:'SECRET'}
        ]
    }}
});
assert.equal(result.report.total,42);
assert.equal(result.report.normal,3);
assert.equal(result.report.auto,18);
assert.equal(result.report.corrected,21);
assert(result.content.includes('수집일 2026-08-10'));
assert(result.content.includes('SEA · Costco LDY_DRYER'));
assert(result.content.includes('SEM · Coppel LDY　39건'));
assert(result.content.includes('상품페이지 내 항목 부재 · 9건'));
assert(result.content.includes('수동 정상 확인 사유 <small>3건</small>'));
assert(result.content.includes('자동 정상 확인 사유 <small>18건</small>'));
assert(result.content.includes('&lt;b&gt;test&lt;/b&gt;'));
assert(!result.content.includes('SECRET'));
assert(!result.content.includes('21건을 수정하고 18건은'));
console.log('PASS: Layer 4 retailer grouping, observations, exclusions, counts, reasons and escaping.');
