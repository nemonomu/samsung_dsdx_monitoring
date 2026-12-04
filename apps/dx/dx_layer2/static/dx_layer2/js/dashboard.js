// ==================== DX ====================
const LAYER2_TABLE_DISPLAY_NAMES = {
    tv_retail: 'SEA TV',
    sea_ref_retail: 'SEA REF',
    sea_ldy_retail: 'SEA LDY',
    sea_ldy_dryer_retail: 'SEA LDY_DRYER',
    seda_tv_retail: 'SEDA TV',
    seda_ref_retail: 'SEDA REF',
    seda_ldy_retail: 'SEDA LDY',
    siel_tv_retail: 'SIEL TV',
    siel_ref_retail: 'SIEL REF',
    siel_ldy_retail: 'SIEL LDY',
    seg_tv_retail: 'SEG TV',
    seg_ref_retail: 'SEG REF',
    seg_ldy_retail: 'SEG LDY',
    seg_ldy_dryer_retail: 'SEG LDY_DRYER',
    seib_tv_retail: 'SEIB TV',
    seuk_tv_retail: 'SEUK TV',
    seib_ref_retail: 'SEIB REF',
    seuk_ref_retail: 'SEUK REF',
    seib_ldy_retail: 'SEIB LDY',
    seuk_ldy_retail: 'SEUK LDY',
    seib_ldy_dryer_retail: 'SEIB LDY_DRYER',
    seuk_ldy_dryer_retail: 'SEUK LDY_DRYER',
    sem_tv_retail: 'SEM TV',
    sem_ref_retail: 'SEM REF',
    sem_ldy_retail: 'SEM LDY',
    sem_ldy_dryer_retail: 'SEM LDY_DRYER'
};

const LAYER2_TABLE_DISPLAY_ORDER = {
    tv_retail: 0,
    sea_ref_retail: 1,
    sea_ldy_retail: 2,
    sea_ldy_dryer_retail: 2.01,
    seda_tv_retail: 2.1,
    seda_ref_retail: 2.2,
    seda_ldy_retail: 2.3,
    siel_tv_retail: 3,
    siel_ref_retail: 4,
    siel_ldy_retail: 5,
    seg_tv_retail: 6,
    seg_ref_retail: 7,
    seg_ldy_retail: 8,
    seg_ldy_dryer_retail: 8.1,
    sem_tv_retail: 9,
    sem_ref_retail: 10,
    sem_ldy_retail: 11,
    sem_ldy_dryer_retail: 11.1,
    tse_tv_retail: 12,
    tse_ref_retail: 13,
    tse_ldy_retail: 14,
    seib_tv_retail: 14.1,
    seuk_tv_retail: 14.5,
    seib_ref_retail: 14.2,
    seuk_ref_retail: 14.6,
    seib_ldy_retail: 14.3,
    seuk_ldy_retail: 14.7,
    seib_ldy_dryer_retail: 14.4,
    seuk_ldy_dryer_retail: 14.8,
    youtube: 15
};

const LAYER2_NULL_TABLE_GROUPS = [
    {
        key: 'sea',
        name: 'SEA Retail',
        description: 'SEA TV/REF/LDY NULL 검증',
        tableCodes: ['tv_retail', 'sea_ref_retail', 'sea_ldy_retail', 'sea_ldy_dryer_retail']
    },
    {
        key: 'seda',
        name: 'SEDA Retail',
        description: 'SEDA TV/REF/LDY NULL 검증 · 전날 데이터',
        tableCodes: ['seda_tv_retail', 'seda_ref_retail', 'seda_ldy_retail']
    },
    {
        key: 'siel',
        name: 'SIEL Retail',
        description: 'SIEL TV/REF/LDY NULL 검증',
        tableCodes: ['siel_tv_retail', 'siel_ref_retail', 'siel_ldy_retail']
    },
    {
        key: 'seg',
        name: 'SEG Retail',
        description: 'SEG TV/REF/LDY/LDY_DRYER NULL 검증',
        tableCodes: ['seg_tv_retail', 'seg_ref_retail', 'seg_ldy_retail', 'seg_ldy_dryer_retail']
    },
    {
        key: 'sem',
        name: 'SEM Retail',
        description: 'SEM TV/REF/LDY NULL 검증',
        tableCodes: ['sem_tv_retail', 'sem_ref_retail', 'sem_ldy_retail', 'sem_ldy_dryer_retail']
    },
    {
        key: 'tse',
        name: 'TSE Retail',
        description: 'TSE TV/REF/LDY NULL 검증',
        tableCodes: ['tse_tv_retail', 'tse_ref_retail', 'tse_ldy_retail']
    },
    {key: 'seib', name: 'SEIB Retail', description: '스페인 MediaMarkt 당일 NULL 검증',
     tableCodes: ['seib_tv_retail', 'seib_ref_retail', 'seib_ldy_retail', 'seib_ldy_dryer_retail']},
    {key: 'seuk', name: 'SEUK Retail', description: '영국 리테일 당일 검증',
     tableCodes: ['seuk_tv_retail', 'seuk_ref_retail', 'seuk_ldy_retail', 'seuk_ldy_dryer_retail']}
];

function buildLayer2NullGroups(tables, validationType) {
    const indexedTables = (tables || []).map(function(table, index) {
        return { table, index };
    });
    const groupedCodes = new Set();
    const entries = [];

    LAYER2_NULL_TABLE_GROUPS.forEach(function(group) {
        const members = group.tableCodes.map(function(code) {
            const found = indexedTables.find(function(entry) {
                return entry.table.table === code;
            });
            if (found) groupedCodes.add(code);
            return found;
        }).filter(Boolean);
        if (members.length === 0) return;

        const hasResults = members.some(member => String(member.table.status || '').toUpperCase() !== 'ERROR' || (member.table.retailers || []).some(row => String(row.status || '').toUpperCase() !== 'ERROR'));
        const totalRecords = members.reduce(function(total, member) {
            return total + Number(
                member.table.total_records || member.table.total_checked || 0
            );
        }, 0);
        const totalIssues = members.reduce(function(total, member) {
            return total + Number(member.table.total_issues || 0);
        }, 0);
        const hasError = members.some(function(member) {
            return String(member.table.status || '').toUpperCase() === 'ERROR' || (member.table.retailers || []).some(row => String(row.status || '').toUpperCase() === 'ERROR');
        });
        entries.push({
            type: 'group',
            key: group.key,
            name: group.name,
            description: validationType && validationType.type_name
                ? `${group.key.toUpperCase()} TV/REF/LDY ${validationType.type_name}`
                : group.description,
            members, hasResults, showError: !validationType || validationType.type !== 'format',
            total_records: totalRecords,
            total_issues: totalIssues,
            status: hasError ? 'ERROR' : totalIssues > 0 ? 'CRITICAL' : 'OK'
        });
    });

    indexedTables.forEach(function(entry) {
        if (!groupedCodes.has(entry.table.table)) {
            entries.push({ type: 'table', member: entry });
        }
    });
    return entries;
}

function prepareLayer2DisplayData(data) {
    if (!data || !Array.isArray(data.validation_types)) return data;

    data.validation_types.forEach(function(validationType) {
        if (!Array.isArray(validationType.tables)) return;

        validationType.tables.forEach(function(table) {
            const displayName = LAYER2_TABLE_DISPLAY_NAMES[table.table];
            if (displayName) table.table_name = displayName;
        });

        validationType.tables = validationType.tables
            .map(function(table, index) {
                return { table: table, index: index };
            })
            .sort(function(left, right) {
                const leftOrder = Object.prototype.hasOwnProperty.call(
                    LAYER2_TABLE_DISPLAY_ORDER, left.table.table
                ) ? LAYER2_TABLE_DISPLAY_ORDER[left.table.table] : 100;
                const rightOrder = Object.prototype.hasOwnProperty.call(
                    LAYER2_TABLE_DISPLAY_ORDER, right.table.table
                ) ? LAYER2_TABLE_DISPLAY_ORDER[right.table.table] : 100;
                return leftOrder - rightOrder || left.index - right.index;
            })
            .map(function(entry) { return entry.table; });
    });

    return data;
}

let layer2StatsRequestId = 0;
let layer2SidebarRequestId = 0;
let layer2SidebarSnapshot = null;
let layer2SidebarDate = null;
let layer2SidebarGeneration = 0;
const layer2SidebarPending = new Map();
const LAYER2_SIDEBAR_TTL = 30000;

function getLayer2SidebarSnapshot(date) {
    if (layer2SidebarSnapshot && layer2SidebarSnapshot.date === date) return layer2SidebarSnapshot;
    try {
        const saved = JSON.parse(window.sessionStorage.getItem(
            'layer2Sidebar:v1:' + (window.LAYER2.username || '')));
        if (saved && saved.date === date && saved.sections) {
            layer2SidebarSnapshot = saved;
            return saved;
        }
    } catch (_) { /* Storage may be disabled. Keep the in-memory fallback. */ }
    layer2SidebarSnapshot = { date: date, sections: {} };
    return layer2SidebarSnapshot;
}

function saveLayer2SidebarSnapshot() {
    try {
        window.sessionStorage.setItem('layer2Sidebar:v1:' + (window.LAYER2.username || ''),
            JSON.stringify(layer2SidebarSnapshot));
    } catch (_) { /* Counts still work when storage is unavailable. */ }
}

function rememberLayer2SidebarStats(date, data) {
    if (data.scoped_table) return;
    const snapshot = getLayer2SidebarSnapshot(date);
    (data.validation_types || []).forEach(function(validation) {
        if (validation.type === 'format' && validation.status === 'ERROR') return;
        const section = LAYER2_SIDEBAR_GROUP_BY_TYPE[validation.type];
        if (!section) return;
        // Persist counts only, never product rows or review evidence.
        snapshot.sections[section] = { savedAt: Date.now(), data: {
            date: date, validation_types: [{ type: validation.type,
                total_issues: validation.total_issues, status: validation.status,
                tables: (validation.tables || []).map(function(table) {
                    return { table: table.table, table_name: table.table_name, total_issues: table.total_issues, status: table.status };
                }) }]
        } };
    });
    saveLayer2SidebarSnapshot();
}

function restoreLayer2SidebarStats(date) {
    if (layer2SidebarDate !== date) resetLayer2SidebarIssueBadges();
    layer2SidebarDate = date;
    const snapshot = getLayer2SidebarSnapshot(date);
    Object.values(snapshot.sections).forEach(function(entry) {
        if (Date.now() - entry.savedAt < 300000) updateLayer2SidebarIssueBadges(entry.data);
    });
}

function invalidateLayer2SidebarStats(date) {
    layer2SidebarGeneration += 1;
    layer2SidebarRequestId += 1;
    layer2SidebarPending.clear();
    const snapshot = getLayer2SidebarSnapshot(date);
    Object.values(snapshot.sections).forEach(function(entry) { entry.savedAt = 0; });
    saveLayer2SidebarSnapshot();
}

function freshLayer2SidebarData(date, section) {
    const entry = getLayer2SidebarSnapshot(date).sections[section];
    const failed = entry && (entry.data.validation_types || []).some(item => item.status === 'ERROR');
    return entry && !failed && Date.now() - entry.savedAt < LAYER2_SIDEBAR_TTL ? entry.data : null;
}

function fetchLayer2SidebarStats(date, section) {
    const fresh = freshLayer2SidebarData(date, section);
    if (fresh) return Promise.resolve(fresh);
    const key = date + ':' + section;
    if (layer2SidebarPending.has(key)) return layer2SidebarPending.get(key);
    const generation = layer2SidebarGeneration;
    const request = fetchLayer2StatsSection(date, section).then(function(data) {
        if (generation !== layer2SidebarGeneration) return null;
        if (layer2SidebarSnapshot && layer2SidebarSnapshot.date === date) rememberLayer2SidebarStats(date, data);
        return data;
    }).finally(function() {
        if (layer2SidebarPending.get(key) === request) layer2SidebarPending.delete(key);
    });
    layer2SidebarPending.set(key, request);
    return request;
}

function createLayer2StatsState(date) {
    return {
        timestamp: null,
        date: date,
        layer: 2,
        name: '형식/NULL 검수',
        validation_types: [],
        summary: {
            total_issues: 0,
            null_issues: 0,
            format_issues: 0,
            duplicate_issues: 0,
            overall_status: 'OK'
        }
    };
}

const LAYER2_SIDEBAR_GROUP_BY_TYPE = {
    null: 'null_validation',
    format: 'format_validation',
    duplicate: 'anomaly_validation'
};

function resetLayer2SidebarIssueBadges() {
    if (typeof clearSidebarIssueBadges !== 'function') return;
    clearSidebarIssueBadges(Object.values(LAYER2_SIDEBAR_GROUP_BY_TYPE));
}

function updateLayer2SidebarIssueBadges(data) {
    if (typeof updateSidebarIssueBadges !== 'function') return;

    (data.validation_types || []).forEach(function(validationType) {
        const groupKey = LAYER2_SIDEBAR_GROUP_BY_TYPE[validationType.type];
        if (!groupKey) return;

        const tables = validationType.tables || [];
        if (validationType.type !== 'format' && (validationType.status === 'ERROR' || tables.some(table => table.status === 'ERROR' || (table.retailers || []).some(row => row.status === 'ERROR')))) {
            if (typeof clearSidebarIssueBadges === 'function') clearSidebarIssueBadges([groupKey]);
            return;
        }
        const itemCounts = tables.map(function(table) {
            return {
                name: table.table_name || '',
                detailCode: table.table || '',
                count: Number(table.total_issues || 0)
            };
        });

        LAYER2_NULL_TABLE_GROUPS.forEach(function(tableGroup) {
            const groupCount = tables.reduce(function(total, table) {
                return tableGroup.tableCodes.includes(table.table)
                    ? total + Number(table.total_issues || 0)
                    : total;
            }, 0);
            itemCounts.push({ name: tableGroup.name, count: groupCount });
        });

        updateSidebarIssueBadges(
            groupKey,
            Number(validationType.total_issues || 0),
            itemCounts
        );
    });
}

function mergeLayer2Stats(target, source) {
    const issueKeyByType = {
        null: 'null_issues',
        format: 'format_issues',
        duplicate: 'duplicate_issues'
    };

    (source.validation_types || []).forEach(function(validationType) {
        target.validation_types = target.validation_types.filter(function(item) {
            return item.type !== validationType.type;
        });
        target.validation_types.push(validationType);

        const issueKey = issueKeyByType[validationType.type];
        if (issueKey) {
            target.summary[issueKey] = Number(validationType.total_issues || 0);
        }
    });

    const displayOrder = { null: 0, format: 1, duplicate: 2 };
    target.validation_types.sort(function(left, right) {
        return (displayOrder[left.type] ?? 99) - (displayOrder[right.type] ?? 99);
    });
    target.summary.total_issues = target.summary.null_issues
        + target.summary.format_issues
        + target.summary.duplicate_issues;
    target.summary.overall_status = target.validation_types.some(item => item.type !== 'format' && item.status === 'ERROR')
        ? 'ERROR' : target.summary.total_issues === 0 ? 'OK' : 'CRITICAL';
    target.timestamp = source.timestamp || target.timestamp;
    return target;
}

function markLayer2SectionError(target, section) {
    const config = {
        null_validation: {
            type: 'null', icon: '🔍', type_name: 'NULL 검증',
            type_name_en: 'Null Validation'
        },
        format_validation: {
            type: 'format', icon: '📋', type_name: '형식 검증',
            type_name_en: 'Format Validation'
        },
        anomaly_validation: {
            type: 'duplicate', icon: '🔄', type_name: '중복 검증',
            type_name_en: 'Duplicate Validation'
        }
    }[section];
    if (!config) return;

    target.validation_types = target.validation_types.filter(function(item) {
        return item.type !== config.type;
    });
    target.validation_types.push(Object.assign({}, config, {
        total_issues: 0,
        status: 'ERROR',
        tables: []
    }));
    if (config.type !== 'format') target.summary.overall_status = 'ERROR';
    const displayOrder = { null: 0, format: 1, duplicate: 2 };
    target.validation_types.sort(function(left, right) {
        return (displayOrder[left.type] ?? 99) - (displayOrder[right.type] ?? 99);
    });
}

function renderLayer2Stats(data, updateSidebar = true) {
    prepareLayer2DisplayData(data);
    if (updateSidebar) updateLayer2SidebarIssueBadges(data);
    dxData = data;
    renderDXSummary(data);
    renderDXValidationTypes(data);
    updateCurrentInfo(data.date);
}

async function fetchLayer2StatsSection(date, section, table) {
    const tableParam = table ? `&table=${encodeURIComponent(table)}` : '';
    const url = `/dx/layer2/api/stats/?date=${encodeURIComponent(date)}&section=${encodeURIComponent(section)}${tableParam}`;
    const initial = window.layer2InitialStats;
    window.layer2InitialStats = null;
    const response = await (initial && initial.url === url ? initial.response : fetch(url));
    if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
    }
    const data = await response.json();
    if (data.error) throw new Error(data.error);
    return data;
}

async function fetchDXStats(tableTarget) {
    if (typeof tableTarget === 'string') currentFocusTable = tableTarget;
    const date = getSelectedDate();
    const section = (window.LAYER2 && window.LAYER2.section) || 'dashboard';
    const requestId = ++layer2StatsRequestId;
    const sidebarRequestId = ++layer2SidebarRequestId;
    const container = document.getElementById('dx-validation-container');

    restoreLayer2SidebarStats(date);

    if (container) {
        container.innerHTML = '<div class="loading"><p>검증 데이터를 불러오는 중...</p></div>';
    }

    if (section !== 'dashboard') {
        const table = currentFocusTable || new URLSearchParams(window.location.search).get('focus');
        const detailRequest = fetchLayer2StatsSection(date, section, table);
        const detailTask = detailRequest.then(function(data) {
            if (requestId !== layer2StatsRequestId) return;
            // A focused response is only a subset of the sidebar's totals.
            renderLayer2Stats(data, false);
        }).catch(function(error) {
            if (requestId !== layer2StatsRequestId) return;
            console.error('DX Error:', error);
            if (container) container.innerHTML =
                '<div class="loading"><p style="color: var(--color-critical);">DX 데이터 로딩 실패</p></div>';
        });
        // Finish the selected table before starting the sidebar.
        await detailTask;
        if (requestId !== layer2StatsRequestId || sidebarRequestId !== layer2SidebarRequestId) return;
        const sections = Object.values(LAYER2_SIDEBAR_GROUP_BY_TYPE);
        async function updateSection(statsSection) {
            if (requestId !== layer2StatsRequestId || sidebarRequestId !== layer2SidebarRequestId) return;
            try {
                const data = await (!table && statsSection === section
                    ? detailRequest : fetchLayer2SidebarStats(date, statsSection));
                if (!data || sidebarRequestId !== layer2SidebarRequestId) return;
                if (!table && statsSection === section) rememberLayer2SidebarStats(date, data);
                updateLayer2SidebarIssueBadges(data);
            } catch (error) {
                if (sidebarRequestId !== layer2SidebarRequestId) return;
                console.error(`DX sidebar ${statsSection} Error:`, error);
                if (statsSection !== 'format_validation') {
                    const failedState = createLayer2StatsState(date);
                    markLayer2SectionError(failedState, statsSection);
                    rememberLayer2SidebarStats(date, failedState);
                    updateLayer2SidebarIssueBadges(failedState);
                }
            }
        }
        const pair = ['null_validation', 'anomaly_validation'];
        const other = sections.filter(name => !pair.includes(name));
        if (window.LAYER2.parallelSidebar && other.every(name => freshLayer2SidebarData(date, name))) {
            // Sibling badges were already restored. Only these two reads need scheduling.
            await Promise.all(pair.map(updateSection));
        } else {
            for (const name of sections) await updateSection(name);
        }
        return;
    }

    const state = createLayer2StatsState(date);
    const sections = ['null_validation', 'format_validation', 'anomaly_validation'];
    let successCount = 0;
    state.pending_sections = sections.length;

    await Promise.allSettled(sections.map(async function(statsSection) {
        try {
            const data = await fetchLayer2StatsSection(date, statsSection);
            if (requestId !== layer2StatsRequestId) return;
            successCount += 1;
            rememberLayer2SidebarStats(date, data);
            mergeLayer2Stats(state, data);
            state.pending_sections--;
            renderLayer2Stats(state);
        } catch (error) {
            console.error(`DX ${statsSection} Error:`, error);
            if (requestId !== layer2StatsRequestId) return;
            markLayer2SectionError(state, statsSection);
            if (statsSection !== 'format_validation') {
                rememberLayer2SidebarStats(date, {validation_types: state.validation_types.filter(item => LAYER2_SIDEBAR_GROUP_BY_TYPE[item.type] === statsSection)});
            }
            state.pending_sections--;
            renderLayer2Stats(state);
        }
    }));

    if (requestId !== layer2StatsRequestId) return;
    if (successCount === 0 && state.validation_types.length === 0 && container) {
        container.innerHTML =
            '<div class="loading"><p style="color: var(--color-critical);">DX 데이터 로딩 실패</p></div>';
    }
}

function renderDXSummary(data) {
    const el = document.getElementById('dx-totalIssues');
    if (!el) return;

    const summary = data.summary;

    const types = data.validation_types || [];
    const incomplete = summary.overall_status === 'ERROR' || data.pending_sections > 0;
    const hasResults = types.some(item => item.status !== 'ERROR' || (item.tables || []).some(table => table.status !== 'ERROR' || table.partial));
    el.textContent = incomplete ? (hasResults ? '부분 ' + summary.total_issues.toLocaleString() : '-') : summary.total_issues.toLocaleString();
    el.className = `value ${summary.overall_status.toLowerCase()}`;

    [['null', 'dx-nullIssues', 'null_issues'], ['duplicate', 'dx-duplicateIssues', 'duplicate_issues']].forEach(function([type, id, key]) {
        const item = types.find(entry => entry.type === type);
        const value = document.getElementById(id);
        const failed = item && item.status === 'ERROR';
        value.textContent = !item && data.pending_sections ? '-' : failed
            ? ((item.tables || []).some(table => table.status !== 'ERROR' || table.partial) ? '부분 ' + summary[key].toLocaleString() : '-')
            : summary[key].toLocaleString();
        value.className = `value ${failed ? 'error' : getStatusClass(summary[key])}`;
    });
    document.getElementById('dx-formatIssues').textContent = summary.format_issues.toLocaleString();
    document.getElementById('dx-formatIssues').className = `value ${getStatusClass(summary.format_issues)}`;
}

function renderInlineTableRow(member, childClass, vType) {
    const table = member.table;
    const issueCount = Number(table.total_issues || 0);
    const checkedCount = Number(table.total_records || table.total_checked || 0);
    const status = String(table.status || 'OK');
    const failed = vType && vType.type !== 'format' && status === 'ERROR';
    return `
        <div class="table-item clickable-table ${childClass || ''}"
             onclick="showTableDetail(${member.index})">
            <div class="table-header">
                <div class="table-info">
                    <span class="table-name">${renderCountryFlagLabel(table.table_name)}</span>
                    <span class="null-table-checked">${failed ? (table.partial ? '(부분 ' + checkedCount.toLocaleString() + '건 검사 · 조회 실패)' : '(조회 실패)') : '(' + checkedCount.toLocaleString() + '건 검사)'}</span>
                </div>
                <div class="table-stats">
                    <span class="table-count ${status.toLowerCase()}">${failed ? (table.partial ? '부분 ' + issueCount.toLocaleString() + '건' : '-') : issueCount.toLocaleString() + '건'}</span>
                    <span class="status-badge ${status.toLowerCase()}">${failed ? '조회 실패' : status}</span>
                    <span class="toggle-icon">▶</span>
                </div>
            </div>
        </div>`;
}

function renderInlineTableList(vType) {
    return (vType.tables || []).map(function(table, index) {
        return renderInlineTableRow({ table, index }, '', vType);
    }).join('');
}

function renderInlineNullGroups(vType) {
    return buildLayer2NullGroups(vType.tables, vType).map(function(entry) {
        if (entry.type === 'table') {
            return renderInlineTableRow(entry.member, '', vType);
        }

        const groupId = `inline-null-group-${entry.key}`;
        const children = entry.members.map(function(member) {
            return renderInlineTableRow(member, 'null-group-child', vType);
        }).join('');
        return `
            <div class="table-item null-country-group">
                <div class="table-header null-country-header"
                     onclick="toggleNullTableGroup('${groupId}', 'icon-${groupId}')">
                    <div class="null-country-info">
                        <span class="table-name">${renderCountryFlagLabel(entry.name)}</span>
                        <span class="null-country-description">${entry.description}</span>
                        <span class="null-country-checked">${entry.showError && entry.status === 'ERROR' ? (entry.hasResults ? '부분 ' + entry.total_records.toLocaleString() + '건 검사' : '조회 실패') : entry.total_records.toLocaleString() + '건 검사'}</span>
                    </div>
                    <div class="table-stats">
                        <span class="table-count ${entry.status.toLowerCase()}">${entry.showError && entry.status === 'ERROR' ? (entry.hasResults ? '부분 ' + entry.total_issues.toLocaleString() + '건' : '-') : entry.total_issues.toLocaleString() + '건'}</span>
                        <span class="status-badge ${entry.status.toLowerCase()}">${entry.showError && entry.status === 'ERROR' ? '조회 실패' : entry.status}</span>
                        <span class="toggle-icon" id="icon-${groupId}">▶</span>
                    </div>
                </div>
                <div class="null-group-children" id="${groupId}">${children}</div>
            </div>`;
    }).join('');
}

function renderDXValidationTypes(data) {
    const container = document.getElementById('dx-validation-container');

    // 섹션별 필터링
    const section = (window.LAYER2 && window.LAYER2.section) || 'dashboard';
    const typeMap = { null_validation: 'null', format_validation: 'format', anomaly_validation: 'duplicate' };
    if (typeMap[section] && data.validation_types) {
        data.validation_types = data.validation_types.filter(v => v.type === typeMap[section]);
    }

    if (!data.validation_types || data.validation_types.length === 0) {
        container.innerHTML = '<div class="loading"><p>검증 데이터 없음</p></div>';
        return;
    }

    let html = '';

    if (isInlineMode()) {
        // 섹션 페이지: validation 헤더 없이 테이블 목록만 직접 표시
        // 테이블 클릭 → 인라인 상세 전환
        const vType = data.validation_types[0];
        if (vType && vType.tables) {
            html = vType.type !== 'format' && vType.status === 'ERROR' && !vType.tables.length
                ? '<div class="loading">조회 실패</div>' : renderInlineNullGroups(vType);
            if (vType.type !== 'format' && vType.status === 'ERROR' && vType.tables.length && vType.failed_sources?.length) {
                const sources = Array.from(new Set(vType.failed_sources)).map(name => esc(name)).join(', ');
                html = '<p role="status">조회 실패 · ' + sources + '</p>' + html;
            }
        }
        // focus 결정: currentFocusTable > URL focus
        var focusTarget = currentFocusTable;
        if (!focusTarget) {
            const focus = new URLSearchParams(window.location.search).get('focus');
            if (focus) {
                focusTarget = decodeURIComponent(focus);
            }
        }
        if (focusTarget && vType) {
            const idx = vType.tables.findIndex(function(table) {
                return table.table_name === focusTarget
                    || table.table === focusTarget
                    || (focusTarget === 'SEA Retail' && table.table === 'tv_retail');
            });
            if (idx >= 0) {
                // 목록 HTML은 ViewStack에만 저장 (뒤로가기용)
                ViewStack.stack = [{ html: html, scrollTop: 0, loadOverview: Boolean(data.scoped_table) }];
                ViewStack._updateBackBtn();
                const table = vType.tables[idx];
                currentFocusTable = table.table_name;
                let detailHtml = `
                    <div class="inline-detail-view">
                        <div class="inline-detail-header">
                            <div>
                                <div class="inline-detail-title">${renderCountryFlagLabel(table.table_name)}</div>
                                <div class="inline-detail-subtitle">${vType.type !== 'format' && table.status === 'ERROR' ? (table.partial ? '부분 ' + (table.total_records || table.total_checked || 0).toLocaleString() + '건 검사 | 부분 ' + table.total_issues + '건 오류 · 조회 실패' : '조회 실패') : (table.total_records || table.total_checked || 0).toLocaleString() + '건 검사 | ' + table.total_issues + '건 오류'}</div>
                            </div>
                        </div>
                        <div class="inline-detail-body">
                            ${renderDXTableDetail(vType, table)}
                        </div>
                    </div>`;
                container.innerHTML = detailHtml;
            } else {
                container.innerHTML = html;
            }
        } else {
            container.innerHTML = html;
        }
    } else {
        // 대시보드: 기존 validation-section + toggle 구조
        data.validation_types.forEach((vType, vIdx) => {
            html += `
                <div class="validation-section">
                    <div class="validation-header" onclick="toggleValidation(${vIdx})">
                        <div class="validation-title">
                            <span class="validation-icon">${vType.icon}</span>
                            <div>
                                <div class="validation-name">${vType.type_name}</div>
                                <div class="validation-name-en">${vType.type_name_en}</div>
                            </div>
                        </div>
                        <div class="validation-stats">
                            <span class="validation-count ${vType.status.toLowerCase()}">${vType.type !== 'format' && vType.status === 'ERROR' ? ((vType.tables || []).some(table => table.status !== 'ERROR' || table.partial) ? '부분 ' + vType.total_issues.toLocaleString() + '건' : '-') : vType.total_issues.toLocaleString() + '건'}</span>
                            <span class="status-badge ${vType.status.toLowerCase()}">${vType.type !== 'format' && vType.status === 'ERROR' ? '조회 실패' : vType.status}</span>
                            <span class="toggle-icon" id="toggle-dx-v-${vIdx}">▶</span>
                        </div>
                    </div>
                    <div class="tables-container" id="dx-tables-${vIdx}">
                        ${renderDXTables(vType, vIdx)}
                    </div>
                </div>
            `;
        });
        container.innerHTML = html;
    }
}

// 섹션 페이지: 테이블 클릭 → 리테일러 카드를 인라인으로 표시
function showTableDetail(tableIdx) {
    if (!dxData || !dxData.validation_types) return;
    const vType = dxData.validation_types[0];
    if (!vType || !vType.tables || !vType.tables[tableIdx]) return;
    const table = vType.tables[tableIdx];
    currentFocusTable = table.table_name;
    // URL에 focus 파라미터 반영 (새로고침 시 현재 메뉴 유지)
    const url = new URL(window.location);
    url.searchParams.set('focus', table.table_name);
    history.replaceState(null, '', url);

    let html = `
        <div class="inline-detail-view">
            <div class="inline-detail-header">
                <div>
                    <div class="inline-detail-title">${renderCountryFlagLabel(table.table_name)}</div>
                    <div class="inline-detail-subtitle">${vType.type !== 'format' && table.status === 'ERROR' ? (table.partial ? '부분 ' + (table.total_records || table.total_checked || 0).toLocaleString() + '건 검사 | 부분 ' + table.total_issues + '건 오류 · 조회 실패' : '조회 실패') : (table.total_records || table.total_checked || 0).toLocaleString() + '건 검사 | ' + table.total_issues + '건 오류'}</div>
                </div>
            </div>
            <div class="inline-detail-body">
    `;

    html += renderDXTableDetail(vType, table);

    html += '</div></div>';
    ViewStack.push(html);
}

function renderDXTables(vType, vIdx) {
    if (!vType.tables || vType.tables.length === 0) {
        return '<p style="padding: 20px; color: var(--text-secondary);">테이블 데이터 없음</p>';
    }

    return renderDashboardNullGroups(vType, vIdx);
}

function renderDashboardTableItem(vType, vIdx, table, tIdx, childClass) {
    const checkedCount = Number(table.total_records || table.total_checked || 0);
    const issueCount = Number(table.total_issues || 0);
    const status = String(table.status || 'OK');
    const failed = vType && vType.type !== 'format' && status === 'ERROR';
    return `
        <div class="table-item ${childClass || ''}">
            <div class="table-header" onclick="toggleTable(${vIdx}, ${tIdx})">
                <div class="table-info">
                    <span class="table-name">${renderCountryFlagLabel(table.table_name)}</span>
                    <span class="null-table-checked">${failed ? (table.partial ? '(부분 ' + checkedCount.toLocaleString() + '건 검사 · 조회 실패)' : '(조회 실패)') : '(' + checkedCount.toLocaleString() + '건 검사)'}</span>
                </div>
                <div class="table-stats">
                    <span class="table-count ${status.toLowerCase()}">${failed ? (table.partial ? '부분 ' + issueCount.toLocaleString() + '건' : '-') : issueCount.toLocaleString() + '건'}</span>
                    <span class="status-badge ${status.toLowerCase()}">${failed ? '조회 실패' : status}</span>
                    <span class="toggle-icon" id="toggle-dx-t-${vIdx}-${tIdx}">▶</span>
                </div>
            </div>
            <div class="detail-container" id="dx-detail-${vIdx}-${tIdx}">
                ${renderDXTableDetail(vType, table)}
            </div>
        </div>`;
}

function renderDashboardNullGroups(vType, vIdx) {
    return buildLayer2NullGroups(vType.tables, vType).map(function(entry) {
        if (entry.type === 'table') {
            return renderDashboardTableItem(
                vType, vIdx, entry.member.table, entry.member.index
            );
        }

        const groupId = `dashboard-null-group-${vIdx}-${entry.key}`;
        const children = entry.members.map(function(member) {
            return renderDashboardTableItem(
                vType, vIdx, member.table, member.index, 'null-group-child'
            );
        }).join('');
        return `
            <div class="table-item null-country-group">
                <div class="table-header null-country-header"
                     onclick="toggleNullTableGroup('${groupId}', 'icon-${groupId}')">
                    <div class="null-country-info">
                        <span class="table-name">${renderCountryFlagLabel(entry.name)}</span>
                        <span class="null-country-description">${entry.description}</span>
                        <span class="null-country-checked">${entry.showError && entry.status === 'ERROR' ? (entry.hasResults ? '부분 ' + entry.total_records.toLocaleString() + '건 검사' : '조회 실패') : entry.total_records.toLocaleString() + '건 검사'}</span>
                    </div>
                    <div class="table-stats">
                        <span class="table-count ${entry.status.toLowerCase()}">${entry.showError && entry.status === 'ERROR' ? (entry.hasResults ? '부분 ' + entry.total_issues.toLocaleString() + '건' : '-') : entry.total_issues.toLocaleString() + '건'}</span>
                        <span class="status-badge ${entry.status.toLowerCase()}">${entry.showError && entry.status === 'ERROR' ? '조회 실패' : entry.status}</span>
                        <span class="toggle-icon" id="icon-${groupId}">▶</span>
                    </div>
                </div>
                <div class="null-group-children" id="${groupId}">${children}</div>
            </div>`;
    }).join('');
}

function retailerCardAttributes(table, retailer, count = 0, code = '') {
    const attribute = value => esc(value).replace(/"/g, '&quot;');
    return 'data-table="' + attribute(table) + '" data-retailer="' + attribute(retailer) +
        '" data-count="' + attribute(count) + '" data-code="' + attribute(code) + '"';
}

function renderDXTableDetail(vType, table) {
    let html = vType.type !== 'format' && table.status === 'ERROR'
        ? '<p class="loading">조회 실패</p>' : '';
    const tableName = table.table_name;
    const tableCode = table.table || '';

    // NULL 검증 - 리테일러별 상세
    if (vType.type === 'null' && table.retailers) {
        if (table.inspection_date && table.source_date) {
            const offsetDays = Number(table.offset_days || 0);
            const offsetLabel = offsetDays === 0
                ? 'D'
                : (offsetDays > 0 ? `D+${offsetDays}` : `D${offsetDays}`);
            html += `<div style="margin:0 0 12px;color:var(--text-secondary);font-size:12px;">
                검수일 ${table.inspection_date} · 데이터일 ${table.source_date} · ${offsetLabel}
            </div>`;
        }
        const retailerCount = table.retailers.length;
        const gridCols = retailerCount <= 2 ? retailerCount : 3;
        html += `<div class="retailer-grid" data-columns="${gridCols}">`;
        table.retailers.forEach(retailer => {
            const hasIssue = (retailer.total_null_count || 0) > 0;
            const totalCount = retailer.total || 0;
            const nullCount = retailer.total_null_count || 0;
            const supportsReview = !retailer.preview_mode && !retailer.readonly && (retailer.supports_null_auto_review === true
                || table.supports_null_auto_review === true);
            const reviewedCount = Number(retailer.reviewed_null_count || 0);
            const automaticCount = Number(retailer.auto_reviewed_count || 0);
            const manualCount = Number(retailer.manual_reviewed_count || 0);
            const reviewState = hasIssue ? 'unreviewed'
                : (automaticCount > 0 ? 'automatic' : (reviewedCount > 0 ? 'manual' : 'clear'));
            const loadError = String(retailer.status || '').toUpperCase() === 'ERROR';
            const cardClass = retailer.validation_label ? 'pending' : loadError ? 'error'
                : (supportsReview ? 'null-review-' + reviewState : (retailer.status || 'ok').toLowerCase());
            const countLabel = loadError ? '조회 실패' : hasIssue ? `확인 필요 ${nullCount}건`
                : (automaticCount > 0 ? `자동확인 ${automaticCount}건`
                    : (reviewedCount > 0 ? `수동확인 ${manualCount}건` : 'NULL 없음'));
            const queryCount = supportsReview
                ? Number(retailer.raw_null_count || (nullCount + reviewedCount))
                : nullCount;
            const fieldsPayload = supportsReview ? {
                field_counts: retailer.fields_detail || {},
                raw_fields_detail: retailer.raw_fields_detail || {},
                reviewed_fields_detail: retailer.reviewed_fields_detail || {},
                manual_reviewed_fields_detail: retailer.manual_reviewed_fields_detail || {},
                auto_reviewed_fields_detail: retailer.auto_reviewed_fields_detail || {},
                supports_null_auto_review: true,
                manual_reviewed_count: Number(retailer.manual_reviewed_count || 0),
                auto_reviewed_count: Number(retailer.auto_reviewed_count || 0)
            } : (retailer.fields_detail || {});
            const fieldsJson = JSON.stringify(fieldsPayload)
                .replace(/&/g, '&amp;').replace(/'/g, '&#39;');
            html += `
                <div class="retailer-card ${cardClass}">
                    <div class="retailer-card-main"
                         data-fields='${fieldsJson}'
                         ${retailerCardAttributes(tableName, retailer.retailer, queryCount, tableCode)}
                         onclick="openDetailModal('null', this.dataset.table, this.dataset.retailer, Number(this.dataset.count), 1, this.dataset.fields, this.dataset.code)"
                         ${!(hasIssue || queryCount > 0) ? 'style="cursor: default;"' : 'style="cursor: pointer;"'}>
                        <div class="retailer-header">
                            <span class="retailer-name">${esc(retailer.retailer)}</span>
                            <span class="retailer-issue-count ${cardClass}">${loadError ? '조회 실패' : retailer.validation_label || (supportsReview ? countLabel : nullCount + '건')}</span>
                        </div>
                        <div class="retailer-detail">
                            ${supportsReview || retailer.preview_mode ? `총 ${totalCount.toLocaleString()}건 검사 · 필수값 NULL 항목` : `총 ${totalCount.toLocaleString()}건 중 필수값 NULL 레코드`}
                        </div>
                        ${supportsReview ? `<div class="null-review-counts">${hasIssue ? `<span class="null-review-status unreviewed">확인 필요 ${nullCount}건</span>` : ''} ${automaticCount > 0 ? `<span class="null-review-status automatic">자동확인 ${automaticCount}건</span>` : ''} ${manualCount > 0 ? `<span class="null-review-status manual">수동확인 ${manualCount}건</span>` : ''}</div>` : ''}
                        <div class="retailer-fields">
                            ${renderNullFieldsDetail(retailer.fields_detail, supportsReview ? fieldsPayload : null)}
                        </div>
                    </div>
                </div>
            `;
        });
        html += '</div>';
    }

    // 형식 검증 - 리테일러별
    if (vType.type === 'format' && table.retailers) {
        const retailerCount = table.retailers.length;
        const gridCols = retailerCount <= 2 ? retailerCount : 3;
        html += `<div class="retailer-grid" data-columns="${gridCols}">`;
        table.retailers.forEach(retailer => {
            const hasIssue = (retailer.issue_count || 0) > 0;
            const totalCount = retailer.total || 0;
            const issueCount = retailer.issue_count || 0;
            html += `
                <div class="retailer-card ${(retailer.status || 'ok').toLowerCase()}">
                    <div class="retailer-header">
                        <span class="retailer-name">${esc(retailer.retailer)}</span>
                        <span class="retailer-issue-count ${(retailer.status || 'ok').toLowerCase()}">${retailer.validation_label || issueCount + '건'}</span>
                    </div>
                    <div class="retailer-detail">
                        총 ${totalCount.toLocaleString()}건 중 형식 오류 레코드
                    </div>
                    <div class="retailer-actions">
                        <button class="btn-rule" ${retailerCardAttributes(tableCode, retailer.retailer)} onclick="event.stopPropagation(); openRuleModal(this.dataset.table, this.dataset.retailer)">검증규칙</button>
                        ${typeof window !== 'undefined' && window.FormatReview && !retailer.readonly && FormatReview.supports(table.table) ? FormatReview.button(table.table, retailer.retailer) : ''}
                        ${hasIssue ? `<button class="btn-detail" ${retailerCardAttributes(tableName, retailer.retailer, issueCount)} onclick="event.stopPropagation(); openDetailModal('format', this.dataset.table, this.dataset.retailer, Number(this.dataset.count))">상세보기</button>` : ''}
                    </div>
                </div>
            `;
        });
        html += '</div>';
    }

    // 중복 검증 - 리테일러별 중복
    if (vType.type === 'duplicate' && table.retailers) {
        const isYouTube = table.table === 'youtube';
        const isMarket = table.table === 'market';
        const isSeaRetail = /^sea_(ref|ldy|ldy_dryer)_retail$/.test(table.table || '');
        const isSielRetail = /^siel_(tv|ref|ldy)_retail$/.test(table.table || '');
        const isSegRetail = /^seg_(tv|ref|ldy|ldy_dryer)_retail$/.test(table.table || '');
        const isSedaRetail = /^seda_(tv|ref|ldy)_retail$/.test(table.table || '');
        const isTseRetail = /^tse_(tv|ref|ldy)_retail$/.test(table.table || '');
        const isItemRetail = /^(sem|seib|seuk)_(tv|ref|ldy|ldy_dryer)_retail$/.test(table.table || '');
        const retailerCount = table.retailers.length;
        const gridCols = retailerCount <= 2 ? retailerCount : 3;
        html += `<div class="retailer-grid" data-columns="${gridCols}">`;
        table.retailers.forEach(retailer => {
            const dupGroups = retailer.duplicate_groups || 0;
            const mappingGroups = retailer.mapping_groups || 0;
            const reviewGroups = dupGroups + mappingGroups;
            let detailTableName = tableName;
            if (isYouTube) {
                if (retailer.retailer === 'Logs') detailTableName = 'YouTube Logs';
                else if (retailer.retailer === 'Videos') detailTableName = 'YouTube Videos';
                else detailTableName = 'YouTube Comments';
            }
            let detailText = '중복 그룹 수';
            if (isYouTube && retailer.retailer === 'Logs') {
                detailText = 'keyword + category 중복';
            } else if (isYouTube && retailer.retailer === 'Videos') {
                detailText = 'video_id + keyword 중복';
            } else if (isYouTube && retailer.retailer === 'Comments') {
                detailText = 'video_id + comment_id 중복';
            } else if (isMarket && retailer.retailer === 'Trend') {
                detailText = 'keyword 중복';
            } else if (isMarket && retailer.retailer === 'Product') {
                detailText = 'batch_id + samsung_series + comp_brand + comp_series 중복';
            } else if (isMarket && retailer.retailer === 'Event') {
                detailText = 'batch_id + comp_brand + comp_sku 중복';
            } else if (isTseRetail) {
                detailText = '완전 중복 및 Item↔Retailer SKU Name 매핑 충돌';
            } else if (isItemRetail) {
                detailText = '최신 배치의 Item 중복';
            } else if (isSeaRetail && String(retailer.retailer).toLowerCase() === 'homedepot') {
                detailText = '최신 배치의 Item 중복 및 상품 매핑 충돌';
            } else if (isSeaRetail || isSegRetail || isSedaRetail) {
                detailText = '최신 배치의 Page Type + Item 중복 및 상품 매핑 충돌';
            } else if (isSielRetail && retailer.retailer === 'Jiomart') {
                detailText = '최신 배치의 Item 중복' + (mappingGroups ? ` · 상품 매핑 확인 필요 ${mappingGroups}건` : '');
            } else if (isSielRetail) {
                detailText = '당일 최신 배치의 Page Type + Item 중복 및 상품 매핑 충돌';
            }
            html += `
                <div class="retailer-card ${(retailer.status || 'ok').toLowerCase()}"
                     ${retailerCardAttributes(detailTableName, retailer.retailer, reviewGroups)}
                     onclick="openDetailModal('duplicate', this.dataset.table, this.dataset.retailer, Number(this.dataset.count))"
                     ${!reviewGroups ? 'style="cursor: default;"' : ''}>
                    <div class="retailer-header">
                        <span class="retailer-name">${esc(retailer.retailer)}</span>
                        <span class="retailer-issue-count ${(retailer.status || 'ok').toLowerCase()}">${retailer.status === 'ERROR' ? '조회 실패' : retailer.validation_label || dupGroups + '건'}</span>
                    </div>
                    <div class="retailer-detail">${detailText}</div>
                </div>
            `;
        });
        html += '</div>';
    }

    if (!html) {
        html = '<p style="padding: 20px; color: var(--text-secondary);">상세 데이터 없음</p>';
    }

    return html;
}

// ==================== 공통 함수 ====================
function getStatusClass(count) {
    if (count === 0) return 'ok';
    if (count <= 10) return 'warning';
    return 'critical';
}

function renderNullFieldsDetail(fieldsDetail, reviewData) {
    if (reviewData && reviewData.supports_null_auto_review) {
        const fields = Object.assign({}, reviewData.raw_fields_detail, fieldsDetail);
        return Object.keys(fields).map(function(field) {
            const pending = Number((fieldsDetail || {})[field] || 0);
            const automatic = Number((reviewData.auto_reviewed_fields_detail || {})[field] || 0);
            const manual = Number((reviewData.manual_reviewed_fields_detail || {})[field] || 0);
            const otherReviewed = Math.max(0, Number((reviewData.reviewed_fields_detail || {})[field] || 0) - automatic - manual);
            const safeField = String(field).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const badges = [];
            if (pending) badges.push(`<span class="field-badge has-issue">${safeField}: 확인 필요 ${pending}건</span>`);
            if (automatic) badges.push(`<span class="field-badge automatic">${safeField}: 자동확인 ${automatic}건</span>`);
            if (manual) badges.push(`<span class="field-badge manual">${safeField}: 수동확인 ${manual}건</span>`);
            if (otherReviewed) badges.push(`<span class="field-badge manual">${safeField}: 확인 완료 ${otherReviewed}건</span>`);
            return badges.length ? badges.join('') : `<span class="field-badge ok">${safeField}: 0</span>`;
        }).join('');
    }
    if (!fieldsDetail) return '';
    return Object.entries(fieldsDetail).map(([field, count]) => {
        const safeCount = count || 0;
        const hasIssue = safeCount > 0;
        return `<span class="field-badge ${hasIssue ? 'has-issue' : 'ok'}">${field}: ${safeCount}</span>`;
    }).join('');
}

function toggleValidation(vIdx) {
    const container = document.getElementById(`dx-tables-${vIdx}`);
    const icon = document.getElementById(`toggle-dx-v-${vIdx}`);

    if (container.classList.contains('show')) {
        container.classList.remove('show');
        icon.classList.remove('expanded');
    } else {
        container.classList.add('show');
        icon.classList.add('expanded');
    }
}

function toggleTable(vIdx, tIdx) {
    const container = document.getElementById(`dx-detail-${vIdx}-${tIdx}`);
    const icon = document.getElementById(`toggle-dx-t-${vIdx}-${tIdx}`);

    if (container.classList.contains('show')) {
        container.classList.remove('show');
        icon.classList.remove('expanded');
    } else {
        container.classList.add('show');
        icon.classList.add('expanded');
    }
}

function toggleNullTableGroup(groupId, iconId) {
    const container = document.getElementById(groupId);
    const icon = document.getElementById(iconId);
    if (!container) return;

    const expanded = container.classList.toggle('show');
    if (icon) icon.classList.toggle('expanded', expanded);
}

function updateCurrentInfo(date) {
    const el = document.getElementById('current-info');
    if (!el) return;

    const today = new Date().toISOString().split('T')[0];
    const yesterday = new Date(Date.now() - 86400000).toISOString().split('T')[0];

    let badgeClass = 'past';
    let badgeText = '';
    if (date === today) {
        badgeClass = 'today';
        badgeText = 'TODAY';
    } else if (date === yesterday) {
        badgeClass = 'yesterday';
        badgeText = 'D-1';
    } else {
        const diffDays = Math.floor((new Date(today) - new Date(date)) / 86400000);
        badgeText = `D-${diffDays}`;
    }
    el.innerHTML = `<strong>${date}</strong> DX 검증 현황 <span class="date-badge ${badgeClass}">${badgeText}</span>`;
}

