(function () {
    'use strict';
    const labels = {abnormal: '이상', review: '확인 필요', normal: '정상', pending: '수집 중', uncollected: '전체 미수집', insufficient: '비교 이력 부족', no_baseline: '기준값 0 · 비교 불가', not_scheduled: '수집 시작 전', preview: '테스트 조회', observing: '관찰 중', unverified_start: '수집 시작 미확인 · 판정 유보', no_scoped_rows: '판정 범위 데이터 없음', not_applicable: '이상 판정 제외'};
    const esc = value => String(value).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    const number = value => value == null ? '—' : Number(value).toLocaleString('ko-KR', {maximumFractionDigits: 1});
    const comparable = row => ['abnormal', 'review', 'normal'].includes(row.status);
    const badge = row => {
        const confirmed = row.review?.active;
        const label = confirmed ? '✓ 정상 확인' : labels[row.status] || '비교 불가';
        if (row.review_target && (['abnormal', 'review'].includes(row.status) || row.review || row.review_history)) {
            return `<button type="button" class="ccs-badge ${confirmed ? 'normal' : esc(row.status)}" data-column-review="${esc(JSON.stringify(row.review_target))}" aria-haspopup="dialog">${esc(!confirmed && row.status === 'abnormal' ? '이상 확인' : label + (row.review_history && !confirmed ? ' · 검수 이력' : ''))}</button>`;
        }
        return `<span class="ccs-badge ${esc(row.status)}">${esc(label)}</span>`;
    };
    const verdictBadge = row => row.review?.active ? '' :
        `<span class="ccs-badge ${esc(row.status)}">${esc(labels[row.status] || '비교 불가')}</span>`;
    const ratio = row => {
        if (!comparable(row)) return '—';
        const rounded = Number(row.ratio.toFixed(2));
        // A rounded 60% must not contradict a normal (>60%) verdict.
        if ((rounded === 30 || rounded === 60) && row.ratio > rounded) return rounded + '% 초과';
        return row.ratio.toLocaleString('ko-KR', {maximumFractionDigits: 2}) + '%';
    };
    const delta = row => comparable(row) ? (row.delta > 0 ? '+' : row.delta < 0 ? '−' : '') + number(Math.abs(row.delta)) + '건' : '—';
    function volatility(row, linkToStatistics = false) {
        if (!['abnormal', 'review'].includes(row.status)) return '';
        const range = row.volatility;
        if (!range) return '<small>건수 범위 자료 없음</small>';
        const low = Math.round(range.count_low);
        const high = Math.round(range.count_high);
        const label = `건수 범위 ${number(low)}~${number(high)}건`;
        if (linkToStatistics) {
            return `<a class="ccs-volatility-link" href="${esc(detail(row, row.column))}" aria-label="${esc(row.column)} ${label}, 통계 상세 보기">${label}</a>`;
        }
        const current = range.current_pct == null ? '' : ` · 당일 ${number(range.current_pct)}%`;
        const rate = `수집률 범위 ${number(range.p10)}~${number(range.p90)}%${current}`;
        return `<div class="ccs-volatility" title="${esc(rate)}"><strong>${label}</strong></div>`;
    }
    const group = row => row.status === 'not_applicable' ? row.status : row.review?.active ? 'confirmed'
        : comparable(row) || row.status === 'uncollected' ? row.status : 'unavailable';
    const rank = row => row.review?.active ? 8 : ({abnormal: 0, review: 1, uncollected: 2, insufficient: 3, no_baseline: 4, pending: 5, normal: 6}[row.status] ?? 7);
    const detail = (data, column) => '/dx/layer1/column-statistics/?' + new URLSearchParams({country: data.country, product: data.product, retailer: data.retailer, date: data.inspection_date || data.comparison_date, days: '7', column});
    function tabs(rows, selected, alerts) {
        const choices = alerts ? [['alerts', '알림'], ['abnormal', '이상'], ['review', '확인 필요'], ['uncollected', '전체 미수집'], ['unavailable', '대기·비교 불가']] : [['all', '전체'], ['abnormal', '이상'], ['review', '확인 필요'], ['uncollected', '전체 미수집'], ['attention', '확인 및 이상'], ['unavailable', '대기·비교 불가']];
        choices.push(['confirmed', '정상 확인']);
        return choices.map(([value, label]) => {
            const count = rows.filter(row => matches(row, value)).length;
            return `<button type="button" class="ccs-filter ${value === selected ? 'active' : ''}" data-status="${value}" aria-pressed="${value === selected}">${label} <strong>${number(count)}</strong></button>`;
        }).join('');
    }
    function matches(row, status) {
        const statusGroup = group(row);
        if (status === 'attention') return ['abnormal', 'review'].includes(statusGroup);
        if (status === 'alerts') return ['abnormal', 'review', 'uncollected'].includes(statusGroup);
        return status === 'all' || statusGroup === status;
    }
    window.ColumnComparison = {labels, esc, number, badge, verdictBadge, ratio, delta, volatility, group, rank, detail, tabs, matches};
})();
