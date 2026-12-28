(function () {
    'use strict';
    // Only derived comparison counts are retained, never raw product/review data.
    // Per-tab, per-user, date/retailer-specific and short-lived across navigation.
    const storageKey = 'column-alert-comparisons:v4-review-state:' + (window.LAYER1.username || '');
    const ttl = 60000;
    let entries = {};
    try { entries = JSON.parse(window.sessionStorage.getItem(storageKey) || '{}'); } catch (_) {}
    if (!entries || typeof entries !== 'object' || Array.isArray(entries)) entries = {};
    const keyFor = (job, date) => JSON.stringify([date, job.country, job.product, job.retailer]);
    const fresh = entry => entry && Number.isFinite(entry.at)
        && Date.now() >= entry.at && Date.now() - entry.at < ttl
        && Array.isArray(entry.data?.comparisons);
    function persist() {
        entries = Object.fromEntries(Object.entries(entries).filter(([, entry]) => fresh(entry))
            .sort((a, b) => b[1].at - a[1].at).slice(0, 256));
        try { window.sessionStorage.setItem(storageKey, JSON.stringify(entries)); } catch (_) {}
    }
    function remember(job, date, data) {
        if (!Array.isArray(data.comparisons) || data.issue_history_error || data.review_error) return;
        const comparisons = data.comparisons.map(row => Object.fromEntries(
            ['column', 'status', 'history_days', 'baseline', 'current', 'ratio', 'delta']
                .filter(key => Object.hasOwn(row, key)).map(key => [key, row[key]])
        ));
        comparisons.forEach((row, index) => {
            if (data.comparisons[index].review) row.review = {active:data.comparisons[index].review.active === true};
        });
        entries[keyFor(job, date)] = {at: Date.now(), data: {
            comparison_date: data.comparison_date || date, inspection_date: data.inspection_date || date, comparisons,
        }};
        persist();
    }
    async function load(job, date, {signal, force = false, refresh = false, days = 5} = {}) {
        const key = keyFor(job, date);
        if (!force && !refresh && fresh(entries[key])) return {...structuredClone(entries[key].data), fromCache:true};
        // A failed manual refresh must not leave an earlier successful value behind.
        if (Object.hasOwn(entries, key)) {
            delete entries[key];
            persist();
        }
        const query = new URLSearchParams({...job, date, days});
        if (refresh) query.set('refresh', '1');
        else if (window.LAYER1.section === 'dashboard' && !force) query.set('reuse_history', '1');
        const response = await fetch('/dx/layer1/api/column-statistics/?' + query,
            {signal, ...(refresh ? {cache:'no-store'} : {})});
        if (!response.ok) throw new Error('Query failed');
        const data = await response.json();
        if (!Array.isArray(data.comparisons)) throw new Error('Invalid comparison response');
        if (!signal?.aborted) remember(job, date, data);
        return data;
    }
    function invalidate(job, date) {delete entries[keyFor(job,date)]; persist();}
    window.ColumnAlertCache = {load, remember, invalidate};
})();
