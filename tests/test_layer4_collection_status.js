const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const source = fs.readFileSync(
    path.join(
        __dirname,
        '..',
        'apps',
        'dx',
        'dx_layer4',
        'static',
        'dx_layer4',
        'js',
        'collection_status.js'
    ),
    'utf8'
);

const layer1Data = {
    checks: [{
        check_type: 'retail',
        name: 'Retail',
        is_target_date: true,
        categories: [{
            name: 'TV',
            expected: 900,
            total: 879
        }]
    }, {
        check_type: 'youtube',
        name: 'Consumer (YouTube)',
        is_target_date: true,
        inspection_date: '2026-07-29',
        source_date: '2026-07-28',
        offset_days: -1,
        categories: [{
            name: 'HHP',
            expected_country_count: 10,
            completed_country_count: 10,
            expected: 240,
            log_count: 240,
            video_count: 841,
            comment_count: 40938
        }]
    }]
};

const emailReportData = {
    success: true,
    complete: true,
    date: '2026-07-29',
    inspection_date: '2026-07-29',
    sources: [{
        key: 'sea_tv',
        country: 'SEA',
        product: 'TV',
        label: 'SEA TV 수집 데이터',
        table_name: 'public.tv_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-28',
        offset_days: -1,
        total_count: 879,
        main_count: 750,
        bsr_count: 100,
        column_order: [
            'item', 'sku', 'sku_popularity', 'promotion_position',
            'promotion_type', 'trend_rank',
            'number_of_ppl_purchased_yesterday',
            'number_of_ppl_added_to_carts', 'discount_type',
            'delivery_availability', 'sku_status', 'offer',
            'retailer_sku_name_similar'
        ],
        retailers: [{
            retailer: 'Amazon',
            total_count: 248,
            main_count: 220,
            bsr_count: 80,
            redirect_true_count: 2,
            columns: [
                { column: 'item', total_count: 248, null_count: 0 },
                { column: 'sku', total_count: 248, null_count: 2 },
                { column: 'sku_popularity', total_count: 248, null_count: 3 },
                { column: 'discount_type', total_count: 248, null_count: 7 },
                { column: 'delivery_availability', total_count: 248, null_count: 8 }
            ]
        }, {
            retailer: 'Bestbuy',
            total_count: 315,
            main_count: 300,
            bsr_count: 20,
            redirect_true_count: 0,
            columns: [
                { column: 'item', total_count: 315, null_count: 0 },
                { column: 'sku', total_count: 315, null_count: 3 },
                { column: 'promotion_position', total_count: 16, null_count: 0 },
                { column: 'promotion_type', total_count: 16, null_count: 1 },
                { column: 'trend_rank', total_count: 10, null_count: 0 },
                { column: 'sku_status', total_count: 315, null_count: 9 }
            ]
        }, {
            retailer: 'Walmart',
            total_count: 316,
            main_count: 230,
            bsr_count: 0,
            redirect_true_count: 0,
            columns: [
                { column: 'item', total_count: 316, null_count: 0 },
                { column: 'sku', total_count: 316, null_count: 4 },
                { column: 'sku_popularity', total_count: 316, null_count: 4 },
                {
                    column: 'number_of_ppl_purchased_yesterday',
                    total_count: 316,
                    null_count: 5
                },
                {
                    column: 'number_of_ppl_added_to_carts',
                    total_count: 316,
                    null_count: 6
                },
                { column: 'offer', total_count: 316, null_count: 10 },
                { column: 'retailer_sku_name_similar', total_count: 316, null_count: 11 }
            ]
        }]
    }, {
        key: 'sea_ref',
        country: 'SEA',
        product: 'REF',
        label: 'SEA REF 수집 데이터',
        table_name: 'public.ref_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-28',
        offset_days: -1,
        total_count: 690,
        main_count: 600,
        bsr_count: 100,
        column_order: ['sku', 'bsr_rank', 'offer', 'ref_capacity', 'item'],
        retailers: [{
            retailer: 'Bestbuy',
            total_count: 390,
            collected_count: 390,
            main_count: 300,
            bsr_count: 100,
            has_data: true,
            columns: [
                { column: 'sku', total_count: 390, null_count: 0 },
                {
                    column: 'bsr_rank',
                    total_count: 100,
                    null_count: 0,
                    remark: 'BSR page count'
                },
                { column: 'ref_capacity', total_count: 390, null_count: 3 },
                { column: 'item', total_count: 390, null_count: 0 }
            ]
        }, {
            retailer: 'Lowes',
            total_count: 300,
            collected_count: 300,
            main_count: 300,
            bsr_count: 0,
            has_data: true,
            columns: [
                { column: 'sku', total_count: 300, null_count: 1 },
                { column: 'offer', total_count: 300, null_count: 5 },
                { column: 'ref_capacity', total_count: 300, null_count: 2 },
                { column: 'item', total_count: 300, null_count: 0 }
            ]
        }]
    }, {
        key: 'seda_tv',
        country: 'SEDA',
        product: 'TV',
        label: 'SEDA TV 수집 데이터',
        table_name: 'dx_seda.dx_seda_tv_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-28',
        offset_days: -1,
        total_count: 546,
        main_count: 500,
        bsr_count: 90,
        column_order: ['screen_size'],
        retailers: [{
            retailer: 'Magalu',
            main_count: 200,
            bsr_count: 38,
            columns: [{ column: 'screen_size', total_count: 238, null_count: 3 }]
        }]
    }, {
        key: 'seg_tv',
        country: 'SEG',
        product: 'TV',
        label: 'SEG TV 수집 데이터',
        table_name: 'dx_seg.dx_seg_tv_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-29',
        offset_days: 0,
        total_count: 935,
        main_count: 900,
        bsr_count: 100,
        column_order: ['screen_size'],
        retailers: []
    }, {
        key: 'siel_tv',
        country: 'SIEL',
        product: 'TV',
        label: 'SIEL TV 수집 데이터',
        table_name: 'dx_siel.dx_siel_tv_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-29',
        offset_days: 0,
        total_count: 602,
        main_count: 600,
        bsr_count: 100,
        column_order: ['screen_size'],
        retailers: []
    }, {
        key: 'tse_ldy',
        country: 'TSE',
        product: 'LDY',
        label: 'TSE LDY 수집 데이터',
        table_name: 'dx_tse.dx_tse_ldy_retail_com',
        inspection_date: '2026-07-29',
        source_date: '2026-07-29',
        offset_days: 0,
        total_count: 287,
        main_count: 250,
        bsr_count: 80,
        column_order: ['ldy_capacity'],
        retailers: [{
            retailer: 'Homepro',
            main_count: 250,
            bsr_count: 80,
            columns: [{ column: 'ldy_capacity', total_count: 287, null_count: 6 }]
        }]
    }],
    errors: []
};

function response(data) {
    return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(data)
    });
}

class FixedDate extends Date {
    constructor(...args) {
        super(...(args.length > 0 ? args : ['2026-07-29T12:00:00']));
    }
}

function loadPage(
    search,
    statsData = layer1Data,
    collectionData = { success: true, retailers: [] },
    integratedEmailData = emailReportData
) {
    const requests = [];
    const listeners = {};
    const selectedDate = { value: '2026-07-29' };
    const elements = {
        'cs-daily-container': { innerHTML: '' },
        'cs-container': { innerHTML: '' },
        'cs-email-container': { innerHTML: '' },
        'email-send-btn': {
            textContent: '',
            title: '',
            disabled: false,
            addEventListener: (type, handler) => {
                listeners['email-send-btn:' + type] = handler;
            }
        },
        'email-copy-btn': {
            addEventListener: (type, handler) => {
                listeners['email-copy-btn:' + type] = handler;
            }
        },
        'email-preview-content': {
            innerHTML: '<div>email body</div>',
            querySelector: selector => selector === '.email-subject'
                ? { textContent: 'monitoring subject' }
                : null
        }
    };
    const L4 = {
        _sectionInit: {},
        _sectionHandler: {},
        escapeHtml: value => String(value),
        formatNumber: value => String(value)
    };
    const context = {
        console: {
            log: () => {},
            warn: () => {},
            error: () => {}
        },
        Promise,
        Date: FixedDate,
        URLSearchParams,
        setTimeout,
        clearTimeout,
        L4,
        getSelectedDate: () => selectedDate.value,
        showToast: () => {},
        showConfirm: () => Promise.resolve(true),
        fetch: (url, options) => {
            requests.push({ url, options });
            if (url.startsWith('/dx/layer1/api/stats/')) {
                return typeof statsData === 'function' ? statsData(url) : response(statsData);
            }
            if (url.includes('email-check')) {
                return response({ count: 0 });
            }
            if (url.includes('email-report-data')) {
                return response(integratedEmailData);
            }
            if (url.startsWith('/dx/layer4/api/collection-status/')) {
                if (typeof collectionData === 'function') return collectionData(url);
                if (collectionData.byCategory) {
                    const category = new URL('http://test' + url).searchParams.get('category');
                    return response(collectionData.byCategory[category] || { success: true, retailers: [] });
                }
                return response(collectionData);
            }
            return response({});
        },
        document: {
            cookie: '',
            getElementById: id => elements[id] || null,
            addEventListener: (type, handler) => {
                if (type === 'DOMContentLoaded') handler();
            },
            querySelectorAll: () => [],
            querySelector: () => null
        },
        window: {
            location: { search },
            getSelection: () => ({
                removeAllRanges: () => {},
                addRange: () => {}
            })
        }
    };
    vm.createContext(context);
    vm.runInContext(source, context);
    return { L4, elements, requests, listeners, selectedDate };
}

async function flushPromises() {
    await Promise.resolve();
    await new Promise(resolve => setTimeout(resolve, 0));
}

async function run() {
    const email = loadPage('?focus=' + encodeURIComponent('이메일 보고'));
    email.L4._sectionHandler.collection_status();
    await flushPromises();

    const emailHtml = email.elements['cs-email-container'].innerHTML;
    assert(!emailHtml.includes('YouTube 국가 실행 (HHP)'));
    assert(!emailHtml.includes('YouTube 완료 키워드 작업 (HHP)'));
    assert(emailHtml.includes('YouTube 영상 데이터 (HHP)'));
    assert(!emailHtml.includes('YouTube 댓글 데이터 (HHP)'));
    assert(!emailHtml.includes('youtube_country_collection_runs'));
    assert(emailHtml.includes('RAW_EXT_YOUTUBE_VIDEOS_VIEW'));
    assert(!emailHtml.includes('>youtube_videos</td>'));
    assert(!emailHtml.includes('youtube_comments'));
    assert(emailHtml.includes('>841</td>'));
    assert(!emailHtml.includes('예상건수'));
    assert(!emailHtml.includes('예상 건수'));
    assert(!emailHtml.includes('필터링 기준'));
    assert(emailHtml.includes('<tr><th colspan="4">합 계</th><th>4780</th></tr>'));
    assert(emailHtml.includes(
        'SEA·YouTube·SEDA: 전날(D-1) / SEG·SIEL·TSE: 금일(D)'
    ));
    assert(!emailHtml.includes('거래선 TV 제품 정보 / 감성점수'));
    const emailDailyTable = emailHtml.match(
        /<table class="e"[^>]*>[\s\S]*?<\/table>/
    )[0];
    assert(!emailDailyTable.includes('main_rank'));
    assert(!emailDailyTable.includes('bsr_rank'));
    assert.strictEqual(
        (emailDailyTable.match(/RAW_EXT_TV_RETAIL_COM_VIEW/g) || []).length,
        1
    );
    assert.strictEqual(
        (emailDailyTable.match(/RAW_EXT_REF_RETAIL_COM_VIEW/g) || []).length,
        1
    );
    assert.strictEqual(
        (emailDailyTable.match(/RAW_EXT_LDY_RETAIL_COM_VIEW/g) || []).length,
        1
    );
    assert(emailDailyTable.includes(
        '<td rowspan="4" align="center" valign="middle">RAW_EXT_TV_RETAIL_COM_VIEW</td>'
    ));
    assert(emailDailyTable.includes(
        '<td rowspan="4" align="center" valign="middle">TV 수집 데이터</td>'
    ));
    assert(emailDailyTable.includes(
        '<td rowspan="1" align="center" valign="middle" style="border-top:2px solid #1f4e78;">RAW_EXT_REF_RETAIL_COM_VIEW</td>'
    ));
    assert(emailDailyTable.includes(
        '<td rowspan="1" align="center" valign="middle" style="border-top:2px solid #1f4e78;">REF 수집 데이터</td>'
    ));
    assert(emailDailyTable.includes(
        '<td rowspan="1" align="center" valign="middle" style="border-top:2px solid #1f4e78;">RAW_EXT_LDY_RETAIL_COM_VIEW</td>'
    ));
    assert(emailDailyTable.includes(
        '<td rowspan="1" align="center" valign="middle" style="border-top:2px solid #1f4e78;">LDY 수집 데이터</td>'
    ));
    const dailyCategories = Array.from(
        emailDailyTable.matchAll(/<tr><td align="center"[^>]*>\d+<\/td><td align="center"[^>]*>([^<]+)<\/td>/g),
        match => match[1]
    );
    assert.deepStrictEqual(
        dailyCategories,
        ['SEA', 'SEG', 'SIEL', 'SEDA', 'SEA', 'TSE', 'Consumer']
    );
    assert(emailDailyTable.indexOf('LDY 수집 데이터')
        < emailDailyTable.indexOf('YouTube 영상 데이터 (HHP)'));
    assert.deepStrictEqual(
        Array.from(
            emailDailyTable.matchAll(/<tr><td align="center"[^>]*>(\d+)<\/td>/g),
            match => Number(match[1])
        ),
        [1, 2, 3, 4, 5, 6, 7]
    );
    assert.strictEqual(
        (emailDailyTable.match(/border-top:2px solid #1f4e78;/g) || []).length,
        15
    );
    const dividerRows = Array.from(
        emailDailyTable.matchAll(/<tr><td align="center" style="border-top:2px solid #1f4e78;">(\d+)<\/td>/g),
        match => Number(match[1])
    );
    assert.deepStrictEqual(dividerRows, [5, 6, 7]);
    assert(!emailDailyTable.includes(
        '<tr><th colspan="4" style="border-top:2px solid #1f4e78;">합 계</th>'
    ));
    assert.strictEqual(
        (emailDailyTable.match(/2026\.07\.28 \(D-1\)/g) || []).length,
        0
    );
    assert.strictEqual(
        (emailDailyTable.match(/2026\.07\.29 \(D\)/g) || []).length,
        0
    );
    assert(emailHtml.includes(
        'SEA - REF · 데이터일 2026.07.28 (D-1)'
    ));
    assert(emailHtml.includes(
        'TSE - LDY · 데이터일 2026.07.29 (D)'
    ));
    const seaTvStart = emailHtml.indexOf('<div class="et">SEA - TV');
    const seaTvEnd = emailHtml.indexOf('<div class="et">SEA - REF', seaTvStart);
    const seaTvTables = Array.from(
        emailHtml.slice(seaTvStart, seaTvEnd).matchAll(/<table[\s\S]*?<\/table>/g),
        match => match[0]
    );
    assert.strictEqual(seaTvTables.length, 2);
    const seaTvRankTable = seaTvTables[0];
    const seaTvMissingTable = seaTvTables[1];
    assert(seaTvRankTable.includes('style="table-layout:fixed;"'));
    assert(seaTvRankTable.includes(
        '<colgroup><col style="width:100px;"><col><col><col></colgroup>'
    ));
    assert(seaTvRankTable.includes(
        '<th>구분</th><th>Amazon</th><th>Bestbuy</th><th>Walmart</th>'
    ));
    assert(seaTvRankTable.includes(
        '<tr><th>main_rank</th><td>220</td><td>300</td><td>230</td></tr>'
    ));
    assert(seaTvRankTable.includes(
        '<tr><th>bsr_rank</th><td>80</td><td>20</td><td>0</td></tr>'
    ));
    function seaTvMissingRow(columnName) {
        const row = seaTvMissingTable.match(
            new RegExp('<tr><td[^>]*>' + columnName + '<\\/td>([\\s\\S]*?)<\\/tr>')
        );
        assert(row);
        return row[1];
    }
    const skuRow = seaTvMissingRow('sku');
    [
        [248, 2], [315, 3], [316, 4]
    ].forEach(function(expected) {
        assert(skuRow.includes(
            '<td align="center">' + expected[0] + '</td>'
            + '<td align="center">' + expected[1] + '</td>'
        ));
    });
    assert.strictEqual((skuRow.match(/>-<\/td>/g) || []).length, 0);
    const skuPopularityRow = seaTvMissingRow('sku_popularity');
    assert(skuPopularityRow.includes(
        '<td align="center">248</td><td align="center">3</td>'
    ));
    assert(skuPopularityRow.includes(
        '<td align="center">316</td><td align="center">4</td>'
    ));
    assert.strictEqual((skuPopularityRow.match(/>-<\/td>/g) || []).length, 2);
    [
        ['promotion_position', 16, 0],
        ['promotion_type', 16, 1],
        ['trend_rank', 10, 0]
    ].forEach(function(expected) {
        const row = seaTvMissingRow(expected[0]);
        assert(row.includes(
            '<td align="center">' + expected[1] + '</td>'
            + '<td align="center">' + expected[2] + '</td>'
        ));
        assert.strictEqual((row.match(/>-<\/td>/g) || []).length, 4);
    });
    [
        ['discount_type', 248, 7],
        ['delivery_availability', 248, 8],
        ['sku_status', 315, 9],
        ['offer', 316, 10],
        ['retailer_sku_name_similar', 316, 11]
    ].forEach(function(expected) {
        const row = seaTvMissingRow(expected[0]);
        assert(row.includes(
            '<td align="center">' + expected[1] + '</td>'
            + '<td align="center">' + expected[2] + '</td>'
        ));
        assert.strictEqual((row.match(/>-<\/td>/g) || []).length, 4);
    });
    [
        ['number_of_ppl_purchased_yesterday', 5],
        ['number_of_ppl_added_to_carts', 6]
    ].forEach(function(expected) {
        const row = seaTvMissingRow(expected[0]);
        assert(row.includes(
            '<td align="center">316</td>'
            + '<td align="center">' + expected[1] + '</td>'
        ));
        assert.strictEqual((row.match(/>-<\/td>/g) || []).length, 4);
    });
    assert(!emailDailyTable.includes('국가 공통'));
    assert(!emailDailyTable.includes('한 번만 표시'));
    assert(!emailDailyTable.includes('public.tv_retail_com'));
    assert(!emailDailyTable.includes('dx_tse.dx_tse_ldy_retail_com'));
    assert.strictEqual((emailDailyTable.match(/TV 수집 데이터/g) || []).length, 1);
    assert.strictEqual((emailDailyTable.match(/REF 수집 데이터/g) || []).length, 1);
    assert.strictEqual((emailDailyTable.match(/LDY 수집 데이터/g) || []).length, 1);
    assert(!emailHtml.includes('SEA TV 수집 데이터'));
    assert(!emailHtml.includes('SEA REF 수집 데이터'));
    assert(!emailHtml.includes('SEDA TV 수집 데이터'));
    assert(!emailHtml.includes('SEG TV 수집 데이터'));
    assert(!emailHtml.includes('SIEL TV 수집 데이터'));
    assert(!emailHtml.includes('TSE LDY 수집 데이터'));
    assert(!emailHtml.includes('>bsr_rank</td>'));
    assert(!emailHtml.includes('BSR page count'));
    assert(emailHtml.includes('cellpadding="6"'));
    assert(!emailHtml.includes('cellpadding="5"'));
    assert(emailHtml.includes(
        '.e td,.e th{border:1px solid #ccc;padding:6px;text-align:center}'
    ));
    assert(emailHtml.includes('SEA - REF'));
    assert(emailHtml.includes('SEDA - TV'));
    assert(emailHtml.includes('TSE - LDY'));
    const homeproOnlyTseTable = emailHtml.match(
        /<div class="et">TSE - LDY[^<]*<\/div>(<table[\s\S]*?<\/table>)/
    )[1];
    assert(homeproOnlyTseTable.includes('>Homepro</th>'));
    assert(!homeproOnlyTseTable.includes('>Lotuss</th>'));
    assert(emailHtml.includes('redirect'));
    assert(emailHtml.includes('Amazon redirect=TRUE 건수'));
    assert(emailHtml.includes('>2</td>'));
    const seaRefStart = emailHtml.indexOf('<div class="et">SEA - REF');
    const seaRefEnd = emailHtml.indexOf('<div class="et">SEDA - TV', seaRefStart);
    const seaRefTables = Array.from(
        emailHtml.slice(seaRefStart, seaRefEnd).matchAll(/<table[\s\S]*?<\/table>/g),
        match => match[0]
    );
    assert.strictEqual(seaRefTables.length, 2);
    const seaRefRankTable = seaRefTables[0];
    const seaRefTable = seaRefTables[1];
    assert(seaRefRankTable.includes(
        '<colgroup><col style="width:100px;"><col><col></colgroup>'
    ));
    assert(seaRefRankTable.includes(
        '<th>구분</th><th>Bestbuy</th><th>Lowes</th>'
    ));
    assert(seaRefRankTable.includes(
        '<tr><th>main_rank</th><td>300</td><td>300</td></tr>'
    ));
    assert(seaRefRankTable.includes(
        '<tr><th>bsr_rank</th><td>100</td><td>0</td></tr>'
    ));
    assert(seaRefTable.indexOf('>item</td>') < seaRefTable.indexOf('>sku</td>'));
    assert(seaRefTable.indexOf('>sku</td>') < seaRefTable.indexOf('>offer</td>'));
    assert(seaRefTable.indexOf('>offer</td>') < seaRefTable.indexOf('>ref_capacity</td>'));
    const itemRow = seaRefTable.match(/<tr><td[^>]*>item<\/td>([\s\S]*?)<\/tr>/);
    assert(itemRow);
    assert(itemRow[1].includes('>390</td><td align="center">0</td>'));
    assert(itemRow[1].includes('>300</td><td align="center">0</td>'));
    assert.strictEqual(
        (emailHtml.match(/<th class="ec" width="250" rowspan="2">수집항목<\/th>/g) || []).length,
        4
    );
    assert.strictEqual(
        (emailHtml.match(/<th rowspan="2">비고<\/th>/g) || []).length,
        4
    );
    const offerRow = seaRefTable.match(/<tr><td[^>]*>offer<\/td>([\s\S]*?)<\/tr>/);
    assert(offerRow);
    assert.strictEqual((offerRow[1].match(/>-<\/td>/g) || []).length, 2);

    const sielEmailData = {
        success: true,
        complete: true,
        date: '2026-07-29',
        inspection_date: '2026-07-29',
        sources: ['TV', 'REF', 'LDY'].map(function(product, index) {
            return {
                key: 'siel_' + product.toLowerCase(),
                country: 'SIEL',
                product: product,
                table_name: 'dx_siel.dx_siel_' + product.toLowerCase() + '_retail_com',
                inspection_date: '2026-07-29',
                source_date: '2026-07-29',
                offset_days: 0,
                total_count: 605 + index,
                main_count: 600,
                bsr_count: 100,
                column_order: ['item'],
                retailers: [{
                    retailer: 'Amazon',
                    total_count: 305,
                    main_count: 300,
                    bsr_count: 100,
                    redirect_true_count: 5 + index,
                    columns: [{ column: 'item', total_count: 305, null_count: 0 }]
                }, {
                    retailer: 'Flipkart',
                    total_count: 300,
                    main_count: 300,
                    bsr_count: 0,
                    columns: [{ column: 'item', total_count: 300, null_count: 0 }]
                }]
            };
        }),
        errors: []
    };
    const sielEmail = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        layer1Data,
        { success: true, retailers: [] },
        sielEmailData
    );
    sielEmail.L4._sectionHandler.collection_status();
    await flushPromises();
    const sielHtml = sielEmail.elements['cs-email-container'].innerHTML;
    ['TV', 'REF', 'LDY'].forEach(function(product, index) {
        const sectionStart = sielHtml.indexOf(
            '<div class="et">SIEL - ' + product
        );
        const nextProduct = ['REF', 'LDY'][index];
        const sectionEnd = nextProduct
            ? sielHtml.indexOf('<div class="et">SIEL - ' + nextProduct, sectionStart)
            : sielHtml.indexOf('<br>감사합니다.', sectionStart);
        const sectionTables = Array.from(
            sielHtml.slice(sectionStart, sectionEnd).matchAll(/<table[\s\S]*?<\/table>/g),
            match => match[0]
        );
        assert.strictEqual(sectionTables.length, 2);
        const redirectRow = sectionTables[1].match(
            /<tr><td[^>]*>redirect<\/td>([\s\S]*?)<\/tr>/
        );
        assert(redirectRow);
        assert(redirectRow[1].includes(
            '<td align="center">' + (5 + index) + '</td><td align="center">0</td>'
        ));
        assert.strictEqual((redirectRow[1].match(/>-<\/td>/g) || []).length, 2);
        assert(redirectRow[1].includes('Amazon redirect=TRUE 건수'));
    });

    // Unsupported fields retain a dash row even with no metric for any retailer.
    for (const [country, products, retailer, field] of [
        ['SEG', ['TV', 'REF', 'LDY'], 'OTTO', 'summarized_review_content'],
        ['SIEL', ['TV', 'REF', 'LDY'], 'Amazon', 'fastest_delivery'],
        ['SEA', ['REF', 'LDY'], 'Lowes', 'available_quantity_for_purchase_fastdelivery']
    ]) {
        for (const product of products) {
            const report = {
                ...emailReportData,
                sources: [{
                    ...emailReportData.sources[0],
                    key: country.toLowerCase() + '_' + product.toLowerCase(),
                    country, product,
                    column_order: ['item', field],
                    retailers: [{
                        retailer, total_count: 300, main_count: 300, bsr_count: 100,
                        columns: [{ column: 'item', total_count: 300, null_count: 0 }]
                    }]
                }]
            };
            const page = loadPage('?focus=' + encodeURIComponent('이메일 보고'),
                layer1Data, { success: true, retailers: [] }, report);
            page.L4._sectionHandler.collection_status();
            await flushPromises();
            const html = page.elements['cs-email-container'].innerHTML;
            const row = html.match(new RegExp(
                '<tr><td[^>]*>' + field + '</td>([\\s\\S]*?)</tr>'
            ));
            assert(row, country + ' ' + product + ' ' + field);
            assert(row[1].includes('<td align="center">-</td><td align="center">-</td>'));
        }
    }

    for (const [product, productType] of [
        ['REF', 'ref_refrigerator_type'], ['LDY', 'ldy_loading_type']
    ]) {
        const fields = ['original_sku_price', 'savings', productType];
        const report = {
            ...emailReportData,
            sources: [{
                ...emailReportData.sources[0],
                key: 'sea_' + product.toLowerCase(), product,
                column_order: fields,
                retailers: [{
                    retailer: 'HomeDepot', total_count: 300, main_count: 300, bsr_count: 100,
                    columns: fields.map((column, index) => ({
                        column, total_count: 300, null_count: index * 3
                    }))
                }]
            }]
        };
        const page = loadPage('?focus=' + encodeURIComponent('이메일 보고'),
            layer1Data, { success: true, retailers: [] }, report);
        page.L4._sectionHandler.collection_status();
        await flushPromises();
        const html = page.elements['cs-email-container'].innerHTML;
        fields.forEach((field, index) => {
            const row = html.match(new RegExp(
                '<tr><td[^>]*>' + field + '</td>([\\s\\S]*?)</tr>'
            ));
            assert(row);
            assert(row[1].includes('<td align="center">300</td><td align="center">'
                + index * 3 + '</td>'));
            assert(!row[1].includes('>-</td>'));
        });
    }

    const lotussEmailData = JSON.parse(JSON.stringify(emailReportData));
    const lotussLdy = lotussEmailData.sources.find(source => source.key === 'tse_ldy');
    lotussLdy.total_count = 326;
    lotussLdy.column_order = [
        'count_of_reviews', 'star_rating', 'count_of_star_ratings',
        'original_sku_price', 'savings', 'ldy_loading_type',
        'ldy_capacity', 'bsr_rank'
    ];
    lotussLdy.retailers = [{
        retailer: 'Homepro',
        total_count: 287,
        main_count: 211,
        bsr_count: 80,
        columns: [
            { column: 'count_of_reviews', total_count: 287, null_count: 0 },
            { column: 'star_rating', total_count: 287, null_count: 0 },
            { column: 'count_of_star_ratings', total_count: 287, null_count: 0 },
            { column: 'original_sku_price', total_count: 287, null_count: 30 },
            { column: 'savings', total_count: 287, null_count: 30 },
            { column: 'ldy_loading_type', total_count: 287, null_count: 4 },
            { column: 'ldy_capacity', total_count: 287, null_count: 0 },
            { column: 'bsr_rank', total_count: 100, null_count: 0 }
        ]
    }, {
        retailer: 'Lotuss',
        total_count: 39,
        main_count: 39,
        bsr_count: 0,
        columns: [
            { column: 'ldy_loading_type', total_count: 39, null_count: 20 },
            { column: 'ldy_capacity', total_count: 39, null_count: 0 }
        ]
    }];
    const lotussEmail = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        layer1Data,
        { success: true, retailers: [] },
        lotussEmailData
    );
    lotussEmail.L4._sectionHandler.collection_status();
    await flushPromises();
    const lotussHtml = lotussEmail.elements['cs-email-container'].innerHTML;
    const lotussStart = lotussHtml.indexOf('<div class="et">TSE - LDY');
    const lotussEnd = lotussHtml.indexOf('<br>감사합니다.', lotussStart);
    const lotussTables = Array.from(
        lotussHtml.slice(lotussStart, lotussEnd).matchAll(/<table[\s\S]*?<\/table>/g),
        match => match[0]
    );
    assert.strictEqual(lotussTables.length, 2);
    const lotussRankTable = lotussTables[0];
    const lotussTable = lotussTables[1];
    assert(lotussRankTable.includes(
        '<th>구분</th><th>Homepro</th><th>Lotuss</th>'
    ));
    assert(lotussRankTable.includes(
        '<tr><th>main_rank</th><td>211</td><td>39</td></tr>'
    ));
    assert(lotussTable.indexOf('>Homepro</th>') < lotussTable.indexOf('>Lotuss</th>'));
    ['count_of_reviews', 'star_rating', 'count_of_star_ratings',
        'original_sku_price', 'savings'].forEach(function(columnName) {
        const row = lotussTable.match(
            new RegExp('<tr><td[^>]*>' + columnName + '<\\/td>([\\s\\S]*?)<\\/tr>')
        );
        assert(row);
        assert(row[1].includes('<td align="center">-</td><td align="center">-</td>'));
    });
    const loadingTypeRow = lotussTable.match(
        /<tr><td[^>]*>ldy_loading_type<\/td>([\s\S]*?)<\/tr>/
    );
    assert(loadingTypeRow);
    assert(loadingTypeRow[1].includes(
        '<td align="center">39</td><td align="center">20</td>'
    ));
    assert(!lotussTable.includes('>bsr_rank</td>'));
    assert(lotussHtml.includes('>326</td>'));
    assert.strictEqual(email.elements['email-send-btn'].disabled, false);
    assert(email.requests.some(request => request.url ===
        '/dx/layer4/api/collection-status/email-report-data/?date=2026-07-29'
    ));
    assert(!email.requests.some(request => request.url.includes('category=tv')));

    const semEmailData = {
        success: true,
        complete: true,
        date: '2026-07-29',
        inspection_date: '2026-07-29',
        sources: [{
            key: 'sem_tv',
            country: 'SEM',
            product: 'TV',
            table_name: 'dx_sem.dx_sem_tv_retail_com',
            inspection_date: '2026-07-29',
            source_date: '2026-07-29',
            offset_days: 0,
            total_count: 637,
            main_count: 637,
            bsr_count: 0,
            column_order: [
                'item', 'sku', 'retailer_sku_name', 'screen_size',
                'final_sku_price', 'original_sku_price', 'savings',
                'product_url', 'star_rating', 'count_of_star_ratings',
                'count_of_reviews'
            ],
            retailers: [{
                retailer: 'Liverpool',
                total_count: 637,
                main_count: 637,
                bsr_count: 0,
                columns: [
                    { column: 'item', total_count: 637, null_count: 0 },
                    { column: 'sku', total_count: 637, null_count: 0 },
                    { column: 'retailer_sku_name', total_count: 637, null_count: 0 },
                    { column: 'screen_size', total_count: 637, null_count: 0 },
                    { column: 'final_sku_price', total_count: 637, null_count: 0 },
                    { column: 'original_sku_price', total_count: 637, null_count: 11 },
                    { column: 'savings', total_count: 637, null_count: 637 },
                    { column: 'product_url', total_count: 637, null_count: 0 },
                    { column: 'star_rating', total_count: 637, null_count: 20 },
                    { column: 'count_of_star_ratings', total_count: 637, null_count: 20 },
                    { column: 'count_of_reviews', total_count: 637, null_count: 20 }
                ]
            }]
        }],
        errors: []
    };
    const semEmail = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        layer1Data,
        { success: true, retailers: [] },
        semEmailData
    );
    semEmail.L4._sectionHandler.collection_status();
    await flushPromises();
    const semHtml = semEmail.elements['cs-email-container'].innerHTML;
    const semStart = semHtml.indexOf('<div class="et">SEM - TV');
    const semEnd = semHtml.indexOf('<br>감사합니다.', semStart);
    const semTables = Array.from(
        semHtml.slice(semStart, semEnd).matchAll(/<table[\s\S]*?<\/table>/g),
        match => match[0]
    );
    assert.strictEqual(semTables.length, 2);
    const semMissingTable = semTables[1];
    [
        'item', 'sku', 'retailer_sku_name', 'screen_size',
        'final_sku_price', 'original_sku_price', 'savings', 'product_url',
        'star_rating', 'count_of_star_ratings', 'count_of_reviews'
    ].forEach(columnName => assert(semMissingTable.includes('>' + columnName + '</td>')));
    const semSavingsRow = semMissingTable.match(
        /<tr><td[^>]*>savings<\/td>([\s\S]*?)<\/tr>/
    );
    assert(semSavingsRow);
    assert(semSavingsRow[1].includes(
        '<td align="center">-</td><td align="center">-</td>'
    ));
    assert(!semSavingsRow[1].includes('637'));

    const observedSams = {
        retailer: "Sam's Club", has_data: false, total_count: 0, main_count: 0, bsr_count: 0,
        columns: [{column: 'item', total_count: 0, null_count: 0}]
    };
    const observationPage = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'), layer1Data, {},
        {...semEmailData, sem_tv_preview: {source_date: '2026-11-27', offset_days: 0, retailers: [observedSams]}}
    );
    observationPage.L4._sectionHandler.collection_status();
    await flushPromises();
    const observationHtml = observationPage.elements['cs-email-container'].innerHTML;
    const internalStart = observationHtml.indexOf('<div class="email-preview"><h3>SEM TV');
    assert(internalStart > 0);
    assert(observationHtml.slice(0, internalStart).endsWith('</td></tr></table></div>'));
    assert(!observationHtml.slice(0, internalStart).includes("Sam's Club"));
    assert(observationHtml.slice(internalStart).includes("수집 대기 Sam's Club"));
    assert(!observationPage.elements['email-send-btn'].disabled);

    const semNullPage = loadPage(
        '?focus=' + encodeURIComponent('항목별 NULL 현황') + '&category=sem_tv',
        layer1Data,
        {byCategory: {sem_tv: {success: true, retailers: [{
            ...observedSams, total_count: 1,
            columns: [{column: 'final_sku_price', total_count: 1, null_count: 1}]
        }]}}}
    );
    semNullPage.selectedDate.value = '2026-11-27';
    semNullPage.L4._sectionHandler.collection_status();
    await flushPromises();
    assert(semNullPage.elements['cs-container'].innerHTML.includes(
        "/dx/layer4/collection-status/detail/?date=2026-11-27&category=sem_tv&retailer=Sam's%20Club&column=final_sku_price"
    ));

    const redirectData = {
        success: true,
        retailers: [{
            retailer: 'Amazon',
            total_count: 248,
            redirect_true_count: 2,
            columns: [{ column: 'item', total_count: 248, null_count: 0 }]
        }, {
            retailer: 'Bestbuy',
            total_count: 315,
            redirect_true_count: 0,
            columns: [{ column: 'item', total_count: 315, null_count: 0 }]
        }]
    };
    const nullPage = loadPage(
        '?focus=' + encodeURIComponent('항목별 NULL 현황'),
        layer1Data,
        redirectData
    );
    nullPage.L4._sectionHandler.collection_status();
    await flushPromises();
    const nullHtml = nullPage.elements['cs-container'].innerHTML;
    assert(!nullHtml.includes('redirect'));

    const daily = loadPage('?focus=' + encodeURIComponent('일일 수집 현황'));
    daily.L4._sectionHandler.collection_status();
    await flushPromises();

    const dailyHtml = daily.elements['cs-daily-container'].innerHTML;
    assert(dailyHtml.includes('YouTube 영상 데이터 (HHP)'));
    assert(!dailyHtml.includes('YouTube 국가 실행 (HHP)'));
    assert(dailyHtml.includes('예상건수'));

    for (const [focus, containerId, newerData] of [
        ['일일 수집 현황', 'cs-daily-container', {checks: []}],
        ['항목별 NULL 현황', 'cs-container', {success: true, retailers: []}]
    ]) {
        let finishPrevious;
        const previous = new Promise(resolve => { finishPrevious = resolve; });
        const read = url => url.includes('2026-07-29') ? previous : response(newerData);
        const page = loadPage('?focus=' + encodeURIComponent(focus), read, read);
        page.L4._sectionHandler.collection_status();
        page.selectedDate.value = '2026-07-30';
        page.L4._sectionHandler.collection_status();
        await flushPromises();
        finishPrevious(await response({success: false, error: '이전 날짜 조회 실패'}));
        await flushPromises();
        assert(page.elements[containerId].innerHTML.includes('수집 데이터가 없습니다.'));
    }

    const seib = loadPage('?focus=' + encodeURIComponent('일일 수집 현황'), {checks: [{
        check_type: 'seib_retail', name: 'SEIB Retail', actual: 87,
        categories: [{product_line: 'seib_tv', table_name: 'dx_seib.dx_seib_tv_retail_com',
            retailers: [{retailer: 'MediaMarkt', actual: 60}, {retailer: 'Carrefour', actual: 27}]}]
    }]});
    seib.L4._sectionHandler.collection_status();
    await flushPromises();
    const seibHtml = seib.elements['cs-daily-container'].innerHTML;
    assert.match(seibHtml, /SEIB Retail.*class="num">60<\/td><\/tr>/);
    assert.match(seibHtml, /SEIB TV Carrefour 수집 데이터.*class="num">27<\/td><\/tr>/);
    assert.match(seibHtml, /합 계.*class="num">87<\/td><\/tr>/);

    const tseLayer1Data = {
        checks: [{
            check_type: 'tse_retail',
            name: 'TSE Retail',
            is_target_date: true,
            categories: [{
                name: 'TV',
                product_line: 'tse_tv',
                table_name: 'dx_tse.dx_tse_tv_retail_com',
                retailers: [{ retailer: 'Homepro', expected: 300, actual: 300 }]
            }, {
                name: 'REF',
                product_line: 'tse_ref',
                table_name: 'dx_tse.dx_tse_ref_retail_com',
                retailers: [{ retailer: 'Homepro', expected: 300, actual: 300 }]
            }, {
                name: 'LDY',
                product_line: 'tse_ldy',
                table_name: 'dx_tse.dx_tse_ldy_retail_com',
                retailers: [{ retailer: 'Homepro', expected: 300, actual: 287 }]
            }]
        }]
    };
    const tseCollections = {
        byCategory: {
            tv: { success: true, retailers: [] },
            tse_tv: {
                success: true,
                retailers: [{
                    retailer: 'Homepro',
                    total_count: 300,
                    columns: [{ column: 'screen_size', total_count: 300, null_count: 0 }]
                }]
            },
            tse_ref: {
                success: true,
                retailers: [{
                    retailer: 'Homepro',
                    total_count: 300,
                    columns: [{ column: 'ref_capacity', total_count: 300, null_count: 0 }]
                }]
            },
            tse_ldy: {
                success: true,
                retailers: [{
                    retailer: 'Homepro',
                    total_count: 287,
                    columns: [{ column: 'ldy_capacity', total_count: 287, null_count: 6 }]
                }]
            }
        }
    };
    const tseDaily = loadPage(
        '?focus=' + encodeURIComponent('일일 수집 현황'),
        tseLayer1Data,
        tseCollections
    );
    tseDaily.L4._sectionHandler.collection_status();
    await flushPromises();
    const tseDailyHtml = tseDaily.elements['cs-daily-container'].innerHTML;
    assert(tseDailyHtml.includes('TSE TV 수집 데이터'));
    assert(tseDailyHtml.includes('dx_tse.dx_tse_tv_retail_com'));

    const tseEmail = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        tseLayer1Data,
        tseCollections,
        emailReportData
    );
    tseEmail.L4._sectionHandler.collection_status();
    await flushPromises();
    const tseEmailHtml = tseEmail.elements['cs-email-container'].innerHTML;
    assert(!tseEmailHtml.includes(
        '<td rowspan="1" align="center" valign="middle">TV 수집 데이터</td>'
    ));
    assert(tseEmailHtml.includes('>LDY 수집 데이터</td>'));
    assert(tseEmailHtml.includes('RAW_EXT_LDY_RETAIL_COM_VIEW'));
    assert(tseEmailHtml.includes('TSE - LDY'));
    assert(tseEmailHtml.includes('ldy_capacity'));
    assert(!tseEmailHtml.includes('TSE Cross-field 검증 현황'));
    assert(!tseEmailHtml.includes('할인율 불일치'));
    assert(!tseEmail.requests.some(request =>
        request.url.startsWith('/dx/layer3/api/tse-crossfield-summary/')
    ));
    assert(!tseEmail.requests.some(request => request.url.includes('category=tse_tv')));
    assert(!tseEmail.requests.some(request => request.url.includes('category=tse_ref')));
    assert(!tseEmail.requests.some(request => request.url.includes('category=tse_ldy')));

    assert(source.includes("fetch('/dx/layer4/api/collection-status/send-email/'"));
    assert(source.includes('date: renderedDate'));
    assert(!source.includes('당일 데이터는 이메일 발송할 수 없습니다.'));
    assert(source.includes('내일 이후 검수일은 이메일 발송할 수 없습니다.'));

    // The selected inspection date is today (FixedDate). It must be sendable.
    email.listeners['email-send-btn:click']();
    await flushPromises();
    await flushPromises();
    const sendRequest = email.requests.find(request =>
        request.url === '/dx/layer4/api/collection-status/send-email/'
    );
    assert(sendRequest);
    assert.strictEqual(sendRequest.options.method, 'POST');
    const sendPayload = JSON.parse(sendRequest.options.body);
    assert.strictEqual(sendPayload.subject, 'monitoring subject');
    assert.strictEqual(sendPayload.html, '<div>email body</div>');
    assert.strictEqual(sendPayload.date, '2026-07-29');

    const staleDate = loadPage('?focus=' + encodeURIComponent('이메일 보고'));
    staleDate.L4._sectionHandler.collection_status();
    await flushPromises();
    staleDate.selectedDate.value = '2026-07-30';
    staleDate.listeners['email-send-btn:click']();
    await flushPromises();
    assert(!staleDate.requests.some(request =>
        request.url === '/dx/layer4/api/collection-status/send-email/'
    ));
    assert.strictEqual(staleDate.elements['email-send-btn'].disabled, true);

    const tseNull = loadPage(
        '?focus=' + encodeURIComponent('항목별 NULL 현황') + '&category=tse_ldy',
        tseLayer1Data,
        tseCollections
    );
    tseNull.L4._sectionHandler.collection_status();
    await flushPromises();
    assert(tseNull.elements['cs-container'].innerHTML.includes('ldy_capacity'));

    const marketData = {
        checks: [
            {
                check_type: 'market_trend',
                name: 'Market Trend',
                expected: 1,
                actual: 1
            },
            {
                check_type: 'market_demand',
                name: 'Market Demand',
                expected: 1,
                actual: 1
            },
            {
                check_type: 'market_promotion',
                name: 'Market Promotion',
                expected: 1,
                actual: 1
            },
            {
                check_type: 'market_competitor',
                name: 'Market Competitor',
                expected: 1,
                actual: 1
            },
            {
                check_type: 'market_competitor_event',
                name: 'Market Competitor Event',
                expected: 1,
                actual: 1
            }
        ]
    };
    const marketDaily = loadPage(
        '?focus=' + encodeURIComponent('?쇱씪 ?섏쭛 ?꾪솴'),
        marketData
    );
    marketDaily.L4._sectionHandler.collection_status();
    await flushPromises();
    const marketDailyHtml =
        marketDaily.elements['cs-daily-container'].innerHTML;
    assert(!marketDailyHtml.includes('RAW_EXT_MARKET_TREND_VIEW'));
    assert(!marketDailyHtml.includes('RAW_EXT_OPENAI_FORECAST_RESULTS_VIEW'));
    assert(!marketDailyHtml.includes('RAW_EXT_MARKET_COMP_EVENT_VIEW'));
    assert(!marketDailyHtml.includes(
        'RAW_EXT_OPENAI_RETAILER_PROMOTIONS_VIEW'
    ));
    assert(!marketDailyHtml.includes('Market Competitor'));

    const failed = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        { error: 'redacted' }
    );
    failed.L4._sectionHandler.collection_status();
    await flushPromises();
    const failedHtml = failed.elements['cs-email-container'].innerHTML;
    assert(failedHtml.includes('이메일 보고 데이터가 불완전하여 발송할 수 없습니다.'));
    assert(!failedHtml.includes('합 계'));
    assert.strictEqual(failed.elements['email-send-btn'].disabled, true);

    const incompleteData = {
        success: true,
        complete: false,
        date: '2026-07-29',
        sources: emailReportData.sources.slice(0, 1),
        errors: [{ key: 'seg_tv', message: 'SEG TV 조회 실패' }]
    };
    const incomplete = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        layer1Data,
        { success: true, retailers: [] },
        incompleteData
    );
    incomplete.L4._sectionHandler.collection_status();
    await flushPromises();
    const incompleteHtml = incomplete.elements['cs-email-container'].innerHTML;
    assert(incompleteHtml.includes('이메일 보고 데이터가 불완전하여 발송할 수 없습니다.'));
    assert(incompleteHtml.includes('SEG TV 조회 실패'));
    assert(incompleteHtml.includes('TV 수집 데이터'));
    assert(!incompleteHtml.includes('SEA TV 수집 데이터'));
    assert.strictEqual(incomplete.elements['email-send-btn'].disabled, true);
    incomplete.listeners['email-send-btn:click']();
    await flushPromises();
    assert(!incomplete.requests.some(request =>
        request.url === '/dx/layer4/api/collection-status/send-email/'
    ));

    const requiredApiFailed = loadPage(
        '?focus=' + encodeURIComponent('이메일 보고'),
        layer1Data,
        { success: true, retailers: [] },
        { error: 'email report API unavailable' }
    );
    requiredApiFailed.L4._sectionHandler.collection_status();
    await flushPromises();
    assert(requiredApiFailed.elements['cs-email-container'].innerHTML.includes(
        '이메일 보고 데이터가 불완전하여 발송할 수 없습니다.'
    ));
    assert.strictEqual(requiredApiFailed.elements['email-send-btn'].disabled, true);
}

run().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
