function fallbackCopy(text, onSuccess, onError) {
    const textArea = document.createElement('textarea');
    textArea.value = text;
    textArea.style.position = 'fixed';
    textArea.style.left = '-9999px';
    textArea.style.top = '-9999px';
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    try {
        document.execCommand('copy');
        if (onSuccess) onSuccess();
    } catch (err) {
        console.error('복사 실패:', err);
        if (onError) onError(err);
    }
    document.body.removeChild(textArea);
}

function copyToClipboard(element) {
    const text = element.textContent;
    function showSuccess() {
        element.style.background = '#c8e6c9';
        element.setAttribute('data-copied', 'true');
        setTimeout(() => {
            element.style.background = '#e3f2fd';
            element.removeAttribute('data-copied');
        }, 1000);
    }
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(showSuccess).catch(err => {
            console.error('복사 실패:', err);
            fallbackCopy(text, showSuccess);
        });
    } else {
        fallbackCopy(text, showSuccess);
    }
}

function formatSQL(sql) {
    if (!sql) return sql;
    let formatted = sql.replace(/\s+/g, ' ').trim();
    const keywords = ['SELECT', 'FROM', 'WHERE', 'AND', 'OR', 'ORDER BY', 'GROUP BY', 'HAVING', 'JOIN', 'LEFT JOIN', 'RIGHT JOIN', 'INNER JOIN', 'LIMIT', 'OFFSET'];
    keywords.forEach(kw => {
        const regex = new RegExp(`\\s+(${kw})\\s+`, 'gi');
        formatted = formatted.replace(regex, `\n${kw} `);
    });
    formatted = formatted.replace(/\nAND /gi, '\n    AND ');
    formatted = formatted.replace(/\nOR /gi, '\n    OR ');
    return formatted;
}

function copyQueryToClipboard(element, preserveRaw) {
    const text = element.textContent;
    const clipboardSQL = preserveRaw === true ? text : formatSQL(text);
    function showSuccess() {
        let btn = element.previousElementSibling?.querySelector?.('.btn-copy');
        if (!btn) btn = element.previousElementSibling?.querySelector?.('.btn-copy-query');
        if (!btn && element.nextElementSibling?.classList?.contains('btn-copy-query')) {
            btn = element.nextElementSibling;
        }
        if (btn) {
            const originalText = btn.textContent;
            const originalBg = btn.style.background;
            btn.textContent = '복사됨!';
            btn.style.background = '#22c55e';
            setTimeout(() => {
                btn.textContent = originalText;
                btn.style.background = originalBg || '#3b82f6';
            }, 1500);
        }
    }
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(clipboardSQL).then(showSuccess).catch(err => {
            console.error('복사 실패:', err);
            fallbackCopy(clipboardSQL, showSuccess);
        });
    } else {
        fallbackCopy(clipboardSQL, showSuccess);
    }
}

let layer3ReadRevision = 0;
const layer3ReadRevisions = new Map();

function markLayer3Changed() {
    if (!window.LAYER3?.phase2) return;
    layer3ReadRevision++;
    if (typeof retailerMissingCache !== 'undefined') retailerMissingCache = {};
    if (typeof fieldMissingRequestId !== 'undefined') fieldMissingRequestId++;
    if (typeof fieldMissingInFlight !== 'undefined') fieldMissingInFlight = null;
}

async function layer3FetchAPI(url, forceRefresh = false, options) {
    const revision = layer3ReadRevision;
    const refresh = forceRefresh || (window.LAYER3?.phase2 && revision > 0 && layer3ReadRevisions.get(url) !== revision);
    const data = await fetchAPI(url + (refresh ? (url.includes('?') ? '&' : '?') + 'refresh=1' : ''), options);
    if (window.LAYER3?.phase2 && revision === layer3ReadRevision) layer3ReadRevisions.set(url, revision);
    return data;
}

let currentData = null;
let layer3StatsRequestId = 0;
let layer3DetailRequestId = 0;
let dashboardTimeSeriesState = 'idle';
let renderedLayer3Data = null;
let renderedLayer3Parts = new Map();

function crossFieldProducts() {
    const products = window.LAYER3?.crossFieldProducts;
    if (!products?.length || new Set(products).size !== products.length) {
        throw new Error('Invalid cross-field product list');
    }
    return products;
}

function crossFieldProduct(check) {
    if (check.detail_code) return check.detail_code;
    if (check.name === 'TV Sentiment↔리뷰 일관성') return 'tv';
    if (check.name === 'Comp Product 자사/경쟁사 구분') return 'market';
}

// A zero-count check is valid. An absent, duplicate or unrelated check is not a zero.
function checkedCrossFieldRows(data, date, product) {
    const products = product === 'all' ? crossFieldProducts() : [product];
    const checks = data?.checks;
    if (!Array.isArray(checks) || (data.date && data.date !== date)
        || (data.product_line && data.product_line.toLowerCase() !== product)) {
        throw new Error('Invalid cross-field response');
    }
    const rows = [];
    for (const code of products) {
        const group = checks.filter(row => crossFieldProduct(row) === code);
        const expected = code === 'tv' ? 2 : 1;
        if (group.length === expected && (code !== 'tv' || group.filter(row => row.detail_code === code).length === 1)
            && group.every(row => row.category === SECTION_CATEGORY_MAP.cross_field &&
                (row.status === 'ERROR' || row.load_error ||
                (Number.isFinite(row.checked) && Number.isFinite(row.failed))))) {
            rows.push(...group);
        } else {
            rows.push({category: SECTION_CATEGORY_MAP.cross_field, name: code, detail_code: code,
                status: 'ERROR', error: 'incomplete', load_error: true});
        }
    }
    if (checks.some(row => !products.includes(crossFieldProduct(row)))) {
        rows.push({category: SECTION_CATEGORY_MAP.cross_field, name: '조회 대상 불일치',
            status: 'ERROR', error: 'unexpected_product', load_error: true});
    }
    return rows;
}

async function loadCrossFieldStats(date, forceRefresh = false, product = 'all', signal = AbortSignal.timeout(60000)) {
    const requestId = layer3StatsRequestId;
    try {
        const data = await layer3FetchAPI(`/layer3/api/stats/?date=${encodeURIComponent(date)}&type=${encodeURIComponent(product)}&section=cross_field`,
            forceRefresh, {signal});
        return {...data, checks: checkedCrossFieldRows(data, date, product)};
    } catch (error) {
        if (product !== 'all' || requestId !== layer3StatsRequestId
            || !(isReadDelay(error) || error?.status === 502)) throw error;
        return loadCrossFieldProducts(date, forceRefresh, requestId);
    }
}

async function loadCrossFieldProducts(date, forceRefresh, requestId) {
    const products = crossFieldProducts();
    const signal = AbortSignal.timeout(45000);
    const failures = new Map();
    const results = new Map();
    const queue = [...products];
    async function readProducts() {
        while (queue.length && !signal.aborted && requestId === layer3StatsRequestId) {
            const product = queue.shift();
            try {
                const result = await loadCrossFieldStats(date, forceRefresh, product, signal);
                results.set(product, result.checks);
            } catch (error) {
                if (!signal.aborted && !isReadDelay(error) && error?.status !== 502) {
                    failures.set(product, 'query_failed');
                    console.error('Cross-field query:', error);
                }
            }
        }
    }
    await Promise.all([readProducts(), readProducts()]);
    return {checks: products.flatMap(product => results.get(product) || [{
        category: SECTION_CATEGORY_MAP.cross_field, name: product, detail_code: product,
        checked: 0, passed: 0, failed: 0, status: 'ERROR', error: failures.get(product) || 'timeout', load_error: true
    }])};
}

function isRetryableCrossField(check) {
    return check.category === SECTION_CATEGORY_MAP.cross_field && ['timeout', 'incomplete'].includes(check.error);
}

function isReadDelay(error) {
    return error?.name === 'TimeoutError' || [408, 504].includes(error?.status);
}

async function recoverCrossFieldProducts(state, date, requestId) {
    if (!state.checks?.some(isRetryableCrossField)) return false;
    const supported = new Set(crossFieldProducts());
    const pending = new Set((state.checks || []).filter(check => isRetryableCrossField(check) && supported.has(check.detail_code))
        .map(check => check.detail_code));
    if (pending.size === 0) return false;

    const queue = [...pending];
    const signal = AbortSignal.timeout(30000);
    state.crossFieldRecovering = pending;
    renderData(state);
    async function recover() {
        while (queue.length && !signal.aborted && requestId === layer3StatsRequestId) {
            const product = queue.shift();
            try {
                const result = await loadCrossFieldStats(date, true, product, signal);
                if (requestId !== layer3StatsRequestId) return;
                if (result.checks.every(row => row.status !== 'ERROR' && !row.load_error)) {
                    state.checks = state.checks.filter(row => crossFieldProduct(row) !== product);
                    state.checks.push(...result.checks);
                    sortLayer3Checks(state.checks);
                    refreshLayer3Summary(state);
                }
            } catch (error) {
                if (requestId === layer3StatsRequestId && !isReadDelay(error)) console.error('Cross-field recovery:', error);
            } finally {
                pending.delete(product);
                if (requestId === layer3StatsRequestId) renderData(state);
            }
        }
    }
    try {
        await Promise.all([recover(), recover()]);
    } finally {
        state.crossFieldRecovering = null;
        if (pending.size && requestId === layer3StatsRequestId) renderData(state);
    }
    return true;
}

async function retryLayer3CrossFieldStats() {
    const state = currentData;
    if (!state || state.crossFieldLoading || state.crossFieldRecovering?.size || !(state.checks || []).some(isRetryableCrossField)) return;
    const date = getSelectedDate();
    const requestId = layer3StatsRequestId;
    state.crossFieldLoading = true;
    state.crossFieldRetryError = false;
    renderData(state);
    try {
        const data = await loadCrossFieldStats(date, true);
        if (requestId === layer3StatsRequestId) mergeLayer3Stats(state, data, 'cross_field');
    } catch (error) {
        if (requestId === layer3StatsRequestId) {
            state.crossFieldRetryError = !isReadDelay(error);
            if (state.crossFieldRetryError) console.error('Cross-field retry:', error);
        }
    } finally {
        state.crossFieldLoading = false;
        if (requestId === layer3StatsRequestId) renderData(state);
    }
}

// Time-series queries are expensive and must only run after explicit selection.
async function loadDashboardTimeSeries() {
    if ((window.LAYER3?.section || 'dashboard') !== 'dashboard'
        || !['idle', 'error'].includes(dashboardTimeSeriesState) || !currentData) return;
    const retry = dashboardTimeSeriesState === 'error';
    const requestId = layer3StatsRequestId;
    const state = currentData;
    const date = getSelectedDate();
    dashboardTimeSeriesState = 'loading';
    renderData(state);
    try {
        const data = await layer3FetchAPI(`/layer3/api/stats/?date=${encodeURIComponent(date)}&type=all&section=time_series`, retry);
        if (requestId !== layer3StatsRequestId) return;
        mergeLayer3Stats(state, data, 'time_series');
        dashboardTimeSeriesState = ['ERROR', 'PARTIAL'].includes(data.summary?.status) ||
            (data.checks || []).some(check => check.load_error || check.status === 'ERROR')
            ? 'error' : 'complete';
    } catch (error) {
        if (requestId !== layer3StatsRequestId) return;
        markLayer3SectionError(state, 'time_series');
        dashboardTimeSeriesState = 'error';
    }
    if (requestId !== layer3StatsRequestId) return;
    renderData(state);
}

// 기존 API/규칙 식별자는 유지하고 화면 표시명만 통일한다.
function getLayer3DisplayName(checkName, detailCode) {
    if (
        checkName === 'TV 논리적 일관성'
        || (detailCode === 'tv' && (checkName === 'TV Retail' || checkName === 'SEA Retail'))
    ) {
        return 'SEA Retail';
    }
    return checkName;
}

// product_url 렌더링 헬퍼: 아이콘(링크) + URL 텍스트(잘림)
function renderProductUrl(url) {
    var safe = safeUrl(url);
    if (!safe) return '-';
    return '<span style="display:flex;align-items:center;gap:4px;min-width:0;">'
        + '<a href="' + esc(safe) + '" target="_blank" style="flex-shrink:0;display:flex;color:#2563eb;">' + AppButton.getIcon('external') + '</a>'
        + '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;color:#374151;" title="' + esc(safe) + '">' + esc(safe) + '</span></span>';
}

// ViewStack — 모달 대신 인라인 콘텐츠 교체
const ViewStack = {
    stack: [],
    getContainer() {
        return document.getElementById('categories-container') || document.getElementById('field-missing-section');
    },
    push(html, title) {
        const container = this.getContainer();
        if (!container) return;
        this.stack.push({
            html: container.innerHTML,
            scrollTop: window.scrollY,
            title: AppModal.getTitle('detail')
        });
        container.innerHTML = html;
        window.scrollTo(0, 0);
        // 하위 뷰 진입 시 category-section 배경/보더 제거 (필터바는 유지)
        if (container.classList.contains('category-section')) {
            container.style.background = 'none';
            container.style.border = 'none';
        }
    },
    pop() {
        if (this.stack.length === 0) return false;
        layer3DetailRequestId++;
        const state = this.stack.pop();
        const container = this.getContainer();
        if (container) {
            container.innerHTML = state.html;
            if (state.refreshStats && currentData) renderData(currentData);
            window.scrollTo(0, state.scrollTop);
        }
        // 최상위로 돌아오면 category-section 스타일 복원
        if (this.stack.length === 0) {
            if (container && container.classList.contains('category-section')) {
                container.style.background = '';
                container.style.border = '';
            }
        }
        return true;
    },
    reset(html) {
        this.stack = [];
        const container = this.getContainer();
        if (container) container.innerHTML = html;
    },
    depth() { return this.stack.length; }
};

// 카테고리별 특성 인라인 모드 판별
function isCatSpecInline() {
    return (window.LAYER3 && window.LAYER3.section) === 'category_spec';
}

// 크로스 필드 검증 인라인 모드 판별
function isCrossFieldInline() {
    return (window.LAYER3 && window.LAYER3.section) === 'cross_field';
}

// 인라인 상세 타이틀 HTML (제목 + 날짜)
function _inlineTitle(title) {
    var dateVal = getSelectedDate();
    var dateDisplay = '';
    if (dateVal) {
        var d = new Date(dateVal + 'T00:00:00');
        var weekdays = ['일', '월', '화', '수', '목', '금', '토'];
        dateDisplay = dateVal + '(' + weekdays[d.getDay()] + ')';
    }
    return '<span>' + title + '</span>' + (dateDisplay ? '<span class="inline-detail-date">' + dateDisplay + '</span>' : '');
}

// 초기화
document.addEventListener('DOMContentLoaded', function() {
    initFilterBar();
    loadData();
});

function formatBackupPendingCounts(data) {
    return `SEA TV: ${Number(data.tv_count || 0).toLocaleString()}, ` +
        `SEA REF: ${Number(data.sea_ref_count || 0).toLocaleString()}, ` +
        `SEA LDY: ${Number(data.sea_ldy_count || 0).toLocaleString()}, ` +
        `TSE TV: ${Number(data.tse_tv_count || 0).toLocaleString()}, ` +
        `TSE REF: ${Number(data.tse_ref_count || 0).toLocaleString()}, ` +
        `TSE LDY: ${Number(data.tse_ldy_count || 0).toLocaleString()}, ` +
        `SEIB TV: ${Number(data.seib_tv_count || 0).toLocaleString()}, ` +
        `SEIB REF: ${Number(data.seib_ref_count || 0).toLocaleString()}, ` +
        `SEIB LDY: ${Number(data.seib_ldy_count || 0).toLocaleString()}, ` +
        `SEIB LDY_DRYER: ${Number(data.seib_ldy_dryer_count || 0).toLocaleString()}, ` +
        `SEA LDY_DRYER: ${Number(data.sea_ldy_dryer_count || 0).toLocaleString()}, ` +
        `SEM LDY_DRYER: ${Number(data.sem_ldy_dryer_count || 0).toLocaleString()}`;
}

async function checkBackupStatus() {
    const date = getSelectedDate();
    if (!date) return;
    try {
        const res = await fetch(`/dx/layer1/retail/api/backup-status/?date=${encodeURIComponent(date)}`);
        if (!res.ok) return;
        const data = await res.json();
        if (!data.success || data.pending_count === 0) return;
        const counts = formatBackupPendingCounts(data);

        if (!data.has_backup) {
            const goBackup = await showConfirm(`${date} 미백업 ${data.pending_count}건 (${counts})\n백업 후 검수를 진행해주세요.`, 'warning', { okText: 'Layer 1 이동', cancelText: '계속 조회' });
            if (goBackup) window.location.href = '/dx/layer1/';
        } else {
            const goBackup = await showConfirm(`추가 수집 데이터 ${data.pending_count}건 미백업 (${counts})\n백업 후 검수를 진행해주세요.`, 'warning', { okText: 'Layer 1 이동', cancelText: '계속 조회' });
            if (goBackup) window.location.href = '/dx/layer1/';
        }
    } catch (e) { /* 백업 상태 조회 실패 시 무시 */ }
}


// 섹션 → 카테고리명 매핑
const SECTION_CATEGORY_MAP = {
    'time_series': '시계열 이상치',
    'cross_field': '크로스 필드 검증',
    'category_spec': '카테고리별 특성'
};

function createLayer3StatsState(date) {
    return {
        timestamp: null,
        date: date,
        layer: 3,
        name: '이상치/특수 케이스 검수',
        product_line: 'ALL',
        checks: [],
        summary: {
            total_checked: 0,
            passed: 0,
            failed: 0,
            pass_rate: 0,
            status: 'OK'
        }
    };
}

const LAYER3_SIDEBAR_GROUP_BY_CATEGORY = {
    '시계열 이상치': 'time_series',
    '크로스 필드 검증': 'cross_field',
    '카테고리별 특성': 'category_spec'
};

const LAYER3_CROSSFIELD_SIDEBAR_REGIONS = [
    { name: 'SEA Retail', detailCodes: ['tv', 'sea_ref', 'sea_ldy', 'sea_ldy_dryer'] },
    { name: 'SEDA Retail', detailCodes: ['seda_tv', 'seda_ref', 'seda_ldy'] },
    { name: 'SEIB Retail', detailCodes: ['seib_tv', 'seib_ref', 'seib_ldy', 'seib_ldy_dryer'] },
    { name: 'SEUK Retail', detailCodes: ['seuk_tv', 'seuk_ref', 'seuk_ldy', 'seuk_ldy_dryer'] },
    { name: 'SIEL Retail', detailCodes: ['siel_tv', 'siel_ref', 'siel_ldy'] },
    { name: 'SEG Retail', detailCodes: ['seg_tv', 'seg_ref', 'seg_ldy', 'seg_ldy_dryer'] },
    { name: 'SEM Retail', detailCodes: ['sem_tv', 'sem_ref', 'sem_ldy', 'sem_ldy_dryer'] },
    { name: 'TSE Retail', detailCodes: ['tse_tv', 'tse_ref', 'tse_ldy'] }
];

function resetLayer3SidebarIssueBadges() {
    if (typeof clearSidebarIssueBadges !== 'function') return;
    clearSidebarIssueBadges(Object.values(LAYER3_SIDEBAR_GROUP_BY_CATEGORY).concat('field_missing'));
}

function updateLayer3SidebarIssueBadges(data) {
    if (typeof updateSidebarIssueBadges !== 'function') return;

    Object.entries(LAYER3_SIDEBAR_GROUP_BY_CATEGORY).forEach(function(entry) {
        const categoryName = entry[0];
        const groupKey = entry[1];
        const checks = (data.checks || []).filter(function(check) {
            return check.category === categoryName && !check.load_error && check.status !== 'ERROR';
        });
        if (!(data.checks || []).some(check => check.category === categoryName)) return;
        const hasError = (data.checks || []).some(check => check.category === categoryName && (check.load_error || check.status === 'ERROR'));

        const itemCounts = checks.map(function(check) {
            return {
                name: getLayer3DisplayName(check.name, check.detail_code || ''),
                detailCode: check.detail_code || '',
                count: Number(check.failed || 0)
            };
        });
        checks.forEach(function(check) {
            if (/Sentiment↔리뷰 일관성$/.test(check.name)) {
                itemCounts.push({
                    name: check.name.replace('Sentiment↔리뷰 일관성', 'Sentiment 논리적 일관성'),
                    count: Number(check.failed || 0)
                });
            }
        });

        if (groupKey === 'cross_field') {
            LAYER3_CROSSFIELD_SIDEBAR_REGIONS.forEach(function(region) {
                if ((data.checks || []).some(check => check.category === categoryName
                    && (check.load_error || check.status === 'ERROR')
                    && (!check.detail_code || region.detailCodes.includes(String(check.detail_code).toLowerCase())))) return;
                const regionCount = checks.reduce(function(total, check) {
                    const detailCode = String(check.detail_code || '').toLowerCase();
                    return region.detailCodes.includes(detailCode)
                        ? total + Number(check.failed || 0)
                        : total;
                }, 0);
                itemCounts.push({ name: region.name, count: regionCount });
            });
        }

        const totalCount = checks.reduce(function(total, check) {
            return total + Number(check.failed || 0);
        }, 0);
        updateSidebarIssueBadges(groupKey, hasError ? 0 : totalCount, itemCounts);
    });
}

function refreshLayer3Summary(data) {
    const checks = (data.checks || []).filter(function(check) {
        return !check.load_error && check.status !== 'ERROR';
    });
    const hasError = (data.checks || []).some(check => check.load_error || check.status === 'ERROR');
    const totalChecked = checks.reduce(function(sum, check) {
        return sum + Number(check.checked || 0);
    }, 0);
    const totalFailed = checks.reduce(function(sum, check) {
        return sum + Number(check.failed || 0);
    }, 0);
    const reviewNeeded = checks.reduce((sum, check) => sum + Number(check.review_needed || 0), 0);
    const passed = checks.reduce((sum, check) => sum + Number(check.passed ??
        ((check.checked || 0) - (check.failed || 0) - (check.review_needed || 0))), 0);
    data.summary = {
        total_checked: totalChecked,
        passed: passed,
        review_needed: reviewNeeded,
        failed: totalFailed,
        pass_rate: totalChecked > 0 ? Math.round((passed / totalChecked) * 10000) / 100 : 0,
        status: hasError ? 'PARTIAL' : totalFailed ? 'WARNING' : reviewNeeded ? 'REVIEW_NEEDED' : 'OK',
        has_error: hasError,
        has_results: checks.length > 0
    };
}

function sortLayer3Checks(checks) {
    const categoryOrder = {
        '시계열 이상치': 0,
        '크로스 필드 검증': 1,
        '카테고리별 특성': 2
    };
    checks.sort(function(left, right) {
        return (categoryOrder[left.category] ?? 99) - (categoryOrder[right.category] ?? 99);
    });
}

function mergeLayer3Stats(target, source, section) {
    const category = SECTION_CATEGORY_MAP[section];
    target.checks = target.checks.filter(function(check) {
        return check.category !== category;
    });
    target.checks = target.checks.concat(source.checks || []);

    sortLayer3Checks(target.checks);
    target.timestamp = source.timestamp || target.timestamp;
    refreshLayer3Summary(target);
}

function markLayer3SectionError(target, section, error) {
    const category = SECTION_CATEGORY_MAP[section];
    target.checks = target.checks.filter(function(check) {
        return check.category !== category;
    });
    target.checks.push({
        category: category,
        name: '데이터 로딩 실패',
        description: '해당 검사만 응답하지 않았습니다. 다른 검사 결과는 정상적으로 표시됩니다.',
        checked: 0,
        passed: 0,
        failed: 0,
        status: 'ERROR',
        error: isReadDelay(error) ? 'timeout' : 'query_failed',
        load_error: true
    });
    sortLayer3Checks(target.checks);
    refreshLayer3Summary(target);
}

// 데이터 로드
async function loadData() {
    checkBackupStatus();
    const date = getSelectedDate();
    const section = (window.LAYER3 && window.LAYER3.section) || 'dashboard';
    const requestId = ++layer3StatsRequestId;
    layer3DetailRequestId++;
    dashboardTimeSeriesState = 'idle';

    resetLayer3SidebarIssueBadges();

    // 인라인 상세보기 중이면 현재 보고 있는 항목 저장 (날짜 변경 후 복원용)
    let reopenDetail = null;
    if (section === 'category_spec' && ViewStack.depth() > 0 && window.categorySpecTitle) {
        reopenDetail = window.categorySpecTitle;
    }
    ViewStack.stack = [];  // ViewStack 초기화

    const catContainer = document.getElementById('categories-container');

    // focus 파라미터 확인 (사이드바에서 직접 진입 시)
    const urlParams = new URLSearchParams(window.location.search);
    const focusParam = urlParams.get('focus');
    const detailCodeParam = urlParams.get('detail_code') || '';

    // 상세 화면은 즉시 열고 메뉴 건수는 별도로 갱신한다.
    if (focusParam) {
        if (SECTION_CATEGORY_MAP[section]) {
            (section === 'cross_field' ? loadCrossFieldStats(date)
                : layer3FetchAPI(`/layer3/api/stats/?date=${encodeURIComponent(date)}&type=all&section=${section}`))
                .then(function(data) {
                    if (requestId !== layer3StatsRequestId) return;
                    updateLayer3SidebarIssueBadges(data);
                })
                .catch(function(error) {
                    console.error('Layer3 sidebar counts:', error);
                });
        }
        // 사이드바 하위메뉴 active 동기화
        var expGroup = document.querySelector('.sidebar-group.expanded');
        if (expGroup) {
            expGroup.querySelectorAll('.sidebar-subitem').forEach(function(item) {
                const itemName = item.dataset.sidebarItemName || item.dataset.itemName || item.textContent.trim();
                const itemDetailCode = item.dataset.sidebarDetailCode || item.dataset.detailCode || '';
                item.classList.toggle(
                    'active',
                    itemName === focusParam
                        || (detailCodeParam && itemDetailCode === detailCodeParam)
                );
            });
        }

        if (section === 'field_missing') {
            switchFieldMissingTab(detailCodeParam || focusParam.toLowerCase());
        } else if (section === 'time_series' && SECTION_CATEGORY_MAP[section]) {
            // 시계열 이상치: 사이드메뉴에서는 페이지 내 렌더링
            loadTimeSeriesPage(date, focusParam, detailCodeParam);
        } else if (SECTION_CATEGORY_MAP[section]) {
            showDetail(SECTION_CATEGORY_MAP[section], focusParam, detailCodeParam);
        }

        // focus 파라미터 제거 (뒤로가기 시 중복 방지)
        urlParams.delete('focus');
        const cleanUrl = urlParams.toString() ? `${window.location.pathname}?${urlParams}` : window.location.pathname;
        history.replaceState(null, '', cleanUrl);
        return;
    }

    if (!window.LAYER3?.phase2 && typeof retailerMissingCache !== 'undefined') retailerMissingCache = {};
    if (section === 'field_missing') {
        const product = detailCodeParam || urlParams.get('product_line') || urlParams.get('type');
        if (product) return switchFieldMissingTab(product);
        return loadAllRetailersMissing();
    }

    if (catContainer) {
        catContainer.innerHTML = '<div class="loading">데이터를 불러오는 중...</div>';
    }

    // 시계열 검증은 직접 선택할 때만 조회하여 다른 검사의 DB 작업과 겹치지 않는다.
    if (section === 'dashboard') {
        loadAllRetailersMissing();
        const state = createLayer3StatsState(date);
        currentData = state;
        const sections = ['cross_field', 'category_spec'];
        state.pending_sections = sections.length;
        state.crossFieldLoading = true;
        renderData(state);
        await Promise.allSettled(sections.map(async function(statsSection) {
            try {
                // The combined read can hit the gateway deadline before any product is returned.
                const data = statsSection === 'cross_field' ? await loadCrossFieldProducts(date, false, requestId) : await layer3FetchAPI(
                    `/layer3/api/stats/?date=${encodeURIComponent(date)}&type=all&section=${statsSection}`
                );
                if (requestId !== layer3StatsRequestId) return;
                mergeLayer3Stats(state, data, statsSection);
            } catch (error) {
                if (requestId !== layer3StatsRequestId) return;
                console.error(`Layer3 ${statsSection} Error:`, error);
                markLayer3SectionError(state, statsSection, error);
            }
            if (requestId === layer3StatsRequestId) {
                state.pending_sections--;
                if (statsSection === 'cross_field') state.crossFieldLoading = false;
                currentData = state;
                const recovered = statsSection === 'cross_field' && await recoverCrossFieldProducts(state, date, requestId);
                if (!recovered && requestId === layer3StatsRequestId) renderData(state);
            }
        }));
        return;
    }

    try {
        const sectionParam = `&section=${section}`;
        const data = section === 'cross_field' ? await loadCrossFieldStats(date)
            : await layer3FetchAPI(`/layer3/api/stats/?date=${date}&type=all${sectionParam}`);
        if (requestId !== layer3StatsRequestId) return;
        currentData = data;
        const recovered = section === 'cross_field' && await recoverCrossFieldProducts(data, date, requestId);
        if (requestId !== layer3StatsRequestId) return;
        if (!recovered) renderData(data);

        // 인라인 상세보기 복원 (날짜 변경 시 같은 화면 유지)
        if (reopenDetail) {
            showDetail('카테고리별 특성', reopenDetail);
        }
    } catch (error) {
        if (requestId !== layer3StatsRequestId) return;
        console.error('Error:', error);
        if (section === 'cross_field') {
            const state = createLayer3StatsState(date);
            markLayer3SectionError(state, section, error);
            currentData = state;
            renderData(state);
            return;
        }
        if (catContainer) catContainer.innerHTML = '<div class="loading">데이터 로드 실패</div>';
    }
}


function patchLayer3Cards(container, nextContainer) {
    const indexChildren = parent => {
        const occurrences = new Map();
        return new Map(Array.from(parent.children, child => {
            const key = child.dataset.layer3Card;
            const occurrence = occurrences.get(key) || 0;
            occurrences.set(key, occurrence + 1);
            return [`${occurrence}:${key}`, child];
        }));
    };
    const current = indexChildren(container);
    const nextChildren = indexChildren(nextContainer);
    for (const [currentKey, child] of current) {
        if (!nextChildren.has(currentKey)) child.remove();
    }

    let position = container.firstElementChild;
    for (const [key, next] of nextChildren) {
        let child = current.get(key);
        if (!child) {
            child = next;
        } else if (next.hasAttribute('data-layer3-unchanged')) {
            // The same response rows and position already have a live card.
        } else if (child.hasAttribute('data-layer3-card-list')) {
            if (child.id !== next.id) child.id = next.id;
            patchLayer3Cards(child, next);
        } else if (child.hasAttribute('data-layer3-card-header')) {
            // Keep the user's open state and keyboard focus on both accordion headers.
            for (const attr of ['aria-controls', 'onclick']) {
                if (child.getAttribute(attr) !== next.getAttribute(attr)) {
                    child.setAttribute(attr, next.getAttribute(attr));
                }
            }
            const toggle = child.querySelector('.toggle-icon');
            if (toggle) toggle.id = next.querySelector('.toggle-icon').id;
            const stats = child.querySelector('.category-summary, .check-stats');
            const nextStats = next.querySelector('.category-summary, .check-stats');
            if (!stats.isEqualNode(nextStats)) stats.replaceWith(nextStats);
        } else if (!child.isEqualNode(next)) {
            if (child === position) position = child.nextElementSibling;
            child.remove();
            child = next;
        }
        if (child !== position) container.insertBefore(child, position);
        position = child.nextElementSibling;
    }
}

// 데이터 렌더링
function renderData(data) {
    const section = (window.LAYER3 && window.LAYER3.section) || 'dashboard';
    const filterCategory = SECTION_CATEGORY_MAP[section] || null;
    const supportsCardPatch = section === 'cross_field' || section === 'dashboard';

    updateLayer3SidebarIssueBadges(data);

    if (supportsCardPatch && ViewStack.depth() > 0) {
        ViewStack.stack[0].refreshStats = true;
        return;
    }

    // Summary 업데이트 (대시보드에서만 표시)
    if (!filterCategory) {
        const elChecked = document.getElementById('total-checked');
        const elPassed = document.getElementById('total-passed');
        const elReview = document.getElementById('total-review-needed');
        const elFailed = document.getElementById('total-failed');
        const elRate = document.getElementById('pass-rate');
        const incomplete = data.summary.has_error || data.pending_sections > 0;
        const noResults = incomplete && !data.summary.has_results;
        const prefix = incomplete && !noResults ? '부분 ' : '';
        if (elChecked) elChecked.textContent = noResults ? '-' : prefix + (data.summary.total_checked || 0).toLocaleString();
        if (elPassed) elPassed.textContent = noResults ? '-' : prefix + (data.summary.passed || 0).toLocaleString();
        if (elReview) elReview.textContent = noResults ? '-' : prefix + (data.summary.review_needed || 0).toLocaleString();
        if (elFailed) elFailed.textContent = noResults ? '-' : prefix + (data.summary.failed || 0).toLocaleString();
        if (elRate) elRate.textContent = noResults ? '-' : prefix + (data.summary.pass_rate || 0) + '%';
    }

    // 카테고리별 그룹화
    const categories = {};
    (data.checks || []).forEach(check => {
        if (isRetryableCrossField(check) && data.crossFieldRecovering?.has(check.detail_code)) return;
        const cat = check.category || '기타';
        // 섹션 페이지에서는 해당 카테고리만 표시
        if (filterCategory && cat !== filterCategory) return;
        if (!categories[cat]) {
            categories[cat] = [];
        }
        categories[cat].push(check);
    });

    // 카테고리 아이콘 및 색상 매핑
    const categoryConfig = {
        '시계열 이상치': { icon: '📈', class: 'time-series' },
        '크로스 필드 검증': { icon: '🔗', class: 'cross-field' },
        '카테고리별 특성': { icon: '📊', class: 'category-spec' }
    };

    // 검증 규칙이 있는 체크 항목들 (크로스 필드 검증 항목)
    const crossfieldChecksWithRules = ['TV 논리적 일관성', 'HHP 논리적 일관성', 'TV Sentiment↔리뷰 일관성', 'HHP Sentiment↔리뷰 일관성'];

    // 상태 표시 텍스트 변환
    const statusText = (status) => {
        if (status === 'REVIEW_NEEDED') return '확인 필요';
        if (status === 'ERROR') return '조회 실패';
        if (status === 'LOADING') return '계산 중';
        return status;
    };

    const partialValue = (value, hasError, hasResults) =>
        hasError && !hasResults ? '-' : (hasError ? '부분 ' : '') + value.toLocaleString();

    let html = '';
    const catContainer = document.getElementById('categories-container');
    const canPatch = supportsCardPatch && renderedLayer3Data === data
        && catContainer?.firstElementChild?.hasAttribute('data-layer3-card');
    const nextParts = new Map();
    const reusePart = (key, checks, index) => {
        nextParts.set(key, {checks, index});
        if (!canPatch) return false;
        const previous = renderedLayer3Parts.get(key);
        if (previous?.index !== index || previous.checks.length !== checks.length
            || !checks.every((check, position) => check === previous.checks[position])) return false;
        html += `<div data-layer3-card="${key}" data-layer3-unchanged></div>`;
        return true;
    };

    if ((!filterCategory || section === 'cross_field')
        && (data.crossFieldLoading || (data.checks || []).some(isRetryableCrossField))) {
        html += data.crossFieldRecovering?.size ? '<div data-layer3-card="retry" class="category-summary" role="status">응답이 불완전하거나 지연된 크로스필드 항목을 다시 조회하고 있습니다.</div>'
            : data.crossFieldLoading ? '<div data-layer3-card="retry" class="category-summary" role="status">크로스필드 조회 중…</div>'
            : `<div data-layer3-card="retry" class="category-summary"><span>${data.crossFieldRetryError ? '다시 조회하는 중 오류가 발생했습니다.' : '응답이 불완전하거나 지연된 결과가 있습니다.'}</span> <button type="button" class="btn btn-outline" onclick="retryLayer3CrossFieldStats()">크로스필드 다시 조회</button></div>`;
    }

    if (section === 'dashboard' && dashboardTimeSeriesState !== 'complete') {
        const pending = dashboardTimeSeriesState === 'loading';
        const retry = dashboardTimeSeriesState === 'error' ||
            (pending && (data.checks || []).some(check => check.category === '시계열 이상치'));
        if (retry) {
            html += `<div data-layer3-card="time-series" class="category-summary"><button type="button" class="btn btn-outline" onclick="loadDashboardTimeSeries()" ${pending ? 'disabled' : ''}>${pending ? '조회 중…' : '시계열 다시 조회'}</button></div>`;
        } else {
        html += `<div data-layer3-card="time-series" class="category-section"><div class="category-header">
            <div class="category-title"><div class="category-icon time-series">📈</div><span>시계열 이상치</span></div>
            <div class="category-summary"><span>${pending ? '조회 중' : '선택 시 조회 · 현재 합계에서 제외'}</span>
                <button type="button" class="btn btn-outline" onclick="loadDashboardTimeSeries()" ${pending ? 'disabled' : ''}>${pending ? '조회 중…' : '시계열 검증 조회'}</button>
            </div></div></div>`;
        }
    }

    Object.entries(categories).forEach(([categoryName, checks], catIdx) => {
        const categoryKey = `category:${encodeURIComponent(categoryName)}`;
        if (categoryName !== SECTION_CATEGORY_MAP.cross_field && reusePart(categoryKey, checks, catIdx)) return;
        const config = categoryConfig[categoryName] || { icon: '📋', class: 'time-series' };
        const successfulChecks = checks.filter(c => !c.load_error && c.status !== 'ERROR');
        const totalChecked = successfulChecks.reduce((sum, c) => sum + (c.checked || 0), 0);
        const totalFailed = successfulChecks.reduce((sum, c) => sum + (c.failed || 0), 0);
        const totalReviewNeeded = successfulChecks.reduce((sum, c) => sum + (c.review_needed || 0), 0);
        const hasReviewNeeded = totalReviewNeeded > 0 || checks.some(c => c.status === 'REVIEW_NEEDED');
        const hasLoadError = checks.some(c => c.load_error || c.status === 'ERROR');
        const catStatus = hasLoadError
            ? 'error'
            : (totalFailed > 0
                ? (totalFailed < 10 ? 'warning' : 'critical')
                : (hasReviewNeeded ? 'review_needed' : 'ok'));

        if (filterCategory) {
            // 섹션 페이지: 카테고리 헤더 없이 체크 항목만 표시
            html += `<div data-layer3-card="${categoryKey}" data-layer3-card-list class="category-section"><div data-layer3-card="content" data-layer3-card-list class="category-content" id="cat-content-${catIdx}" style="display:block;">`;
        } else {
            // 대시보드: 카테고리 헤더 + 접기/펼치기
            html += `
            <div data-layer3-card="${categoryKey}" data-layer3-card-list class="category-section">
                <div data-layer3-card="header" data-layer3-card-header class="category-header" onclick="toggleCategory(${catIdx})">
                    <div class="category-title">
                        <div class="category-icon ${config.class}">${config.icon}</div>
                        <span>${esc(categoryName)}</span>
                        <span class="toggle-icon" id="cat-toggle-${catIdx}">▶</span>
                    </div>
                    <div class="category-summary">
                        <div class="category-stat">
                            <div class="value">${partialValue(totalChecked, hasLoadError, successfulChecks.length)}</div>
                            <div class="label">검사</div>
                        </div>
                        <div class="category-stat">
                            <div class="value" style="color: var(--color-critical);">${partialValue(totalFailed, hasLoadError, successfulChecks.length)}</div>
                            <div class="label">이상치</div>
                        </div>
                        ${totalReviewNeeded > 0 ? `<div class="category-stat">
                            <div class="value review-needed-value">${partialValue(totalReviewNeeded, hasLoadError, successfulChecks.length)}</div>
                            <div class="label">확인 필요</div>
                        </div>` : ''}
                        <span class="status-badge ${catStatus === 'error' ? 'critical' : catStatus === 'loading' ? 'warning' : catStatus}">${statusText(catStatus.toUpperCase())}</span>
                    </div>
                </div>
                <div class="category-content" data-layer3-card="content" data-layer3-card-list id="cat-content-${catIdx}">
            `;
        }

        const renderCheckItem = (check, childLabel) => {
            const status = (check.load_error ? 'ERROR' : (check.status || 'OK')).toLowerCase();
            const checkError = status === 'error';
            const reviewNeeded = checkError ? 0 : (check.review_needed || 0);
            const displayName = getLayer3DisplayName(check.name, check.detail_code || '');
            const renderedDisplayName = childLabel || displayName;
            // 카테고리별 특성은 모두 검증 규칙 버튼 표시, 크로스 필드는 특정 항목만
            const hasRules = categoryName === '카테고리별 특성'
                || crossfieldChecksWithRules.includes(check.name)
                || /^SEA (REF|LDY|LDY_DRYER) 논리적 일관성$/.test(check.name || '')
                || /^SEDA (TV|REF|LDY) 논리적 일관성$/.test(check.name || '')
                || /^SIEL (TV|REF|LDY) 논리적 일관성$/.test(check.name || '')
                || /^SEG (TV|REF|LDY|LDY_DRYER) 논리적 일관성$/.test(check.name || '')
                || /^SEM (TV|REF|LDY) 논리적 일관성$/.test(check.name || '')
                || /^TSE (TV|REF|LDY) 논리적 일관성$/.test(check.name || '');
            const rulesBtn = hasRules ? `<button class="btn-rules" onclick="event.stopPropagation(); showRulesModal('${escJs(check.name)}')">검증 규칙</button>` : '';

            let rowClass = checkError ? 'check-item' : 'check-item clickable-row';
            if (childLabel) rowClass += ' crossfield-region-child';
            const rowAction = checkError ? '' : `onclick="showDetail('${escJs(categoryName)}', '${escJs(check.name)}', '${escJs(check.detail_code || '')}')"`;

            return `
                <div data-layer3-card="row:${encodeURIComponent(JSON.stringify([check.detail_code || '', check.name]))}" class="${rowClass}" ${rowAction}>
                    <div class="check-info">
                        <div class="check-name">
                            ${renderCountryFlagLabel(renderedDisplayName)}
                            ${check.threshold ? `<span class="threshold-badge">${esc(String(check.threshold))}</span>` : ''}
                            ${rulesBtn}
                        </div>
                        <div class="check-description">${esc(check.description || '')}</div>
                    </div>
                    <div class="check-stats">
                        <div class="check-stat">
                            <div class="value">${checkError ? '-' : (check.checked || 0).toLocaleString()}</div>
                            <div class="label">검사</div>
                        </div>
                        <div class="check-stat">
                            <div class="value" style="color: var(--color-ok);">${checkError ? '-' : (check.passed || 0).toLocaleString()}</div>
                            <div class="label">정상</div>
                        </div>
                        <div class="check-stat">
                            <div class="value" style="color: var(--color-critical);">${checkError ? '-' : (check.failed || 0).toLocaleString()}</div>
                            <div class="label">이상치</div>
                        </div>
                        ${reviewNeeded > 0 ? `<div class="check-stat">
                            <div class="value review-needed-value">${reviewNeeded.toLocaleString()}</div>
                            <div class="label">확인 필요</div>
                        </div>` : ''}
                        <span class="status-badge ${checkError ? 'critical' : status}">${statusText(status.toUpperCase())}</span>
                    </div>
                </div>
            `;
        };

        if (categoryName === '크로스 필드 검증') {
            const regionGroups = { sea: [], seda: [], seib: [], seuk: [], siel: [], seg: [], sem: [], tse: [] };
            const standaloneChecks = [];
            checks.forEach(check => {
                const detailCode = String(check.detail_code || '').toLowerCase();
                const checkName = String(check.name || '');
                if (
                    detailCode === 'sea_ref'
                    || detailCode === 'sea_ldy'
                    || detailCode === 'sea_ldy_dryer'
                    || (
                        detailCode === 'tv'
                        && (checkName === 'SEA Retail' || checkName === 'TV 논리적 일관성')
                    )
                ) {
                    regionGroups.sea.push(check);
                } else if (/^seda_(tv|ref|ldy)$/.test(detailCode)) {
                    regionGroups.seda.push(check);
                } else if (/^seib_(tv|ref|ldy|ldy_dryer)$/.test(detailCode)) {
                    regionGroups.seib.push(check);
                } else if (/^seuk_(tv|ref|ldy|ldy_dryer)$/.test(detailCode)) {
                    regionGroups.seuk.push(check);
                } else if (/^siel_(tv|ref|ldy)$/.test(detailCode)) {
                    regionGroups.siel.push(check);
                } else if (/^seg_(tv|ref|ldy|ldy_dryer)$/.test(detailCode)) {
                    regionGroups.seg.push(check);
                } else if (/^sem_(tv|ref|ldy|ldy_dryer)$/.test(detailCode)) {
                    regionGroups.sem.push(check);
                } else if (/^tse_(tv|ref|ldy)$/.test(detailCode)) {
                    regionGroups.tse.push(check);
                } else {
                    standaloneChecks.push(check);
                }
            });

            [
                { key: 'sea', title: 'SEA Retail', description: 'SEA TV/REF/LDY 크로스필드 검증' },
                { key: 'seda', title: 'SEDA Retail', description: 'SEDA TV/REF/LDY 크로스필드 검증' },
                { key: 'seib', title: 'SEIB Retail', description: '스페인 MediaMarkt·ECI 크로스필드 검증' },
                { key: 'seuk', title: 'SEUK Retail', description: '영국 리테일 크로스필드 검증' },
                { key: 'siel', title: 'SIEL Retail', description: 'SIEL TV/REF/LDY 크로스필드 검증' },
                { key: 'seg', title: 'SEG Retail', description: 'SEG TV/REF/LDY 크로스필드 검증' },
                { key: 'sem', title: 'SEM Retail', description: 'SEM TV/REF/LDY 크로스필드 검증' },
                { key: 'tse', title: 'TSE Retail', description: 'TSE TV/REF/LDY 크로스필드 검증' },
            ].forEach(region => {
                const groupChecks = regionGroups[region.key];
                if (groupChecks.length === 0) return;
                const groupKey = `region:${region.key}`;
                if (reusePart(groupKey, groupChecks, catIdx)) return;

                const groupResults = groupChecks.filter(check => !check.load_error && check.status !== 'ERROR');
                const groupChecked = groupResults.reduce((sum, check) => sum + (check.checked || 0), 0);
                const groupPassed = groupResults.reduce((sum, check) => sum + (check.passed || 0), 0);
                const groupFailed = groupResults.reduce((sum, check) => sum + (check.failed || 0), 0);
                const groupReviewNeeded = groupResults.reduce((sum, check) => sum + (check.review_needed || 0), 0);
                const groupHasReview = groupReviewNeeded > 0 || groupChecks.some(check => check.status === 'REVIEW_NEEDED');
                const groupHasError = groupChecks.some(check => check.load_error || check.status === 'ERROR');
                const groupStatus = groupHasError
                    ? 'error'
                    : (groupFailed > 0
                        ? (groupFailed < 10 ? 'warning' : 'critical')
                        : (groupHasReview ? 'review_needed' : 'ok'));
                const groupId = `crossfield-region-${catIdx}-${region.key}`;

                html += `
                    <div data-layer3-card="${groupKey}" data-layer3-card-list class="crossfield-region-group">
                        <button type="button" data-layer3-card="header" data-layer3-card-header class="crossfield-region-header"
                                aria-expanded="false" aria-controls="${groupId}"
                                onclick="toggleCrossfieldRegion('${groupId}', this)">
                            <div class="crossfield-region-title">
                                <span class="crossfield-region-arrow">▶</span>
                                <div>
                                    <div class="crossfield-region-name">${renderCountryFlagLabel(region.title)}</div>
                                    <div class="check-description">${region.description}</div>
                                </div>
                            </div>
                            <div class="check-stats">
                                <div class="check-stat">
                                    <div class="value">${partialValue(groupChecked, groupHasError, groupResults.length)}</div>
                                    <div class="label">검사</div>
                                </div>
                                <div class="check-stat">
                                    <div class="value" style="color: var(--color-ok);">${partialValue(groupPassed, groupHasError, groupResults.length)}</div>
                                    <div class="label">정상</div>
                                </div>
                                <div class="check-stat">
                                    <div class="value" style="color: var(--color-critical);">${partialValue(groupFailed, groupHasError, groupResults.length)}</div>
                                    <div class="label">이상치</div>
                                </div>
                                ${groupReviewNeeded > 0 ? `<div class="check-stat">
                                    <div class="value review-needed-value">${partialValue(groupReviewNeeded, groupHasError, groupResults.length)}</div>
                                    <div class="label">확인 필요</div>
                                </div>` : ''}
                                <span class="status-badge ${groupHasError ? 'critical' : groupStatus}">${statusText(groupStatus.toUpperCase())}</span>
                            </div>
                        </button>
                        <div data-layer3-card="content" data-layer3-card-list class="crossfield-region-children" id="${groupId}">
                            ${groupChecks.map(check => {
                                const detailCode = String(check.detail_code || '').toLowerCase();
                                const label = ['seg_ldy_dryer', 'sea_ldy_dryer', 'seib_ldy_dryer', 'seuk_ldy_dryer', 'sem_ldy_dryer'].includes(detailCode) ? 'LDY_DRYER' : detailCode === 'tv' || detailCode === 'seda_tv' || detailCode === 'seib_tv' || detailCode === 'seuk_tv' || detailCode === 'siel_tv' || detailCode === 'seg_tv' || detailCode === 'sem_tv' || detailCode === 'tse_tv'
                                    ? 'TV'
                                    : (detailCode === 'sea_ref' || detailCode === 'seda_ref' || detailCode === 'seib_ref' || detailCode === 'seuk_ref' || detailCode === 'siel_ref' || detailCode === 'seg_ref' || detailCode === 'sem_ref' || detailCode === 'tse_ref' ? 'REF' : 'LDY');
                                return renderCheckItem(check, label);
                            }).join('')}
                        </div>
                    </div>`;
            });

            standaloneChecks.forEach(check => {
                html += renderCheckItem(check, '');
            });
        } else {
            checks.forEach(check => {
                html += renderCheckItem(check, '');
            });
        }

        html += `
                </div>
            </div>
        `;
    });

    if (!html) {
        html = '<div data-layer3-card="empty" class="loading">해당 조건의 데이터가 없습니다.</div>';
    }

    if (catContainer) {
        if (canPatch) {
            const next = document.createElement('template');
            next.innerHTML = html;
            patchLayer3Cards(catContainer, next.content);
        } else {
            catContainer.innerHTML = html;
        }
        renderedLayer3Data = data;
        renderedLayer3Parts = nextParts;
        // 섹션 페이지에서는 카테고리를 자동 펼침
        if (filterCategory) {
            catContainer.querySelectorAll('.category-content').forEach(el => el.classList.add('show'));
            catContainer.querySelectorAll('.toggle-icon').forEach(el => el.classList.add('expanded'));
        }
    }

}

// 카테고리 토글
function toggleCategory(idx) {
    const content = document.getElementById(`cat-content-${idx}`);
    const toggle = document.getElementById(`cat-toggle-${idx}`);

    if (content.classList.contains('show')) {
        content.classList.remove('show');
        toggle.classList.remove('expanded');
    } else {
        content.classList.add('show');
        toggle.classList.add('expanded');
    }
}

// 상세 정보 표시
async function showDetail(category, checkName, detailCode) {
    const requestId = ++layer3DetailRequestId;
    const date = getSelectedDate();
    const section = (window.LAYER3 && window.LAYER3.section) || 'dashboard';

    // 시계열 섹션 페이지에서는 모달 대신 페이지 내 렌더링
    if (section === 'time_series' && category === '시계열 이상치') {
        loadTimeSeriesPage(date, checkName, detailCode);
        return;
    }

    // 사이드바 하위메뉴 active 동기화
    var expGroup = document.querySelector('.sidebar-group.expanded');
    if (expGroup) {
        expGroup.querySelectorAll('.sidebar-subitem').forEach(function(item) {
            const itemName = item.dataset.sidebarItemName || item.dataset.itemName || item.textContent.trim();
            const itemDetailCode = item.dataset.sidebarDetailCode || item.dataset.detailCode || '';
            item.classList.toggle(
                'active',
                itemName === checkName
                    || (detailCode && itemDetailCode === detailCode)
            );
        });
    }

    let apiUrl = '';
    let title = getLayer3DisplayName(checkName, detailCode);

    // API URL 결정
    if (category === '시계열 이상치') {
        let itemType = checkName.includes('HHP') ? 'hhp' : 'tv';
        if (detailCode) {
            apiUrl = `/layer3/api/time-series-detail/?date=${date}&detail_code=${encodeURIComponent(detailCode)}`;
        } else if (checkName.includes('리뷰')) {
            apiUrl = `/layer3/api/review-change-detail/?date=${date}&type=${itemType}`;
        } else {
            let code = '';
            if (checkName.includes('HHP') && checkName.includes('중앙값')) code = 'hhp_price_median';
            else if (checkName.includes('HHP') && checkName.includes('/mo')) code = 'hhp_price_format';
            else if (checkName.includes('TV') && checkName.includes('중앙값')) code = 'tv_price_median';
            if (code) apiUrl = `/layer3/api/time-series-detail/?date=${date}&detail_code=${code}`;
        }
    } else if (category === '크로스 필드 검증') {
        if (checkName.includes('Sentiment')) {
            // Sentiment↔리뷰 일관성 검증
            const type = checkName.includes('TV') ? 'tv' : 'hhp';
            apiUrl = `/layer3/api/sentiment-cross-detail/?date=${date}&type=${type}`;
        } else if (checkName.includes('Comp Product')) {
            // Comp Product 자사/경쟁사 구분
            apiUrl = `/layer3/api/comp-product-cross-detail/?date=${date}`;
        } else {
            // TV/HHP 논리적 일관성
            let type = 'hhp';
            if (detailCode && window.LAYER3?.crossFieldProducts?.includes(detailCode)) type = detailCode;
            else if (['tv', 'sea_ref', 'sea_ldy', 'sea_ldy_dryer', 'seg_tv', 'seg_ref', 'seg_ldy', 'seg_ldy_dryer', 'seib_tv', 'seib_ref', 'seib_ldy', 'seib_ldy_dryer', 'seuk_tv', 'seuk_ref', 'seuk_ldy', 'seuk_ldy_dryer'].includes(detailCode)) type = detailCode;
            else if (detailCode === 'seda_tv' || checkName.includes('SEDA TV')) type = 'seda_tv';
            else if (detailCode === 'seda_ref' || checkName.includes('SEDA REF')) type = 'seda_ref';
            else if (detailCode === 'seda_ldy' || checkName.includes('SEDA LDY')) type = 'seda_ldy';
            else if (detailCode === 'sea_ref' || checkName.includes('SEA REF')) type = 'sea_ref';
            else if (detailCode === 'sea_ldy_dryer' || checkName.includes('SEA LDY_DRYER')) type = 'sea_ldy_dryer';
            else if (detailCode === 'sea_ldy' || checkName.includes('SEA LDY')) type = 'sea_ldy';
            else if (detailCode === 'siel_tv' || checkName.includes('SIEL TV')) type = 'siel_tv';
            else if (detailCode === 'siel_ref' || checkName.includes('SIEL REF')) type = 'siel_ref';
            else if (detailCode === 'siel_ldy' || checkName.includes('SIEL LDY')) type = 'siel_ldy';
            else if (detailCode === 'seg_tv' || checkName.includes('SEG TV')) type = 'seg_tv';
            else if (detailCode === 'seg_ref' || checkName.includes('SEG REF')) type = 'seg_ref';
            else if (detailCode === 'seg_ldy_dryer' || checkName.includes('SEG LDY_DRYER')) type = 'seg_ldy_dryer';
            else if (detailCode === 'seg_ldy' || checkName.includes('SEG LDY')) type = 'seg_ldy';
            else if (detailCode === 'sem_tv' || checkName.includes('SEM TV')) type = 'sem_tv';
            else if (detailCode === 'sem_ref' || checkName.includes('SEM REF')) type = 'sem_ref';
            else if (detailCode === 'sem_ldy_dryer' || checkName.includes('SEM LDY_DRYER')) type = 'sem_ldy_dryer';
            else if (detailCode === 'sem_ldy' || checkName.includes('SEM LDY')) type = 'sem_ldy';
            else if (detailCode === 'tse_tv' || checkName.includes('TSE TV')) type = 'tse_tv';
            else if (detailCode === 'tse_ref' || checkName.includes('TSE REF')) type = 'tse_ref';
            else if (detailCode === 'tse_ldy' || checkName.includes('TSE LDY')) type = 'tse_ldy';
            else if (checkName.includes('TV')) type = 'tv';
            apiUrl = `/layer3/api/cross-field-detail/?date=${date}&type=${type}`;
        }

        // 크로스 필드 섹션 페이지 → 인라인 표시
        if (isCrossFieldInline() && apiUrl) {
            ViewStack.push(`
                <div class="inline-detail">
                    <div class="inline-detail-body"><div class="loading">데이터를 불러오는 중...</div></div>
                </div>
            `);
            try {
                const data = await layer3FetchAPI(apiUrl);
                if (requestId !== layer3DetailRequestId) return;
                if (data.error || data.status === 'error') throw new Error('Cross-field query failed');
                if (checkName.includes('Sentiment') || checkName.includes('Comp Product')) {
                    renderDetailModal(title, category, data);
                } else {
                    if (!Array.isArray(data.rule_summary)) throw new Error('Missing rule summary');
                    renderCrossfieldSummaryContent(title, category, data);
                }
            } catch (error) {
                if (requestId !== layer3DetailRequestId) return;
                console.error('Error:', error);
                const body = document.querySelector('.inline-detail-body');
                if (body) body.innerHTML = '<p>데이터 로드 실패</p>';
            }
            return;
        }
    } else if (category === '카테고리별 특성') {
        // display_name을 그대로 전달하여 동적 처리
        apiUrl = `/layer3/api/category-spec-detail/?date=${date}&display_name=${encodeURIComponent(checkName)}&mode=summary`;

        // 카테고리별 특성 섹션 페이지 → 인라인 표시
        if (isCatSpecInline()) {
            ViewStack.push(`
                <div class="inline-detail">
                    <div class="inline-detail-body"><div class="loading">데이터를 불러오는 중...</div></div>
                </div>
            `);
            return reloadCategorySpecData(date, checkName, title);
        }
    }

    if (!apiUrl) {
        AppModal.setTitle('detail', title);
        AppModal.setBody('detail', '<p>상세 조회 API가 구현되지 않았습니다.</p>');
        AppModal.open('detail');
        return;
    }

    try {
        const data = await layer3FetchAPI(apiUrl);
        if (requestId !== layer3DetailRequestId) return;
        if (data.error || data.status === 'error') throw new Error('Detail query failed');
        renderDetailModal(title, category, data);
    } catch (error) {
        if (requestId !== layer3DetailRequestId) return;
        console.error('Error:', error);
        AppModal.setTitle('detail', title);
        AppModal.setBody('detail', '<p>데이터 로드 실패</p>');
        AppModal.open('detail');
    }
}

// 상세 모달 렌더링
function renderDetailModal(title, category, data) {
    const standalone = category === '크로스 필드 검증' && (title.includes('Sentiment') || title.includes('Comp Product'));
    const items = standalone ? data.anomalies : category === '시계열 이상치' ? data.items : data.rule_summary;
    if (!Array.isArray(items)) throw new Error('Missing detail rows');
    const heading = title + ` (${data.total_anomalies || data.anomaly_items || data.total_changes || data.total_duplicates || 0}건)`;
    if (!isCrossFieldInline()) AppModal.setTitle('detail', heading);

    let html = '';

    if (category === '시계열 이상치') {
        const items = data.items || [];
        if (items.length === 0) {
            html = '<p>이상치 데이터가 없습니다.</p>';
        } else {
            html = '<div id="ts-detail-table"></div>';
        }
    } else if (category === '크로스 필드 검증') {
        // Sentiment 검증인 경우 기존 방식 유지
        if (standalone) {
            const anomalies = data.anomalies || [];
            if (anomalies.length === 0) {
                html = '<p>논리 오류 데이터가 없습니다.</p>';
            } else {
                const hasRetailComId = anomalies.some(row => row.retail_com_id);
                html = '<div class="table-scroll-container"><table class="detail-table"><thead><tr>';
                html += '<th>No.</th>';
                if (hasRetailComId) {
                    html += '<th>ID</th>';
                }
                html += '<th>Item</th><th>Retailer</th><th>Page Type</th><th>오류 내용</th>';
                html += '</tr></thead><tbody>';

                anomalies.forEach((row, idx) => {
                    const errorHtml = (row.errors || []).map(e => `<li>${esc(e.error)}</li>`).join('');
                    html += '<tr>';
                    html += `<td>${idx + 1}</td>`;
                    if (hasRetailComId) {
                        html += `<td>${esc(String(row.retail_com_id || '-'))}</td>`;
                    }
                    html += `<td>${esc(row.item || '-')}</td>`;
                    html += `<td>${esc(row.account_name || '-')}</td>`;
                    html += `<td>${esc(row.page_type || '-')}</td>`;
                    html += `<td><ul class="error-list">${errorHtml}</ul></td>`;
                    html += '</tr>';
                });
                html += '</tbody></table></div>';
            }
        } else {
            // TV/HHP 논리적 일관성 - 공통 함수로 위임 (모달/인라인 모두 처리)
            renderCrossfieldSummaryContent(title, category, data);
            return;
        }
    } else if (category === '카테고리별 특성') {
        // 공통 함수로 위임 (모달/인라인 모두 처리)
        renderCatSpecSummaryContent(title, data);
        return;
    } else {
        html = '<p>상세 데이터를 표시할 수 없습니다.</p>';
    }

    if (standalone && isCrossFieldInline()) {
        const body = document.querySelector('.inline-detail-body');
        if (body) body.innerHTML = _inlineTitle(esc(heading)) + html;
        return;
    }
    AppModal.setBody('detail', html);
    AppModal.open('detail');

    // 시계열 이상치: CommonTable 렌더링
    if (category === '시계열 이상치' && data.items && data.items.length > 0) {
        var container = document.getElementById('ts-detail-table');
        if (container) {
            var columns = [
                { key: 'id', label: 'id', width: 80 },
                { key: 'item', label: 'Item', width: 160 },
                { key: 'account_name', label: 'Retailer', width: 100 },
                { key: 'final_sku_price', label: '가격', width: 120 },
                { key: 'crawl_datetime', label: '수집시간', width: 160 },
                { key: 'product_url', label: 'URL', width: 200 }
            ];
            var table = new CommonTable(container, {
                variant: 'detail',
                columns: columns,
                resize: true,
                vlines: true,
                showTotalCount: true
            });
            table.render();
            table.renderBody(data.items, function(row, idx) {
                var html = '<tr>';
                html += '<td>' + esc(String(row.id || '-')) + '</td>';
                html += '<td>' + esc(row.item || '-') + '</td>';
                html += '<td>' + esc(row.account_name || '-') + '</td>';
                html += '<td>' + esc(row.final_sku_price || '-') + '</td>';
                html += '<td>' + esc(row.crawl_datetime || '-') + '</td>';
                if (row.product_url) {
                    html += '<td><a href="' + esc(row.product_url) + '" target="_blank" style="color:var(--page-color);text-decoration:none;">'
                        + '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align:middle;margin-right:3px;"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>'
                        + esc(row.product_url) + '</a></td>';
                } else {
                    html += '<td>-</td>';
                }
                html += '</tr>';
                return html;
            });
        }
    }
}

function getCrossfieldCountLabel(data) {
    const anomalyCount = Number(data?.total_anomalies || 0);
    if (data?.preview_mode) return `테스트 조회 · ${anomalyCount.toLocaleString()}건`;
    const reviewCount = Number(data?.total_review_needed || 0);
    if (reviewCount > 0) {
        return `이상 ${anomalyCount.toLocaleString()}건 · 확인 필요 ${reviewCount.toLocaleString()}건`;
    }
    return `${anomalyCount.toLocaleString()}건`;
}

function renderCrossfieldReviewTypes(summary) {
    const entries = Object.entries(summary || {}).filter(([, count]) => Number(count) > 0);
    if (entries.length === 0) return '';
    return `<div class="review-type-summary">${entries.map(([label, count]) => `
        <span class="review-type-chip">${esc(label)} <strong>${Number(count).toLocaleString()}건</strong></span>
    `).join('')}</div>`;
}

// 크로스필드 요약 렌더링 (모달 / 인라인 공용)
function renderPageExclusions(exclusions) {
    if (!Array.isArray(exclusions) || exclusions.length === 0) return '';
    return '<details class="crossfield-page-exclusions"><summary>상품페이지 없음 · 검증 제외 '
        + exclusions.length.toLocaleString() + '건</summary><ul>'
        + exclusions.map(function(entry) {
            return '<li>' + [entry.retailer, entry.item || ('ID ' + entry.record_id),
                entry.retailer_sku_name, entry.source_column,
                entry.created_id, entry.original_created_at || entry.created_at, entry.memo]
                .filter(Boolean).map(function(value) { return esc(String(value)); }).join(' · ') + '</li>';
        }).join('') + '</ul></details>';
}

function renderCrossfieldSummaryContent(title, _category, data) {
    const inline = isCrossFieldInline();
    const ruleSummary = data.rule_summary || [];
    const isCanonicalProductLine = /^(SEA_|SEDA_|SEIB_|SEUK_|SIEL_|SEM_|TSE_)/.test(
        String(data.product_line || '').toUpperCase()
    );

    // 현재 상태 저장 (뒤로가기용)
    window.crossfieldSummaryData = data;
    window.crossfieldTitle = title;
    window.crossfieldProductLine = data.product_line;

    const titleText = title + ` (${getCrossfieldCountLabel(data)})`;

    // 날짜 선택 UI (인라인은 상단 필터바 사용)
    let html = '';
    if (!inline) {
        html += `<div style="margin-bottom: 16px; display: flex; align-items: center; gap: 12px;">
            <label style="font-weight: 500;">조회 날짜:</label>
            <input type="date" id="crossfield-date-picker" value="${data.date}"
                style="padding: 6px 10px; border: 1px solid #d1d5db; border-radius: 4px; font-size: 14px;"
                onchange="reloadCrossfieldData(this.value, '${escJs(data.product_line)}', '${escJs(title)}')">
        </div>`;
    }

    html += '<div class="crossfield-summary-toolbar">';
    if (data.source_date && data.source_date !== data.date) {
        html += `<div class="inline-detail-subtitle">검수일 ${esc(data.date)} · 데이터일 ${esc(data.source_date)} · D-1</div>`;
    }
    html += '<button type="button" class="btn-crossfield-guide" onclick="showCrossfieldGuide()">검수 기준 안내</button>';
    html += '</div>';

    html += renderPageExclusions(data.page_exclusions);
    if (ruleSummary.length === 0) {
        html += '<p>논리 오류 데이터가 없습니다.</p>';
    } else {
        // 플레이스홀더 치환용 정보
        const tableName = data.table_name || '';
        const dateCol = data.date_col || '';
        const noReviewTexts = data.no_review_texts || '';
        const targetDate = data.source_date || data.date || '';

        html += '<div class="rule-summary-section">';
        if (inline) html += `<div class="rule-summary-section-header">${_inlineTitle(titleText)}</div>`;
        html += '<div class="rule-summary-container">';
        ruleSummary.forEach((rule, idx) => {
            const fieldDisplay = rule.field2 ? `${rule.field1} ↔ ${rule.field2}` : rule.field1;
            const retailerScope = Array.isArray(rule.retailers) ? rule.retailers.join(' · ') : '';
            const ruleTitle = retailerScope ? (rule.detail_name || fieldDisplay) : fieldDisplay;
            const queryId = `crossfield-query-${idx}`;
            const isRetailCopyQuery = isCanonicalProductLine || String(data.product_line).toUpperCase() === 'TV';
            const displayQuery = isRetailCopyQuery
                ? (rule.query || '쿼리 없음')
                : replaceCrossfieldQueryPlaceholders(
                    rule.query, tableName, dateCol, noReviewTexts, targetDate
                );
            const detailTitle = `${ruleTitle}${retailerScope ? ' [' + retailerScope + ']' : ''} (${rule.error_message})`;
            const errorCount = Number(rule.error_count || 0);
            const reviewCount = Number(rule.review_count || 0);
            const sellerChecks = Object.entries(rule.retailer_checks || {});
            const noComparable = sellerChecks.length && sellerChecks.every(([, stat]) => !stat.checked);
            const countBadges = noComparable
                ? '<span class="rule-count zero">' + (sellerChecks.some(([, stat]) => stat.received)
                    ? '비교 대상 없음' : '검수 대기') + '</span>'
                : rule.preview_mode
                ? `<span class="rule-count zero">테스트 조회 · ${errorCount.toLocaleString()}건</span>`
                : errorCount === 0 && reviewCount === 0
                ? '<span class="rule-count zero">0건</span>'
                : `${errorCount > 0 ? `<span class="rule-count">이상 ${errorCount.toLocaleString()}건</span>` : ''}
                   ${reviewCount > 0 ? `<span class="rule-count review-needed">확인 필요 ${reviewCount.toLocaleString()}건</span>` : ''}`;
            html += `
                <div class="rule-summary-card-wrapper">
                    <div class="rule-summary-card" data-rule-id="${esc(String(rule.rule_id))}" onclick="loadCrossfieldRuleDetail('${escJs(data.product_line.toLowerCase())}', '${escJs(rule.rule_id)}', '${escJs(data.date)}', '${escJs(detailTitle)}')">
                        <div class="rule-info">
                            <div class="rule-name">
                                ${esc(ruleTitle)}
                                <button class="btn-show-query" onclick="event.stopPropagation(); toggleCrossfieldQuery('${escJs(queryId)}')" title="검증 쿼리 보기">SQL</button>
                            </div>
                            ${retailerScope ? `<div class="rule-desc">적용 대상: ${esc(retailerScope)}</div><div class="rule-desc">${esc(fieldDisplay)}</div>` : ''}
                            <div class="rule-desc">${esc(rule.error_message)}</div>
                            ${sellerChecks.map(([retailer, stat]) => `<div class="rule-desc">${esc(retailer)} · ${stat.checked
                                ? '비교 ' + Number(stat.checked).toLocaleString() + '건'
                                : stat.received ? '비교 대상 없음' : '검수 대기'}</div>`).join('')}
                            ${Number(rule.missing_comparison_count || 0) > 0
                                ? `<div class="rule-desc">이전 5일 내 비교 기록 없음 ${Number(rule.missing_comparison_count).toLocaleString()}건</div>`
                                : ''}
                            ${renderCrossfieldReviewTypes(rule.review_type_summary)}
                        </div>
                        <div class="rule-count-group">${countBadges}</div>
                    </div>
                    <div id="${queryId}" class="crossfield-query-box" style="display: none;">
                        <pre>${esc(displayQuery)}</pre>
                        <button class="btn-copy-query" onclick="copyQueryToClipboard(this.previousElementSibling, ${isRetailCopyQuery})">복사</button>
                    </div>
                </div>
            `;
        });
        html += '</div>';
        html += '</div>';
    }

    if (inline) {
        const detailEl = document.querySelector('.inline-detail');
        if (detailEl) {
            detailEl.innerHTML = html;
        }
    } else {
        AppModal.setTitle('detail', titleText);
        AppModal.setBody('detail', html);
        AppModal.open('detail');
    }
}

function toggleCrossfieldRegion(groupId, trigger) {
    const children = document.getElementById(groupId);
    if (!children || !trigger) return;
    const expanded = children.classList.toggle('show');
    trigger.setAttribute('aria-expanded', String(expanded));
    const arrow = trigger.querySelector('.crossfield-region-arrow');
    if (arrow) arrow.classList.toggle('expanded', expanded);
}

function showCrossfieldGuide() {
    const data = window.crossfieldSummaryData || {};
    const productLine = String(data.product_line || '').toUpperCase();
    if (/^(SEA_REF|SEA_LDY)$/.test(productLine)) {
        showSeaCrossfieldGuide();
        return;
    }
    showGenericCrossfieldGuide(data, window.crossfieldTitle || data.label || productLine);
}

function renderCrossfieldGuideRule(rule, showRetailers = true, retailer = '') {
    const fieldDisplay = rule.field2
        ? `${rule.field1 || '-'} ↔ ${rule.field2}`
        : (rule.field1 || rule.detail_code || '-');
    const retailerNames = Array.isArray(rule.retailers)
        ? rule.retailers.map(name => name === 'ALL' ? '전체 리테일러' : name).join(' · ')
        : '';
    const description = (rule.guide_descriptions || {})[retailer]
        || rule.guide_description || rule.error_message || '등록된 검수 조건을 확인합니다.';
    return `<li>
        <strong>${esc(rule.guide_name || rule.detail_name || fieldDisplay)}</strong>
        ${showRetailers && retailerNames ? `<p>적용 대상: ${esc(retailerNames)}</p>` : ''}
        <code>${esc(fieldDisplay)}</code>
        <p>${esc(description)}</p>
    </li>`;
}

function showGenericCrossfieldGuide(data, title) {
    const rules = Array.isArray(data.rule_summary) ? data.rule_summary : [];
    const inspectionDate = data.inspection_date || data.date || '-';
    const sourceDate = data.source_date || data.date || '-';
    const datePolicy = inspectionDate !== sourceDate ? '검수일 D → 데이터일 D-1' : '검수일 D → 데이터일 D';
    const targetName = title || data.label || data.product_line || '크로스필드';
    let ruleItems = '<li><p>등록된 검수 규칙 설명이 없습니다.</p></li>';

    if (rules.length) {
        ruleItems = rules.map(rule => renderCrossfieldGuideRule(rule)).join('');
    }

    const html = `
        <div class="sea-crossfield-guide">
            <div class="sea-guide-scope">
                <div class="sea-guide-scope-title">현재 화면에 적용된 검수 기준</div>
                <div class="sea-guide-scope-items">
                    <span>${esc(targetName)}</span>
                    <span>${esc(datePolicy)}</span>
                    <span>현재 등록된 규칙 ${rules.length}개</span>
                    <span>새 대상도 등록 규칙을 자동 표시</span>
                    ${(data.guide_notes || []).map(note => `<p>${esc(note)}</p>`).join('')}
                </div>
            </div>
            <div class="sea-guide-grid single">
                <section class="sea-guide-card">
                    <div class="sea-guide-card-header">
                        <h3>${esc(targetName)}</h3><span>${rules.length}개</span>
                    </div>
                    <ol class="sea-guide-rule-list">${ruleItems}</ol>
                </section>
            </div>
        </div>`;
    AppModal.setTitle('crossfield-guide', `${targetName} 검수 기준 안내`);
    AppModal.setBody('crossfield-guide', html);
    AppModal.open('crossfield-guide');
}

function showSeaCrossfieldGuide() {
    const data = window.crossfieldSummaryData || {};
    const rules = Array.isArray(data.rule_summary) ? data.rule_summary : [];
    const retailers = [...new Set(rules.flatMap(rule => rule.retailers || []))];
    const cards = retailers.map(retailer => {
        const scopedRules = rules.filter(rule => (rule.retailers || []).includes(retailer));
        return `<section class="sea-guide-card">
            <div class="sea-guide-card-header">
                <h3>${esc(retailer)}</h3><span>${scopedRules.length}개</span>
            </div>
            <ol class="sea-guide-rule-list">${scopedRules.map(rule => renderCrossfieldGuideRule(rule, false, retailer)).join('')}</ol>
        </section>`;
    }).join('');
    const html = `<div class="sea-crossfield-guide">
        <div class="sea-guide-scope">
            <div class="sea-guide-scope-title">현재 화면에 적용된 검수 기준</div>
            <div class="sea-guide-scope-items">
                <span>검수일 D → 데이터일 D-1</span>
                <span>리테일러별 최신 MAIN batch의 MAIN+BSR</span>
                <span>활성 규칙과 적용 리테일러 기준</span>
                <span>NULL·형식 오류는 Layer2에서 확인</span>
            </div>
        </div>
        <div class="sea-guide-grid">${cards || '<p>등록된 검수 규칙 설명이 없습니다.</p>'}</div>
    </div>`;
    AppModal.setTitle('crossfield-guide', 'SEA REF/LDY 크로스필드 검수 기준');
    AppModal.setBody('crossfield-guide', html);
    AppModal.open('crossfield-guide');
}

// 카테고리별 특성 요약 렌더링 (모달 / 인라인 공용)
function renderCatSpecSummaryContent(title, data) {
    window.categorySpecSummaryData = data;
    window.categorySpecTitle = title;
    window.categorySpecDisplayName = title;

    const ruleSummary = data.rule_summary || [];
    const titleText = title + ` (${data.partial ? '부분 ' : ''}${data.total_anomalies || 0}건)`;
    const inline = isCatSpecInline();

    // 날짜 선택기: 모달에서만 표시 (인라인은 상단 필터바 사용)
    let html = data.source_date ? `<p class="inline-detail-subtitle">검수일 ${esc(data.date)} · 수집일 ${esc(data.source_date)}${data.offset_days === -1 ? ' · D-1' : ''}</p>` : '';
    if (!inline) {
        html += `<div style="margin-bottom: 16px; display: flex; align-items: center; gap: 12px;">
            <label style="font-weight: 500;">조회 날짜:</label>
            <input type="date" id="category-spec-date-picker" value="${data.date}"
                style="padding: 6px 10px; border: 1px solid #d1d5db; border-radius: 4px; font-size: 14px;"
                onchange="reloadCategorySpecData(this.value, '${escJs(title)}', '${escJs(title)}')">
        </div>`;
    }

    if (data.partial) {
        const names = (data.failed_rules || []).map(rule => esc(rule.detail_name || rule.detail_code || rule.rule_id));
        html += `<p role="alert">부분 집계 · 조회 실패 규칙 ${names.join(', ')}</p>`;
    }
    if (ruleSummary.length === 0) {
        if (!data.partial) html += '<p>범위 이탈 데이터가 없습니다.</p>';
    } else {
        html += '<div class="rule-summary-section">';
        if (isCatSpecInline()) html += `<div class="rule-summary-section-header">${_inlineTitle(titleText)}</div>`;
        html += '<div class="rule-summary-container">';
        ruleSummary.forEach(rule => {
            html += `
                <div class="rule-summary-card" onclick="loadCategorySpecRuleDetail('${escJs(title)}', '${escJs(rule.rule_id)}', '${escJs(data.date)}', '${escJs(rule.detail_name)}')">
                    <div class="rule-info">
                        <div class="rule-name">${esc(rule.detail_name)}</div>
                        <div class="rule-desc">${esc(rule.error_message)}</div>
                    </div>
                    <div class="rule-count${rule.error_count === 0 ? ' zero' : ''}">${rule.error_count}건</div>
                </div>
            `;
        });
        html += '</div>';
        html += '</div>';
    }

    if (isCatSpecInline()) {
        const detailEl = document.querySelector('.inline-detail');
        if (detailEl) {
            detailEl.innerHTML = html;
        }
    } else {
        AppModal.setTitle('detail', titleText);
        AppModal.setBody('detail', html);
        AppModal.open('detail');
    }
}

// 모달 닫기
function closeModal() {
    AppModal.close('detail');
}

// 크로스필드 쿼리 플레이스홀더 치환
function replaceCrossfieldQueryPlaceholders(query, tableName, dateCol, noReviewTexts, targetDate) {
    if (!query) return '쿼리 없음';
    let result = query;
    result = result.replace(/\{table\}/g, tableName || 'table_name');
    result = result.replace(/\{date_col\}/g, dateCol || 'crawl_datetime');
    result = result.replace(/\{no_review_texts\}/g, noReviewTexts || "'No customer reviews', 'Not yet reviewed', 'No ratings yet'");
    result = result.replace(/%s/g, `'${targetDate}'`);
    return result;
}

// 크로스필드 검증 쿼리 토글
function toggleCrossfieldQuery(queryId) {
    const queryBox = document.getElementById(queryId);
    if (queryBox) {
        queryBox.style.display = queryBox.style.display === 'none' ? 'block' : 'none';
    }
}

// 크로스필드 데이터 날짜 변경 시 재로드
async function reloadCrossfieldData(date, productLine, title) {
    const requestId = ++layer3DetailRequestId;
    const inline = isCrossFieldInline();
    const bodyEl = inline ? document.querySelector('.inline-detail-body') : AppModal.getBody('detail');
    if (bodyEl) bodyEl.innerHTML = '<p style="text-align:center;">데이터를 불러오는 중...</p>';

    try {
        const data = await layer3FetchAPI(`/layer3/api/cross-field-detail/?date=${date}&type=${productLine.toLowerCase()}`);

        if (requestId !== layer3DetailRequestId) return;
        if (data.error) {
            if (bodyEl) bodyEl.innerHTML = `<p style="color: red;">오류: ${esc(data.error)}</p>`;
            return;
        }

        // 공통 렌더링 (모달/인라인 모두 처리)
        if (!Array.isArray(data.rule_summary) || data.status === 'error') throw new Error('Missing rule summary');
        renderCrossfieldSummaryContent(title, '크로스 필드 검증', data);

    } catch (error) {
        if (requestId !== layer3DetailRequestId) return;
        console.error('Error:', error);
        if (bodyEl) bodyEl.innerHTML = '<p style="color: red;">데이터 로드 실패</p>';
    }
}

// 크로스필드 검증 유형별 상세 데이터 로드
async function loadCrossfieldRuleDetail(productLine, ruleId, date, ruleName) {
    const requestId = ++layer3DetailRequestId;
    const inline = isCrossFieldInline();
    const historyDays = getDefaultCrossfieldHistoryDays(productLine);

    if (inline) {
        ViewStack.push(`
            <div class="inline-detail">
                <div class="inline-detail-body"><div class="loading">데이터를 불러오는 중...</div></div>
            </div>
        `);
    } else {
        AppModal.setTitle('detail', ruleName);
        AppModal.setBody('detail', '<p style="text-align:center;">데이터를 불러오는 중...</p>');
    }

    try {
        const data = await layer3FetchAPI(`/layer3/api/cross-field-detail/?date=${date}&type=${productLine}&rule_id=${ruleId}&days=${historyDays}`);

        if (requestId !== layer3DetailRequestId) return;
        if (data.error) {
            const errHtml = `<p style="color: red;">오류: ${esc(data.error)}</p>`;
            if (inline) {
                const body = document.querySelector('.inline-detail-body');
                if (body) body.innerHTML = errHtml;
            } else {
                AppModal.setBody('detail', errHtml);
            }
            return;
        }

        let html = '';

        // 뒤로가기 버튼 (모달에서만, 인라인은 상위 컨테이너에 있음)
        if (!inline) {
            html += `<button class="btn-back" onclick="backToCrossfieldSummary()">← 뒤로가기</button>`;
        }

        if (!Array.isArray(data.anomalies) || data.status === 'error') throw new Error('Missing anomaly list');
        const anomalies = data.anomalies;
        const retailerSummary = data.retailer_summary || {};
        if (anomalies.length === 0) {
            const coverage = Object.values(retailerSummary).filter(info => Object.hasOwn(info, 'checked'));
            if (coverage.length && coverage.every(info => !info.checked)) {
                html += coverage.some(info => info.received)
                    ? '<p>이 규칙을 비교할 수 있는 상품이 없습니다.</p>'
                    : '<p>수집 데이터 도착 후 검수를 시작합니다.</p>';
            } else {
                html += '<p>해당 검증 유형에 대한 이상 또는 확인 필요 데이터가 없습니다.</p>';
            }
        } else {
            // 리테일러별 rows 그룹핑 (건수 계산은 백엔드 retailer_summary 사용)
            const retailerData = {};
            anomalies.forEach(row => {
                const retailer = row.account_name || 'Unknown';
                if (!retailerData[retailer]) {
                    retailerData[retailer] = { rows: [] };
                }
                retailerData[retailer].rows.push(row);
            });

            // 전역에 저장 (리테일러 클릭 시 사용)
            window.crossfieldRetailerData = retailerData;
            window.crossfieldRetailerSummary = retailerSummary;
            window.crossfieldAnomalies = anomalies;
            window.crossfieldProductLine = productLine;
            window.crossfieldDate = date;
            window.crossfieldSourceDate = data.source_date || date;
            window.crossfieldOffsetDays = Number(data.offset_days || 0);
            window.crossfieldRuleName = ruleName;
            window.crossfieldRuleId = data.rule_id || ruleId;
            window.crossfieldSelectFields = data.select_fields || '';
            window.crossfieldRuleFields = [data.field1, data.field2];
            window.crossfieldValidationType = data.validation_type || '';
            window.crossfieldTableName = data.table_name || '';
            window.crossfieldDateCol = data.date_col || 'crawl_datetime';
            window.crossfieldReadonly = data.readonly === true;
            window.crossfieldReviewColumns = Array.isArray(data.review_columns) ? data.review_columns : null;
            window.crossfieldEditableCols = new Set(data.editable_columns || []);
            window.crossfieldRetailerEditableColumns = data.retailer_editable_columns || {};
            window.crossfieldNormalReviews = data.normal_reviews || {};
            window.crossfieldRetailerColumns = data.retailer_columns || {};
            window.crossfieldCopySqlColumns = data.copy_sql_columns || null;
            window.crossfieldDisplayQuery = data.query || '';
            window.crossfieldDisplayQueries = data.queries || {};
            window.crossfieldRecordIdQuery = data.record_id_query === true;
            window.crossfieldDays = data.days || historyDays;
            window.crossfieldPendingEdits = {};

            // 건수는 백엔드 계산값 사용
            const titleText = `${ruleName} (${getCrossfieldCountLabel(data)})`;

            // 리테일러 목록 (rule-summary-card 스타일)
            html += '<div class="rule-summary-section">';
            if (inline) html += `<div class="rule-summary-section-header">${_inlineTitle(titleText)}</div>`;
            html += '<div class="rule-summary-container">';
            Object.keys(retailerSummary).sort().forEach(retailer => {
                const info = retailerSummary[retailer];
                const anomalyCount = Number(info.count || 0);
                const reviewCount = Number(info.review_count || 0);
                if (anomalyCount === 0 && reviewCount === 0) return;
                const retailerCounts = data.preview_mode
                    ? `<span class="rule-count zero">테스트 조회 · ${anomalyCount.toLocaleString()}건</span>`
                    : `${anomalyCount > 0 ? `<span class="rule-count">이상 ${anomalyCount.toLocaleString()}건</span>` : ''}
                    ${reviewCount > 0 ? `<span class="rule-count review-needed">확인 필요 ${reviewCount.toLocaleString()}건</span>` : ''}`;
                html += `
                    <div class="rule-summary-card" data-retailer="${esc(retailer)}" onclick="showRetailerDetail('${escJs(retailer)}')">
                        <div class="rule-info">
                            <div class="rule-name">${esc(retailer)}</div>
                            <div class="rule-desc">${info.items.length} items</div>
                            ${renderCrossfieldReviewTypes(info.review_type_summary)}
                        </div>
                        <div class="rule-count-group">${retailerCounts}</div>
                    </div>
                `;
            });
            html += '</div>';
            html += '</div>';
        }
        if (inline) {
            const detailEl = document.querySelector('.inline-detail');
            if (detailEl) {
                detailEl.innerHTML = `<button class="btn-back" onclick="ViewStack.pop()">← 뒤로가기</button>` + html;
            }
        } else {
            AppModal.setTitle('detail', ruleName + ' (' + getCrossfieldCountLabel(data) + ')');
            AppModal.setBody('detail', html);
        }

    } catch (error) {
        if (requestId !== layer3DetailRequestId) return;
        console.error('Error:', error);
        const errHtml = '<p style="color: red;">데이터 로드 실패</p>';
        if (inline) {
            const detailEl = document.querySelector('.inline-detail');
            if (detailEl) detailEl.innerHTML = errHtml;
        } else {
            AppModal.setBody('detail', errHtml);
        }
    }
}

// HTTP 환경용 폴백 복사 함수
function _showReviewDialog(checkType, callback) {
    fetch('/dx/layer3/api/review-reasons/?check_type=' + encodeURIComponent(checkType))
        .then(function(r) { return r.json(); })
        .then(function(data) {
            var reasons = (data.reasons || []).map(function(r) { return typeof r === 'object' ? r.text : r; });
            var overlay = document.createElement('div');
            overlay.className = 'memo-dialog-overlay';
            var reasonOpts = '<option value="">-- 선택 --</option>';
            reasons.forEach(function(r) { reasonOpts += '<option value="' + esc(r) + '">' + esc(r) + '</option>'; });
            var hideReason = reasons.length === 0;
            overlay.innerHTML = '<div class="memo-dialog">'
                + '<div class="memo-dialog-title">확인</div>'
                + '<div class="memo-dialog-field"' + (hideReason ? ' style="display:none"' : '') + '><label class="memo-dialog-label">이유 <span style="color:#dc2626;">*</span></label>'
                + '<select class="memo-dialog-select" id="review-reason-select">' + reasonOpts + '</select></div>'
                + '<div class="memo-dialog-field"><label class="memo-dialog-label">메모</label>'
                + '<textarea class="memo-dialog-input" id="review-memo" placeholder="메모 입력 (선택사항)" rows="3"></textarea></div>'
                + '<div class="memo-dialog-buttons">'
                + '<button class="memo-dialog-cancel">취소</button>'
                + '<button class="memo-dialog-confirm">확인</button>'
                + '</div></div>';
            document.body.appendChild(overlay);
            requestAnimationFrame(function() { overlay.classList.add('show'); });

            function closeDlg() {
                overlay.classList.remove('show');
                setTimeout(function() { overlay.remove(); }, 200);
            }
            overlay.querySelector('.memo-dialog-cancel').onclick = closeDlg;
            overlay.querySelector('.memo-dialog-confirm').onclick = function() {
                var reason = hideReason ? '' : document.getElementById('review-reason-select').value;
                var memo = document.getElementById('review-memo').value.trim();
                if (!hideReason && !reason) { showToast('이유를 선택해주세요', 'warning'); return; }
                closeDlg();
                callback(reason, memo);
            };
            overlay.addEventListener('click', function(e) {
                if (e.target === overlay) closeDlg();
            });
        })
        .catch(function() {
            showToast('이유 목록 로딩 실패', 'error');
        });
}

async function showRulesModal(checkName) {
    AppModal.setTitle('detail', getLayer3DisplayName(checkName, '') + ' - 검증 규칙');
    AppModal.setBody('detail', '<p style="text-align:center;">로딩 중...</p>');
    AppModal.open('detail');

    // 크로스필드 규칙 체크 (Sentiment, 논리적 일관성)
    const crossfieldChecks = ['TV 논리적 일관성', 'HHP 논리적 일관성', 'TV Sentiment↔리뷰 일관성', 'HHP Sentiment↔리뷰 일관성'];
    const isSeaCrossfield = /^SEA (REF|LDY|LDY_DRYER) 논리적 일관성$/.test(checkName || '');
    const isSielCrossfield = /^SIEL (TV|REF|LDY) 논리적 일관성$/.test(checkName || '');
    const isSegCrossfield = /^SEG (TV|REF|LDY|LDY_DRYER) 논리적 일관성$/.test(checkName || '');
    const isSedaCrossfield = /^SEDA (TV|REF|LDY) 논리적 일관성$/.test(checkName || '');
    const isSeukCrossfield = /^SEUK (TV|REF|LDY|LDY_DRYER) 논리적 일관성$/.test(checkName || '');
    const isSeibCrossfield = /^SEIB (TV|REF|LDY|LDY_DRYER) 논리적 일관성$/.test(checkName || '');
    const isSemCrossfield = /^SEM (TV|REF|LDY|LDY_DRYER) 논리적 일관성$/.test(checkName || '');
    const isTseCrossfield = /^TSE (TV|REF|LDY) 논리적 일관성$/.test(checkName || '');
    const isCrossfield = crossfieldChecks.includes(checkName) || isSeaCrossfield || isSielCrossfield || isSegCrossfield || isSemCrossfield || isTseCrossfield || isSedaCrossfield || isSeibCrossfield || isSeukCrossfield;
    const isRetailCrossfield = isCrossfield && !checkName.includes('Sentiment');

    // checkName에서 category 추출
    let category = 'all';
    let apiUrl = '';

    if (isCrossfield) {
        // 크로스필드 규칙
        if (isSedaCrossfield) {
            category = 'seda_' + checkName.split(' ')[1].toLowerCase() + '_retail';
        } else if (isSeukCrossfield) {
            category = 'seuk_' + checkName.split(' ')[1].toLowerCase() + '_retail';
        } else if (isSeibCrossfield) {
            category = 'seib_' + checkName.split(' ')[1].toLowerCase() + '_retail';
        } else if (checkName.includes('SEA REF')) {
            category = 'sea_ref_retail';
        } else if (checkName.includes('SEA LDY_DRYER')) {
            category = 'sea_ldy_dryer_retail';
        } else if (checkName.includes('SEA LDY')) {
            category = 'sea_ldy_retail';
        } else if (checkName.includes('SIEL TV')) {
            category = 'siel_tv_retail';
        } else if (checkName.includes('SIEL REF')) {
            category = 'siel_ref_retail';
        } else if (checkName.includes('SIEL LDY')) {
            category = 'siel_ldy_retail';
        } else if (checkName.includes('SEG TV')) {
            category = 'seg_tv_retail';
        } else if (checkName.includes('SEG REF')) {
            category = 'seg_ref_retail';
        } else if (checkName.includes('SEG LDY_DRYER')) {
            category = 'seg_ldy_dryer_retail';
        } else if (checkName.includes('SEG LDY')) {
            category = 'seg_ldy_retail';
        } else if (checkName.includes('SEM TV')) {
            category = 'sem_tv';
        } else if (checkName.includes('SEM REF')) {
            category = 'sem_ref';
        } else if (checkName.includes('SEM LDY_DRYER')) {
            category = 'sem_ldy_dryer';
        } else if (checkName.includes('SEM LDY')) {
            category = 'sem_ldy';
        } else if (checkName.includes('TSE TV')) {
            category = 'tse_tv_retail';
        } else if (checkName.includes('TSE REF')) {
            category = 'tse_ref_retail';
        } else if (checkName.includes('TSE LDY')) {
            category = 'tse_ldy_retail';
        } else if (checkName.includes('TV') && checkName.includes('Sentiment')) {
            category = 'tv_sentiment';
        } else if (checkName.includes('HHP') && checkName.includes('Sentiment')) {
            category = 'hhp_sentiment';
        } else if (checkName.includes('TV')) {
            category = 'tv_retail';
        } else if (checkName.includes('HHP')) {
            category = 'hhp_retail';
        }
        apiUrl = isRetailCrossfield
            ? `/layer3/api/cross-field-detail/?date=${getSelectedDate()}&type=${category.replace(/_retail$/, '')}`
            : `/layer3/api/crossfield-rules/?section=${category}`;
    } else {
        // 카테고리별 특성 규칙 (display_name으로 매핑)
        // 먼저 category-rules API에서 모든 규칙을 가져와서 display_name으로 매칭
        apiUrl = `/layer3/api/category-rules/?display_name=${encodeURIComponent(checkName)}`;
    }

    // isCategorySpec 변수 (렌더링용)
    const isCategorySpec = !isCrossfield;

    try {
        const data = await layer3FetchAPI(apiUrl);
        if (data.error_kind === 'timeout' || data.status === 'error' || data.error) {
            AppModal.setBody('detail', '<p>검수 기준을 불러오지 못했습니다. 다시 시도해주세요.</p>');
            return;
        }

        const loadedRules = isRetailCrossfield
            ? (data.rule_summary || [])
            : (data.rules || []);
        if (isRetailCrossfield) {
            const notes = (data.guide_notes || []).map(note => `<p>${esc(note)}</p>`).join('');
            const items = loadedRules.map(rule => renderCrossfieldGuideRule(rule)).join('');
            AppModal.setBody('detail', `<div class="sea-crossfield-guide">${notes}<ol class="sea-guide-rule-list">${items || '<li>등록된 검수 규칙 설명이 없습니다.</li>'}</ol></div>`);
            return;
        }
        if (data.status === 'success' && loadedRules.length > 0) {
            let html = '<ul class="rules-list">';
            loadedRules.forEach((rule, idx) => {
                const retailerInfo = rule.retailer && rule.retailer !== 'all' ? ` (${rule.retailer})` : '';
                const thresholdInfo = rule.threshold ? ` [${rule.threshold}]` : '';

                if (isCategorySpec) {
                    // 카테고리별 특성 규칙 표시 - detail_name 사용
                    html += `
                        <li>
                            <div class="rule-number">${idx + 1}</div>
                            <div class="rule-content">
                                <div class="rule-title">${esc(rule.detail_name)}${esc(retailerInfo)}</div>
                                <div class="rule-desc">${esc(rule.error_message)}</div>
                                <div class="rule-example">${esc(rule.error_message)}${thresholdInfo ? ' / 범위: ' + esc(String(rule.threshold)) : ''}</div>
                            </div>
                        </li>
                    `;
                } else {
                    // 크로스필드 규칙 표시
                    html += `
                        <li>
                            <div class="rule-number">${idx + 1}</div>
                            <div class="rule-content">
                                <div class="rule-title">${esc(rule.field1)}${rule.field2 ? ' ↔ ' + esc(rule.field2) : ''}${esc(retailerInfo)}</div>
                                <div class="rule-desc">${esc(rule.error_message)}</div>
                            </div>
                        </li>
                    `;
                }
            });
            html += '</ul>';
            AppModal.setBody('detail', html);
        } else {
            // API 실패 시 기존 하드코딩 데이터 사용 (fallback)
            const rules = getValidationRules(checkName);
            let html = '<ul class="rules-list">';
            rules.forEach((rule, idx) => {
                html += `
                    <li>
                        <div class="rule-number">${idx + 1}</div>
                        <div class="rule-content">
                            <div class="rule-title">${esc(rule.title)}</div>
                            <div class="rule-desc">${esc(rule.description)}</div>
                            ${rule.example ? `<div class="rule-example">${esc(rule.example)}</div>` : ''}
                        </div>
                    </li>
                `;
            });
            html += '</ul>';
            AppModal.setBody('detail', html);
        }
    } catch (error) {
        console.error('Failed to fetch rules:', error);
        if (isRetailCrossfield) {
            AppModal.setBody('detail', '<p>검수 기준을 불러오지 못했습니다. 다시 시도해주세요.</p>');
            return;
        }
        // 에러 시 기존 하드코딩 데이터 사용 (fallback)
        const rules = getValidationRules(checkName);
        let html = '<ul class="rules-list">';
        rules.forEach((rule, idx) => {
            html += `
                <li>
                    <div class="rule-number">${idx + 1}</div>
                    <div class="rule-content">
                        <div class="rule-title">${rule.title}</div>
                        <div class="rule-desc">${rule.description}</div>
                        ${rule.example ? `<div class="rule-example">${rule.example}</div>` : ''}
                    </div>
                </li>
            `;
        });
        html += '</ul>';
        AppModal.setBody('detail', html);
    }
}

function getCsrfToken() {
    const name = 'csrftoken';
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}

// 시계열 이상치: 사이드메뉴 페이지 렌더링

// 사이드메뉴 서브아이템 클릭
function onSubitemClick(parentSection, checkName, detailCode) {
    var date = getSelectedDate();
    var params = [];
    if (date) params.push('date=' + date);
    if (checkName) params.push('focus=' + encodeURIComponent(checkName));
    if (detailCode) params.push('detail_code=' + encodeURIComponent(detailCode));
    var qs = params.length > 0 ? '?' + params.join('&') : '';

    var sectionUrls = {
        time_series: 'time-series',
        cross_field: 'cross-field',
        category_spec: 'category-spec',
        field_missing: 'field-missing'
    };
    var path = sectionUrls[parentSection] || '';
    window.location.href = '/dx/layer3/' + path + '/' + qs;
}

// 검증 규칙 정적 데이터 (showRulesModal fallback)
function getValidationRules(checkName) {
    const rulesData = {
        'TV 논리적 일관성': [
            {
                title: 'star_rating ↔ count_of_star_ratings 일관성',
                description: 'star_rating(별점)이 존재하는데 count_of_star_ratings(리뷰 수)가 NULL 또는 0인 경우 오류로 판정합니다.',
                example: '오류: star_rating=4.5, count_of_star_ratings=NULL'
            },
            {
                title: 'page_type ↔ 순위 필드 일관성',
                description: 'page_type에 따라 해당 순위 필드가 존재해야 합니다. main→main_rank, bsr→bsr_rank, promotion→promotion_position',
                example: '오류: page_type=main, main_rank=NULL / page_type=bsr, bsr_rank=NULL'
            },
            {
                title: 'promotion_position ↔ promotion_type 일관성 (Bestbuy)',
                description: 'promotion_position이 있는데 promotion_type이 NULL인 경우 오류로 판정합니다. 프로모션 페이지에 노출된 상품은 promotion_type이 있어야 합니다.',
                example: '오류: promotion_position=1, promotion_type=NULL'
            },
            {
                title: 'final_sku_price ↔ original_sku_price 비교',
                description: '최종 가격이 원가보다 높거나 같으면 오류입니다. 월 할부 가격($X/month)은 제외합니다.',
                example: '오류: final=$1,299, original=$999'
            },
            {
                title: '할인율 90% 이상 검증',
                description: '두 가격 필드 간 할인율이 90% 이상인 경우 비정상적인 가격 관계로 판정합니다.',
                example: '오류: final=$99, original=$999 (90% 할인)'
            },
            {
                title: 'count_of_reviews ↔ detailed_review_content 일관성',
                description: '리테일러별 형식으로 검증합니다. Amazon: "N-" 형식, Bestbuy: "|" 구분자 개수, Walmart: "reviewN" 형식',
                example: 'Amazon: 5- / Bestbuy: 구분자 19개=리뷰 20개 / Walmart: review5'
            }
        ],
        'HHP 논리적 일관성': [
            {
                title: 'star_rating ↔ count_of_star_ratings 일관성',
                description: 'star_rating(별점)이 존재하는데 count_of_star_ratings(리뷰 수)가 NULL 또는 0인 경우 오류로 판정합니다.',
                example: '오류: star_rating=4.5, count_of_star_ratings=NULL'
            },
            {
                title: 'page_type ↔ 순위 필드 일관성',
                description: 'page_type에 따라 해당 순위 필드가 존재해야 합니다. main→main_rank, bsr→bsr_rank, trend→trend_rank(Bestbuy)',
                example: '오류: page_type=main, main_rank=NULL / page_type=trend, trend_rank=NULL'
            },
            {
                title: 'promotion_position ↔ promotion_type 일관성 (Bestbuy)',
                description: 'promotion_position이 있는데 promotion_type이 NULL인 경우 오류로 판정합니다. 프로모션 페이지에 노출된 상품은 promotion_type이 있어야 합니다.',
                example: '오류: promotion_position=1, promotion_type=NULL'
            },
            {
                title: 'final_sku_price ↔ original_sku_price 비교',
                description: '할인 가격이 원래 가격보다 높은 경우 오류입니다. 월 할부 가격($X/month)은 제외합니다.',
                example: '오류: final=$1,299, original=$999'
            },
            {
                title: '할인율 90% 이상 검증',
                description: '두 가격 필드 간 할인율이 90% 이상인 경우 비정상적인 가격 관계로 판정합니다.',
                example: '오류: final=$99, original=$999 (90% 할인)'
            },
            {
                title: 'count_of_reviews ↔ detailed_review_content 일관성',
                description: 'HHP는 "reviewN" 형식으로 검증합니다. 리뷰 20개 이상이면 review20, 5개면 review5가 있어야 합니다.',
                example: '오류: count_of_reviews=5, review5=없음 / count_of_reviews=452, review20=없음'
            }
        ]
    };

    return rulesData[checkName] || [];
}
