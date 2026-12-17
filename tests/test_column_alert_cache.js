const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('apps/dx/dx_layer1/static/dx_layer1/js/column-alert-cache.js', 'utf8');
const storage = new Map();
let now = 100000;
class TestDate extends Date { static now() { return now; } }
function page(username = 'reviewer', blockedStorage = false, section = '') {
    const requests = [];
    const sandbox = {
        LAYER1: {username, section}, Date: TestDate, structuredClone, URLSearchParams,
        sessionStorage: {
            getItem(key) { if (blockedStorage) throw Error('blocked'); return storage.get(key); },
            setItem(key, value) { if (blockedStorage) throw Error('blocked'); storage.set(key, value); },
        },
        fetch: (url, options) => new Promise(resolve => requests.push({url, options, resolve})),
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);
    return {cache: sandbox.ColumnAlertCache, requests};
}
const date = '2026-09-23';
const jobs = Array.from({length:150}, (_, i) => ({country:'SEA', product:'TV', retailer:'Retailer'+i}));
const result = {comparison_date:date, comparisons:[{column:'sku', status:'abnormal', current:0,
    baseline:100, ratio:0, delta:-100, history_days:28}], daily:[{raw:'not for storage'}]};
const reply = (req, ok = true) => req.resolve({ok, json:async () => structuredClone(result)});
(async () => {
    const dashboard = page('dashboard-reviewer', false, 'dashboard');
    const initialDashboardRead = dashboard.cache.load(jobs[0], date);
    assert.equal(new URL(dashboard.requests[0].url, 'https://dashboard.test').searchParams.get('reuse_history'), '1');
    reply(dashboard.requests[0]);
    await initialDashboardRead;
    const manualDashboardRead = dashboard.cache.load(jobs[0], date, {force:true});
    assert.equal(new URL(dashboard.requests[1].url, 'https://dashboard.test').searchParams.has('reuse_history'), false);
    reply(dashboard.requests[1]);
    await manualDashboardRead;

    const forcedDashboardRead = dashboard.cache.load(jobs[0], date, {force:true, refresh:true});
    const forced = new URL(dashboard.requests[2].url, 'https://dashboard.test').searchParams;
    assert.equal(forced.get('refresh'), '1');
    assert.equal(forced.has('reuse_history'), false);
    assert.equal(dashboard.requests[2].options.cache, 'no-store');
    reply(dashboard.requests[2]);
    await forcedDashboardRead;

    const first = page();
    const cold = jobs.map(job => first.cache.load(job, date));
    assert.equal(first.requests.length, 150);
    first.requests.forEach(req => reply(req));
    await Promise.all(cold);
    const nextPage = page();
    const recent = jobs.map(job => nextPage.cache.load(job, date));
    assert.equal(nextPage.requests.length, 0, 'all 150 scopes fit in one tab');
    const cached = await Promise.all(recent);
    assert.equal(cached[0].comparisons[0].current, 0);
    assert(![...storage.values()].join('').includes('not for storage'), 'only comparison counts are persisted');
    cached[0].comparisons[0].current = 999;
    assert.equal((await nextPage.cache.load(jobs[0], date)).comparisons[0].current, 0);

    const manual = nextPage.cache.load(jobs[0], date, {force:true});
    assert.equal(nextPage.requests.length, 1, 'explicit query bypasses recent data');
    reply(nextPage.requests[0], false);
    await assert.rejects(manual);
    const afterFailure = page();
    const retry = afterFailure.cache.load(jobs[0], date);
    assert.equal(afterFailure.requests.length, 1, 'failed refresh cannot reuse the old success');
    reply(afterFailure.requests[0]); await retry;

    for (const [job, day, username] of [[jobs[0], '2026-09-22', 'reviewer'],
        [{...jobs[0], product:'REF'}, date, 'reviewer'], [jobs[0], date, 'someone-else']]) {
        const scoped = page(username), request = scoped.cache.load(job, day);
        assert.equal(scoped.requests.length, 1, 'cache is scoped to date, product, retailer and user');
        reply(scoped.requests[0]); await request;
    }
    now += 60000;
    const expired = page(), refresh = expired.cache.load(jobs[1], date);
    assert.equal(expired.requests.length, 1, 'expired counts are fetched again');
    reply(expired.requests[0]); await refresh;

    const aborted = page(), controller = new AbortController();
    const abandoned = aborted.cache.load(jobs[2], date, {signal:controller.signal, force:true});
    controller.abort(); reply(aborted.requests[0]); await abandoned;
    const revisit = page(), reload = revisit.cache.load(jobs[2], date);
    assert.equal(revisit.requests.length, 1, 'cancelled responses are never stored');
    reply(revisit.requests[0]); await reload;

    const blocked = page('reviewer', true), fallback = blocked.cache.load(jobs[3], date);
    reply(blocked.requests[0]); await fallback;
    await blocked.cache.load(jobs[3], date);
    assert.equal(blocked.requests.length, 1, 'storage denial falls back to in-page reuse');
    const reviewed = page('review-images');
    reviewed.cache.remember(jobs[0],date,{...result,comparisons:[{...result.comparisons[0],
        review:{active:true,history:[{memo:'private evidence',images:['secret image']}],revision:2}}]});
    assert.equal((await reviewed.cache.load(jobs[0],date)).comparisons[0].review.active,true);
    assert(![...storage.values()].join('').includes('private evidence'));
    assert(![...storage.values()].join('').includes('secret image'));
    reviewed.cache.invalidate(jobs[0],date);
    const invalidated=reviewed.cache.load(jobs[0],date);
    assert.equal(reviewed.requests.length,1,'a saved decision invalidates cached counts');
    reply(reviewed.requests[0]); await invalidated;
    console.log('Column alert cache: 150 → 0 repeat requests, refresh, TTL, isolation, failures, cancellation and storage denial passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
