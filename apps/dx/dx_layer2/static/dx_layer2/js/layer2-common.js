// Layer 2: 형식/NULL 검수 (DX 데이터 품질 모니터링)
let dxData = null;
let currentFocusTable = null;  // 현재 보고 있는 테이블 이름 (날짜 변경 시 유지용)

// ==================== 칼럼 설정 레지스트리 ====================
const DETAIL_COLUMNS = {
    // --- NULL 필드 상세 (flat) ---
    null_retail_fallback: [
        { key: 'null_fields', label: 'NULL 필드', width: 150 },
        { key: 'id', label: 'ID', width: 80 },
        { key: 'item', label: 'Item', width: 200 },
        { key: 'crawl_datetime', label: '수집일', width: 120 },
        { key: 'product_url', label: 'URL', width: 80 },
    ],
    null_youtube: [
        { key: 'null_fields', label: 'NULL 필드', width: 150 },
        { key: 'comment_id', label: 'COMMENT_ID', width: 180 },
        { key: 'video_id', label: 'VIDEO_ID', width: 150 },
        { key: 'crawl_datetime', label: '수집일', width: 120 },
    ],
    null_market: [
        { key: 'null_fields', label: 'NULL 필드', width: 80 },
        { key: 'id', label: 'ID', width: 80 },
        { key: 'item', label: 'Item', width: 200 },
        { key: 'crawl_datetime', label: '수집일', width: 120 },
    ],
    // --- 중복 검증 (rowspan) ---
    dup_youtube_logs: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'keyword', label: 'Keyword', width: 150 },
            { key: 'category', label: 'Category', width: 100 },
            { key: 'reason', label: '중복사유', width: 180 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_youtube_comments: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'video_id', label: 'Video ID', width: 120 },
            { key: 'comment_id', label: 'Comment ID', width: 140 },
            { key: 'reason', label: '중복사유', width: 150 },
        ],
        detail: [
            { key: 'comment_text_display', label: '댓글 내용', width: 300 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_youtube_videos: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'video_id', label: 'Video ID', width: 120 },
            { key: 'keyword', label: 'Keyword', width: 100 },
            { key: 'reason', label: '중복사유', width: 180 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'title', label: '제목', width: 200 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_market_trend: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'keyword', label: 'Keyword', width: 150 },
            { key: 'reason', label: '중복사유', width: 180 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'total_article_number', label: 'Article수', width: 100 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_market_product: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'batch_id', label: 'Batch ID', width: 100 },
            { key: 'samsung_series_name', label: 'Samsung Series', width: 150 },
            { key: 'comp_brand', label: 'Comp Brand', width: 100 },
            { key: 'comp_series_name', label: 'Comp Series', width: 150 },
            { key: 'reason', label: '중복사유', width: 150 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 60 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_market_event: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'batch_id', label: 'Batch ID', width: 100 },
            { key: 'comp_brand', label: 'Comp Brand', width: 100 },
            { key: 'comp_sku_name', label: 'Comp SKU', width: 150 },
            { key: 'reason', label: '중복사유', width: 150 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 60 },
            { key: 'created_at', label: '수집시각', width: 140 },
        ]
    },
    dup_default: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'item', label: 'Item', width: 150 },
            { key: 'period', label: '시간대', width: 100 },
            { key: 'reason', label: '중복사유', width: 150 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'page_type', label: 'Page Type', width: 100 },
            { key: 'crawl_datetime', label: '수집시각', width: 140 },
            { key: '_rank', label: 'Rank', width: 80 },
            { key: 'product_url', label: 'URL', width: 80 },
        ]
    },
    dup_tse_retail: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'duplicate_type', label: '중복 유형', width: 130 },
            { key: 'item', label: 'Item', width: 150 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 220 },
            { key: 'reason', label: '중복사유', width: 260 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'sku', label: 'SKU', width: 130 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 200 },
            { key: 'final_sku_price', label: '판매가', width: 110 },
            { key: 'crawl_datetime', label: '수집시각', width: 150 },
            { key: 'product_url', label: 'URL', width: 80 },
        ]
    },
    dup_sem_retail: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'duplicate_type', label: '중복 유형', width: 130 },
            { key: 'item', label: 'Item', width: 150 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 220 },
            { key: 'reason', label: '중복사유', width: 260 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'sku', label: 'SKU', width: 130 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 200 },
            { key: 'final_sku_price', label: '판매가', width: 110 },
            { key: 'crawl_datetime', label: '수집시각', width: 150 },
            { key: 'product_url', label: 'URL', width: 80 },
        ]
    },
    dup_sea_retail: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'duplicate_type', label: '중복 유형', width: 130 },
            { key: 'page_type', label: 'Page Type', width: 100 },
            { key: 'item', label: 'Item', width: 150 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 240 },
            { key: 'reason', label: '중복사유', width: 260 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'sku', label: 'SKU', width: 140 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 220 },
            { key: 'final_sku_price', label: '판매가', width: 110 },
            { key: 'crawl_strdatetime', label: 'crawl_strdatetime', width: 190 },
            { key: 'product_url', label: 'URL', width: 80 },
        ]
    },
    dup_siel_retail: {
        group: [
            { key: '_no', label: 'No', width: 50, align: 'center' },
            { key: 'duplicate_type', label: '중복 유형', width: 130 },
            { key: 'page_type', label: 'Page Type', width: 100 },
            { key: 'item', label: 'Item', width: 150 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 240 },
            { key: 'reason', label: '중복사유', width: 260 },
        ],
        detail: [
            { key: 'id', label: 'ID', width: 80 },
            { key: 'sku', label: 'SKU', width: 140 },
            { key: 'retailer_sku_name', label: 'Retailer SKU Name', width: 220 },
            { key: 'final_sku_price', label: '판매가', width: 110 },
            { key: 'crawl_datetime', label: 'crawl_datetime', width: 190 },
            { key: 'product_url', label: 'URL', width: 80 },
        ]
    },
};

const RETAIL_SOURCE_DATE_COLUMNS = new Set([
    'crawl_datetime',
    'crawl_strdatetime'
]);

function normalizeRetailSourceDateColumns(columns) {
    return (columns || []).map(function(column) {
        if (!column || !RETAIL_SOURCE_DATE_COLUMNS.has(column.key)) {
            return column;
        }
        return Object.assign({}, column, {
            label: column.key,
            width: 190
        });
    });
}

// ==================== 상세 뷰 공통 함수 ====================
// 상세 뷰 상태
var detailViewState = {
    table: null,
    filterBar: null,
    pager: null,
    allData: [],
    filteredData: null,
    columns: [],
    type: null,
    tableParam: null,
    sortColumns: [],
    originalData: null,
    reviewAnchorCell: null,
    reviewSelectedCells: []
};

function getColumnConfig(type, tableParam) {
    if (type === 'duplicate') {
        if (/^sea_(ref|ldy)_retail$/.test(tableParam)) {
            return DETAIL_COLUMNS.dup_sea_retail;
        }
        if (/^siel_(tv|ref|ldy)_retail$/.test(tableParam)) {
            return DETAIL_COLUMNS.dup_siel_retail;
        }
        if (/^seda_(tv|ref|ldy)_retail$/.test(tableParam)) {
            return {
                group: DETAIL_COLUMNS.dup_sea_retail.group,
                detail: [...DETAIL_COLUMNS.dup_sea_retail.detail,
                    { key: 'batch_id', label: '배치 ID', width: 200 }],
            };
        }
        if (['sea_ldy_dryer_retail', 'seg_ldy_dryer_retail'].includes(tableParam)) {
            return {
                group: DETAIL_COLUMNS.dup_sea_retail.group.filter(col => col.key !== 'page_type'),
                detail: DETAIL_COLUMNS.dup_sea_retail.detail.map(col => col.key === 'crawl_strdatetime'
                    ? {...col, key: 'crawl_datetime', label: 'crawl_datetime'} : col)
            };
        }
        if (/^seg_(tv|ref|ldy|ldy_dryer)_retail$/.test(tableParam)) {
            return DETAIL_COLUMNS.dup_sea_retail;
        }
        if (/^tse_(tv|ref|ldy)_retail$/.test(tableParam)) {
            return DETAIL_COLUMNS.dup_tse_retail;
        }
        if (/^(sem|seib|seuk)_(tv|ref|ldy|ldy_dryer)_retail$/.test(tableParam)) {
            return DETAIL_COLUMNS.dup_sem_retail;
        }
        var key = 'dup_' + tableParam;
        return DETAIL_COLUMNS[key] || DETAIL_COLUMNS.dup_default;
    }
    // null
    if (tableParam === 'youtube') return DETAIL_COLUMNS.null_youtube;
    if (tableParam.startsWith('market_')) return DETAIL_COLUMNS.null_market;
    return DETAIL_COLUMNS.null_retail_fallback;
}

function isTseDuplicateTable(tableParam) {
    return /^tse_(tv|ref|ldy)_retail$/.test(String(tableParam || ''));
}

function isReadOnlyDuplicateTable(tableParam) {
    return isTseDuplicateTable(tableParam)
        || /^(sem|seib|seuk)_(tv|ref|ldy|ldy_dryer)_retail$/.test(String(tableParam || ''))
        || tableParam === 'sea_ldy_dryer_retail'
        || /^siel_(tv|ref|ldy)_retail$/.test(String(tableParam || ''))
        || /^seda_(tv|ref|ldy)_retail$/.test(String(tableParam || ''))
        || /^seg_(tv|ref|ldy|ldy_dryer)_retail$/.test(String(tableParam || ''));
}

function getAllColumns(config) {
    if (Array.isArray(config)) return config;
    var cols = [];
    if (config.group) cols = cols.concat(config.group);
    if (config.detail) cols = cols.concat(config.detail);
    if (config.trailing) cols = cols.concat(config.trailing);
    return cols;
}

function ensureProductUrlColumn(columns, selectCols) {
    var result = (columns || []).slice();
    if (!Array.isArray(selectCols) || selectCols.indexOf('product_url') < 0) {
        return result;
    }
    var alreadyVisible = result.some(function(column) {
        return column && column.key === 'product_url';
    });
    if (!alreadyVisible) {
        result.push({ key: 'product_url', label: 'URL', width: 80 });
    }
    return result;
}

function arrangeRetailInspectionColumns(columns, availableKeys, inspectedField) {
    var nameColumn = columns.find(function(col) { return col.key === 'retailer_sku_name'; });
    if (!nameColumn && availableKeys.includes('retailer_sku_name')) {
        nameColumn = { key: 'retailer_sku_name', label: 'retailer_sku_name', width: 200 };
    }
    var hiddenKeys = ['account_name', 'country', 'retailer_sku_name'].filter(function(key) {
        return key === 'retailer_sku_name' || key !== inspectedField;
    });
    var accountIndex = columns.findIndex(function(col) { return col.key === 'account_name'; });
    var result = columns.filter(function(col) { return !hiddenKeys.includes(col.key); });
    if (nameColumn) {
        var nameIndex = accountIndex >= 0
            ? columns.slice(0, accountIndex).filter(function(col) { return !hiddenKeys.includes(col.key); }).length
            : result.findIndex(function(col) { return col.key === 'item'; }) + 1;
        result.splice(nameIndex, 0, nameColumn);
    }
    return result;
}

function flattenRecords(type, records, tableParam) {
    var flat = [];
    var groupNum = 0;
    records.forEach(function(record) {
        var children;
        if (type === 'duplicate') {
            children = record.records || [];
            if (children.length === 0) return;
        } else {
            flat.push(record);
            return;
        }
        groupNum++;
        children.forEach(function(child, childIdx) {
            flat.push(Object.assign({}, child, {
                _parent: record,
                _isGroupFirst: childIdx === 0,
                _isGroupLast: childIdx === children.length - 1,
                _groupSize: children.length,
                _groupNumber: groupNum
            }));
        });
    });
    return flat;
}

function _editableAttr(row, key) {
    if (!isInlineMode()) return '';
    if (!detailViewState.editableCols || !detailViewState.editableCols.has(key)) return '';
    var reviewAttr = _reviewAttr(row, key);
    return reviewAttr ? reviewAttr + ' data-editable="true"' : '';
}

function _reviewAttr(row, key) {
    if (!isInlineMode()) return '';
    var rowId = row.id || (row._parent && row._parent.id);
    if (!rowId) return '';
    // 다일치 조회 시 현재 검수 대상 데이터일만 수정 가능
    if ((modalState.days || 1) > 1 && detailViewState.crawlDate) {
        var dateCol = detailViewState.dateColumn || (modalState.nullFieldsData && modalState.nullFieldsData.date_column) || 'crawl_datetime';
        var recDate = retailSourceDate(row, dateCol);
        var editableDate = detailViewState.editableDate
            || detailViewState.crawlDate;
        if (recDate !== editableDate) return '';
    }
    return ' data-row-id="' + rowId + '" data-col="' + esc(key) + '"';
}

function retailSourceDate(row, dateColumn) {
    return row._source_date || String(row[dateColumn] || '').trim().substring(0, 10);
}

function _nullReviewForRow(row) {
    var isNullReview = detailViewState.type === 'null' && detailViewState.supportsNullAutoReview;
    if (!isNullReview) return null;
    if (!(row.null_fields || []).includes(detailViewState.nullReviewField)) return null;
    var rowId = row.id || (row._parent && row._parent.id);
    return (detailViewState.normalReviews || {})[
        rowId + '_' + detailViewState.nullReviewField
    ] || null;
}

function _annotateNullReviewRows(rows) {
    rows.forEach(function(row) {
        var review = _nullReviewForRow(row);
        var dateColumn = detailViewState.dateColumn;
        var isHistory = dateColumn && row[dateColumn]
            && retailSourceDate(row, dateColumn) !== detailViewState.editableDate;
        var hasNull = (row.null_fields || []).includes(detailViewState.nullReviewField);
        row._null_review_status = review
            ? (review.auto_applied ? '자동확인' : '수동확인')
            : (isHistory ? '비교 이력' : (hasNull ? '확인 필요' : '정상'));
        row._null_review_reason = review
            ? (review.reason || '-') + (review.same_record_applied ? ' · 연동 자동확인' : '') : '-';
        row._null_review_basis = review
            ? [review.original_crawl_date || detailViewState.crawlDate,
                review.created_id || '', review.revoked_at ? '근거 취소됨' : '']
                .filter(Boolean).join(' · ')
            : '-';
    });
}

function _nullReviewStatusClass(row) {
    var review = _nullReviewForRow(row);
    return review ? (review.auto_applied ? 'automatic' : 'manual')
        : (row._null_review_status === '확인 필요' ? 'unreviewed' : 'history');
}

function _nullReviewGroupKey(row) {
    var item = row.item === null || row.item === undefined ? '' : String(row.item).trim();
    if (!item) return row;
    return JSON.stringify([
        String(row.country || '').trim().toUpperCase(),
        String(row.account_name || '').trim().toLowerCase(),
        item
    ]);
}

function _sortNullReviewGroups(rows) {
    if (detailViewState.type !== 'null' || !detailViewState.supportsNullAutoReview) return rows;
    var byItem = new Map();
    rows.forEach(function(row) {
        var key = _nullReviewGroupKey(row);
        if (!byItem.has(key)) byItem.set(key, { rows: [], pending: false });
        var group = byItem.get(key);
        group.rows.push(row);
        if (row._null_review_status === '확인 필요') group.pending = true;
    });
    var groups = Array.from(byItem.values());
    groups.sort(function(a, b) { return Number(b.pending) - Number(a.pending); });
    var ordered = [];
    groups.forEach(function(group) {
        group.rows.sort(function(a, b) {
            var dateColumn = detailViewState.dateColumn;
            return retailSourceDate(a, dateColumn).localeCompare(retailSourceDate(b, dateColumn));
        });
        group.rows.forEach(function(row) { ordered.push(row); });
    });
    return ordered;
}

function getCellHtml(row, col, tableParam) {
    var key = col.key;
    var val;

    if (detailViewState.supportsNullAutoReview && key.indexOf('_null_review_') === 0) {
        var review = _nullReviewForRow(row);
        if (key === '_null_review_status') {
            return '<td><span class="null-review-status ' + _nullReviewStatusClass(row) + '">'
                + esc(row[key] || '-') + '</span></td>';
        }
        if (key === '_null_review_reason') {
            return '<td class="null-review-reason">' + esc(row[key] || '-')
                + (review && review.memo ? '<span class="null-review-note">메모: ' + esc(review.memo) + '</span>' : '')
                + '</td>';
        }
        var basisHtml = '<td class="null-review-basis">' + esc(row[key] || '-');
        if (review) {
            var confirmedAt = review.original_created_at || review.created_at;
            if (confirmedAt) basisHtml += '<span class="null-review-note">수동확인 ' + esc(confirmedAt) + '</span>';
            if (review.reason === '상품페이지 없음') {
                basisHtml += '<span class="null-review-note">같은 검수일·수집 건의 NULL 확인 및 크로스필드 제외'
                    + (review.source_column ? ' · 최초 항목: ' + esc(review.source_column) : '')
                    + '</span>';
            } else if (review.reason === '수집 대상 제품 아님' && review.source_column && !review.same_record_applied) {
                basisHtml += '<span class="null-review-note">동일 상품의 이전 수집 대상 제외 확인 적용 · 최초 항목: '
                    + esc(review.source_column) + ' · 금액·별점·별점 수·리뷰 수 제외</span>';
            } else if (review.reason === '수집 대상 제품 아님'
                && (review.same_record_applied || !review.auto_applied)) {
                basisHtml += '<span class="null-review-note">같은 검수일·수집 건의 NULL 항목 연동 · 금액·별점·별점 수·리뷰 수 제외'
                    + (review.source_column ? ' · 최초 항목: ' + esc(review.source_column) : '')
                    + '</span>';
            }
            if (review.auto_eligible === false && !review.same_record_applied
                && review.reason !== '상품페이지 없음') {
                basisHtml += '<span class="null-review-note">다음 검수일 자동확인 제외'
                    + (review.auto_exclusion_reason ? ' · ' + esc(review.auto_exclusion_reason) : '')
                    + '</span>';
            }
            var correctionId = Number(review.correction_id);
            if (!review.revoked_at && Number.isSafeInteger(correctionId) && correctionId > 0) {
                var reviewKey = (row.id || (row._parent && row._parent.id))
                    + '_' + detailViewState.nullReviewField;
                basisHtml += '<button type="button" class="null-review-cancel" data-review-key="'
                    + esc(reviewKey) + '" onclick="event.stopPropagation();cancelNullReviewEvidence(this)">'
                    + (review.same_record_applied ? '원 확인 취소' : review.auto_applied ? '자동확인 중단' : '확인 취소') + '</button>';
            }
        }
        return basisHtml + '</td>';
    }

    // 특수 키 처리
    if (key === '_no') {
        return '<td' + (col.align ? ' style="text-align:' + col.align + ';font-weight:500;"' : '') + '>' + (row._groupNumber || '') + '</td>';
    }
    if (key === '_identifier') {
        val = row._parent ? (row._parent.keyword || row._parent.video_id || row._parent.comment_type || '-') : '-';
        return '<td>' + esc(String(val)) + '</td>';
    }
    if (key === '_rank') {
        val = row.rank !== undefined ? (row.rank || '-') : (row.main_rank || row.bsr_rank || '-');
        return '<td>' + esc(String(val)) + '</td>';
    }

    // _parent에서 값 가져오기 (group 칼럼)
    val = row[key];
    if (val === undefined && row._parent) val = row._parent[key];

    // 리테일 원본 날짜 컬럼은 날짜 전체와 수정 대상/비교 이력을 표시한다.
    if (
        (detailViewState.type === 'null' || detailViewState.type === 'format')
        && RETAIL_SOURCE_DATE_COLUMNS.has(key)
    ) {
        var rawDateValue = val === null || val === undefined ? '' : String(val);
        var sourceDateValue = retailSourceDate(row, key) || '-';
        var targetSourceDate = detailViewState.editableDate
            || detailViewState.crawlDate || '';
        var isTargetSourceDate = sourceDateValue === targetSourceDate;
        var sourceDateBadge = isTargetSourceDate
            ? '<span class="source-date-badge target">수정 대상</span>'
            : '<span class="source-date-badge history">비교 이력</span>';
        return '<td class="source-date-cell" title="' + esc(rawDateValue || '-') + '">'
            + '<span>' + esc(sourceDateValue) + '</span>'
            + sourceDateBadge
            + '</td>';
    }

    // product_url → 링크 아이콘 + URL 텍스트
    if (key === 'product_url') {
        if (!val) return '<td>-</td>';
        var sielUrlEditAttr = /^siel_(tv|ref|ldy)_retail$/.test(
            String(detailViewState.tableParam || '')
        ) ? _editableAttr(row, key) : '';
        return '<td' + sielUrlEditAttr + ' data-copy-text="' + esc(val) + '" title="' + esc(val) + '">'
            + '<a href="' + esc(val) + '" target="_blank" onclick="event.stopPropagation();" style="color:#2563eb;margin-right:6px;vertical-align:middle;cursor:pointer;">'
            + '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>'
            + '</a>'
            + esc(val)
            + '</td>';
    }

    // null_fields → 배열 join + 하이라이트
    if (key === 'null_fields') {
        var nf = row.null_fields;
        var text = (Array.isArray(nf) ? nf.join(', ') : nf) || '-';
        return '<td class="null-value">' + esc(text) + '</td>';
    }

    // reason 스타일
    if (key === 'reason') {
        return '<td style="color:#dc2626;font-size:12px;">' + esc(String(val || '-')) + '</td>';
    }

    // comment_text_display → word-break
    if (key === 'comment_text_display') {
        return '<td style="white-space:normal;word-break:break-word;">' + esc(String(val || '-')) + '</td>';
    }

    // 확인된 원본 NULL은 그대로 표시하고 상태·이유는 같은 표의 별도 열에 둔다.
    if (detailViewState.supportsNullAutoReview && key === detailViewState.nullReviewField) {
        var nullReview = _nullReviewForRow(row);
        if (nullReview) {
            return '<td class="cell-normal null-review-value '
                + (nullReview.auto_applied ? 'automatic' : 'manual') + '">'
                + esc(val === null || val === undefined || val === '' ? 'NULL' : String(val)) + '</td>';
        }
    }

    // NULL 필드 하이라이트 (해당 필드가 record의 null_fields에 포함된 경우)
    if (row.null_fields && Array.isArray(row.null_fields) && row.null_fields.includes(key)) {
        var rowId2 = row.id || (row._parent && row._parent.id);
        var nrKey = rowId2 + '_' + key;
        var nr = detailViewState.normalReviews && detailViewState.normalReviews[nrKey];
        if (nr) {
            // 정상 처리된 셀: 회색 + 툴팁
            var nrTip = '정상 처리됨';
            if (nr.reason) nrTip += ' | 이유: ' + nr.reason;
            if (nr.memo) nrTip += ' | 메모: ' + nr.memo;
            if (nr.created_id) nrTip += ' | ' + nr.created_id;
            if (nr.created_at) nrTip += ' (' + nr.created_at + ')';
            return '<td class="cell-normal" data-normal-key="' + esc(nrKey) + '" data-row-id="' + rowId2 + '" data-col="' + esc(key) + '" title="' + esc(nrTip) + '">' + esc(String(val || 'NULL')) + ' <span class="normal-badge">정상</span></td>';
        }
        var reviewAttr2 = _editableAttr(row, key) || _reviewAttr(row, key);
        return '<td class="null-value"' + reviewAttr2 + ' title="' + esc(String(val || 'NULL')) + '">' + esc(String(val || 'NULL')) + '</td>';
    }

    // 형식 오류 필드 하이라이트 (error_fields에 포함된 경우)
    if (row.error_fields && Array.isArray(row.error_fields) && row.error_fields.includes(key)) {
        var rowId3 = row.id || (row._parent && row._parent.id);
        var nrKey3 = rowId3 + '_' + key;
        var nr3 = detailViewState.normalReviews && detailViewState.normalReviews[nrKey3];
        if (nr3) {
            var nrTip3 = '정상 처리됨';
            if (nr3.reason) nrTip3 += ' | 이유: ' + nr3.reason;
            if (nr3.memo) nrTip3 += ' | 메모: ' + nr3.memo;
            if (nr3.created_id) nrTip3 += ' | ' + nr3.created_id;
            if (nr3.created_at) nrTip3 += ' (' + nr3.created_at + ')';
            return '<td class="cell-normal" data-normal-key="' + esc(nrKey3) + '" data-row-id="' + rowId3 + '" data-col="' + esc(key) + '" title="' + esc(nrTip3) + '">' + esc(String(val || '-')) + ' <span class="normal-badge">정상</span></td>';
        }
        var errDetail = row.error_details && row.error_details[key];
        var errTip = errDetail ? (errDetail.rule + ': ' + errDetail.reason) : '';
        var reviewAttr3 = _editableAttr(row, key) || _reviewAttr(row, key);
        return '<td class="null-value"' + reviewAttr3 + ' title="' + esc(errTip) + '">' + esc(String(val || '-')) + '</td>';
    }

    var editAttr = _editableAttr(row, key);
    if (val === null || val === undefined || val === '') return '<td' + editAttr + '>-</td>';
    return '<td' + editAttr + ' title="' + esc(String(val)) + '">' + esc(String(val)) + '</td>';
}

function buildDetailContainerHtml(options) {
    var html = '<div class="detail-view-wrapper">';
    if (options.itemQueryHtml) {
        html += '<div id="detail-item-query">' + options.itemQueryHtml + '</div>';
    }
    html += '<div id="detail-filter-bar"></div>';
    html += '<div id="detail-action-bar"></div>';
    html += '<div id="detail-table-area"></div>';
    html += '<div id="detail-pagination"></div>';
    html += '</div>';
    return html;
}

function renderDetailWithTable(options) {
    var config = options.config;
    var data = options.data;
    var tableParam = options.tableParam || '';
    var type = options.type || 'null';
    var selectCols = options.selectCols || null;
    var editableCols = options.readonly ? [] : options.editableCols || [];
    var actualTable = options.actualTable || '';
    var crawlDate = options.crawlDate || '';
    var editableDate = options.editableDate || crawlDate;
    var normalReviews = options.normalReviews || {};
    var dateColumn = options.dateColumn || '';
    var enableModalColumnSelector = options.enableModalColumnSelector === true;
    var isRowspan = !Array.isArray(config);
    // Retail inspection details must expose the source link whenever the
    // backend selected product_url, even if an older DB display rule omitted it.
    var defaultCols = ensureProductUrlColumn(getAllColumns(config), selectCols).slice();
    if (type === 'null' || type === 'format') {
        defaultCols = normalizeRetailSourceDateColumns(defaultCols);
    }
    if (!isRowspan && /^(?:(?:tv|hhp)_retail|(?:sea|seda|siel|seg|sem|tse)_(?:tv|ref|ldy|ldy_dryer)_retail)$/.test(tableParam)) {
        defaultCols = arrangeRetailInspectionColumns(defaultCols,
            (selectCols || []).concat(data.flatMap(function(row) { return Object.keys(row); })),
            type === 'format' ? options.formatReviewField : '');
    }

    detailViewState.type = type;
    detailViewState.tableParam = tableParam;
    detailViewState.editableCols = new Set(editableCols);
    detailViewState.normalReviews = normalReviews;
    detailViewState.actualTable = actualTable;
    detailViewState.crawlDate = crawlDate;
    detailViewState.editableDate = editableDate;
    detailViewState.dateColumn = dateColumn;
    detailViewState.onColumnsChanged = options.onColumnsChanged || null;
    detailViewState.supportsNullAutoReview = !options.readonly && type === 'null'
        && options.supportsNullAutoReview === true;
    detailViewState.nullReviewField = options.nullReviewField || '';
    var reviewColumnsHelper = window.RetailReviewColumns;
    if (type === 'null' && !options.readonly && reviewColumnsHelper
        && reviewColumnsHelper.isPrice(detailViewState.nullReviewField)) {
        editableCols = Array.from(new Set(
            editableCols.concat(reviewColumnsHelper.getPriceColumns())
        ));
        detailViewState.editableCols = new Set(editableCols);
    }
    if (type === 'null' && !isRowspan && reviewColumnsHelper) {
        var availableKeys = (selectCols || []).concat(data.flatMap(function(row) { return Object.keys(row); }));
        var columnByKey = new Map(defaultCols.map(function(col) { return [col.key, col]; }));
        defaultCols = reviewColumnsHelper.expand(
            defaultCols.map(function(col) { return col.key; }), availableKeys,
            [detailViewState.nullReviewField]
        ).map(function(key) {
            return columnByKey.get(key) || {
                key: key, label: key === 'review_body_count' ? '리뷰본문 수' : key, width: 130
            };
        });
    }
    if (detailViewState.supportsNullAutoReview) {
        var reviewColumns = [
            { key: '_null_review_status', label: '검수 상태', width: 100 },
            { key: '_null_review_reason', label: '확인 사유', width: 200 },
            { key: '_null_review_basis', label: '확인 근거', width: 210 }
        ];
        var productUrlColumn = defaultCols.find(function(col) {
            return col.key === 'product_url';
        });
        if (productUrlColumn) {
            defaultCols = defaultCols.filter(function(col) {
                return col.key !== 'product_url';
            });
            reviewColumns.splice(1, 0, productUrlColumn);
        }
        var fieldIndex = defaultCols.findIndex(function(col) {
            return col.key === detailViewState.nullReviewField;
        });
        if (reviewColumnsHelper && (
            reviewColumnsHelper.isRelated(detailViewState.nullReviewField)
            || reviewColumnsHelper.isPrice(detailViewState.nullReviewField)
        )) {
            var relatedMatcher = reviewColumnsHelper.isPrice(detailViewState.nullReviewField)
                ? reviewColumnsHelper.isPrice : reviewColumnsHelper.isRelated;
            defaultCols.forEach(function(col, index) {
                if (relatedMatcher(col.key)) fieldIndex = index;
            });
        }
        defaultCols.splice.apply(defaultCols, [fieldIndex >= 0 ? fieldIndex + 1 : defaultCols.length, 0]
            .concat(reviewColumns));
    }

    // flat 데이터 생성
    var flatData;
    if (isRowspan) {
        flatData = flattenRecords(type, data, tableParam);
    } else {
        flatData = data;
    }
    if (detailViewState.supportsNullAutoReview) {
        _annotateNullReviewRows(flatData);
        flatData = _sortNullReviewGroups(flatData);
    }
    detailViewState.allData = flatData;
    detailViewState.originalData = flatData.slice();
    detailViewState.filteredData = null;
    detailViewState.sortColumns = [];

    // 전체 컬럼 목록 구성
    var defaultKeySet = {};
    defaultCols.forEach(function(c) { defaultKeySet[c.key] = c; });

    var allColumns = [];
    var defaultVisibleKeys = [];

    // 기본 표시 컬럼 키 수집
    defaultCols.forEach(function(c) { defaultVisibleKeys.push(c.key); });

    if (isRowspan) {
        // rowspan 모드(중복 검증): group + detail 원래 순서 유지 (헤더와 데이터 셀 순서 일치 필수)
        defaultCols.forEach(function(c) { allColumns.push(c); });
    } else {
        // flat 모드: id → 디폴트 컬럼 순서 → 나머지 asc 정렬
        // 1) id를 맨 앞에
        if (defaultKeySet['id']) {
            allColumns.push(defaultKeySet['id']);
        }

        // 2) 나머지 디폴트 컬럼 (id, null_fields 제외) 정해진 순서대로
        defaultCols.forEach(function(c) {
            if (c.key === 'id' || c.key === 'null_fields') return;
            allColumns.push(c);
        });
    }

    // selectCols(백엔드)에 있지만 defaultCols에 없는 추가 컬럼 → asc 정렬
    if (selectCols && selectCols.length > 0) {
        var extraCols = [];
        selectCols.forEach(function(key) {
            if (key === 'null_fields' || key === '_no') return;
            if (defaultKeySet[key]) return;
            extraCols.push({
                key: key,
                label: key,
                width: type === 'null' && RETAIL_SOURCE_DATE_COLUMNS.has(key)
                    ? 190
                    : 120
            });
        });
        extraCols.sort(function(a, b) { return a.key.localeCompare(b.key); });
        extraCols.forEach(function(c) { allColumns.push(c); });
    }

    // FilterBar (섹션 페이지 + 명시적으로 허용한 상세 모달)
    if (isInlineMode() || enableModalColumnSelector) {
        var visibleKeys = defaultVisibleKeys.filter(function(k) { return k !== 'null_fields'; });
        var filterCols = visibleKeys.map(function(key) {
            var col = defaultKeySet[key];
            return { value: key, label: col ? col.label : key };
        });
        var fbOptions = {
            sticky: false,
            padding: '8px 12px',
            controls: [
                { type: 'select', key: 'filterCol', label: '항목', width: 'auto', options: filterCols },
                { type: 'input', key: 'filterVal', placeholder: '검색어 입력...', onEnter: function() { applyDetailFilter(); } }
            ],
            onSearch: function() { applyDetailFilter(); },
            onReset: function() { clearDetailFilter(); },
            columnSelector: {
                columns: allColumns,
                fixed: defaultVisibleKeys.indexOf('id') >= 0 ? ['id'] : [],
                defaultVisible: defaultVisibleKeys,
                onUpdate: function() { _rebuildDetailTable(); }
            }
        };
        fbOptions.right = [
            { type: 'button', label: '정렬 초기화', style: 'outline', size: 'fb', onClick: function() { resetDetailSort(); } }
        ];
        detailViewState.filterBar = new FilterBar('#detail-filter-bar', fbOptions).render();
        detailViewState.columns = detailViewState.filterBar.getVisibleColumns();
    } else {
        detailViewState.filterBar = null;
        detailViewState.columns = defaultCols;
    }

    // CommonTable 생성
    _buildDetailTable();

    // 중복 검증: 액션 버튼바
    if (isRowspan && type === 'duplicate' && !isReadOnlyDuplicateTable(tableParam)) {
        _renderDupActionBar();
    }

    // Pagination
    var pageSize = detailViewState.pageSize || 100;
    detailViewState.pager = new Pagination('#detail-pagination', {
        pageSize: pageSize,
        showInfo: true,
        padding: '0',
        margin: '0',
        border: 'none',
        onPageChange: function(page) {
            _resetPendingEdits();
            detailRenderPage(page);
        }
    });

    // 첫 페이지 렌더
    detailRenderPage(1);
}

// 컬럼 선택 변경 시 테이블 재생성
function _rebuildDetailTable() {
    if (!detailViewState.filterBar) return;
    detailViewState.columns = detailViewState.filterBar.getVisibleColumns();
    _buildDetailTable();

    // FilterBar select 옵션 갱신 (현재 visible 컬럼만)
    var sel = document.getElementById('filterCol');
    if (sel) {
        sel.innerHTML = '';
        detailViewState.columns.forEach(function(c) {
            if (c.key === 'null_fields') return;
            var opt = document.createElement('option');
            opt.value = c.key;
            opt.textContent = c.label;
            sel.appendChild(opt);
        });
    }

    var currentPage = detailViewState.pager ? detailViewState.pager.getCurrentPage() : 1;
    detailRenderPage(currentPage);
}

function _buildDetailTable() {
    var visibleCols = detailViewState.columns;
    var config = getColumnConfig(detailViewState.type, detailViewState.tableParam);
    var isRowspan = !Array.isArray(config);
    // No 컬럼을 항상 맨 앞에 추가 (컬럼 선택과 무관)
    var isDuplicate = detailViewState.type === 'duplicate';
    var ctColumns = [];
    if (isDuplicate && !isReadOnlyDuplicateTable(detailViewState.tableParam)) {
        ctColumns.push({ key: '_chk', label: '', width: 40, sortable: false, align: 'center' });
    }
    ctColumns.push({ key: '_no', label: 'No', width: 50, sortable: false, align: 'center' });
    visibleCols.forEach(function(col) {
        if (col.key === '_no') return;
        ctColumns.push({ key: col.key, label: col.label, width: col.width, sortable: !isRowspan && col.key === 'item', align: col.align });
    });
    document.getElementById('detail-table-area').innerHTML = '';
    detailViewState.table = new CommonTable('#detail-table-area', {
        variant: 'detail',
        columns: ctColumns,
        vlines: true,
        rounded: true,
        showTotalCount: true,
        padding: '6px 12px',
        reorder: true,
        fixedColumns: ['_no'],
        multiSort: !isRowspan,
        pageSize: detailViewState.pageSize || 100,
        onPageSizeChange: function(val) {
            detailViewState.pageSize = val;
            if (detailViewState.pager) detailViewState.pager.options.pageSize = val;
            detailRenderPage(1);
        },
        onSort: !isRowspan ? function(sortCols) { handleDetailSort(sortCols); } : undefined,
        onReorder: function(newColumns) {
            // No 컬럼 제외한 순서로 detailViewState.columns 갱신
            var cols = [];
            newColumns.forEach(function(c) {
                if (c.key === '_no') return;
                cols.push(c);
            });
            detailViewState.columns = cols;
            if (detailViewState.onColumnsChanged) detailViewState.onColumnsChanged(cols);
            // FilterBar 컬럼 선택 드롭다운 순서 동기화
            if (detailViewState.filterBar && detailViewState.filterBar.reorderColumns) {
                detailViewState.filterBar.reorderColumns(cols.map(function(c) { return c.key; }));
            }
            // 항목 드롭다운 갱신
            var sel = document.getElementById('filterCol');
            if (sel) {
                sel.innerHTML = '';
                cols.forEach(function(c) {
                    if (c.key === 'null_fields') return;
                    var opt = document.createElement('option');
                    opt.value = c.key;
                    opt.textContent = c.label;
                    sel.appendChild(opt);
                });
            }
            // rowspan 사용 시 DOM 재정렬이 셀 수 불일치로 깨지므로 테이블 재생성
            if (detailViewState.type === 'null') {
                setTimeout(function() {
                    _buildDetailTable();
                    var currentPage = detailViewState.pager ? detailViewState.pager.getCurrentPage() : 1;
                    detailRenderPage(currentPage);
                }, 0);
            }
        }
    });
    detailViewState.table.render();
    if (detailViewState.onColumnsChanged) detailViewState.onColumnsChanged(visibleCols);
    if (isDuplicate && !isReadOnlyDuplicateTable(detailViewState.tableParam)) {
        _injectDupCheckboxHeader();
    }

    // 정렬 상태 복원
    if (!isRowspan && detailViewState.sortColumns.length > 0) {
        detailViewState.table.setSortColumns(detailViewState.sortColumns.map(function(s) {
            return { key: s.key, order: s.direction };
        }));
    }

    _bindDetailEditing();
}

function _bindDetailEditing() {
    // 인라인 NULL 확인 / 편집
    // - NULL 셀 클릭: 정상 확인, Shift+클릭: 같은 컬럼 범위 선택
    // - editable 셀 클릭: 셀 선택 (Ctrl+V 붙여넣기 가능)
    // - 더블클릭: 직접 입력 모드
    if (
        isInlineMode()
        && (
            detailViewState.type === 'null'
            || (detailViewState.editableCols && detailViewState.editableCols.size > 0)
        )
    ) {
        detailViewState.pendingEdits = {};
        detailViewState.selectedCell = null;
        detailViewState.reviewAnchorCell = null;
        detailViewState.reviewSelectedCells = [];

        var tableEl = detailViewState.table.getTable();

        // 클릭: NULL 셀 정상 확인 또는 editable 셀 선택
        tableEl.addEventListener('click', function(e) {
            var td = e.target.closest('td[data-editable]');
            var reviewTd = e.target.closest(
                'td.null-value[data-row-id][data-col]'
            );
            var normalTd = e.target.closest('td.cell-normal');
            var prev = tableEl.querySelector('.cell-selected');
            if (prev) prev.classList.remove('cell-selected');
            _hideNullReviewBar();
            if (reviewTd && !reviewTd.classList.contains('cell-pending')) {
                if (e.shiftKey && detailViewState.reviewAnchorCell) {
                    e.preventDefault();
                    var rangeCells = _getNullReviewRangeCells(
                        tableEl, detailViewState.reviewAnchorCell, reviewTd
                    );
                    if (rangeCells.length > 0) {
                        _setNullReviewSelection(rangeCells, false);
                    } else {
                        _setNullReviewSelection([reviewTd], true);
                    }
                } else {
                    _setNullReviewSelection([reviewTd], true);
                }
                detailViewState.selectedCell = (
                    detailViewState.reviewSelectedCells.length === 1
                        && reviewTd.dataset.editable ? reviewTd : null
                );
                _showNullReviewBar(detailViewState.reviewSelectedCells);
            } else if (td) {
                _clearNullReviewSelection();
                td.classList.add('cell-selected');
                detailViewState.selectedCell = td;
            } else if (normalTd) {
                _clearNullReviewSelection();
                detailViewState.selectedCell = null;
            } else {
                _clearNullReviewSelection();
                detailViewState.selectedCell = null;
            }
        });

        // 테이블 외부 클릭 시 선택 해제
        document.addEventListener('click', function(e) {
            if (!e.target.closest('#detail-table-area table') && !e.target.closest('#null-review-bar')) {
                var sel = tableEl.querySelector('.cell-selected');
                if (sel) sel.classList.remove('cell-selected');
                _clearNullReviewSelection();
                detailViewState.selectedCell = null;
                _hideNullReviewBar();
            }
        });

        // Ctrl+V 붙여넣기
        document.addEventListener('paste', function(e) {
            var td = detailViewState.selectedCell;
            if (!td || !td.dataset.editable || document.querySelector('.cell-edit-overlay')) return;
            e.preventDefault();
            var pastedText = (e.clipboardData || window.clipboardData).getData('text').trim();
            _applyEdit(td, pastedText);
        });

        // 더블클릭: 직접 입력 모드
        tableEl.addEventListener('dblclick', function(e) {
            var td = e.target.closest('td[data-editable]');
            if (!td || document.querySelector('.cell-edit-overlay')) return;

            e.preventDefault();
            e.stopPropagation();

            var oldText = td.textContent.trim();
            if (oldText === '-') oldText = '';

            var rect = td.getBoundingClientRect();
            var input = document.createElement('input');
            input.type = 'text';
            input.className = 'cell-edit-overlay';
            input.value = oldText;
            input.style.cssText = 'position:fixed;z-index:9999;'
                + 'left:' + rect.left + 'px;top:' + rect.top + 'px;'
                + 'width:' + rect.width + 'px;height:' + rect.height + 'px;';
            document.body.appendChild(input);
            setTimeout(function() { input.focus(); input.select(); }, 0);

            var committed = false;
            function commit() {
                if (committed) return;
                committed = true;
                var newVal = input.value.trim();
                input.remove();
                if (newVal === oldText) return;
                _applyEdit(td, newVal);
            }

            input.addEventListener('keydown', function(ev) {
                if (ev.key === 'Enter') { ev.preventDefault(); commit(); }
                if (ev.key === 'Escape') { committed = true; input.remove(); }
            });
            input.addEventListener('blur', commit);
        });
    }
}

function _applyEdit(td, newVal) {
    var rowId = td.dataset.rowId;
    var colName = td.dataset.col;
    var oldText = td.textContent.trim();
    if (oldText === '-') oldText = '';
    if (newVal === oldText) return;
    _hideNullReviewBar();
    td.textContent = newVal || '-';
    td.classList.remove('null-value');
    td.classList.add('cell-pending');
    var editKey = rowId + '_' + colName;
    var prev = detailViewState.pendingEdits[editKey];
    detailViewState.pendingEdits[editKey] = {
        table_name: detailViewState.actualTable,
        row_id: parseInt(rowId),
        column_name: colName,
        new_value: newVal,
        _oldValue: prev ? prev._oldValue : oldText,
        crawl_date: detailViewState.crawlDate || '',
        td: td
    };
    _updateDetailData(rowId, colName, newVal);
    _updateSaveButton();
}

function _updateSaveButton() {
    var countEl = document.querySelector('#detail-table-area .ct-count');
    if (!countEl) return;
    var wrap = document.getElementById('detail-edit-actions');
    var count = Object.keys(detailViewState.pendingEdits || {}).length;
    if (count === 0) {
        if (wrap) wrap.remove();
        return;
    }
    if (!wrap) {
        wrap = document.createElement('div');
        wrap.id = 'detail-edit-actions';
        wrap.className = 'detail-edit-actions';
        var infoSpan = document.createElement('span');
        infoSpan.id = 'edit-actions-info';
        infoSpan.className = 'edit-actions-info';
        var btnGroup = document.createElement('div');
        btnGroup.style.cssText = 'display:flex;gap:8px;';
        var btnCancel = document.createElement('button');
        btnCancel.className = 'btn-cancel-edits';
        btnCancel.textContent = '취소';
        btnCancel.addEventListener('click', _cancelAllEdits);
        var btnSave = document.createElement('button');
        btnSave.id = 'btn-save-edits';
        btnSave.className = 'btn-save-edits';
        btnSave.addEventListener('click', _saveAllEdits);
        btnGroup.appendChild(btnCancel);
        btnGroup.appendChild(btnSave);
        wrap.appendChild(infoSpan);
        wrap.appendChild(btnGroup);
        var tableEl = document.querySelector('#detail-table-area table');
        if (tableEl) {
            tableEl.parentNode.insertBefore(wrap, tableEl);
        } else {
            countEl.parentNode.insertBefore(wrap, countEl);
        }
    }
    document.getElementById('edit-actions-info').textContent = count + '건 변경됨';
    document.getElementById('btn-save-edits').textContent = '저장';
}

function _resetPendingEdits() {
    var edits = detailViewState.pendingEdits;
    if (!edits) return;
    Object.keys(edits).forEach(function(k) {
        var edit = edits[k];
        _updateDetailData(edit.row_id, edit.column_name, edit._oldValue);
    });
    detailViewState.pendingEdits = {};
    var wrap = document.getElementById('detail-edit-actions');
    if (wrap) wrap.remove();
}

function _cancelAllEdits() {
    var edits = detailViewState.pendingEdits;
    if (!edits) return;
    Object.keys(edits).forEach(function(k) {
        var edit = edits[k];
        if (edit.td) {
            edit.td.classList.remove('cell-pending');
            // 원래 값 복원
            var origVal = edit._oldValue;
            edit.td.textContent = (origVal === null || origVal === undefined || origVal === '') ? '-' : origVal;
            _updateDetailData(edit.row_id, edit.column_name, origVal);
        }
    });
    detailViewState.pendingEdits = {};
    _updateSaveButton();
}

function _saveAllEdits() {
    var edits = detailViewState.pendingEdits;
    if (!edits) return;
    var keys = Object.keys(edits);
    if (keys.length === 0) return;

    _showMemoDialog(function(memo) {
        _doSaveEdits(memo);
    }, '수정 메모', '수정 사유 입력 (선택사항)');
}

function _doSaveEdits(memo) {
    var edits = detailViewState.pendingEdits;
    if (!edits) return;
    var keys = Object.keys(edits);
    if (keys.length === 0) return;

    var btn = document.getElementById('btn-save-edits');
    if (btn) { btn.disabled = true; btn.textContent = '저장 중...'; }

    var requests = keys.map(function(k) {
        var edit = edits[k];
        return fetch('/dx/layer2/api/update-cell/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body: JSON.stringify({
                table_name: edit.table_name,
                row_id: edit.row_id,
                column_name: edit.column_name,
                new_value: edit.new_value,
                crawl_date: edit.crawl_date,
                correction_type: detailViewState.type || 'null',
                memo: memo || ''
            })
        }).then(function(r) { return r.json(); }).then(function(res) {
            return { key: k, success: res.success, error: res.error };
        }).catch(function() {
            return { key: k, success: false, error: '네트워크 오류' };
        });
    });

    return Promise.all(requests).then(function(results) {
        var successCount = 0;
        var failCount = 0;
        results.forEach(function(r) {
            var edit = edits[r.key];
            if (r.success) {
                successCount++;
                if (edit.td) {
                    edit.td.classList.remove('cell-pending');
                    edit.td.classList.add('cell-saved');
                    setTimeout(function() { edit.td.classList.remove('cell-saved'); }, 1500);
                }
                delete edits[r.key];
            } else {
                failCount++;
            }
        });
        if (successCount > 0) {
            showToast(successCount + '건 저장 완료', 'success');
            if (typeof invalidateLayer2SidebarStats === 'function') invalidateLayer2SidebarStats(getSelectedDate());
        }
        if (failCount > 0) showToast(failCount + '건 저장 실패', 'error');
        _updateSaveButton();
        var retryButton = document.getElementById('btn-save-edits');
        if (retryButton) retryButton.disabled = false;
        if (successCount > 0 && failCount === 0 && detailViewState.type === 'duplicate') {
            return openDetailModal('duplicate', modalState.tableName,
                modalState.retailer, modalState.count, 1);
        }
        if (successCount > 0 && failCount === 0 && detailViewState.type === 'null'
            && detailViewState.supportsNullAutoReview
            && typeof refreshNullReviewDetail === 'function') {
            return refreshNullReviewDetail();
        }
    });
}

function _updateDetailData(rowId, colName, newVal) {
    var id = parseInt(rowId);
    if (detailViewState.allData) {
        detailViewState.allData.forEach(function(row) {
            if (row.id === id || (row._parent && row._parent.id === id)) {
                var target = row[colName] !== undefined ? row : (row._parent || row);
                target[colName] = newVal === '' ? null : newVal;
            }
        });
    }
}

// ==================== NULL 정상 처리 ====================
function _clearNullReviewSelection() {
    (detailViewState.reviewSelectedCells || []).forEach(function(cell) {
        if (cell && cell.classList) cell.classList.remove('cell-review-selected');
    });
    detailViewState.reviewSelectedCells = [];
    detailViewState.reviewAnchorCell = null;
}

function _setNullReviewSelection(cells, updateAnchor) {
    (detailViewState.reviewSelectedCells || []).forEach(function(cell) {
        if (cell && cell.classList) cell.classList.remove('cell-review-selected');
    });
    detailViewState.reviewSelectedCells = cells.slice();
    detailViewState.reviewSelectedCells.forEach(function(cell) {
        cell.classList.add('cell-review-selected');
    });
    if (updateAnchor && cells.length > 0) {
        detailViewState.reviewAnchorCell = cells[0];
    }
}

function _getNullReviewRangeCells(tableEl, anchorCell, targetCell) {
    if (!anchorCell || !targetCell || !anchorCell.isConnected) return [];
    if (anchorCell.dataset.col !== targetCell.dataset.col) return [];
    var candidates = Array.from(
        tableEl.querySelectorAll('tbody td.null-value[data-row-id][data-col]')
    ).filter(function(cell) {
        return cell.dataset.col === targetCell.dataset.col
            && !cell.classList.contains('cell-pending');
    });
    var start = candidates.indexOf(anchorCell);
    var end = candidates.indexOf(targetCell);
    if (start < 0 || end < 0) return [];
    var from = Math.min(start, end);
    var to = Math.max(start, end);
    return candidates.slice(from, to + 1);
}

function _showNullReviewBar(cells) {
    _hideNullReviewBar();
    cells = Array.isArray(cells) ? cells : [cells];
    cells = cells.filter(Boolean);
    if (cells.length === 0) return;
    var bar = document.createElement('div');
    bar.id = 'null-review-bar';
    bar.className = 'null-review-bar';
    var colName = cells[0].dataset.col || '';
    var rowId = cells[0].dataset.rowId || '';
    var errLabel = detailViewState.type === 'format' ? '형식 오류' : 'NULL 오류';
    var infoText = cells.length > 1
        ? colName + ' ' + cells.length + '건 선택 — ' + errLabel
        : colName + ' (ID: ' + rowId + ') — ' + errLabel + ' · Shift+클릭으로 범위 선택';
    var info = document.createElement('span');
    info.className = 'null-review-info';
    info.textContent = infoText;
    var btn = document.createElement('button');
    btn.className = 'btn-null-normal';
    btn.textContent = cells.length > 1 ? cells.length + '건 확인' : '확인';
    btn.addEventListener('click', function() {
        _showReviewDialog(function(reason, memo) {
            _submitNullReviews(cells, 'normal', memo, reason);
        }, {
            title: cells.length > 1 ? cells.length + '건 일괄 확인' : '확인',
            defaultReason: cells.length > 1 && !detailViewState.supportsNullAutoReview
                ? '해당값정상 확인' : '',
            requireMemo: false
        });
    });
    bar.appendChild(info);
    bar.appendChild(btn);
    var tableEl = document.querySelector('#detail-table-area table');
    if (tableEl) tableEl.parentNode.insertBefore(bar, tableEl);
}

function _hideNullReviewBar() {
    var bar = document.getElementById('null-review-bar');
    if (bar) bar.remove();
}

// 정상 처리 다이얼로그 (이유 선택 필수 + 메모 선택)
function _showReviewDialog(callback, options) {
    options = options || {};
    var overlay = document.createElement('div');
    overlay.className = 'memo-dialog-overlay';
    var memoRequired = options.requireMemo === true;
    overlay.innerHTML = '<div class="memo-dialog">'
        + '<div class="memo-dialog-title">' + esc(options.title || '확인') + '</div>'
        + '<div class="memo-dialog-field"><label class="memo-dialog-label">이유 <span style="color:#dc2626;">*</span></label>'
        + '<select class="memo-dialog-select" id="review-reason-select"><option value="">불러오는 중...</option></select></div>'
        + (detailViewState.type === 'null' && detailViewState.supportsNullAutoReview
            ? '<p class="null-review-dialog-note">상품페이지 없음은 같은 검수일·수집 건의 다른 NULL 항목을 자동 확인하고 모든 크로스필드 검증에서 제외합니다.</p>'
                + '<p class="null-review-dialog-note">수집 대상 제품 아님은 같은 검수일·수집 건의 다른 NULL 항목을 자동 확인합니다. 같은 국가·리테일러·제품군의 item·제품명이 일치하면 실제 확인일 다음 검수일부터 다른 NULL 항목에도 이어집니다. 금액·별점·별점 수·리뷰 수의 NULL은 이 사유로 확인할 수 없으며 이상치로 남습니다.</p>'
                + '<p class="null-review-dialog-note">상품페이지 내 항목 부재, 해당값 정상 확인은 같은 국가·리테일러·제품군의 상품·NULL 항목·값이 일치할 때 실제 확인일 다음 검수일부터 자동 적용됩니다. item·제품명 정보가 부족한 건은 이번 검수만 수동확인합니다.</p>' : '')
        + '<div class="memo-dialog-field"><label class="memo-dialog-label">메모'
        + (memoRequired ? ' <span style="color:#dc2626;">*</span>' : '')
        + '</label>'
        + '<textarea class="memo-dialog-input" placeholder="'
        + (memoRequired ? '확인 메모 입력 (필수)' : '메모 입력 (선택사항)')
        + '" rows="3"></textarea></div>'
        + '<div class="memo-dialog-buttons">'
        + '<button class="memo-dialog-cancel">취소</button>'
        + '<button class="memo-dialog-confirm">확인</button>'
        + '</div></div>';
    document.body.appendChild(overlay);
    setTimeout(function() { overlay.classList.add('show'); }, 10);

    // 이유 목록 조회
    var checkType = (detailViewState.type === 'null') ? 'null_check' : (detailViewState.type + '_check');
    fetch('/dx/layer2/api/review-reasons/?check_type=' + encodeURIComponent(checkType))
        .then(function(r) { return r.json(); })
        .then(function(res) {
            var sel = document.getElementById('review-reason-select');
            if (!sel) return;
            var reasons = res.reasons || [];
            if (reasons.length === 0) {
                // 사유 목록이 비어있으면 select 영역 숨김 (메모만 사용)
                var reasonField = sel.closest('.memo-dialog-field');
                if (reasonField) reasonField.style.display = 'none';
            } else {
                sel.innerHTML = '<option value="">-- 선택 --</option>';
                reasons.forEach(function(r) {
                    var opt = document.createElement('option');
                    opt.value = r.text;
                    opt.textContent = r.text;
                    sel.appendChild(opt);
                });
                if (options.defaultReason && reasons.some(function(r) {
                    return r.text === options.defaultReason;
                })) {
                    sel.value = options.defaultReason;
                }
            }
        })
        .catch(function() {
            var sel = document.getElementById('review-reason-select');
            if (sel) sel.innerHTML = '<option value="">로딩 실패</option>';
        });

    var textarea = overlay.querySelector('.memo-dialog-input');
    function closeDlg() {
        overlay.classList.remove('show');
        setTimeout(function() { overlay.remove(); }, 200);
    }
    overlay.querySelector('.memo-dialog-cancel').addEventListener('click', closeDlg);
    overlay.querySelector('.memo-dialog-confirm').addEventListener('click', function() {
        var selEl = document.getElementById('review-reason-select');
        var reasonField = selEl ? selEl.closest('.memo-dialog-field') : null;
        var reasonHidden = reasonField && reasonField.style.display === 'none';
        var reason = reasonHidden ? '' : (selEl ? selEl.value : '');
        var memo = textarea.value.trim();
        if (!reasonHidden && !reason) { showToast('이유를 선택해주세요', 'error'); return; }
        if (memoRequired && !memo) { showToast('확인 메모를 입력해주세요', 'error'); return; }
        closeDlg();
        callback(reason, memo);
    });
    overlay.addEventListener('click', function(e) {
        if (e.target === overlay) closeDlg();
    });
}

// 수정 저장용 메모 다이얼로그 (이유 없음, 메모 선택)
function _showMemoDialog(callback, title, placeholder) {
    var dlgTitle = title || '수정 메모';
    var dlgPlaceholder = placeholder || '메모 입력 (선택사항)';
    var overlay = document.createElement('div');
    overlay.className = 'memo-dialog-overlay';
    overlay.innerHTML = '<div class="memo-dialog">'
        + '<div class="memo-dialog-title">' + dlgTitle + '</div>'
        + '<textarea class="memo-dialog-input" placeholder="' + dlgPlaceholder + '" rows="3"></textarea>'
        + '<div class="memo-dialog-buttons">'
        + '<button class="memo-dialog-cancel">취소</button>'
        + '<button class="memo-dialog-confirm">확인</button>'
        + '</div></div>';
    document.body.appendChild(overlay);
    setTimeout(function() { overlay.classList.add('show'); }, 10);
    var textarea = overlay.querySelector('.memo-dialog-input');
    textarea.focus();
    function closeDlg() {
        overlay.classList.remove('show');
        setTimeout(function() { overlay.remove(); }, 200);
    }
    overlay.querySelector('.memo-dialog-cancel').addEventListener('click', closeDlg);
    overlay.querySelector('.memo-dialog-confirm').addEventListener('click', function() {
        var memo = textarea.value.trim();
        closeDlg();
        callback(memo);
    });
    overlay.addEventListener('click', function(e) {
        if (e.target === overlay) closeDlg();
    });
}

function _submitNullReview(td, status, memo, reason) {
    return _submitNullReviews([td], status, memo, reason);
}

function _markNullReviewSuccess(td, rowId, colName, memo, reason, reviewMetadata) {
    var nrKey = rowId + '_' + colName;
    if (!detailViewState.normalReviews) detailViewState.normalReviews = {};
    detailViewState.normalReviews[nrKey] = reviewMetadata || {
        memo: memo,
        reason: reason || '',
        created_id: '',
        created_at: ''
    };
    if (detailViewState.supportsNullAutoReview) {
        _annotateNullReviewRows(detailViewState.allData || []);
    }
    td.className = detailViewState.supportsNullAutoReview
        ? 'cell-normal null-review-value '
            + (detailViewState.normalReviews[nrKey].auto_applied ? 'automatic' : 'manual')
        : 'cell-normal';
    td.dataset.normalKey = nrKey;
    td.removeAttribute('data-editable');
    var badge = td.querySelector('.normal-badge');
    if (!badge) {
        var span = document.createElement('span');
        span.className = 'normal-badge';
        span.textContent = '정상';
        td.appendChild(span);
    }
    var tip = '정상 처리됨';
    if (reason) tip += ' | 이유: ' + reason;
    if (memo) tip += ' | 메모: ' + memo;
    td.title = tip;
}

function _submitNullReviews(cells, status, memo, reason) {
    cells = (cells || []).filter(function(td) {
        return td && td.dataset && td.dataset.rowId && td.dataset.col;
    });
    if (cells.length === 0) return Promise.resolve([]);

    var button = document.querySelector('#null-review-bar .btn-null-normal');
    if (button) {
        button.disabled = true;
        button.textContent = '처리 중...';
    }

    var requests = cells.map(function(td) {
        var rowId = td.dataset.rowId || (td.dataset.normalKey && td.dataset.normalKey.split('_')[0]);
        var colName = td.dataset.col || (td.dataset.normalKey && td.dataset.normalKey.split('_').slice(1).join('_'));
        return fetch('/dx/layer2/api/null-review/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body: JSON.stringify({
                table_name: detailViewState.actualTable,
                record_id: parseInt(rowId),
                column_name: colName,
                status: status,
                memo: memo || '',
                reason: reason || '',
                crawl_date: detailViewState.crawlDate || '',
                correction_type: detailViewState.type === 'format' ? 'format' : 'null'
            })
        }).then(function(r) { return r.json(); })
        .then(function(res) {
            return { td: td, rowId: rowId, colName: colName, response: res };
        }).catch(function() {
            return {
                td: td, rowId: rowId, colName: colName,
                response: { error: '네트워크 오류' }
            };
        });
    });

    return Promise.all(requests).then(function(results) {
        var successCount = 0;
        var failCount = 0;
        var failureMessages = [];
        results.forEach(function(result) {
            if (result.response.success) {
                successCount++;
                if (status === 'normal') {
                    _markNullReviewSuccess(
                        result.td, result.rowId, result.colName, memo, reason,
                        result.response.normal_review
                    );
                }
            } else {
                failCount++;
                var message = result.response && result.response.error;
                if (message && failureMessages.indexOf(message) === -1) {
                    failureMessages.push(message);
                }
            }
        });
        _hideNullReviewBar();
        _clearNullReviewSelection();
        detailViewState.selectedCell = null;
        if (successCount > 0) {
            showToast(successCount + '건 확인 처리 완료', 'success');
            if (typeof invalidateLayer2SidebarStats === 'function') invalidateLayer2SidebarStats(getSelectedDate());
        }
        if (failCount > 0) {
            var failureDetail = failureMessages.length > 0
                ? ': ' + failureMessages.join(' / ') : '';
            showToast(failCount + '건 처리 실패' + failureDetail, 'error');
        }
        if (successCount > 0 && detailViewState.supportsNullAutoReview
            && typeof refreshNullReviewDetail === 'function') {
            return refreshNullReviewDetail().then(function() { return results; });
        }
        return results;
    });
}

async function cancelNullReviewEvidence(button) {
    var isNullReview = detailViewState.type === 'null' && detailViewState.supportsNullAutoReview;
    if (!isNullReview) return;
    var review = (detailViewState.normalReviews || {})[button.dataset.reviewKey];
    var correctionId = review && Number(review.correction_id);
    if (!review || review.revoked_at || !Number.isSafeInteger(correctionId) || correctionId <= 0) return;
    var cancelMessage = review.reason === '상품페이지 없음'
        ? '원래 상품페이지 없음 확인을 취소하면 같은 수집 건에 연동된 NULL 자동확인과 크로스필드 제외가 함께 해제됩니다. 취소하시겠습니까?'
        : '원래 수동확인을 취소하면 이 근거를 사용하는 현재·이후 자동확인이 중단됩니다. 이미 남긴 이력과 사유는 유지됩니다. 취소하시겠습니까?';
    var confirmation = await showConfirm(
        cancelMessage,
        'warning', { input: { placeholder: '취소 사유 (선택)' } }
    );
    if (!confirmation.confirmed) return;
    button.disabled = true;
    try {
        var response = await fetch('/dx/layer4/api/corrections/cancel/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body: JSON.stringify({ ids: [correctionId], cancel_memo: confirmation.value || '' })
        });
        var result = await response.json();
        if (!response.ok || !result.success || !result.cancelled) {
            throw new Error(result.error || '확인 취소에 실패했습니다.');
        }
        showToast('확인을 취소하고 자동확인 적용을 중단했습니다.', 'success');
        await refreshNullReviewDetail();
    } catch (error) {
        showToast(error.message || '확인 취소에 실패했습니다.', 'error');
    } finally {
        button.disabled = false;
    }
}

function handleDetailSort(sortCols) {
    detailViewState.sortColumns = sortCols.map(function(s) {
        return { key: s.key, direction: s.order };
    });

    if (detailViewState.sortColumns.length === 0) {
        detailViewState.allData = detailViewState.originalData.slice();
    } else {
        var cols = detailViewState.sortColumns;
        detailViewState.allData.sort(function(a, b) {
            for (var i = 0; i < cols.length; i++) {
                var key = cols[i].key;
                var dir = cols[i].direction;
                var valA = a[key], valB = b[key];
                var aIsNull = (valA === null || valA === undefined || valA === '');
                var bIsNull = (valB === null || valB === undefined || valB === '');
                if (aIsNull && bIsNull) continue;
                if (aIsNull) return 1;
                if (bIsNull) return -1;
                var numA = parseFloat(valA), numB = parseFloat(valB);
                if (!isNaN(numA) && !isNaN(numB)) {
                    var diff = dir === 'asc' ? numA - numB : numB - numA;
                    if (diff !== 0) return diff;
                    continue;
                }
                var strA = String(valA).toLowerCase(), strB = String(valB).toLowerCase();
                var cmp = dir === 'asc' ? strA.localeCompare(strB) : strB.localeCompare(strA);
                if (cmp !== 0) return cmp;
            }
            return 0;
        });
    }

    detailViewState.allData = _sortNullReviewGroups(detailViewState.allData);
    if (detailViewState.filteredData) applyDetailFilter();
    detailRenderPage(1);
}

function resetDetailSort() {
    detailViewState.sortColumns = [];
    detailViewState.allData = _sortNullReviewGroups(detailViewState.originalData.slice());
    if (detailViewState.table) detailViewState.table.setSortColumns([]);
    if (detailViewState.filteredData) applyDetailFilter();
    detailRenderPage(1);
}

function detailRenderPage(page) {
    var source = detailViewState.filteredData || detailViewState.allData;
    var config = getColumnConfig(detailViewState.type, detailViewState.tableParam);
    var isRowspan = !Array.isArray(config);
    var tableParam = detailViewState.tableParam;
    var visibleCols = detailViewState.columns;
    var pageSize = (detailViewState.table && detailViewState.table.getPageSize)
        ? detailViewState.table.getPageSize()
        : (detailViewState.pager ? detailViewState.pager.getPageSize() : 100);
    if (detailViewState.pager) detailViewState.pager.options.pageSize = pageSize;

    // rowspan인 경우 그룹 단위로 페이징
    var pageData, totalItems, startIdx;
    if (isRowspan) {
        var groups = [];
        var curGroup = [];
        source.forEach(function(row) {
            if (row._isGroupFirst && curGroup.length > 0) {
                groups.push(curGroup);
                curGroup = [];
            }
            curGroup.push(row);
        });
        if (curGroup.length > 0) groups.push(curGroup);

        totalItems = groups.length;
        var startGroup = (page - 1) * pageSize;
        var endGroup = Math.min(startGroup + pageSize, groups.length);
        pageData = [];
        startIdx = startGroup;
        for (var g = startGroup; g < endGroup; g++) {
            pageData = pageData.concat(groups[g]);
        }
    } else {
        totalItems = source.length;
        var start = (page - 1) * pageSize;
        startIdx = start;
        var end = Math.min(start + pageSize, source.length);
        pageData = source.slice(start, end);
    }

    // item rowspan 계산 (flat 모드, null 타입만)
    if (!isRowspan && detailViewState.type === 'null') {
        var itemGroupKey = detailViewState.supportsNullAutoReview
            ? _nullReviewGroupKey : function(row) { return row.item || ''; };
        for (var ri = 0; ri < pageData.length; ri++) {
            var curItem = itemGroupKey(pageData[ri]);
            var span = 1;
            while (ri + span < pageData.length && itemGroupKey(pageData[ri + span]) === curItem) {
                span++;
            }
            if (span > 1) {
                pageData[ri]._itemRowspan = span;
                for (var si = 1; si < span; si++) {
                    pageData[ri + si]._itemRowspan = 0;
                }
                ri += span - 1;
            } else {
                delete pageData[ri]._itemRowspan;
            }
        }
    }

    // renderBody
    var rowNum = startIdx;
    var isDup = detailViewState.type === 'duplicate';
    detailViewState.table.renderBody(pageData, function(row) {
        if (isRowspan) {
            var tr = '<tr>';
            // 중복 검증: 체크박스 (매 행, rowspan 없음)
            if (isDup && !isReadOnlyDuplicateTable(tableParam)) {
                tr += '<td style="text-align:center"><input type="checkbox" class="dup-check" data-id="' + row.id + '"' +
                      (row._isGroupLast ? ' data-group-last="1"' : '') + '></td>';
            }
            if (row._isGroupFirst) {
                config.group.forEach(function(col) {
                    tr += '<td rowspan="' + row._groupSize + '"' +
                          (col.align ? ' style="text-align:' + col.align + ';font-weight:500;"' : '') + '>' +
                          getCellHtml(row, col, tableParam).replace(/^<td[^>]*>/, '').replace(/<\/td>$/, '') + '</td>';
                });
            }
            config.detail.forEach(function(col) {
                tr += getCellHtml(row, col, tableParam);
            });
            if (row._isGroupFirst && config.trailing) {
                config.trailing.forEach(function(col) {
                    tr += '<td rowspan="' + row._groupSize + '">' +
                          getCellHtml(row, col, tableParam).replace(/^<td[^>]*>/, '').replace(/<\/td>$/, '') + '</td>';
                });
            }
            return tr + '</tr>';
        } else {
            rowNum++;
            var tr = '<tr>';
            // No 컬럼 (항상 맨 앞)
            tr += '<td style="text-align:center;font-weight:500;">' + rowNum + '</td>';
            visibleCols.forEach(function(col) {
                if (col.key === 'item' && row._itemRowspan !== undefined) {
                    if (row._itemRowspan > 0) {
                        tr += '<td rowspan="' + row._itemRowspan + '">' + esc(String(row.item || '')) + '</td>';
                    }
                } else {
                    tr += getCellHtml(row, col, tableParam);
                }
            });
            return tr + '</tr>';
        }
    });

    // Pagination
    detailViewState.pager.render(totalItems, page);

    // 건수 (CommonTable의 ct-count를 전체 건수로 덮어쓰기)
    var countEl = document.querySelector('#detail-table-area .ct-count');
    if (countEl) {
        var suffix = detailViewState.filteredData ? ' (필터 적용)' : '';
        countEl.innerHTML = '총 <strong>' + totalItems.toLocaleString() + '</strong>건' + suffix;
    }

}

function applyDetailFilter() {
    if (!detailViewState.filterBar) return;
    var colKey = detailViewState.filterBar.getValue('filterCol');
    var keyword = (detailViewState.filterBar.getValue('filterVal') || '').trim().toLowerCase();
    var allCols = detailViewState.columns;
    var config = getColumnConfig(detailViewState.type, detailViewState.tableParam);
    var isRowspan = !Array.isArray(config);
    var col = null;
    for (var i = 0; i < allCols.length; i++) {
        if (allCols[i].key === colKey) { col = allCols[i]; break; }
    }
    if (!col) return;

    var source = detailViewState.allData;
    if (!keyword) {
        detailViewState.filteredData = null;
    } else if (isRowspan) {
        // 그룹 단위 필터: 그룹 내 어느 행이든 매칭 시 전체 그룹 포함
        var groups = [];
        var curGroup = [];
        source.forEach(function(row) {
            if (row._isGroupFirst && curGroup.length > 0) {
                groups.push(curGroup);
                curGroup = [];
            }
            curGroup.push(row);
        });
        if (curGroup.length > 0) groups.push(curGroup);

        var filtered = [];
        groups.forEach(function(group) {
            var match = group.some(function(row) {
                var val = row[col.key];
                if (val === undefined && row._parent) val = row._parent[col.key];
                if (col.key === '_no') val = String(row._groupNumber || '');
                if (col.key === '_identifier') val = row._parent ? (row._parent.keyword || row._parent.video_id || '') : '';
                if (col.key === '_rank') val = row.rank || row.main_rank || row.bsr_rank || '';
                if (col.key === 'null_fields' && Array.isArray(row.null_fields)) val = row.null_fields.join(', ');
                return val !== null && val !== undefined && String(val).toLowerCase().indexOf(keyword) !== -1;
            });
            if (match) filtered = filtered.concat(group);
        });
        detailViewState.filteredData = filtered;
    } else {
        detailViewState.filteredData = source.filter(function(row) {
            var val = row[col.key];
            if (col.key === 'null_fields' && Array.isArray(row.null_fields)) val = row.null_fields.join(', ');
            return val !== null && val !== undefined && String(val).toLowerCase().indexOf(keyword) !== -1;
        });
    }

    detailRenderPage(1);
}

function clearDetailFilter() {
    detailViewState.filteredData = null;
    detailRenderPage(1);
}


// ViewStack — 섹션 페이지에서 모달 대신 인라인 콘텐츠 교체
const ViewStack = {
    stack: [],
    getContainer() { return document.getElementById('dx-validation-container'); },
    push(html) {
        const c = this.getContainer();
        if (!c) return;
        this.stack.push({ html: c.innerHTML, scrollTop: window.scrollY });
        c.innerHTML = html;
        window.scrollTo(0, 0);
        this._updateBackBtn();
    },
    pop() {
        if (this.stack.length === 0) return false;
        const s = this.stack.pop();
        const c = this.getContainer();
        if (s.loadOverview) {
            currentFocusTable = null;
            const url = new URL(window.location.href);
            url.searchParams.delete('focus');
            history.replaceState(null, '', url);
            this.nullReviewStatsDirty = false;
            this._updateBackBtn();
            fetchDXStats();
            return true;
        }
        if (c) { c.innerHTML = s.html; window.scrollTo(0, s.scrollTop); }
        if (this.stack.length === 0) {
            currentFocusTable = null;
            const url = new URL(window.location.href);
            url.searchParams.delete('focus');
            history.replaceState(null, '', url);
        }
        this._updateBackBtn();
        if (s.nullReviewSummary && typeof renderNullFieldSummary === 'function') {
            renderNullFieldSummary(modalState.nullFieldsData || {});
        } else if (this.nullReviewStatsDirty && this.stack.length <= 1
            && typeof fetchDXStats === 'function') {
            this.nullReviewStatsDirty = false;
            fetchDXStats();
        }
        return true;
    },
    depth() { return this.stack.length; },
    _updateBackBtn() {
        var el = document.getElementById('viewstack-back-container');
        if (el) el.style.display = this.stack.length > 0 ? '' : 'none';
        var fb = document.getElementById('filter-bar-container');
        if (fb) fb.style.display = this.stack.length > 1 ? 'none' : '';
    }
};

function isInlineMode() {
    const s = (window.LAYER2 && window.LAYER2.section) || 'dashboard';
    return s !== 'dashboard';
}

function getDetailBody() {
    return document.getElementById('detail-body') || document.getElementById('modal-body');
}

function getDetailSubtitle() {
    return document.getElementById('detail-subtitle') || (function() {
        var body = AppModal.getBody('l2-detail');
        return body ? body.querySelector('#modal-subtitle') : null;
    })();
}

let layer2Initialized = false;
function initializeLayer2() {
    if (layer2Initialized) return;
    layer2Initialized = true;
    initFilterBar();
    checkBackupStatus();
    fetchDXStats();
}
document.addEventListener('DOMContentLoaded', initializeLayer2);

function formatBackupPendingCounts(data) {
    return `SEA TV: ${Number(data.tv_count || 0).toLocaleString()}, ` +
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

// 로컬 날짜를 YYYY-MM-DD 형식으로 변환
function formatLocalDate(date) {
    const yyyy = date.getFullYear();
    const mm = String(date.getMonth() + 1).padStart(2, '0');
    const dd = String(date.getDate()).padStart(2, '0');
    return `${yyyy}-${mm}-${dd}`;
}

function handleSearch() {
    if (typeof invalidateLayer2SidebarStats === 'function') invalidateLayer2SidebarStats(getSelectedDate());
    checkBackupStatus();
    dxData = null;
    ViewStack.stack = [];
    ViewStack._updateBackBtn();
    document.getElementById('dx-validation-container').innerHTML = `
        <div class="loading">
            <div class="loading-spinner"></div>
            <p>데이터 로딩 중...</p>
        </div>`;
    fetchDXStats();
}


function closeModal() {
    AppModal.close('l2-detail');
}

// 검증규칙 모달
async function openRuleModal(tableName, retailer) {
    AppModal.setTitle('l2-rule', `${retailer} - 형식 검증 규칙`);
    AppModal.setBody('l2-rule', '<div style="text-align: center; padding: 20px;">로딩 중...</div>');
    AppModal.open('l2-rule');
    const body = AppModal.getBody('l2-rule');

    const tableNameMap = {
        'TV Retail': 'tv_retail_com',
        'tv_retail': 'tv_retail_com',
        'HHP Retail': 'hhp_retail_com',
        'hhp_retail': 'hhp_retail_com',
        'SEDA TV': 'seda_tv', 'seda_tv_retail': 'seda_tv',
        'SEDA REF': 'seda_ref', 'seda_ref_retail': 'seda_ref',
        'SEDA LDY': 'seda_ldy', 'seda_ldy_retail': 'seda_ldy',
        'SEA REF': 'ref_retail_com',
        'sea_ref_retail': 'ref_retail_com',
        'SEA LDY': 'ldy_retail_com',
        'sea_ldy_retail': 'ldy_retail_com',
        'SEA LDY_DRYER': 'ldy_dryer_retail',
        'sea_ldy_dryer_retail': 'ldy_dryer_retail',
        'SIEL TV': 'siel_tv',
        'siel_tv_retail': 'siel_tv',
        'SIEL REF': 'siel_ref',
        'siel_ref_retail': 'siel_ref',
        'SIEL LDY': 'siel_ldy',
        'siel_ldy_retail': 'siel_ldy',
        'SEG TV': 'seg_tv',
        'seg_tv_retail': 'seg_tv',
        'SEG REF': 'seg_ref',
        'seg_ref_retail': 'seg_ref',
        'SEG LDY_DRYER': 'seg_ldy_dryer',
        'seg_ldy_dryer_retail': 'seg_ldy_dryer',
        'SEG LDY': 'seg_ldy',
        'seg_ldy_retail': 'seg_ldy',
        'SEM TV': 'sem_tv',
        'sem_tv_retail': 'sem_tv',
        'SEM REF': 'sem_ref',
        'sem_ref_retail': 'sem_ref',
        'SEM LDY': 'sem_ldy',
        'sem_ldy_retail': 'sem_ldy',
        'SEM LDY_DRYER': 'sem_ldy_dryer',
        'sem_ldy_dryer_retail': 'sem_ldy_dryer',
        'SEIB TV': 'seib_tv',
        'SEUK TV': 'seuk_tv',
        'seib_tv_retail': 'seib_tv',
        'seuk_tv_retail': 'seuk_tv',
        'SEIB REF': 'seib_ref',
        'SEUK REF': 'seuk_ref',
        'seib_ref_retail': 'seib_ref',
        'seuk_ref_retail': 'seuk_ref',
        'SEIB LDY': 'seib_ldy',
        'SEUK LDY': 'seuk_ldy',
        'seib_ldy_retail': 'seib_ldy',
        'seuk_ldy_retail': 'seuk_ldy',
        'SEIB LDY_DRYER': 'seib_ldy_dryer',
        'SEUK LDY_DRYER': 'seuk_ldy_dryer',
        'seib_ldy_dryer_retail': 'seib_ldy_dryer',
        'seuk_ldy_dryer_retail': 'seuk_ldy_dryer',
        'TSE TV': 'tse_tv',
        'tse_tv_retail': 'tse_tv',
        'TSE REF': 'tse_ref',
        'tse_ref_retail': 'tse_ref',
        'TSE LDY': 'tse_ldy',
        'tse_ldy_retail': 'tse_ldy',
        'YouTube': 'youtube_videos',
        'Market': 'market_trend'
    };

    const marketRetailerMap = {
        'Trend': 'market_trend',
        'Comp Product': 'market_comp_product',
        'Comp Event': 'market_comp_event',
        'Forecast': 'openai_forecast_results'
    };

    let dbTableName = tableNameMap[tableName] || tableName;
    if (tableName === 'Market' && marketRetailerMap[retailer]) {
        dbTableName = marketRetailerMap[retailer];
    }

    try {
        let url = `/dx/layer2/api/format-rules/?table=${encodeURIComponent(dbTableName)}&retailer=${encodeURIComponent(retailer)}`;
        if (dbTableName.startsWith('sem_')) {
            url += `&date=${encodeURIComponent(getSelectedDate())}`;
        }
        const response = await fetch(url);
        const data = await response.json();
        const rules = data.rules || [];
        const showPattern = data.show_pattern !== false;

        let html = '<table class="rule-table"><thead><tr>';
        html += '<th>필드명</th>' + (showPattern
            ? '<th>검증 규칙</th><th>허용 패턴/값</th>' : '<th>검증 설명</th>') + '<th>정상 예시</th>';
        html += '</tr></thead><tbody>';

        if (rules.length === 0) {
            html += `<tr><td colspan="${showPattern ? 4 : 3}" style="text-align: center;">등록된 규칙이 없습니다.</td></tr>`;
        } else {
            const exampleNote = showPattern ? '허용 패턴과 설명을 함께 확인하세요.' : '검증 설명을 확인하세요.';
            rules.forEach(rule => {
                html += `<tr>
                    <td class="rule-field">${esc(rule.field)}</td>
                    <td>${esc(rule.description)}</td>
                    ${showPattern ? `<td><span class="rule-pattern">${esc(rule.pattern)}</span></td>` : ''}
                    <td class="rule-examples">${(rule.examples || []).length ? rule.examples.map(value => `<code>${esc(value)}</code>`).join('<br>') : esc(rule.example_note || exampleNote)}</td>
                </tr>`;
            });
        }

        html += '</tbody></table>';
        body.innerHTML = html;
    } catch (error) {
        console.error('형식 검증 규칙 로드 실패:', error);
        body.innerHTML = '<div style="text-align: center; padding: 20px; color: #dc3545;">규칙 로드 실패</div>';
    }
}

function closeRuleModal() {
    AppModal.close('l2-rule');
}

// ==================== 사이드바 ====================
function onSubitemClick(parentSection, tableName, detailCode) {
    const section = (window.LAYER2 && window.LAYER2.section) || 'dashboard';
    const date = getSelectedDate();
    const dateParam = date ? `?date=${date}` : '';

    if (section !== parentSection) {
        const sectionUrls = {
            null_validation: 'null',
            format_validation: 'format',
            anomaly_validation: 'anomaly'
        };
        const path = sectionUrls[parentSection] || '';
        const sep = dateParam ? '&' : '?';
        window.location.href = `/dx/layer2/${path}/${dateParam}${sep}focus=${encodeURIComponent(tableName)}`;
        return;
    }

    // 같은 섹션: ViewStack으로 해당 테이블 상세 표시
    showTableDetailByName(detailCode || tableName);

    // 사이드바 active 갱신
    document.querySelectorAll('.sidebar-subitem').forEach(function(el) {
        const itemDetailCode = el.dataset ? el.dataset.detailCode : '';
        const isActive = detailCode
            ? itemDetailCode === detailCode
            : el.textContent.trim() === tableName;
        el.classList.toggle('active', isActive);
    });
    document.querySelectorAll('.sidebar-subgroup').forEach(function(subgroup) {
        const hasActiveChild = Boolean(subgroup.querySelector('.sidebar-subgroup-child.active'));
        subgroup.classList.toggle('active', hasActiveChild);
        if (hasActiveChild && !subgroup.classList.contains('expanded')) {
            const title = subgroup.querySelector('.sidebar-subgroup-title');
            if (title) toggleSidebarSubgroup(title);
        }
    });
}

function scrollToTable(tableName) {
    const tableItems = document.querySelectorAll('.table-item');
    for (const tableEl of tableItems) {
        const nameEl = tableEl.querySelector('.table-name');
        if (nameEl && nameEl.textContent.trim() === tableName) {
            // 상위 validation-section 펼침
            const vSection = tableEl.closest('.validation-section');
            if (vSection) {
                const tablesContainer = vSection.querySelector('.tables-container');
                const vIcon = vSection.querySelector('.toggle-icon');
                if (tablesContainer && !tablesContainer.classList.contains('show')) {
                    tablesContainer.classList.add('show');
                    if (vIcon) vIcon.classList.add('expanded');
                }
            }
            // 테이블 상세 펼침
            const detail = tableEl.querySelector('.detail-container');
            const tIcon = tableEl.querySelector('.toggle-icon');
            if (detail && !detail.classList.contains('show')) {
                detail.classList.add('show');
                if (tIcon) tIcon.classList.add('expanded');
            }
            tableEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
            tableEl.style.outline = '2px solid var(--layer-color)';
            setTimeout(() => { tableEl.style.outline = ''; }, 2000);
            return;
        }
    }
}

// 표시명 또는 canonical section code로 테이블 상세 열기
function showTableDetailByName(tableTarget) {
    const tables = dxData && dxData.date === getSelectedDate() && dxData.validation_types && dxData.validation_types[0]
        ? dxData.validation_types[0].tables || [] : [];
    const idx = tables.findIndex(
        t => t.table_name === tableTarget || t.table === tableTarget
    );
    if (idx >= 0) {
        // Invalidate an older country request before showing an already loaded table.
        if (typeof layer2StatsRequestId !== 'undefined') layer2StatsRequestId += 1;
        currentFocusTable = tables[idx].table_name;
        const url = new URL(window.location.href);
        url.searchParams.set('focus', currentFocusTable);
        history.replaceState(null, '', url);
        renderDXValidationTypes(dxData);
    } else {
        const url = new URL(window.location.href);
        url.searchParams.set('focus', tableTarget);
        history.replaceState(null, '', url);
        fetchDXStats(tableTarget);
    }
}

function handleFocusParam() {
    var target = currentFocusTable;
    if (!target) {
        const focus = new URLSearchParams(window.location.search).get('focus');
        if (focus) target = decodeURIComponent(focus);
    }

    if (target) {
        if (isInlineMode()) {
            showTableDetailByName(target);
        } else {
            scrollToTable(target);
        }
    }
}
