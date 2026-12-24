/* DX daily inspection. Build one immutable document before applying any screen filters. */
window.DXDailyContent = (function () {
    'use strict';

    const types = {
        null_check: ['NULL 검증', 'NULL 검수'],
        cross_field: ['크로스필드', '크로스필드 검수'],
        format_check: ['형식 검증', '형식 검수'],
        field_missing: ['누락필드', '누락필드 검수'],
        duplicate_check: ['중복 검증', '중복 검수']
    };
    const markets = {
        SEA: '미국', SEG: '독일', SEM: '멕시코', SIEL: '인도', SEIB: '스페인',
        SEDA: '브라질', SEUK: '영국', TSE: '태국', OTHER: '기타 검수'
    };
    const products = {TV: 'TV', REF: '냉장고', LDY: '세탁기', LDY_DRYER: '건조기'};
    const names = new Map(Object.entries({
        mediamarkt: 'MediaMarkt', casasbahia: 'Casas Bahia', homepro: 'HomePro', homedepot: 'HomeDepot',
        amazon: 'Amazon', carrefour: 'Carrefour', otto: 'OTTO', costco: 'Costco', walmart: 'Walmart',
        samsclub: "Sam's Club", liverpool: 'Liverpool', flipkart: 'Flipkart', bestbuy: 'Bestbuy'
    }));
    const otherSources = {
        youtube_collection_logs: 'YouTube 수집', youtube_videos: 'YouTube 영상', youtube_comments: 'YouTube 댓글',
        market_trend: 'Market Trend', market_comp_product: 'Market 제품', market_comp_event: 'Market 이벤트',
        openai_forecast_results: '수요증감율'
    };
    const esc = value => String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    const count = row => Number(row.count ?? 1);
    const sum = rows => rows.reduce((n, row) => n + count(row), 0);
    const stats = () => ({total: 0, corrected: 0, normal: 0, auto: 0, error: 0});
    const order = (a, b) => b.corrected - a.corrected || b.total - a.total;
    const sorted = map => Array.from(map.values()).sort(order);

    function bucket(map, key, init) {
        if (!map.has(key)) map.set(key, {...stats(), ...init()});
        return map.get(key);
    }

    function source(table, retailer) {
        const name = table.split('.').pop().toLowerCase();
        const parts = /^(?:dx_([a-z]+)_)?(tv|ref|ldy_dryer|ldy)_retail(?:_com)?$/.exec(name);
        const region = parts ? (parts[1] || 'sea').toUpperCase() : 'OTHER';
        const product = parts ? parts[2].toUpperCase() : otherSources[name] || name;
        const raw = String(retailer || '').trim();
        const key = raw.toLowerCase().replace(/[\s'’]/g, '');
        if (region === 'TSE' && ['powerbuy', 'lazada'].includes(key)) return null;
        const generic = ['', '-', 'retail', 'unknown', region.toLowerCase()].includes(key);
        const shop = generic ? (region === 'SEM' ? 'Liverpool' : '판매처 미지정') : names.get(key) || raw;
        return {region, product, shop};
    }

    function aggregate(data) {
        const rows = data.grouped_details || {};
        const report = {...stats(), regions: new Map(), shops: new Map(),
            reasons: {normal: new Map(), auto: new Map()}, sections: []};
        for (const [type, [label, reviewLabel]] of Object.entries(types)) {
            const section = {...stats(), type, label, regions: new Map()};
            report.sections.push(section);
            for (const [table, records] of Object.entries(rows[type] || {})) {
                for (const row of records) {
                    const src = source(table, row.retailer);
                    if (!src || !['corrected', 'normal', 'error'].includes(row.status)) continue;
                    const state = row.status === 'normal' && row.auto_applied ? 'auto' : row.status;
                    const {region, shop, product} = src;
                    const key = JSON.stringify([region, product, shop.toLowerCase()]);
                    const ruleName = type === 'cross_field' ? row.rule_name || row.detail_code || '' : '';
                    const rule = type === 'cross_field' ? ruleName || '기타 규칙' : '';
                    const field = row.column_name || (type === 'duplicate_check' ? '중복 처리' : '기타');
                    const country = bucket(report.regions, region, () => ({region, sourceDate: data.source_dates?.[region]}));
                    const seller = bucket(report.shops, key, () => ({...src, fields: new Map()}));
                    const rank = bucket(seller.fields, field, () => ({field}));
                    const part = bucket(section.regions, region, () => ({region, groups: new Map()}));
                    const group = bucket(part.groups, key + rule, () => ({...src, rule, seller, fields: new Map()}));
                    const column = bucket(group.fields, field, () => ({field, reasons: new Map(), changes: new Map()}));
                    const targets = [report, country, seller, rank, section, part, group, column];
                    if (state === 'corrected') {
                        for (const change of row.changes || []) {
                            const pairKey = JSON.stringify([change.old_value, change.new_value]);
                            const stored = column.changes.get(pairKey) || {...change, count: 0};
                            stored.count += count(change);
                            column.changes.set(pairKey, stored);
                        }
                    } else {
                        const reason = (row.reason || '').trim().replace(/\s*\(자동 적용\)$/, '')
                            .replace(/^해당\s*값\s*정상\s*확인$/, '해당 값 정상 확인') || '사유 미등록';
                        targets.push(bucket(column.reasons, reason, () => ({reason})));
                        if (state !== 'error') {
                            const groupReason = bucket(report.reasons[state], JSON.stringify([type, reason]), () => ({
                                reason, reviewLabel, fields: new Map()
                            }));
                            targets.push(groupReason);
                            targets.push(bucket(groupReason.fields, JSON.stringify([key, ruleName, field]),
                                () => ({group, field, ruleName})));
                        }
                    }
                    for (const target of targets) {
                        target.total += count(row);
                        target[state] += count(row);
                    }
                }
            }
        }
        return report;
    }

    const countryName = code => esc(markets[code] || code);
    const pair = (a, b) => '<div class="dr-pair"><span>' + a + '</span><strong>' + b + '</strong></div>';
    const jump = (id, name, main = false) =>
        '<a class="dr-jump' + (main ? ' dr-main' : '') + '" href="#dr-' + id + '">' + name + '</a>';
    const heading = name => '<h3>' + name + '</h3>';
    const alert = text => '<div class="dr-alert">' + text + '</div>';
    const note = text => '<div class="dr-note">' + text + '</div>';
    const title = g => esc(g.region + ' · ' + g.shop + ' ' + g.product);
    const shopLabel = shop => countryName(shop.region) + ' · ' + esc(shop.shop) + ' ' +
        esc(products[shop.product] || shop.product);
    const outcomes = [['normal', '수동 정상 확인'], ['auto', '자동 정상 확인'], ['error', '오류 확정']];

    function normalReasons(report, state, label) {
        const reasons = sorted(report.reasons[state]);
        if (!reasons.length) return '';
        return heading(label + ' 사유 <small>' + report[state] + '건</small>') +
            reasons.map(r => {
                const fields = sorted(r.fields);
                const namedRules = fields.filter(row => row.ruleName).length;
                const mixed = namedRules > 0 && namedRules < fields.length;
                let breakdownLabel = '컬럼';
                if (namedRules) breakdownLabel = mixed ? '검증 규칙 또는 컬럼' : '검증 규칙';
                const counts = new Map();
                for (const {field, ruleName, total} of fields) {
                    const name = ruleName || (mixed ? '컬럼 ' + field : field);
                    counts.set(name, (counts.get(name) || 0) + total);
                }
                const breakdown = [...counts].sort((a, b) => b[1] - a[1]).map(([name, total]) =>
                    '<tr><td>' + esc(name) + '</td><td>' + total + '건</td></tr>').join('');
                const targets = fields.map(({group, field, ruleName, total}) =>
                    pair('<a href="#dr-g' + group.id + '">' + shopLabel(group) + '</a><p>' +
                        esc(field) + (ruleName ? ' · ' + esc(ruleName) : '') + '</p>', total + '건')).join('');
                return '<details class="dr-normal-reason"><summary><span class="dr-validation-line">' +
                    '<span><b class="dr-validation-label">' + esc(r.reviewLabel) +
                    '</b><span class="dr-validation-separator"> › </span>' + esc(r.reason) +
                    '</span><strong>' + r.total + '건</strong></span></summary>' +
                    '<table class="dr-rule-counts"><thead><tr><th>' + breakdownLabel + '</th><th>' +
                    label + '</th></tr></thead><tbody>' + breakdown + '</tbody></table>' +
                    '<details class="dr-reason-targets"><summary>국가·리테일러·컬럼별 내역</summary>' +
                    targets + '</details></details>';
            }).join('');
    }

    function correctionValue(value) {
        if (value === null) return '<code class="dr-null-value">NULL</code>';
        return '<code>' + (value === '' ? '빈 문자열 ("")' : esc(value)) + '</code>';
    }

    function correctionValues(row) {
        if (!row.changes?.size) return '';
        const changes = [...row.changes.values()].sort((a, b) => b.count - a.count);
        return '<details class="dr-value-changes"><summary>값 수정 전후 ' + row.corrected +
            '건</summary><table class="dr-value-table"><thead><tr><th>원래 값</th><th></th><th>수정된 값</th>' +
            '<th>건수</th></tr></thead><tbody>' + changes.map(change =>
                '<tr><td>' + correctionValue(change.old_value) + '</td><td>→</td><td>' +
                correctionValue(change.new_value) + '</td><td>' + change.count + '건</td></tr>').join('') +
            '</tbody></table></details>';
    }

    function resultsTable(first, entries) {
        const errors = entries.some(([, r]) => r.error);
        return '<table><thead><tr><th>' + first +
            '</th><th>전체</th><th>값 수정</th><th>수동 정상 확인</th><th>자동 정상 확인</th>' +
            (errors ? '<th>오류</th>' : '') + '</tr></thead><tbody>' +
            entries.map(([name, r]) => {
                const reasons = r.reasons ? sorted(r.reasons) : [];
                const changes = correctionValues(r);
                return '<tr><td>' + name + '</td><td>' + r.total + '</td><td><b>' + r.corrected +
                    '</b></td><td>' + r.normal + '</td><td>' + r.auto + '</td>' +
                    (errors ? '<td>' + r.error + '</td>' : '') + '</tr>' +
                    (reasons.length || changes ? '<tr class="dr-reason"><td colspan="' + (errors ? 6 : 5) + '">' +
                        outcomes.filter(([key]) => reasons.length && r[key]).map(([key, label]) =>
                            '<details class="dr-field-reasons"><summary>' + label + ' 사유 ' + r[key] +
                            '건</summary>' + reasons.filter(reason => reason[key]).map(reason =>
                                '<p>' + esc(reason.reason) + ' · ' + reason[key] + '건</p>').join('') +
                            '</details>').join('') + changes + '</td></tr>' : '');
            }).join('') + '</tbody></table>';
    }

    function reviewWarnings(data) {
        const sem = data.sem_tv_observation;
        const seib = data.carrefour_tv;
        let warnings = '';
        if (seib?.error) warnings += alert(esc(seib.error));
        for (const check of seib?.retailers?.[0]?.checks || []) {
            if (check.pending > 0) warnings += alert('<b>스페인 · Carrefour TV　' + esc(check.label) +
                ' 미검수 ' + Number(check.pending) + '건</b><p>처리 합계에서 제외했습니다.</p>');
        }
        if (sem?.error) warnings += alert(esc(sem.error));
        for (const row of sem?.retailers || []) {
            if (row.failed || row.review_count) warnings += alert('<b>멕시코 · ' + esc(row.retailer) +
                ' TV 크로스필드</b><p>이상 ' + Number(row.failed || 0) + '건 · 확인 필요 ' +
                Number(row.review_count || 0) + '건</p>');
        }
        return warnings;
    }

    function collection(data) {
        const logs = data.collection_status || [];
        const issues = data.collection_issues || [];
        const excluded = data.excluded_items || [];
        const keywords = data.missing_keywords || [];
        const label = row => esc(L4.CHECK_SECTION_NAMES[row.section] || row.section);
        let html = heading('수집 및 제외 기록') + note((logs.length ? '수집현황 ' + logs.length + '건' : '수집현황 기록 없음') +
            ' · 수집 이슈 ' + issues.length + '건 · 비제품 제외 ' + sum(excluded) + '건 · 부족 키워드 ' + keywords.length + '건');
        for (const row of logs) {
            html += '<p>' + label(row) + '　예정 ' + Number(row.expected) + ' · 수집 ' + Number(row.actual) + '</p>';
            if (row.memo) html += '<p class="dr-internal">' + esc(row.memo) + '</p>';
        }
        for (const row of excluded) html += '<p>' + esc(row.category) + ' · ' + esc(row.account_name) + '　' + count(row) + '건 제외</p>';
        for (const issue of issues) {
            const resolved = issue.resolution_status === 'resolved';
            html += '<div class="dr-internal"><h4>' + label(issue) + (resolved ? ' · 확인 완료　' : '　') + esc(issue.title) + '</h4>';
            for (const [key, name] of Object.entries({issue_date:'일시', symptom:'현상', cause:'원인', action:'조치', resolution_memo:'처리 사유'})) {
                if (issue[key]) html += '<p><b>' + name + '</b>　' + esc(issue[key]) + '</p>';
            }
            html += '</div>';
        }
        if (keywords.length) html += '<div class="dr-internal">' + heading('수요증감율 부족 키워드') +
            keywords.map(k => '<p>' + [k.event_date, k.category, k.event_name, k.product_name].map(esc).join(' · ') + '</p>').join('') + '</div>';
        return html;
    }

    function columnReviews(data) {
        const entries = data.column_reviews || [];
        if (!entries.length && !data.column_reviews_unavailable) return '';
        const stateLabels = {
            applied: '정상', not_applied: '현재 판정 미반영',
            cancelled: '정상 확인 취소', unknown: '현재 판정 확인 불가'
        };
        const statusLabels = {abnormal: '이상', review: '확인 필요'};
        const title = '<div id="dr-column-review">' + heading('컬럼 수집 이상 정상 확인 <small>Layer 1</small>');
        if (data.column_reviews_unavailable) {
            return title + note('컬럼 정상 확인 등록 내역을 불러오지 못했습니다.') + '</div>';
        }
        return title + '<details class="dr-column-review-group" open><summary>' +
            '<span class="dr-validation-line"><b>' + esc(data.date) + ' 정상 확인 등록</b><strong>' +
            entries.length + '건</strong></span></summary>' + entries.map(row => {
            const time = row.registered_at.slice(11, 19);
            const counts = row.baseline == null ? '' : ' · 등록 당시 기준 ' + Number(row.baseline) +
                '건 / 수집 ' + Number(row.current) + '건 · 등록 당시 판정 ' + esc(statusLabels[row.status] || row.status);
            const stateClass = row.state === 'applied' ? ' class="dr-column-review-normal"' : '';
            return '<div class="dr-column-review-item"><div class="dr-column-review-head"><b>' +
                countryName(row.country) + ' · ' + esc(row.retailer) + ' · ' + esc(products[row.product] || row.product) +
                '</b><small>' + esc(time) + ' KST</small></div><div class="dr-column-review-field"><code>' +
                esc(row.column) + '</code><strong' + stateClass + '>' + esc(stateLabels[row.state] || stateLabels.unknown) +
                '</strong></div><p>데이터일 ' + esc(row.source_date) + counts + '</p>' +
                (row.memo ? '<p class="dr-column-review-memo">' + esc(row.memo) + '</p>' : '') + '</div>';
        }).join('') + '</details></div>';
    }

    const shortNames = new Map(Object.entries({
        sku: 'SKU', ldy_capacity: '용량', capacity: '용량', ref_capacity: '용량', screen_size: '화면 크기',
        final_sku_price: '판매가', original_sku_price: '원가', savings: '할인 정보', star_rating: '별점',
        count_of_star_ratings: '별점 수', count_of_reviews: '리뷰 수', detailed_review_content: '리뷰 본문',
        ldy_color: '색상', ldy_loading_type: '투입 방식', loading_type: '투입 방식'
    }));

    function summary(report, data, warnings) {
        const countries = report.regions.size - Number(report.regions.has('OTHER'));
        let html = '<div class="dr-page" id="dr-summary"><div class="dr-kicker">DX　/　LAYER 4　·　' +
            data.date + ' 일일 검수 보고서</div><h2>' + (countries ? countries + '개 법인' +
                (report.regions.has('OTHER') ? ' 및 기타 검수' : '') + '에서 ' : '') +
            report.total + '건 처리</h2><div class="dr-stats">';
        for (const [name, key] of [['값 수정', 'corrected'], ['수동 정상 확인', 'normal'], ['자동 정상 확인', 'auto']]) {
            html += '<div>' + name + '<b>' + report[key] + '</b></div>';
        }
        html += '</div>' + (report.error ? alert('오류 확정 ' + report.error + '건 · 처리 합계에 포함') : '') +
            warnings + '<div class="dr-links">' + jump('detail', '검증 상세 보기 ↓', true) +
            jump('compare', '법인별 비교 ↓') + '</div>';
        if (report.corrected) {
            html += heading('수정이 많았던 판매처');
            for (const shop of sorted(report.shops).filter(s => s.corrected).slice(0, 3)) {
                const fields = sorted(shop.fields).filter(f => f.corrected);
                const lines = fields.slice(0, 3).map(f => esc(shortNames.get(f.field) || f.field) + ' ' + f.corrected + '건');
                const other = fields.slice(3).reduce((n, f) => n + f.corrected, 0);
                if (other) lines.push('그 외 ' + other + '건');
                html += pair('<a href="#dr-g' + shop.anchor + '">' + shopLabel(shop) + '</a><p>' +
                    lines.join(' · ') + '</p>', '수정 ' + shop.corrected + '건');
            }
        }
        html += heading('검증별 처리 결과') + resultsTable('검증 유형', report.sections.map(s =>
            ['<a href="#dr-' + s.type + '">' + s.label + '</a>', s]));
        html += normalReasons(report, 'normal', '수동 정상 확인') +
            normalReasons(report, 'auto', '자동 정상 확인');
        return html + collection(data) + columnReviews(data) +
            '<p>검수일에 처리한 필드별 건수입니다. 같은 상품의 서로 다른 필드를 수정하면 각각 집계합니다.</p></div>';
    }

    function details(report) {
        let id = 0;
        let html = '<div class="dr-page" id="dr-detail"><h2>검증 상세</h2>' +
            '<p>값 수정은 수집값을 고친 건, 수동 정상 확인은 값을 그대로 두고 검수자가 정상으로 확인한 건, ' +
            '자동 정상 확인은 시스템이 기존 확인 이력 등을 적용한 건입니다.</p>' +
            '<div class="dr-index">' + report.sections.map(s => jump(s.type, s.label + ' ' + s.total)).join('') + '</div>';
        for (const section of report.sections) {
            const regions = sorted(section.regions);
            html += '<div class="dr-type" id="dr-' + section.type + '"><h3 class="dr-section">' +
                section.label + '　' + section.total + '건</h3>';
            if (!regions.length) html += '<p>해당 검증의 처리 기록이 없습니다.</p>';
            if (section.type === 'format_check') {
                html += '<p>조회일의 직접 검수 기록을 집계합니다. 이전 정상 승인 재적용 건은 집계에서 제외합니다.</p>';
            }
            if (regions.length > 1) html += '<div class="dr-index">' +
                regions.map(r => jump(section.type + '-' + r.region, countryName(r.region))).join('') + '</div>';
            for (const region of regions) {
                const code = region.region;
                html += '<div class="dr-market" id="dr-' + section.type + '-' + code +
                    '"><div class="dr-region">' + countryName(code) + ' · ' + code + '　' + region.total + '건</div>';
                for (const g of sorted(region.groups)) {
                    g.id = ++id;
                    const shop = g.seller;
                    if (!shop.anchor || shop.best < g.corrected) {
                        shop.anchor = id;
                        shop.best = g.corrected;
                    }
                    html += '<div class="dr-shop" id="dr-g' + id + '"><h4>' + title(g) + '　' + g.total + '건</h4>' +
                        (g.rule ? '<p>' + esc(g.rule) + '</p>' : '') +
                        resultsTable('컬럼', sorted(g.fields).map(f => [esc(f.field), f])) + '</div>';
                }
                html += '<div class="dr-back"><a href="#dr-' + section.type + '">법인 선택 ↑</a>' +
                    '<a href="#dr-detail">검증 선택 ↑</a><a href="#dr-summary">요약 ↑</a></div></div>';
            }
            html += '</div>';
        }
        return html + '</div>';
    }

    function compare(report) {
        return '<div class="dr-page" id="dr-compare"><h2>법인별 비교</h2><p>수정 건수가 많은 순서입니다.</p>' +
            (sorted(report.regions).map(r => {
                const parts = report.sections.filter(s => s.regions.has(r.region));
                return '<div class="dr-country">' + pair('<b>' + countryName(r.region) + ' · ' + r.region +
                    '</b>', '수정 ' + r.corrected + '건') +
                    '<p>' + (r.sourceDate ? '수집일 ' + esc(r.sourceDate) + ' · ' : '') + '전체 ' + r.total +
                    ' · 수동 정상 확인 ' + r.normal + ' · 자동 정상 확인 ' + r.auto +
                    (r.error ? ' · 오류 확정 ' + r.error : '') + '</p>' +
                    parts.map(s => jump(s.type + '-' + r.region, s.label + ' ' + s.regions.get(r.region).total)).join('') +
                    '</div>';
            }).join('') || '<p>법인별 처리 기록이 없습니다.</p>') +
            '<div class="dr-back"><a href="#dr-summary">요약 ↑</a></div></div>';
    }

    function snapshot(data) {
        const report = aggregate(data);
        const warnings = reviewWarnings(data);
        if (!report.total && !warnings &&
            !data.column_reviews_unavailable &&
            ![data.collection_status, data.collection_issues, data.missing_keywords,
                data.excluded_items, data.column_reviews].some(list => list?.length)) return null;
        // The archive and the offline copy always include every page, including hidden tabs.
        const detail = details(report);
        const content = '<div class="dx-daily" id="dr-day-' + data.date + '">' +
            summary(report, data, warnings) + detail + compare(report) + '</div>';
        return {date: data.date, content, report};
    }

    return {snapshot, sorted, countryName, products, esc};
})();
