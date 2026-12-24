// ============================================================
// Retail Render Functions
// ============================================================

var SEA_RETAIL_PRODUCTS = [
    { key: 'tv', category: 'TV', retailers: ['Amazon', 'Bestbuy', 'Walmart', 'Costco'] },
    { key: 'ref', category: 'REF', retailers: ['Bestbuy', 'Lowes', 'HomeDepot', 'Costco'] },
    { key: 'ldy', category: 'LDY', retailers: ['Bestbuy', 'Lowes', 'HomeDepot', 'Costco'] },
    { key: 'ldy_dryer', category: 'LDY_DRYER', retailers: ['Bestbuy', 'Lowes', 'Costco', 'HomeDepot'] }
];
var seaRetailSummaryLoadId = 0;

function getSeaRetailProduct(categoryName) {
    var key = String(categoryName || '').toLowerCase();
    for (var i = 0; i < SEA_RETAIL_PRODUCTS.length; i++) {
        if (SEA_RETAIL_PRODUCTS[i].key === key) return SEA_RETAIL_PRODUCTS[i];
    }
    return null;
}

function getRetailSummaryData(categoryName) {
    if (typeof currentStatsData !== 'undefined' && (currentStatsData?.checks || [])
        .some(check => check.check_type === 'retail' && check._liveCollection)) return null;
    var key = String(categoryName || '').toLowerCase();
    if (typeof currentRetailSummary !== 'undefined' && currentRetailSummary) {
        return currentRetailSummary[key] || null;
    }
    return null;
}

function getRetailContractValue(summaryData, categoryData, field, legacyField) {
    if (summaryData && summaryData[field] !== undefined && summaryData[field] !== null && summaryData[field] !== '') {
        return summaryData[field];
    }
    if (categoryData && categoryData[field] !== undefined && categoryData[field] !== null && categoryData[field] !== '') {
        return categoryData[field];
    }
    if (legacyField && summaryData && summaryData[legacyField]) {
        return summaryData[legacyField];
    }
    return '';
}

function formatRetailOffset(offsetDays) {
    if (offsetDays === '' || offsetDays === null || offsetDays === undefined) return '';
    var offset = Number(offsetDays);
    if (!Number.isFinite(offset)) return '';
    if (offset === 0) return 'D';
    return offset > 0 ? 'D+' + offset : 'D' + offset;
}

function renderRetailDateContract(categoryData) {
    var summaryData = getRetailSummaryData(categoryData && categoryData.name);
    var inspectionDate = getRetailContractValue(summaryData, categoryData, 'inspection_date', 'date');
    var sourceDate = getRetailContractValue(summaryData, categoryData, 'source_date');
    var offsetDays = getRetailContractValue(summaryData, categoryData, 'offset_days');
    if (!inspectionDate && !sourceDate && offsetDays === '') return '';

    var offsetLabel = formatRetailOffset(offsetDays);
    return '<span class="retail-date-contract" style="font-size:12px;font-weight:400;color:#64748b;margin-left:10px;">' +
        '검수일 ' + esc(inspectionDate || '-') +
        ' · 데이터일 ' + esc(sourceDate || '-') +
        (offsetLabel ? ' · ' + esc(offsetLabel) : '') +
    '</span>';
}

function retailCount(value) {
    var count = Number(value || 0);
    return Number.isFinite(count) ? count : 0;
}

function hasRetailExtraRank(summaryData, categoryData, categoryName) {
    if (summaryData && typeof summaryData.has_extra_rank === 'boolean') {
        return summaryData.has_extra_rank;
    }
    if (categoryData && typeof categoryData.has_extra_rank === 'boolean') {
        return categoryData.has_extra_rank;
    }
    if (summaryData && summaryData.extra_rank_name) return true;
    var product = getSeaRetailProduct(categoryData && categoryData.name || categoryName);
    return product ? product.key === 'tv' : true;
}

function renderRetailCategory(cat, checkIdx, catIdx) {
    const catStatusClass = getStatusClass(cat.status);
    const hasTimeSlots = cat.time_slots && cat.time_slots.length > 0;
    const hasNullAlert = hasRetailNullAlert(cat);
    const hasUnassessed = hasTimeSlots
        ? cat.time_slots.some(slot => (slot.retailers || []).some(row => row.status === 'UNASSESSED'))
        : (cat.unassessed_retailers || []).length > 0;

    // Retail은 기준일 전체를 단일 일일 슬롯으로 표시
    let timeSlotsHtml = '';
    if (hasTimeSlots) {
        const slotClass = cat.time_slots.length > 1 ? 'sentiment-two-column' : 'sentiment-two-column retail-single-column';
        timeSlotsHtml = '<div class="' + slotClass + (hasNullAlert ? ' show' : '') + '" id="retail-cat-' + checkIdx + '-' + catIdx + '">' +
            cat.time_slots.map((slot, slotIdx) => renderRetailSlotCard(slot, checkIdx, catIdx, slotIdx, cat.name, cat)).join('') +
        '</div>';
    }

    return '<div class="sentiment-category-item">' +
        '<div class="sentiment-category-header" onclick="toggleRetailCategory(this, ' + checkIdx + ', ' + catIdx + ')">' +
            '<div class="sentiment-category-info">' +
                '<span class="toggle-icon-small' + (hasNullAlert ? ' expanded' : '') + '">▶</span>' +
                '<span class="sentiment-category-name">' + esc(cat.name) + '</span>' +
                renderRetailDateContract(cat) +
            '</div>' +
            '<div class="sentiment-category-stats">' +
                L1.retailQuery.button('SEA', cat, checkIdx, catIdx) +
                '<span class="sentiment-category-count">' + retailCount(cat.total).toLocaleString() + '</span>' +
                getStatusBadge(cat.status, cat) +
                (hasUnassessed ? ' <span class="status-badge pending">최소 건수 미판정 포함</span>' : '') +
            '</div>' +
        '</div>' +
        timeSlotsHtml +
    '</div>';
}

// 일일 슬롯별 NULL 컬럼 목록 조회 (categoryName: 'TV', slotName: '일일')
// 반환: [{retailer, columns}] 또는 빈 배열
function getSlotNullColumns(categoryName, slotName) {
    var key = categoryName.toLowerCase();
    var summaryData = getRetailSummaryData(categoryName);
    var data = summaryData && summaryData.null_columns;
    if (!data && typeof currentNullData !== 'undefined' && currentNullData) {
        data = currentNullData[key];
    }
    if (!data) return [];
    var result = [];
    for (var i = 0; i < data.length; i++) {
        var timeSlots = data[i].time_slots || [];
        for (var j = 0; j < timeSlots.length; j++) {
            var ts = timeSlots[j];
            if (ts.time_slot === slotName && ts.null_columns && ts.null_columns.length > 0) {
                // Older summary responses may still contain these accepted NULLs.
                var columns = ts.null_columns.filter(column =>
                    String(data[i].retailer || '').trim().toLowerCase() !== 'costco'
                    || !['original_sku_price', 'savings'].includes(column));
                if (columns.length) result.push({ retailer: data[i].retailer, columns: columns.join(', ') });
            }
        }
    }
    return result;
}
function hasRetailNullAlert(category) {
    return (category.time_slots || []).some(slot => getSlotNullColumns(category.name, slot.name).length > 0);
}
function getRetailItemCount(retailer, names) {
    var items = retailer.items || [];
    for (var i = 0; i < items.length; i++) {
        for (var j = 0; j < names.length; j++) {
            if (items[i].name === names[j]) {
                return items[i].count || 0;
            }
        }
    }
    return 0;
}

function renderRetailRankRow(categoryName, period, retailerName, row, status, showExtra, retailerBatchId, collectionStatus, batchMetadata) {
    if (showExtra === undefined) showExtra = true;
    var batchId = row.batch_id || retailerBatchId || '';
    var batchHtml = batchId
        ? ' <span class="retail-batch-id" style="font-size:11px;color:#64748b;">/ ' + esc(batchId) + '</span>'
        : '';
    var detailUrl = '/dx/layer1/retail/?category=' + encodeURIComponent(categoryName) +
        '&retailer=' + encodeURIComponent(retailerName) +
        '&period=' + encodeURIComponent(period) +
        '&date=' + encodeURIComponent(getSelectedDate());
    var collectionLabels = { PENDING: '수집 예정', COLLECTING: '수집 시간', ENDED: '예정 시간 종료',
        '9/20 수집 예정': '9/20 수집 예정', '수집 대기': '수집 대기',
        '수집 확인 · 건수 기준 미정': '수집 확인 · 건수 기준 미정' };
    var collectionHtml = status === 'UNASSESSED' && collectionLabels[collectionStatus]
        ? '<span style="display:block;font-size:11px;color:#64748b;">' + collectionLabels[collectionStatus] + '</span>' : '';
    return '<tr>' +
        '<td class="rt-name"><a href="' + detailUrl + '">' + esc(retailerName) + '</a>' + batchHtml + '</td>' +
        '<td>' + retailCount(row.main).toLocaleString() + '</td>' +
        (L1.retailStatus.bsrCell ? L1.retailStatus.bsrCell(batchMetadata, retailCount(row.bsr).toLocaleString()) : '<td>' + retailCount(row.bsr).toLocaleString() + '</td>') +
        (showExtra ? '<td class="rt-extra">' + retailCount(row.extra).toLocaleString() + '</td>' : '') +
        '<td class="rt-total">' + retailCount(row.total).toLocaleString() + '</td>' +
        '<td class="rt-status ct-nc">' + L1.retailStatus.rowBadge(Object.assign({}, batchMetadata, { status: status })) + collectionHtml + '</td>' +
    '</tr>';
}

// Retail 일일 슬롯 테이블 렌더링
function renderRetailSlotCard(slot, checkIdx, catIdx, slotIdx, categoryName, categoryData) {
    var period = slot.name;

    // retail-summary API에서 rank별 건수 가져오기
    var summaryData = getRetailSummaryData(categoryName);
    var showExtra = hasRetailExtraRank(summaryData, categoryData, categoryName);
    var extraName = (summaryData && summaryData.extra_rank_name) ||
        (categoryData && categoryData.extra_rank_name) || 'Extra';
    var slotIdx2 = slotIdx;

    // 리테일러별 status 매핑 (slot.retailers에서 가져옴)
    var statusMap = {};
    var batchCountMap = {};
    var collectionStatusMap = {};
    var slotRetailerSet = {};
    if (slot.retailers) {
        slot.retailers.forEach(function(r) {
            var retailerKey = String(r.retailer || '').toLowerCase();
            statusMap[retailerKey] = r.status;
            batchCountMap[retailerKey] = r;
            collectionStatusMap[retailerKey] = r.collection_status;
            slotRetailerSet[retailerKey] = true;
        });
    }

    // 테이블 행 생성
    var rowsHtml = '';
    var totals = { main: 0, bsr: 0, extra: 0, total: 0 };
    var renderedRows = 0;

    if (summaryData && summaryData.summary) {
        summaryData.summary.forEach(function(ret) {
            if (!ret || !ret.retailer) return;
            // 해당 슬롯에 속하는 리테일러만 표시
            if (Object.keys(slotRetailerSet).length > 0 && !slotRetailerSet[ret.retailer.toLowerCase()]) return;
            var row = null;
            var summaryRows = ret.rows || [];
            for (var rowIdx = 0; rowIdx < summaryRows.length; rowIdx++) {
                if (summaryRows[rowIdx].time_slot === period) {
                    row = summaryRows[rowIdx];
                    break;
                }
            }
            if (!row) row = summaryRows[slotIdx2];
            if (!row) return;
            totals.main += retailCount(row.main);
            totals.bsr += retailCount(row.bsr);
            if (showExtra) totals.extra += retailCount(row.extra);
            totals.total += retailCount(row.total);
            var retailerKey = String(ret.retailer).toLowerCase();
            var rStatus = statusMap[retailerKey] || ret.status || (retailerKey === 'homedepot' ? 'UNASSESSED' : 'PENDING');
            rowsHtml += renderRetailRankRow(
                categoryName, period, ret.retailer, row, rStatus,
                showExtra, ret.batch_id, collectionStatusMap[retailerKey] || ret.collection_status,
                batchCountMap[retailerKey]
            );
            renderedRows += 1;
        });
    }

    if (renderedRows === 0 && slot.retailers && slot.retailers.length > 0) {
        slot.retailers.forEach(function(ret) {
            if (!ret || !ret.retailer) return;
            var row = {
                main: getRetailItemCount(ret, ['Main Rank']),
                bsr: getRetailItemCount(ret, ['BSR Rank']),
                extra: getRetailItemCount(ret, ['Promotion Position', 'Trend Rank']),
                total: ret.count || 0,
                batch_id: ret.batch_id || ''
            };
            totals.main += retailCount(row.main);
            totals.bsr += retailCount(row.bsr);
            if (showExtra) totals.extra += retailCount(row.extra);
            totals.total += retailCount(row.total);
            rowsHtml += renderRetailRankRow(
                categoryName, period, ret.retailer, row,
                ret.status || 'PENDING', showExtra, ret.batch_id, ret.collection_status, ret
            );
            renderedRows += 1;
        });
    }

    // 합계 행
    var totalRowHtml = '<tr class="rt-sum">' +
        '<td>합계</td>' +
        '<td>' + totals.main.toLocaleString() + '</td>' +
        '<td>' + totals.bsr.toLocaleString() + '</td>' +
        (showExtra ? '<td>' + totals.extra.toLocaleString() + '</td>' : '') +
        '<td>' + totals.total.toLocaleString() + '</td>' +
        '<td></td>' +
    '</tr>';

    // NULL 컬럼
    var nullItems = getSlotNullColumns(categoryName, period);
    var nullHtml = '';
    if (nullItems.length > 0) {
        nullHtml = '<div class="null-summary">' +
            '<div class="null-summary-title">⚠ NULL 컬럼</div>' +
            '<div class="null-summary-table-wrap">' +
            '<table class="null-summary-table">' +
                '<thead><tr><th>리테일러</th><th>NULL 컬럼</th></tr></thead>' +
                '<tbody>' +
                nullItems.map(function(n) {
                    return '<tr><td>' + esc(n.retailer) + '</td><td class="null-col-cell">' + esc(n.columns) + '</td></tr>';
                }).join('') +
                '</tbody>' +
            '</table>' +
            '</div>' +
        '</div>';
    }

    return '<div class="sentiment-column">' +
        '<div class="sentiment-column-header">' +
                '<span class="sentiment-column-title">' + period + '</span>' +
            '<div class="sentiment-column-stats">' +
                '<span class="sentiment-column-count">' + retailCount(slot.total).toLocaleString() + '건</span>' +
                getStatusBadge(slot.status, slot) +
            '</div>' +
        '</div>' +
        '<div class="retail-rank-wrap">' +
            '<table class="ct ct-grid">' +
                '<colgroup>' +
                    (showExtra
                        ? '<col style="width:22%"><col style="width:14%"><col style="width:14%"><col style="width:14%"><col style="width:14%"><col style="width:14%">'
                        : '<col style="width:28%"><col style="width:18%"><col style="width:18%"><col style="width:18%"><col style="width:18%">') +
                '</colgroup>' +
                '<thead><tr>' +
                    '<th style="text-align:left">리테일러</th>' +
                    '<th>MAIN</th>' +
                    '<th>BSR</th>' +
                    (showExtra ? '<th>' + esc(extraName) + '</th>' : '') +
                    '<th>총 건수</th>' +
                    '<th></th>' +
                '</tr></thead>' +
                '<tbody>' + rowsHtml + totalRowHtml + '</tbody>' +
            '</table>' +
            nullHtml +
        '</div>' +
    '</div>';
}

function getRetailSummaryTotal(summaryData) {
    if (summaryData && summaryData.totals && summaryData.totals.grand_total !== undefined) {
        return retailCount(summaryData.totals.grand_total);
    }
    var total = 0;
    var rows = summaryData && summaryData.summary || [];
    rows.forEach(function(retailer) {
        total += retailCount(retailer && retailer.total);
    });
    return total;
}

function buildSeaRetailFallbackCategories() {
    return SEA_RETAIL_PRODUCTS.map(function(product) {
        var summaryData = getRetailSummaryData(product.key);
        var total = getRetailSummaryTotal(summaryData);
        var summaryRetailers = summaryData && summaryData.summary || [];
        var retailers = product.retailers.filter(function(retailerName) {
            if (product.key === 'ldy_dryer' && retailerName === 'Lowes') return getSelectedDate() >= '2026-10-18';
            if (product.key === 'ldy_dryer' && retailerName === 'HomeDepot') return getSelectedDate() >= '2026-10-16';
            return product.key !== 'ldy_dryer' || retailerName !== 'Bestbuy' || getSelectedDate() >= '2026-10-13';
        }).map(function(retailerName) {
            var summaryRetailer = null;
            for (var i = 0; i < summaryRetailers.length; i++) {
                if (String(summaryRetailers[i].retailer || '').toLowerCase() === retailerName.toLowerCase()) {
                    summaryRetailer = summaryRetailers[i];
                    break;
                }
            }
            return {
                retailer: retailerName,
                count: retailCount(summaryRetailer && summaryRetailer.total),
                batch_id: summaryRetailer && summaryRetailer.batch_id || '',
                status: retailerName === 'HomeDepot' ? 'UNASSESSED' : 'PENDING',
                items: []
            };
        });
        return {
            name: product.category,
            product_line: product.key,
            total: total,
            expected: 0,
            status: 'PENDING',
            inspection_date: getRetailContractValue(summaryData, null, 'inspection_date', 'date'),
            source_date: getRetailContractValue(summaryData, null, 'source_date'),
            offset_days: getRetailContractValue(summaryData, null, 'offset_days'),
            has_extra_rank: summaryData
                ? summaryData.has_extra_rank
                : product.key === 'tv',
            extra_rank_name: summaryData && summaryData.extra_rank_name ||
                (product.key === 'tv' ? 'Promotion' : ''),
            time_slots: [{
                name: '일일',
                total: total,
                expected: 0,
                status: 'PENDING',
                retailers: retailers
            }]
        };
    });
}

function renderRetailCheck(check, checkIdx) {
    const hasCategories = check.categories && check.categories.length > 0;
    const statusClass = getStatusClass(check.status);

    // Display server schedule times while the data table stays daily aggregated.
    const timeInfo = check.time_info || { am: { us: '00:00', kst: '14:00' }, pm: { us: '12:00', kst: '02:00' } };
    const isDst = timeInfo.is_dst || (timeInfo.am && timeInfo.am.is_dst) || false;
    const kstLabel = isDst ? 'KST(DST)' : 'KST';
    const amInfo = timeInfo.am || { us: getSelectedDate() + ' 00:00', kst: getSelectedDate() + ' 13:00' };
    const pmInfo = timeInfo.pm || { us: getSelectedDate() + ' 12:00', kst: getSelectedDate() + ' 01:00' };
    const amUsTime = amInfo.us ? amInfo.us.split(' ')[1] || amInfo.us : '00:00';
    const pmUsTime = pmInfo.us ? pmInfo.us.split(' ')[1] || pmInfo.us : '12:00';
    const amCompletion = amInfo.collection_completion_kst || '09:00';
    const pmCompletion = pmInfo.collection_completion_kst || '21:00';
    const newSeaSchedule = getSelectedDate() >= '2026-10-26';
    const amRetailerStarts = amInfo.retailer_start_times || (newSeaSchedule
        ? [['Amazon', '05:50']]
        : [['Amazon', '05:50'], ['Best Buy', '06:55'], ['Lowes', '06:55']]);
    const pmRetailerStarts = pmInfo.retailer_start_times || [['Walmart', '16:55']];
    const amRetailerTimes = amRetailerStarts.map(function(item) {
        return item[0] + ' ' + item[1] + ' 시작';
    }).join(' · ');
    const pmRetailerTimes = pmRetailerStarts.map(function(item) {
        return item[0] + ' ' + item[1] + ' 시작';
    }).join(' · ');
    const homedepotWindow = timeInfo.homedepot || { start_kst: '13:00', end_kst: '14:00' };
    const afternoonWindow = timeInfo.bestbuy_lowes || (newSeaSchedule ? {start_kst: '13:00', end_kst: '18:00'} : null);
    const afternoonInspection = timeInfo.afternoon_inspection;

    const timeHeader = '<div class="time-slot-item" style="margin-bottom: 16px;">' +
        '<div class="time-slot-header" style="cursor: default;">' +
            '<div class="time-slot-info">' +
                '<span class="time-slot-name">서버별 시간</span>' +
                '<span class="time-slot-time" style="display:flex;flex-direction:column;align-items:flex-start;gap:6px;">' +
                    '<span class="utc">[오전] US(NY) ' + amUsTime + ' ' + kstLabel + ' ' + amInfo.kst +
                        ' / 수집 완료 시간 KST ' + amCompletion + ' (' + amRetailerTimes + ')</span>' +
                    (afternoonInspection ? '<span class="utc">Best Buy · Lowe’s · Walmart · Costco · Home Depot: 전날 KST ' +
                        esc(afternoonInspection.start_kst) + '~' + esc(afternoonInspection.end_kst) +
                        ' 수집 · 검수일 ' + esc(afternoonInspection.cutoff_kst) + ' 마감</span>' :
                    '<span class="utc">[오후] US(NY) ' + pmUsTime + ' ' + kstLabel + ' ' + pmInfo.kst +
                        ' / 수집 완료 시간 KST ' + pmCompletion + ' (' + pmRetailerTimes + ')</span>' +
                    '<span class="utc">HomeDepot REF·LDY: KST ' + esc(homedepotWindow.start_kst) + ' 시작 / ' + esc(homedepotWindow.end_kst) + ' 완료 예정 · 최소 수집 건수 미판정</span>' +
                    (afternoonWindow ? '<span class="utc">Best Buy TV·REF·LDY·LDY_DRYER / Lowe’s REF·LDY·LDY_DRYER: KST ' +
                        esc(afternoonWindow.start_kst) + ' 시작 / ' + esc(afternoonWindow.end_kst) + ' 완료 예정 (10/26 수집분부터)</span>' : '')) +
                '</span>' +
            '</div>' +
        '</div>' +
    '</div>';

    var displayCategories = hasCategories ? check.categories : buildSeaRetailFallbackCategories();
    const hasNullAlert = displayCategories.some(hasRetailNullAlert);
    let categoriesHtml = '<div class="time-slots-container' + (hasNullAlert ? ' show' : '') + '" id="time-slots-' + checkIdx + '">' +
        timeHeader +
        '<div class="sentiment-categories">' +
            displayCategories.map(function(cat, catIdx) {
                return renderRetailCategory(cat, checkIdx, catIdx);
            }).join('') +
        '</div>' +
    '</div>';

    return '<div class="check-item">' +
        '<div class="check-main retail-check-main" onclick="L1.retailStatus.toggle(this, ' + checkIdx + ')">' +
            '<div class="check-info">' +
                '<div class="check-name">' +
                    '<span class="toggle-icon' + (hasNullAlert ? ' expanded' : '') + '">▶</span>' +
                    renderCountryFlagLabel(check.name) +
                '</div>' +
                '<div class="check-description">' + check.description + '</div>' +
            '</div>' +
            L1.retailStatus.render(check, checkIdx, 'retail') +
            '<div class="check-criteria">' +
                '<button class="btn-columns-info" onclick="event.stopPropagation(); openColumnsModal()">수집 항목 정보</button>' +
            '</div>' +
            '<div class="check-stats">' +
                '<div class="check-stat">' +
                    '<div class="value">' + (check.actual !== undefined ? check.actual.toLocaleString() : '-') + '</div>' +
                    '<div class="label">총 수집량</div>' +
                '</div>' +
                getStatusBadge(check.status, check) +
            '</div>' +
        '</div>' +
        categoriesHtml +
    '</div>';
}

function toggleRetailCategory(element, checkIdx, catIdx) {
    const container = document.getElementById('retail-cat-' + checkIdx + '-' + catIdx);
    const icon = element.querySelector('.toggle-icon-small');

    if (container) {
        container.classList.toggle('show');
        if (icon) {
            icon.classList.toggle('expanded');
        }
    }
}

// ============================================================
// Raw Data View (인라인)
// ============================================================

var rawView = new RawDataView({
    apiUrl: '/dx/layer1/retail/api/raw-data/',
    backUrl: '/dx/layer1/retail/',
    title: function(p) { return 'SEA Retail - ' + p.retailer + ' (' + p.period + ')'; },
    urlParams: ['category', 'retailer', 'period']
});


// ============================================================
// Columns Info Modal
// ============================================================
var columnsData = null;
var currentColumnsTab = 'tv';

function openColumnsModal() {
    currentColumnsTab = 'tv';
    AppModal.setTitle('columns', '수집 항목 정보');
    AppModal.setBody('columns',
        '<div class="columns-modal-tabs">' +
            '<button class="columns-tab active" onclick="switchColumnsTab(\'tv\')">TV</button>' +
            '<button class="columns-tab" onclick="switchColumnsTab(\'ref\')">REF</button>' +
            '<button class="columns-tab" onclick="switchColumnsTab(\'ldy\')">LDY</button>' +
            '<button class="columns-tab" onclick="switchColumnsTab(\'ldy_dryer\')">LDY_DRYER</button>' +
        '</div>' +
        '<div class="columns-table-wrapper"><table class="columns-table" id="columnsTable"><thead id="columnsTableHead"></thead><tbody id="columnsTableBody"></tbody></table></div>'
    );
    AppModal.open('columns');

    if (!columnsData) {
        loadColumnsData();
    } else {
        renderColumnsTable();
    }
}

function closeColumnsModal() {
    AppModal.close('columns');
}

function switchColumnsTab(tab) {
    currentColumnsTab = tab;

    // 탭 버튼 활성화
    var tabs = document.querySelectorAll('.columns-tab');
    tabs.forEach(function(t) {
        t.classList.remove('active');
        if (t.textContent.toLowerCase() === tab) {
            t.classList.add('active');
        }
    });

    renderColumnsTable();
}

function loadColumnsData() {
    fetch('/dx/layer1/retail/api/columns/')
        .then(function(response) { return response.json(); })
        .then(function(data) {
            columnsData = data;
            renderColumnsTable();
        })
        .catch(function(error) {
            console.error('Error loading columns data:', error);
        });
}

function renderColumnsTable() {
    if (!columnsData) return;

    var data = columnsData[currentColumnsTab];
    var allColumns = data.all_columns;
    var columnsByRetailer = data.columns;
    var retailers = Object.keys(columnsByRetailer);

    // 헤더 렌더링
    var thead = document.getElementById('columnsTableHead');
    var headerHtml = '<tr><th>컬럼명</th>';
    retailers.forEach(function(retailer) {
        headerHtml += '<th>' + retailer + '</th>';
    });
    headerHtml += '</tr>';
    thead.innerHTML = headerHtml;

    // 바디 렌더링
    var tbody = document.getElementById('columnsTableBody');
    var bodyHtml = '';

    allColumns.forEach(function(col) {
        bodyHtml += '<tr>';
        bodyHtml += '<td>' + esc(col) + '</td>';
        retailers.forEach(function(retailer) {
            var hasColumn = columnsByRetailer[retailer].indexOf(col) !== -1;
            if (hasColumn) {
                bodyHtml += '<td class="col-check">O</td>';
            } else {
                bodyHtml += '<td class="col-empty">-</td>';
            }
        });
        bodyHtml += '</tr>';
    });

    tbody.innerHTML = bodyHtml;
}

// ============================================================
// Data Loading
// ============================================================

function syncSeaRetailSummaryGlobals(summaryCache) {
    var summaries = {};
    var nullColumns = {};
    SEA_RETAIL_PRODUCTS.forEach(function(product) {
        var summaryData = summaryCache[product.key];
        if (!summaryData) return;
        summaries[product.key] = summaryData;
        nullColumns[product.key] = summaryData.null_columns || [];
    });
    currentRetailSummary = summaries;
    currentNullData = nullColumns;
}

function resetSeaRetailSummaries() {
    seaRetailSummaryLoadId++;
    currentRetailSummary = null;
    currentNullData = null;
}

async function loadSeaRetailSummaries(inspectionDate, refresh = false) {
    var selectedInspectionDate = inspectionDate || getSelectedDate();
    resetSeaRetailSummaries();
    var loadId = seaRetailSummaryLoadId;

    var results = await Promise.all(SEA_RETAIL_PRODUCTS.filter(product =>
        product.key !== 'ldy_dryer' || selectedInspectionDate >= '2026-10-10'
    ).map(async function(product) {
        var url = '/dx/layer1/retail/api/summary/?type=' + encodeURIComponent(product.key) +
            '&date=' + encodeURIComponent(selectedInspectionDate) + (refresh ? '&refresh=1' : '');
        try {
            var response = await fetch(url, refresh ? {cache:'no-store'} : undefined);
            if (response.ok === false) throw new Error('HTTP ' + response.status);
            var data = await response.json();
            if (data && data.error) throw new Error(data.error);
            return { key: product.key, data: data };
        } catch (error) {
            console.error('SEA Retail ' + product.category + ' summary load failed:', error);
            return { key: product.key, data: null };
        }
    }));

    // 날짜 변경 중 먼저 시작한 응답이 최신 화면을 덮어쓰지 않도록 한다.
    if (loadId !== seaRetailSummaryLoadId) return currentRetailSummary;

    var nextCache = {};
    results.forEach(function(result) {
        if (result.data) nextCache[result.key] = result.data;
    });
    syncSeaRetailSummaryGlobals(nextCache);
    return nextCache;
}

var seaRetailSectionRequestId = 0;

async function loadSectionData() {
    const requestId = ++seaRetailSectionRequestId;
    if (rawView.checkUrlAndShow()) return;
    const selectedDate = getSelectedDate();
    let data = null;
    let volume = null;
    currentCheckStatus = null;
    const render = function() {
        if (requestId === seaRetailSectionRequestId && data) {
            if (L1.collectionVolume) L1.collectionVolume.decorate(data, volume, selectedDate, currentRetailSummary);
            renderSeaRetailSection(data);
        }
    };
    if (L1.collectionVolume) L1.collectionVolume.load(selectedDate).then(function(result) {
        if (requestId !== seaRetailSectionRequestId) return;
        volume = result;
        render();
    });
    const statusRequest = loadCheckStatus(selectedDate).then(function(status) {
        if (requestId !== seaRetailSectionRequestId) return;
        currentCheckStatus = status;
        render();
    }).catch(function() {});
    const summaryRequest = loadSeaRetailSummaries(selectedDate).then(render).catch(function() {});
    if (L1.retailReview) L1.retailReview.load(selectedDate).then(render);
    try {
        const response = await fetch('/dx/layer1/api/stats/?date=' + selectedDate + '&check_type=retail');
        if (!response.ok) throw new Error('HTTP ' + response.status);
        data = await response.json();
        if (requestId !== seaRetailSectionRequestId) return;
        currentStatsData = data;
        render();
        await Promise.allSettled([statusRequest, summaryRequest]);
    } catch (error) {
        if (requestId !== seaRetailSectionRequestId) return;
        data = null;
        console.error('Load failed:', error);
        document.getElementById('section-content').innerHTML = '<div class="check-item"><div class="check-main"><div class="check-info"><div class="check-name">데이터를 불러올 수 없습니다</div><div class="check-description">잠시 후 다시 시도해주세요.</div></div></div></div>';
    }
}

function renderSeaRetailSection(data) {
    if (L1.retailReview) L1.retailReview.decorate(data, getSelectedDate());
    var check = data.checks ? data.checks.find(function(c) { return c.check_type === 'retail'; }) : null;
    var checkIdx = check ? data.checks.indexOf(check) : 0;
    if (!check) check = { name: 'SEA Retail', description: '데이터 없음', check_type: 'retail', status: 'PENDING', categories: [] };

    var container = document.getElementById('section-content');
    var html = renderRetailCheck(check, checkIdx);
    html = html.replace('<div class="check-item">', '<div class="check-item" data-check-type="retail">');
    container.innerHTML = html;
    addCheckBadges();
    expandSectionContent();
}

function loadAllData() { loadSectionData(); }

L1.initLayer1Page({ modals: [{ name: 'columns', style: 'wide' }] });

L1.renderers.retail = renderRetailCheck;
