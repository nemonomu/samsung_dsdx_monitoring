let modalState = {
    type: null,
    tableName: null,
    tableParam: null,
    retailer: null,
    count: 0,
    currentPage: 1,
    totalPages: 1,
    totalGroups: 0,
    nullFieldsData: null,
    selectedField: null
};
var _dupPageSize = 50;
const SEA_TSE_NULL_HISTORY_TABLES = new Set([
    'seuk_tv_retail', 'seuk_ref_retail', 'seuk_ldy_retail', 'seuk_ldy_dryer_retail',
    'seib_tv_retail', 'seib_ref_retail', 'seib_ldy_retail', 'seib_ldy_dryer_retail',
    'seda_tv_retail', 'seda_ref_retail', 'seda_ldy_retail',
    'tv_retail',
    'sea_ref_retail',
    'sea_ldy_retail',
    'sea_ldy_dryer_retail',
    'tse_tv_retail',
    'tse_ref_retail',
    'tse_ldy_retail',
    'sem_tv_retail',
    'sem_ref_retail',
    'sem_ldy_retail',
    'sem_ldy_dryer_retail',
    'seg_tv_retail',
    'seg_ref_retail',
    'seg_ldy_retail',
    'seg_ldy_dryer_retail'
]);
const SIEL_NULL_HISTORY_TABLES = new Set([
    'siel_tv_retail',
    'siel_ref_retail',
    'siel_ldy_retail'
]);

function getDefaultNullHistoryDays(tableParam) {
    const tableCode = String(tableParam || '').toLowerCase();
    return (SEA_TSE_NULL_HISTORY_TABLES.has(tableCode)
        || SIEL_NULL_HISTORY_TABLES.has(tableCode))
        ? 3
        : 1;
}

function getDefaultFormatHistoryDays(tableParam) {
    const tableCode = String(tableParam || '').toLowerCase();
    return (SEA_TSE_NULL_HISTORY_TABLES.has(tableCode)
        || SIEL_NULL_HISTORY_TABLES.has(tableCode))
        ? 3
        : 1;
}

function parseLayer2DetailResponse(response) {
    return response.json()
        .catch(function() { return {}; })
        .then(function(data) {
            if (!response.ok || data.error) {
                throw new Error(data.error || `HTTP ${response.status}`);
            }
            return data;
        });
}

function _escapeTseSqlHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

function _tseSqlLiteral(value) {
    return "'" + String(value == null ? '' : value).replace(/'/g, "''") + "'";
}

function _retailSqlAccountName(data, records, fallback, isSedaRetail = false) {
    const sourceRow = records.find(row => row.account_name != null && String(row.account_name).trim() !== '');
    if (sourceRow) return String(sourceRow.account_name);
    const name = data.query_retailer != null ? data.query_retailer : (fallback || '');
    if (isSedaRetail && name === 'Casas Bahia') return 'CasasBahia';
    if (data.retailer && String(data.retailer).toLowerCase() === String(name).toLowerCase()) {
        return data.retailer;
    }
    return name;
}

function _isTseSqlIdentifier(value, allowQualified) {
    const pattern = allowQualified
        ? /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$/
        : /^[A-Za-z_][A-Za-z0-9_]*$/;
    return pattern.test(String(value || ''));
}

function _tseHistoryStartDate(date, days) {
    const parsed = new Date(date + 'T00:00:00');
    parsed.setDate(parsed.getDate() - Math.max(0, days - 1));
    const year = parsed.getFullYear();
    const month = String(parsed.getMonth() + 1).padStart(2, '0');
    const day = String(parsed.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
}

function _tseNextDate(date) {
    const parsed = new Date(date + 'T00:00:00');
    parsed.setDate(parsed.getDate() + 1);
    const year = parsed.getFullYear();
    const month = String(parsed.getMonth() + 1).padStart(2, '0');
    const day = String(parsed.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
}

function _tseRecordItems(records) {
    return [...new Set(records
        .map(row => row.item)
        .filter(value => value != null && String(value).trim() !== '')
        .map(value => String(value)))].sort();
}

function _tseCountryScope(alias) {
    const prefix = alias ? alias + '.' : '';
    return `(${prefix}country = 'TSE'
       OR ${prefix}country IS NULL
       OR ${prefix}country = '')`;
}

function _buildTseNullQuery(fieldName, data, records, queryColumns, date, days, reviewCopy = false) {
    const tableName = data.actual_table || '';
    const retailer = _retailSqlAccountName(data, records, data.retailer);
    if (!_isTseSqlIdentifier(tableName, true)
        || !_isTseSqlIdentifier(fieldName, false)
        || !queryColumns.length
        || queryColumns.some(col => !_isTseSqlIdentifier(col, false))) {
        return '';
    }

    const retailerSql = _tseSqlLiteral(retailer);
    const sourceDate = data.source_date || date;
    const startDateSql = _tseSqlLiteral(_tseHistoryStartDate(sourceDate, days));
    const nextDateSql = _tseSqlLiteral(_tseNextDate(sourceDate));
    let accountScope = `account_name = ${retailerSql}`;
    if (data.query_include_unassigned === true) {
        accountScope = `(${accountScope} OR account_name IS NULL OR account_name = '')`;
    }

    const items = _tseRecordItems(records);
    const hasMissingItem = records.some(
        row => row.item == null || String(row.item).trim() === ''
    );
    const missingItemIds = [...new Set(records
        .filter(row => row.item == null || String(row.item).trim() === '')
        .map(row => Number(row.id))
        .filter(id => Number.isSafeInteger(id) && id > 0))];
    const recordConditions = [];
    if (items.length > 0) {
        recordConditions.push(
            `item IN (\n${items.map(item => `    ${_tseSqlLiteral(item)}`).join(',\n')}\n  )`
        );
    }
    if (hasMissingItem && missingItemIds.length > 0) {
        recordConditions.push(`id IN (${missingItemIds.join(', ')})`);
    }
    if (recordConditions.length === 0) return '';

    if (reviewCopy) {
        const filters = [
            accountScope, '(' + recordConditions.join(' OR ') + ')',
            'crawl_datetime >= ' + startDateSql, 'crawl_datetime < ' + nextDateSql,
            _tseCountryScope(),
        ];
        return `SELECT *\nFROM ${tableName}\nWHERE ${filters.join('\n  AND ')}\nORDER BY item, crawl_datetime;`;
    }
    return `SELECT *
FROM ${tableName}
WHERE crawl_datetime >= ${startDateSql}
  AND crawl_datetime < ${nextDateSql}
  AND ${accountScope}
  AND ${_tseCountryScope()}
  AND (${recordConditions.join(' OR ')})
ORDER BY item, crawl_datetime;`;

}

function _buildTseNullQueryHtml(fieldName, data, records, queryColumns, date, days) {
    const items = _tseRecordItems(records);
    const ids = records.map(row => row.id).filter(Boolean);
    const query = _buildTseNullQuery(
        fieldName, data, records, queryColumns, date, days
    );
    let html = '<div class="item-query-section">';
    if (items.length > 0) {
        html += `<div class="item-list-box">
            <div class="item-copy-header"><span class="item-copy-title">Item 목록 (${items.length}개)</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
            <div class="item-copy-content">${_escapeTseSqlHtml(items.join(', '))}</div>
        </div>`;
    } else if (ids.length > 0) {
        html += `<div class="item-list-box">
            <div class="item-copy-header"><span class="item-copy-title">ID 목록 (${ids.length}개)</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
            <div class="item-copy-content">${_escapeTseSqlHtml(ids.join(', '))}</div>
        </div>`;
    }
    if (query) {
        const label = `${days}일 수정용 조회 SQL`;
        html += `<div class="query-box">
            <div class="item-copy-header"><span class="item-copy-title">${label} (${_escapeTseSqlHtml(date)} 기준)</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
            <pre class="query-content">${_escapeTseSqlHtml(query)}</pre>
        </div>`;
    }
    html += '</div>';
    return html;
}

function _buildSemTvBatchQuery(data, date, days, recordFilter) {
    if (data.actual_table !== 'dx_sem.dx_sem_tv_retail_com' || !data.active_from || !recordFilter) return '';
    const sourceDate = data.source_date || date;
    const historyStart = _tseHistoryStartDate(sourceDate, days);
    const start = historyStart < data.active_from ? data.active_from : historyStart;
    const rawAccount = data.query_retailer || data.retailer;
    const account = String(rawAccount || '').trim().toLowerCase() === 'samsclub' ? "Sam's Club" : rawAccount;
    // The copy SQL column selector expects an unaliased outer FROM clause.
    const source = 'dx_sem_tv_retail_com';
    const day = alias => `LEFT(BTRIM(CAST(${alias}.crawl_datetime AS TEXT)), 10)`;
    const accountKey = alias => `CASE WHEN LOWER(BTRIM(${alias}.account_name)) = 'samsclub' THEN 'sam''s club' ELSE LOWER(BTRIM(${alias}.account_name)) END`;
    return `SELECT *
FROM ${data.actual_table}
WHERE ${day(source)} BETWEEN ${_tseSqlLiteral(start)} AND ${_tseSqlLiteral(sourceDate)}
  AND ${accountKey(source)} = LOWER(${_tseSqlLiteral(account)})
  AND ${source}.batch_id = (
      SELECT latest.batch_id FROM ${data.actual_table} latest
      WHERE ${day('latest')} = ${day(source)}
        AND ${accountKey('latest')} = ${accountKey(source)}
        AND NULLIF(BTRIM(latest.batch_id), '') IS NOT NULL
      ORDER BY latest.id DESC LIMIT 1
  )
  AND (${recordFilter})
ORDER BY item, crawl_datetime;`;
}

function _buildNullRetailDisplayQuery(fieldName, data, records, date, days, retailer, isTseRetail, reviewCopy = false) {
    if (data.query_sql) return data.query_sql;
    if (isTseRetail) {
        const configured = (data.query_config || {})[fieldName] || [];
        const columns = reviewCopy && !configured.length ? ['id', fieldName] : configured;
        return _buildTseNullQuery(fieldName, data, records, columns, date, days, reviewCopy);
    }
    const tableName = data.actual_table || '';
    const dateColumn = data.date_column || 'crawl_datetime';
    const sourceDate = data.source_date || date;
    if (!_isTseSqlIdentifier(tableName, true)
        || !_isTseSqlIdentifier(dateColumn, false)
        || !/^\d{4}-\d{2}-\d{2}$/.test(sourceDate)) return '';

    const items = _tseRecordItems(records);
    const ids = [...new Set(records.filter(row => row.item == null || String(row.item).trim() === '')
        .map(row => Number(row.id))
        .filter(id => Number.isSafeInteger(id) && id > 0))];
    if (!items.length && !ids.length) return '';

    const accountName = _retailSqlAccountName(data, records, retailer,
        /^dx_seda\./.test(tableName));
    if (tableName === 'dx_seib.dx_seib_tv_retail_com' && data.query_retailer === 'Carrefour') {
        const recordIds = [...new Set(records.map(row => String(row.id)).filter(id => /^[1-9]\d*$/.test(id)))];
        if (!recordIds.length) return '';
        return `SELECT *\nFROM ${tableName}\nWHERE LOWER(BTRIM(account_name)) = 'carrefour'\n  AND id IN (${recordIds.join(', ')})\nORDER BY item, crawl_datetime, id;`;
    }
    const isCostcoDryer = tableName === 'public.ldy_dryer_retail' && accountName.toLowerCase() === 'costco';
    const isSeib = /^dx_seib\./.test(tableName);
    const isSeuk = /^dx_seuk\./.test(tableName);
    const isSiel = /^dx_siel\./.test(tableName);
    const isJiomart = isSiel && String(retailer || '').trim().toLowerCase() === 'jiomart';
    const copySamsClub = reviewCopy && tableName === 'dx_sem.dx_sem_tv_retail_com'
        && ["sam's club", 'samsclub'].includes(String(data.query_retailer || retailer).trim().toLowerCase());
    const dateExpression = isCostcoDryer
        ? `TO_CHAR(NULLIF(BTRIM(CAST(${dateColumn} AS TEXT)), '')::timestamptz AT TIME ZONE 'Asia/Seoul', 'YYYY-MM-DD')`
        : (isSeib || isSeuk) ? `LEFT(BTRIM(CAST(${dateColumn} AS TEXT)), 10)` : dateColumn;
    const historyStart = _tseHistoryStartDate(sourceDate, days);
    const seibStart = (reviewCopy && data.copy_sql_start_date) || '2026-10-18';
    const startDate = isCostcoDryer && historyStart < '2026-10-09' ? '2026-10-09'
        : isSeib && historyStart < seibStart ? seibStart
        : (isSeuk || isSiel || copySamsClub) && data.active_from && historyStart < data.active_from ? data.active_from : historyStart;
    const recordScope = [];
    if (items.length) recordScope.push(`item IN (${items.map(_tseSqlLiteral).join(', ')})`);
    if (ids.length) recordScope.push(`id IN (${ids.join(', ')})`);
    const recordFilter = recordScope.length > 1 ? `(${recordScope.join(' OR ')})` : recordScope[0];
    const semTvBatchQuery = copySamsClub ? '' : _buildSemTvBatchQuery(data, date, days, recordFilter);
    if (semTvBatchQuery) return semTvBatchQuery;
    if (reviewCopy) {
        const zone = isSiel ? ' 00:00:00+09:00' : '';
        const kstDay = `(${dateColumn} AT TIME ZONE 'Asia/Seoul')::date`;
        const filters = [
            `account_name = ${_tseSqlLiteral(copySamsClub ? 'samsclub' : accountName)}`, recordFilter,
        ];
        if (isJiomart) {
            filters.push(startDate === sourceDate
                ? `${kstDay} = ${_tseSqlLiteral(sourceDate)}`
                : `${kstDay} BETWEEN ${_tseSqlLiteral(startDate)} AND ${_tseSqlLiteral(sourceDate)}`);
        } else {
            filters.push(`${dateExpression} >= ${_tseSqlLiteral(startDate + zone)}`,
                `${dateExpression} < ${_tseSqlLiteral(_tseNextDate(sourceDate) + zone)}`);
        }
        return `SELECT *\nFROM ${tableName}\nWHERE ${filters.join('\n  AND ')}\nORDER BY item, ${dateColumn};`;
    }
    const where = [
        `${dateExpression} >= ${_tseSqlLiteral(startDate)}`,
        `${dateExpression} < ${_tseSqlLiteral(_tseNextDate(sourceDate))}`,
        `account_name = ${_tseSqlLiteral(accountName)}`
    ];
    if (days === 1 && data.batch_id != null && data.batch_id !== '') {
        where.push(`batch_id = ${_tseSqlLiteral(data.batch_id)}`);
    }
    where.push(recordFilter);
    return `SELECT *\nFROM ${tableName}\nWHERE ${where.join('\n  AND ')}\nORDER BY item, ${dateColumn};`;
}

function openDetailModal(type, tableName, retailer, count, page = 1, fieldsDetailJson = null, tableCode = null) {
    if (count === 0) { showToast('조회된 데이터가 없습니다.', 'info'); return; }

    const typeNames = { 'null': 'NULL 검증', 'format': '형식 검증', 'duplicate': '중복 검증' };
    const fieldsPayload = type === 'null' && fieldsDetailJson
        ? (typeof fieldsDetailJson === 'string' ? JSON.parse(fieldsDetailJson) : fieldsDetailJson)
        : null;
    const supportsReview = fieldsPayload && fieldsPayload.supports_null_auto_review === true;
    const titleText = `${retailer} - ${typeNames[type]}${supportsReview ? '' : ' 오류'}`;
    const subtitleText = `${renderCountryFlagLabel(tableName)} | ${count}건의 ${supportsReview ? 'NULL 조회 데이터' : '오류 데이터'}`;

    const date = getSelectedDate();
    const tableParam = tableCode || (tableName === 'YouTube' ? 'youtube' :
                       tableName === 'YouTube Logs' ? 'youtube_logs' :
                       tableName === 'YouTube Comments' ? 'youtube_comments' :
                       tableName === 'YouTube Videos' ? 'youtube_videos' :
                       tableName === 'SEA Retail' ? 'tv_retail' :
                       tableName === 'SEA TV' ? 'tv_retail' :
                       tableName === 'SEA REF' ? 'sea_ref_retail' :
                       tableName === 'SEA LDY' ? 'sea_ldy_retail' :
                       tableName === 'SEA LDY_DRYER' ? 'sea_ldy_dryer_retail' :
                       tableName === 'SEDA TV' ? 'seda_tv_retail' :
                       tableName === 'SEDA REF' ? 'seda_ref_retail' :
                       tableName === 'SEDA LDY' ? 'seda_ldy_retail' :
                       tableName === 'SIEL TV' ? 'siel_tv_retail' :
                       tableName === 'SIEL REF' ? 'siel_ref_retail' :
                       tableName === 'SIEL LDY' ? 'siel_ldy_retail' :
                       tableName === 'SEG TV' ? 'seg_tv_retail' :
                       tableName === 'SEG REF' ? 'seg_ref_retail' :
                       tableName === 'SEG LDY' ? 'seg_ldy_retail' :
                       tableName === 'SEG LDY_DRYER' ? 'seg_ldy_dryer_retail' :
                       tableName === 'SEIB TV' ? 'seib_tv_retail' :
                       tableName === 'SEUK TV' ? 'seuk_tv_retail' :
                       tableName === 'SEIB REF' ? 'seib_ref_retail' :
                       tableName === 'SEUK REF' ? 'seuk_ref_retail' :
                       tableName === 'SEIB LDY' ? 'seib_ldy_retail' :
                       tableName === 'SEUK LDY' ? 'seuk_ldy_retail' :
                       tableName === 'SEIB LDY_DRYER' ? 'seib_ldy_dryer_retail' :
                       tableName === 'SEUK LDY_DRYER' ? 'seuk_ldy_dryer_retail' :
                       tableName === 'SEM TV' ? 'sem_tv_retail' :
                       tableName === 'SEM REF' ? 'sem_ref_retail' :
                       tableName === 'SEM LDY_DRYER' ? 'sem_ldy_dryer_retail' :
                       tableName === 'SEM LDY' ? 'sem_ldy_retail' :
                       tableName === 'TV Retail' ? 'tv_retail' :
                       tableName === 'HHP Retail' ? 'hhp_retail' :
                       tableName === 'TSE TV' ? 'tse_tv_retail' :
                       tableName === 'TSE REF' ? 'tse_ref_retail' :
                       tableName === 'TSE LDY' ? 'tse_ldy_retail' :
                       tableName === 'Market' ? 'market' :
                       tableName.toLowerCase().replace(' ', '_'));

    const summary = type === 'null' && fieldsDetailJson
        ? (supportsReview ? Object.assign({}, fieldsPayload, {date}) : {field_counts: fieldsPayload, date})
        : null;
    const defaultDays = type === 'null'
        ? getDefaultNullHistoryDays(tableParam)
        : type === 'format'
            ? getDefaultFormatHistoryDays(tableParam)
            : 1;
    modalState = { type, tableName, tableParam, retailer, count, currentPage: page, totalPages: 1, totalGroups: 0, nullFieldsData: summary, selectedField: null, days: defaultDays };

    const initialBody = summary ? nullFieldSummaryHtml(summary) : '<div class="modal-loading">데이터 로딩 중...</div>';

    if (isInlineMode()) {
        // 섹션 페이지: ViewStack 인라인 교체
        var _d = new Date(date + 'T00:00:00');
        var _w = ['일','월','화','수','목','금','토'][_d.getDay()];
        var dateLabel = date + '(' + _w + ')';
        ViewStack.push(`
            <div class="inline-detail-view">
                <div class="inline-detail-header">
                    <div>
                        <div class="inline-detail-title">${titleText}</div>
                        <div class="inline-detail-subtitle" id="detail-subtitle">${subtitleText}</div>
                    </div>
                    <div style="display:flex;align-items:center;"><div class="inline-detail-date">${dateLabel}</div></div>
                </div>
                <div id="detail-body">${initialBody}</div>
            </div>
        `);
    } else {
        // 대시보드: AppModal
        AppModal.setTitle('l2-detail', titleText);
        AppModal.setBody('l2-detail', '<div id="modal-subtitle" style="font-size:13px;color:var(--text-secondary);margin:-8px 0 16px;">' + subtitleText + '</div><div id="modal-body">' + initialBody + '</div>');
        AppModal.open('l2-detail');
    }

    if (summary) return;

    let apiUrl;
    if (type === 'format') {
        apiUrl = `/dx/layer2/api/format-detail/?table=${tableParam}&retailer=${retailer}&date=${date}&days=${defaultDays}`;
    } else if (type === 'duplicate') {
        apiUrl = `/dx/layer2/api/anomaly-detail/?table=${tableParam}&retailer=${retailer}&date=${date}&page=${page}&page_size=${_dupPageSize}`;
    } else {
        apiUrl = `/dx/layer2/api/detail/?type=${type}&table=${tableParam}&retailer=${retailer}&date=${date}`;
    }

    fetch(apiUrl)
        .then(parseLayer2DetailResponse)
        .then(data => {
            // 중복 검증: 메타데이터가 data.results 안에 있음
            var dupResults = (type === 'duplicate' && data.results) ? data.results : null;
            if (dupResults) {
                modalState.totalPages = Math.max(1, dupResults.total_pages || 0);
                modalState.totalGroups = dupResults.total_review_groups ?? (dupResults.total_groups || 0);
                modalState.count = modalState.totalGroups;
                modalState.currentPage = dupResults.page || 1;
            } else if (data.total_pages) {
                modalState.totalPages = data.total_pages;
                modalState.totalGroups = data.total_groups;
                modalState.currentPage = data.page || 1;
            }

            var subtitle = getDetailSubtitle();
            if (subtitle) {
                subtitle.textContent = dupResults?.total_mapping_groups != null
                    ? `${tableName} | Item 중복 ${dupResults.total_groups}건 · 상품 매핑 확인 필요 ${dupResults.total_mapping_groups}건`
                    : tableName + ' | ' + (modalState.count || 0) + '건의 오류 데이터';
            }

            if (type === 'format') {
                modalState.formatFieldsData = data;
                renderFormatFieldSummary(data, tableParam);
            } else {
                renderDetailTable(type, data, tableParam);
            }
        })
        .catch(error => {
            console.error('Detail Error:', error);
            const body = getDetailBody();
            if (body) body.innerHTML = '<div class="modal-loading" style="color: var(--color-critical);">데이터 로딩 실패</div>';
        });
}

// NULL 필드별 요약 표시
function renderNullFieldSummary(data) {
    modalState.nullFieldsData = data;
    modalState.selectedField = null;
    getDetailBody().innerHTML = nullFieldSummaryHtml(data);
}

function nullFieldSummaryHtml(data) {
    const date = data.date || getSelectedDate();

    // 백엔드에서 계산한 필드별 건수 사용
    const fieldCounts = data.field_counts || {};
    const supportsReview = data.supports_null_auto_review === true;
    const reviewedFields = data.reviewed_fields_detail || {};
    const rawFields = data.raw_fields_detail || {};
    const automaticFields = data.auto_reviewed_fields_detail || {};
    const manualFields = data.manual_reviewed_fields_detail || {};

    let html = '';

    if (!isInlineMode()) {
        html += `<div class="modal-toolbar">
            <div class="modal-date-picker">
                <label>조회 날짜:</label>
                <input type="date" id="null-modal-date" value="${date}"
                    onchange="reloadNullData(this.value)">
            </div>
        </div>`;
    }

    const queryFields = Object.assign({}, fieldCounts);
    if (supportsReview) {
        Object.keys(reviewedFields).concat(Object.keys(rawFields)).forEach(function(field) {
            queryFields[field] = Number(rawFields[field] || 0)
                || (Number(fieldCounts[field] || 0) + Number(reviewedFields[field] || 0));
        });
        html += '<div class="null-review-summary">'
            + '<span class="null-review-status automatic">자동확인 ' + Number(data.auto_reviewed_count || 0) + '건</span>'
            + '<span class="null-review-status manual">수동확인 ' + Number(data.manual_reviewed_count || 0) + '건</span>'
            + '<span>확인된 NULL도 조회할 수 있습니다.</span></div>';
    }
    const sortedFields = Object.entries(queryFields).filter(([, count]) => count > 0).sort((a, b) => b[1] - a[1]);

    if (sortedFields.length === 0) {
        html += '<p style="text-align: center; color: var(--text-secondary);">NULL 오류 데이터가 없습니다.</p>';
    } else {
        html += '<div class="null-field-summary-container">';
        sortedFields.forEach(([field, count]) => {
            const pending = Number(fieldCounts[field] || 0);
            const automatic = Number(automaticFields[field] || 0);
            const manual = Number(manualFields[field] || 0);
            const state = pending > 0 ? 'unreviewed' : (automatic > 0 ? 'automatic' : 'manual');
            const countLabel = pending > 0 ? `확인 필요 ${pending}건`
                : (automatic > 0 ? `자동확인 ${automatic}건` : `확인 완료 ${Number(reviewedFields[field] || 0)}건`);
            html += `
                <div class="null-field-card${supportsReview ? ' null-review-' + state : ''}" onclick="showNullFieldDetail('${field}')">
                    <div class="null-field-card-name">${field}</div>
                    <div class="null-field-card-count">${supportsReview ? countLabel : count + '건'}</div>
                    ${supportsReview ? `<div class="null-review-counts">${automatic > 0 ? `<span class="null-review-status automatic">자동확인 ${automatic}건</span>` : ''} ${manual > 0 ? `<span class="null-review-status manual">수동확인 ${manual}건</span>` : ''}</div>` : ''}
                    ${supportsReview ? `<div class="null-review-counts">확인 완료 ${Number(reviewedFields[field] || 0)}건 · 전체 조회 ${count}건</div>` : ''}
                </div>
            `;
        });
        html += '</div>';
    }

    return html;
}

// NULL 필드별 상세 데이터 표시 — API 호출로 해당 컬럼만 조회
let nullFieldRequestId = 0;
function showNullFieldDetail(fieldName, pushStack = true) {
    const body = getDetailBody();
    const requestId = ++nullFieldRequestId;
    if (body) body.innerHTML = '<div class="modal-loading">데이터 로딩 중...</div>';

    const tableParam = modalState.tableParam;
    const date = modalState.nullFieldsData?.date || getSelectedDate();
    const days = modalState.days || 1;
    const retailer = modalState.retailer || '';

    modalState.selectedField = fieldName;

    const query = new URLSearchParams({
        table: tableParam,
        retailer: retailer,
        date: date,
        days: String(days),
        column: fieldName
    });
    const apiUrl = `/dx/layer2/api/null-detail/?${query.toString()}`;
    const isCurrentRequest = () => requestId === nullFieldRequestId
        && fieldName === modalState.selectedField && body === getDetailBody();

    return fetch(apiUrl)
        .then(parseLayer2DetailResponse)
        .then(data => {
            if (!isCurrentRequest()) return;
            renderNullFieldDetailView(fieldName, data, pushStack);
        })
        .catch(error => {
            if (!isCurrentRequest()) return;
            console.error('Null Field Detail Error:', error);
            if (body) body.innerHTML = '<div class="modal-loading" style="color: var(--color-critical);">상세 조회 실패</div>';
        });
}

let nullReviewSummaryRequestId = 0;
async function refreshNullReviewDetail() {
    const state = modalState;
    const date = state.nullFieldsData?.date || getSelectedDate();
    const requestId = ++nullReviewSummaryRequestId;
    const sameSummary = () => requestId === nullReviewSummaryRequestId
        && state === modalState && date === (state.nullFieldsData?.date || getSelectedDate());
    if (typeof invalidateLayer2SidebarStats === 'function') invalidateLayer2SidebarStats(date);
    if (isInlineMode()) ViewStack.nullReviewStatsDirty = true;
    const query = new URLSearchParams({
        type: 'null', table: state.tableParam,
        retailer: state.retailer || '', date: date
    });
    const detailTask = showNullFieldDetail(state.selectedField, false);
    try {
        const response = await fetch('/dx/layer2/api/detail/?' + query.toString());
        const summary = await parseLayer2DetailResponse(response);
        if (sameSummary() && summary.supports_null_auto_review === true) {
            state.nullFieldsData = Object.assign({}, summary, { date: date });
            if (state.selectedField === null && getDetailBody()) renderNullFieldSummary(state.nullFieldsData);
        }
    } catch (error) {
        if (sameSummary()) showToast('확인은 저장됐지만 요약 갱신에 실패했습니다. 다시 조회해주세요.', 'error');
    }
    return detailTask;
}

// NULL 필드별 상세 데이터 렌더링 (API 응답 기반)
function renderNullFieldDetailView(fieldName, data, pushStack = true) {
    const body = getDetailBody();
    const records = data.results || [];
    const displayConfig = data.display_config || {};
    const queryConfig = data.query_config || {};
    const dateColumn = data.date_column || 'crawl_datetime';
    const tableParam = modalState.tableParam;
    const isSeukTv = tableParam === 'seuk_tv_retail';
    const date = data.date || getSelectedDate();
    const supportsReview = !data.readonly && data.supports_null_auto_review === true;
    const isSeaTv = tableParam === 'tv_retail';
    const isSeaAppliance = /^sea_(ref|ldy|ldy_dryer)_retail$/.test(tableParam);
    const isSeaRetail = isSeaTv || isSeaAppliance;
    const isSielRetail = /^siel_(tv|ref|ldy)_retail$/.test(tableParam);
    const isSemRetail = /^sem_(tv|ref|ldy)_retail$/.test(tableParam);
    const isSegRetail = /^seg_(tv|ref|ldy|ldy_dryer)_retail$/.test(tableParam);
    const isSedaRetail = /^seda_(tv|ref|ldy)_retail$/.test(tableParam);
    const isSeibRetail = /^(seib|seuk)_(tv|ref|ldy|ldy_dryer)_retail$/.test(tableParam);
    const isLegacyRetail = isSeaTv || tableParam === 'hhp_retail';
    const isSeaDMinusOneSource = isSeaRetail || isSedaRetail || tableParam === 'youtube';
    const isRetail = isLegacyRetail || isSeaRetail || isSielRetail
        || isSemRetail || isSegRetail || isSedaRetail || isSeibRetail;
    const isTseRetail = /^tse_(tv|ref|ldy)_retail$/.test(tableParam);
    const usesReviewCopySql = isSeukTv || isTseRetail || (isRetail && tableParam !== 'hhp_retail'
        && !tableParam.startsWith('seuk_'));
    const supportsDayHistory = isLegacyRetail
        || (isSeaAppliance && data.supports_day_history === true)
        || (isSielRetail && data.supports_day_history === true)
        || (isSemRetail && data.supports_day_history === true)
        || (isSegRetail && data.supports_day_history === true)
        || (isSedaRetail && data.supports_day_history === true)
        || (isSeibRetail && data.supports_day_history === true)
        || (isTseRetail && data.supports_day_history === true);
    const defaultDays = getDefaultNullHistoryDays(tableParam);
    const currentDays = supportsDayHistory
        ? Math.min(
            30,
            Math.max(1, Number(data.history_days || modalState.days || defaultDays))
        )
        : 1;
    if (supportsDayHistory) modalState.days = currentDays;
    const sourceScope = (isSeaDMinusOneSource || isSielRetail) && data.source_date
        ? ` | 검수일 ${data.inspection_date || date} · 데이터일 ${data.source_date}`
        : '';

    const fieldConfig = displayConfig[fieldName] || {};
    const selectColumns = fieldConfig.select_columns || [];
    const columnHeaders = fieldConfig.column_headers || {};
    const queryColumns = queryConfig[fieldName] || [];
    const daysInputHtml = supportsDayHistory ? `<div style="display:flex;align-items:center;gap:6px;margin-right:12px;">
        <label style="font-size:12px;color:var(--text-secondary);white-space:nowrap;">일수:</label>
        <input type="number" id="detail-days" value="${currentDays}" min="1" max="30"
            style="width:50px;padding:3px 6px;border:1px solid var(--border-color,#e2e8f0);border-radius:4px;font-size:12px;text-align:center;"
            onkeydown="if(event.key==='Enter')reloadNullDays()">
        <button onclick="reloadNullDays()" style="padding:3px 10px;font-size:12px;border:1px solid var(--border-color,#e2e8f0);border-radius:4px;background:var(--page-color,#0d9488);color:#fff;cursor:pointer;white-space:nowrap;">조회</button>
    </div>` : '';

    // 칼럼 설정: displayConfig가 있으면 동적 생성, 없으면 기본 config 사용
    var columns;
    if (selectColumns.length > 0) {
        columns = selectColumns.map(function(col) {
            const isRetailSourceDate = col === 'crawl_datetime'
                || col === 'crawl_strdatetime';
            return {
                key: col,
                label: isRetailSourceDate ? col : (columnHeaders[col] || col),
                width: isRetailSourceDate ? 190 : 120
            };
        });
    } else {
        columns = getColumnConfig('null', tableParam);
    }

    // Item/쿼리 HTML
    var itemQueryHtml = '';
    if (!isInlineMode()) {
        itemQueryHtml += `<div class="modal-toolbar">
            <button class="btn-back" onclick="backToNullFieldSummary()">← 뒤로가기</button>
            <div class="modal-date-picker">
                <label>조회 날짜:</label>
                <input type="date" id="null-modal-date" value="${date}"
                    onchange="reloadNullData(this.value)">
            </div>
            ${(isRetail || isTseRetail) ? daysInputHtml : ''}
        </div>`;
        itemQueryHtml += `<h4 style="margin-bottom: 12px; font-size: 15px;">${fieldName} NULL ${supportsReview ? '검수 조회' : '오류'} (${records.length}건)</h4>`;
    }

    if (records.length === 0) {
        var emptyHtml = itemQueryHtml + '<p>해당 필드의 NULL 오류 데이터가 없습니다.</p>';
        if (isInlineMode()) {
            var _de = new Date(date + 'T00:00:00');
            var _we = ['일','월','화','수','목','금','토'][_de.getDay()];
            var wrapper = `<div class="inline-detail-view">
                <div class="inline-detail-header"><div>
                    <div class="inline-detail-title">${fieldName} NULL 오류 (0건)</div>
                    <div class="inline-detail-subtitle" id="detail-subtitle">${renderCountryFlagLabel(modalState.tableName)} | ${modalState.retailer}${sourceScope}</div>
                </div><div class="inline-detail-date">${date}(${_we})</div></div>
                <div id="detail-body">${emptyHtml}</div>
            </div>`;
            if (pushStack) ViewStack.push(wrapper); else { var c = ViewStack.getContainer(); if (c) c.innerHTML = wrapper; }
        } else {
            body.innerHTML = emptyHtml;
        }
        return;
    }

    // Item/쿼리 섹션 생성 (retail만)
    const allowedCopyColumns = data.copy_sql_columns || data.select_cols || selectColumns;
    const copyTable = data.actual_table || '';
    const copySqlBuilder = typeof window !== 'undefined' && window.RetailReviewColumns;
    const baseCopySql = usesReviewCopySql ? _buildNullRetailDisplayQuery(
        fieldName, data, records, date, currentDays, modalState.retailer || '', isTseRetail, true
    ) : '';
    const initialCopySql = baseCopySql && copySqlBuilder ? copySqlBuilder.projectCopySql(
        columns.map(column => column.key), allowedCopyColumns, baseCopySql, copyTable
    ) : baseCopySql;
    const copyQueryId = usesReviewCopySql ? 'id="retail-null-copy-query"' : '';
    if (isRetail || isTseRetail) {
        const items = [...new Set(records.map(r => r.item).filter(Boolean))].sort();
        const ids = records.map(r => r.id).filter(Boolean);

        if (isInlineMode()) {
            var listLabel = items.length > 0 ? 'Item 목록 (' + items.length + '개)' : ids.length > 0 ? 'ID 목록 (' + ids.length + '개)' : '';
            var listContent = items.length > 0 ? items.join(', ') : ids.join(', ');
            var inlineQuery = usesReviewCopySql ? initialCopySql : _buildNullRetailDisplayQuery(
                fieldName, data, records, date, currentDays, modalState.retailer || '', isTseRetail
            );
            var inlineListHtml = '';
            if (listLabel) {
                inlineListHtml = `<div class="item-toggle-section">
                    <div class="item-toggle-header" onclick="var c=this.nextElementSibling;var h=c.style.display==='none';c.style.display=h?'':'none';this.querySelector('.toggle-arrow').textContent=h?'▾':'▸';">
                        <span class="toggle-arrow">▸</span> ${listLabel}
                    </div>
                    <div class="item-toggle-content" style="display:none;">
                        <div class="item-copy-header"><span class="item-copy-title">${listLabel}</span><button class="btn-copy" onclick="event.stopPropagation();copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                        <div class="item-copy-content">${_escapeTseSqlHtml(listContent)}</div>
                    </div>
                </div>`;
            }
            var inlineQueryHtml = (inlineQuery || baseCopySql) ? `<div class="query-box">
                <div class="item-copy-header"><span class="item-copy-title">${currentDays}일치 ${items.length ? 'Item' : 'ID'} 조회 SQL</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                <pre ${copyQueryId} class="query-content">${_escapeTseSqlHtml(inlineQuery)}</pre>
            </div>` : '';
            if (inlineListHtml || inlineQueryHtml) {
                itemQueryHtml += `<div class="null-detail-query-row">${inlineListHtml}${inlineQueryHtml}</div>`;
            }
        } else {
            const tblName = data.actual_table || (
                tableParam === 'tv_retail'
                    ? 'tv_retail_com' : 'hhp_retail_com'
            );
            const retailerName = modalState.retailer || '';
            const queryCols = queryColumns.length > 0 ? queryColumns.join(', ') : '*';

            if (items.length > 0) {
                const inClause = items.map(item => `'${item}'`).join(', ');
                const sourceDate = data.source_date || date;
                const historyDays = (isSeaRetail || isSielRetail || isSemRetail || isSegRetail || isSedaRetail || isSeibRetail) ? currentDays : 3;
                const historyStartDate = _tseHistoryStartDate(sourceDate, historyDays);
                const accountName = _retailSqlAccountName(data, records,
                    modalState.retailer || '', isSedaRetail);
                const batchFilter = historyDays === 1 && data.batch_id != null && data.batch_id !== ''
                    ? `\n  AND batch_id = ${_tseSqlLiteral(data.batch_id)}` : '';
                const query3Days = usesReviewCopySql ? initialCopySql
                    : tblName === 'public.ldy_dryer_retail' || isSeibRetail
                    ? _buildNullRetailDisplayQuery(fieldName, data, records, date, historyDays, retailerName, false)
                    : `SELECT *\nFROM ${tblName}\nWHERE ${dateColumn} >= '${historyStartDate}'\n  AND ${dateColumn} < '${_tseNextDate(sourceDate)}'\n  AND account_name = ${_tseSqlLiteral(accountName)}${batchFilter}\n  AND item IN (${inClause})\nORDER BY item, ${dateColumn};`;
                const queryLabel = usesReviewCopySql ? `${currentDays}일치 Item 조회 SQL`
                    : (isSeaRetail || isSielRetail || isSemRetail || isSegRetail || isSedaRetail || isSeibRetail)
                    ? `${currentDays}일치 조회 쿼리 (기준 데이터일 ${sourceDate})`
                    : `3일치 조회 쿼리 (${date} 기준)`;
                itemQueryHtml += `<div class="item-query-section">
                    <div class="item-list-box">
                        <div class="item-copy-header"><span class="item-copy-title">Item 목록 (${items.length}개)</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                        <div class="item-copy-content">${items.join(', ')}</div>
                    </div>
                    <div class="query-box">
                        <div class="item-copy-header"><span class="item-copy-title">${queryLabel}</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                        <pre ${copyQueryId} class="query-content">${usesReviewCopySql ? _escapeTseSqlHtml(query3Days) : query3Days}</pre>
                    </div>
                </div>`;
            } else if (ids.length > 0) {
                const queryById = usesReviewCopySql ? initialCopySql
                    : `SELECT ${queryCols}\nFROM ${tblName}\nWHERE id IN (${ids.join(', ')});`;
                itemQueryHtml += `<div class="item-query-section">
                    <div class="item-list-box">
                        <div class="item-copy-header"><span class="item-copy-title">ID 목록 (${ids.length}개)</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                        <div class="item-copy-content">${ids.join(', ')}</div>
                    </div>
                    <div class="query-box">
                        <div class="item-copy-header"><span class="item-copy-title">ID 기반 조회 쿼리</span><button class="btn-copy" onclick="copyToClipboard(this.parentElement.nextElementSibling)">복사</button></div>
                        <pre ${copyQueryId} class="query-content">${usesReviewCopySql ? _escapeTseSqlHtml(queryById) : queryById}</pre>
                    </div>
                </div>`;
            }
        }
    }

    if (supportsReview) {
        const counts = { pending: 0, manual: 0, automatic: 0 };
        const reviews = data.normal_reviews || {};
        const targetDate = data.source_date || date;
        records.forEach(function(row) {
            if (row[dateColumn] && (row._source_date || String(row[dateColumn]).substring(0, 10)) !== targetDate) return;
            if (!(row.null_fields || []).includes(fieldName)) return;
            const review = reviews[row.id + '_' + fieldName];
            if (review) counts[review.auto_applied ? 'automatic' : 'manual']++;
            else counts.pending++;
        });
        itemQueryHtml += '<div class="null-review-summary">'
            + '<span class="null-review-status ' + (counts.pending > 0 ? 'unreviewed' : 'history') + '">확인 필요 ' + counts.pending + '건</span>'
            + '<span class="null-review-status manual">수동확인 ' + counts.manual + '건</span>'
            + '<span class="null-review-status automatic">자동확인 ' + counts.automatic + '건</span>'
            + '<span>선택한 검수일 기준 · 확인된 NULL은 이상치 건수에서 제외됩니다.</span></div>';
    }

    // 컨테이너 HTML 생성
    var containerHtml = buildDetailContainerHtml({ itemQueryHtml: itemQueryHtml });

    if (isInlineMode()) {
        var _dn = new Date(date + 'T00:00:00');
        var _wn = ['일','월','화','수','목','금','토'][_dn.getDay()];
        const fieldTitle = supportsReview
            ? `${fieldName} NULL 검수 조회 (${records.length}건${currentDays > 1 ? ' / ' + currentDays + '일치' : ''})`
            : currentDays > 1
            ? `${fieldName} NULL 오류 항목 (${records.length}건 / ${currentDays}일치)`
            : `${fieldName} NULL 오류 (${records.length}건)`;
        const fieldSubtitle = `${renderCountryFlagLabel(modalState.tableName)} | ${modalState.retailer}${sourceScope}${data.preview_mode ? ' · 테스트 조회' : ''}`;
        const wrapper = `<div class="inline-detail-view">
            <div class="inline-detail-header"><div>
                <div class="inline-detail-title">${fieldTitle}</div>
                <div class="inline-detail-subtitle" id="detail-subtitle">${fieldSubtitle}</div>
            </div><div style="display:flex;align-items:center;">${daysInputHtml}<div class="inline-detail-date">${date}(${_wn})</div></div></div>
            <div id="detail-body">${containerHtml}</div>
        </div>`;
        if (pushStack) {
            ViewStack.push(wrapper);
            if (supportsReview && ViewStack.stack && ViewStack.stack.length) {
                ViewStack.stack[ViewStack.stack.length - 1].nullReviewSummary = true;
            }
        } else { var c = ViewStack.getContainer(); if (c) c.innerHTML = wrapper; }
    } else {
        body.innerHTML = containerHtml;
    }

    // CommonTable + FilterBar + Pagination 렌더
    renderDetailWithTable({
        config: columns,
        data: records,
        tableParam: tableParam,
        type: 'null',
        onColumnsChanged: usesReviewCopySql && copySqlBuilder ? function(visibleColumns) {
            const queryEl = document.getElementById('retail-null-copy-query');
            if (!queryEl) return;
            const sql = copySqlBuilder.projectCopySql(
                visibleColumns.map(column => column.key), allowedCopyColumns, baseCopySql, copyTable
            );
            queryEl.textContent = sql;
            queryEl.closest('.query-box').hidden = !sql;
        } : null,
        selectCols: data.select_cols || null,
        editableCols: data.editable_cols || [],
        readonly: data.readonly === true,
        actualTable: data.actual_table || '',
        crawlDate: date,
        editableDate: (isSeaRetail || isSielRetail || isSegRetail) || isSedaRetail
            ? (data.source_date || date) : date,
        dateColumn: data.date_column || '',
        normalReviews: data.normal_reviews || {},
        supportsNullAutoReview: supportsReview,
        nullReviewField: fieldName,
        enableModalColumnSelector: isTseRetail
    });
}

// 클립보드 복사 함수 (HTTPS/HTTP 모두 지원)
function copyToClipboard(element) {
    const text = element.textContent;
    const btn = element.previousElementSibling.querySelector('.btn-copy');

    function showSuccess() {
        if (btn) {
            const originalText = btn.textContent;
            btn.textContent = '복사됨!';
            btn.style.background = '#22c55e';
            setTimeout(() => {
                btn.textContent = originalText;
                btn.style.background = '';
            }, 1500);
        }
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

function fallbackCopy(text, onSuccess) {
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
        onSuccess();
    } catch (err) {
        console.error('복사 실패:', err);
        alert('복사에 실패했습니다.');
    }
    document.body.removeChild(textArea);
}

function backToNullFieldSummary() {
    if (isInlineMode()) {
        ViewStack.pop();
        return;
    }
    const data = modalState.nullFieldsData;
    renderNullFieldSummary(data);
}
