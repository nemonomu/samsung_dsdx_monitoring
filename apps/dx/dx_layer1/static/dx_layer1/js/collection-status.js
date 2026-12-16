var ddayCollectionRequestId = 0;
var ddayCollectionPending = null;
var ddayCollectionMarkup = '';

function resetDdayCollection() {
    ++ddayCollectionRequestId;
    ddayCollectionPending?.controller.abort();
    ddayCollectionPending = null;
    ddayCollectionMarkup = '';
    const container = document.getElementById('dday-collection-list');
    if (container) container.textContent = '수집 현황을 불러오는 중입니다.';
}

function ddayStatusBadge(status, reason) {
    const styles = {
        scheduled: ['pending', '수집 예정'], waiting: ['collecting', '수집 대기'],
        collecting: ['collecting', '수집 중'],
        unconfirmed: ['pending', '완료 미확인'],
        received: ['ok', '수집 확인'], partial: ['collecting', '일부 수집'],
        error: ['warning', '조회 실패'], uncollected: ['critical', '미수집'],
        abnormal: ['critical', 'BSR 이상'], rank_mismatch: ['critical', '이상'], overdue: ['critical', '이상']
    };
    const entry = styles[status] || styles.error;
    const title = reason ? ' title="' + esc(reason).replace(/"/g, '&quot;') + '"' : '';
    return '<span class="status-badge ' + entry[0] + '"' + title + '>' + entry[1] + '</span>';
}

function ddaySummary(rows) {
    const count = rows.reduce((total, row) => total + (Number(row.count) || 0), 0);
    const mainCount = rows.reduce((total, row) => total + (Number(row.main_count) || 0), 0);
    const bsrCount = rows.reduce((total, row) => total + (Number(row.bsr_count) || 0), 0);
    const status = rows.some(row => row.status === 'error') ? 'error'
        : rows.some(row => row.status === 'overdue') ? 'overdue'
        : rows.some(row => row.status === 'rank_mismatch') ? 'rank_mismatch'
        : rows.some(row => row.status === 'abnormal') ? 'abnormal'
        : rows.some(row => row.status === 'collecting') ? 'collecting'
        : rows.some(row => row.status === 'unconfirmed') ? 'unconfirmed'
        : rows.every(row => row.status === 'received') ? 'received'
        : rows.some(row => row.status === 'received' || row.status === 'partial') ? 'partial'
        : rows.some(row => row.status === 'uncollected') ? 'uncollected'
        : rows.every(row => row.status === 'scheduled') ? 'scheduled' : 'waiting';
    return { count, mainCount, bsrCount, status };
}

function renderDdayCollection(data) {
    if (data.countries) return data.countries.map(renderDdayCollection).join('');
    const country = data.country || 'SEA';
    const countryLabel = country === 'SEDA' ? '🇧🇷 SEDA Retail' : '🇺🇸 SEA Retail';
    const overall = ddaySummary(data.retailers);
    const categories = ['TV', 'REF', 'LDY', 'LDY_DRYER'].map(function(product) {
        const rows = data.retailers.filter(row => row.product === product);
        if (!rows.length) return '';
        const summary = ddaySummary(rows);
        const entries = rows.map(function(row) {
            const scheduled = String(row.scheduled_at || '').slice(0, 16).replace('T', ' ');
            const scheduledEnd = String(row.scheduled_end_at || '').slice(11, 16);
            return {
                retailer: esc(row.retailer), batch: row.batch_id ? esc(row.batch_id) : '',
                main: row.main_count == null ? '-' : Number(row.main_count).toLocaleString(),
                bsr: row.bsr_count == null ? '-' : Number(row.bsr_count).toLocaleString(),
                scheduled: scheduled ? esc(scheduled) + (scheduledEnd ? ' ~ ' + esc(scheduledEnd) : '') + ' KST' : '미정',
                last: esc(row.last_collected_at || '-') + (row.last_collected_at ? ' ' + esc(row.last_collected_timezone || 'KST') : ''),
                count: row.count == null ? '-' : Number(row.count).toLocaleString(),
                badge: ddayStatusBadge(row.status, row.status_reason)
            };
        });
        const body = entries.map(row =>
            '<tr aria-label="' + esc(country) + ' ' + row.retailer + ' ' + product + '">' +
            '<td class="rt-name">' + row.retailer + (row.batch ? ' <span class="dday-batch">/ ' + row.batch + '</span>' : '') +
            '</td><td>' + row.main + '</td><td>' + row.bsr + '</td>' +
            '<td>' + row.scheduled + '</td><td>' + row.last + '</td><td class="rt-total">' + row.count +
            '</td><td class="rt-status ct-nc">' + row.badge + '</td></tr>'
        ).join('');
        const mobile = entries.map(row =>
            '<details class="dday-mobile-row"><summary><strong>' + row.retailer + '</strong>' +
            row.badge + '<span>' + (row.count === '-' ? '-' : row.count + '건') + '</span></summary>' +
            '<dl><dt>MAIN / BSR</dt><dd>' + row.main + ' / ' + row.bsr + '</dd>' +
            '<dt>수집 예정</dt><dd>' + row.scheduled + '</dd><dt>마지막 수집</dt><dd>' + row.last +
            '</dd><dt>배치 ID</dt><dd>' + (row.batch || '-') + '</dd></dl></details>'
        ).join('');
        return '<details class="sentiment-category-item" open>' +
            '<summary class="sentiment-category-header"><div class="sentiment-category-info">' +
            '<span class="toggle-icon-small">▶</span><span class="sentiment-category-name">' + product + '</span>' +
            '<span class="dday-date">수집 대상일 ' + esc(data.source_date) + ' · D-DAY</span></div>' +
            '<div class="sentiment-category-stats"><span class="sentiment-category-count">' + summary.count.toLocaleString() +
            '건</span>' + ddayStatusBadge(summary.status) + '</div></summary>' +
            '<div class="sentiment-two-column retail-single-column show"><div class="sentiment-column">' +
            '<div class="sentiment-column-header"><span class="sentiment-column-title">일일</span>' +
            '<div class="sentiment-column-stats"><span class="sentiment-column-count">' + summary.count.toLocaleString() +
            '건</span>' + ddayStatusBadge(summary.status) + '</div></div>' +
            '<div class="retail-rank-wrap"><table class="ct ct-grid"><colgroup>' +
            '<col style="width:20%"><col style="width:8%"><col style="width:8%"><col style="width:21%"><col style="width:21%"><col style="width:10%"><col style="width:12%">' +
            '</colgroup><thead><tr><th style="text-align:left">리테일러</th><th>MAIN</th><th>BSR</th><th>수집 예정 시각</th>' +
            '<th>마지막 수집 시각</th><th>총 건수</th><th>수집 상태</th></tr></thead><tbody>' + body +
            '<tr class="rt-sum"><td>' + (summary.status === 'error' ? '확인된 합계' : '합계') +
            '</td><td>' + summary.mainCount.toLocaleString() + '</td><td>' + summary.bsrCount.toLocaleString() +
            '</td><td></td><td></td><td>' + summary.count.toLocaleString() + '</td><td></td></tr>' +
            '</tbody></table></div><div class="dday-mobile-list">' + mobile + '</div></div></div></details>';
    }).join('');
    return '<details class="check-item" open><summary class="check-main retail-check-main">' +
        '<div class="check-info"><div class="check-name"><span class="toggle-icon">▶</span> ' + countryLabel + '</div>' +
        '<div class="check-description" id="dday-collection-date-' + esc(country) + '">수집 대상일: ' + esc(data.source_date) +
        ' · 수집일: DB 원본 날짜 · 표시 시각: ' + esc(data.display_time_basis || 'KST') +
        (data.collection_window ? ' · 수집 시간: ' + esc(data.collection_window) : '') + '</div></div><div class="check-stats"><div class="check-stat">' +
        '<div class="value">' + overall.count.toLocaleString() + '</div><div class="label">' +
        (overall.status === 'error' ? '확인된 수집량' : '총 수집량') + '</div></div>' +
        ddayStatusBadge(overall.status) + '</div></summary>' +
        '<div class="time-slots-container show"><div class="dday-notice">D-1 검수와 별도인 당일 수집 여부 안내입니다.</div>' +
        '<div class="sentiment-categories">' + categories + '</div></div></details>';
}

function loadDdayCollection(selectedDate, {refresh = false, background = false} = {}) {
    if (!refresh && ddayCollectionPending?.date === selectedDate) return ddayCollectionPending.request;
    ddayCollectionPending?.controller.abort();
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]);
    const request = readDdayCollection(selectedDate, {refresh, background, signal}).finally(() => {
        if (ddayCollectionPending?.request === request) ddayCollectionPending = null;
    });
    ddayCollectionPending = {date:selectedDate, request, controller};
    return request;
}

async function readDdayCollection(selectedDate, {refresh, background, signal}) {
    const container = document.getElementById('dday-collection-list');
    if (!container) return false;
    const requestId = ++ddayCollectionRequestId;
    if (!background) {
        ddayCollectionMarkup = '';
        container.innerHTML = '<div class="check-item"><div class="check-main">수집 현황을 불러오는 중...</div></div>';
    }
    try {
        const query = new URLSearchParams({date:selectedDate});
        query.set(refresh ? 'refresh' : 'reuse_normal', '1');
        const response = await fetch('/dx/layer1/api/collection-status/?' + query,
            {signal, ...(refresh || background ? {cache:'no-store'} : {})});
        if (!response.ok) throw new Error('collection status unavailable');
        const data = await response.json();
        if (data.source_date !== selectedDate) throw new Error('collection status date mismatch');
        if (requestId !== ddayCollectionRequestId) return;
        const markup = renderDdayCollection(data);
        if (markup !== ddayCollectionMarkup) {
            const open = background ? [...container.querySelectorAll('details')].map(detail => detail.open) : [];
            container.innerHTML = markup;
            container.querySelectorAll('details').forEach((detail, index) => {
                if (index < open.length) detail.open = open[index];
            });
        }
        ddayCollectionMarkup = markup;
        const panels = data.countries || [data];
        return !panels.length || panels.some(country => !country.retailers.length
            || ddaySummary(country.retailers).status !== 'received');
    } catch (_) {
        if (requestId !== ddayCollectionRequestId) return;
        ddayCollectionMarkup = '';
        if (background && container.querySelector('details')) {
            if (!container.querySelector('.dday-refresh-error')) {
                container.insertAdjacentHTML('afterbegin', '<p class="dday-refresh-error" role="status">자동 갱신에 실패했습니다. 이전 조회 결과입니다.</p>');
            }
            return;
        }
        container.innerHTML = '<div class="check-item"><div class="check-main">수집 현황 조회 실패 · 다시 조회해 주세요.</div></div>';
    }
}
