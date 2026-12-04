const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const template = fs.readFileSync('apps/dx/dx_layer2/templates/layer2_null_validation.html', 'utf8');
const early = template.match(/{% block early_head %}\s*<script>([\s\S]*?)<\/script>/)[1];
const base = fs.readFileSync('templates/base.html', 'utf8');
const dashboard = fs.readFileSync('apps/dx/dx_layer2/static/dx_layer2/js/dashboard.js', 'utf8');
assert(base.indexOf('{% block early_head %}') < base.indexOf("css/common.css"));
assert(template.includes("null_validation.js' %}?v=20261204-null-review-refresh"));
assert(template.indexOf("dashboard.js' %}") < template.indexOf('<script>initializeLayer2();</script>'));
assert(template.indexOf('<script>initializeLayer2();</script>') < template.indexOf("format_validation.js' %}"));

function testInitializationOnce() {
    let listener;
    const calls = [];
    const sandbox = {console, window:{LAYER2:{section:'null_validation'}},
        document:{addEventListener(name, callback) { if (name === 'DOMContentLoaded') listener = callback; }},
        initFilterBar(){calls.push('filter');}, checkBackupStatus(){calls.push('backup');}, fetchDXStats(){calls.push('stats');}};
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync('apps/dx/dx_layer2/static/dx_layer2/js/layer2-common.js', 'utf8'), sandbox);
    sandbox.checkBackupStatus = () => calls.push('backup');
    sandbox.initializeLayer2();
    listener();
    assert.deepStrictEqual(calls, ['filter', 'backup', 'stats'], 'early and DOM ready must initialize once');
}
testInitializationOnce();

function setup({search = '', saved = null, storageError = false, response} = {}) {
    const calls = [];
    const sandbox = {
        URLSearchParams, Date, console, location: {search}, window: {},
        sessionStorage: {getItem() { if (storageError) throw Error('denied'); return saved; }},
        document: {createElement() {
            let value = '';
            return {set value(v) {
                const day = /^\d{4}-\d{2}-\d{2}$/.test(v) ? new Date(v + 'T00:00:00Z') : null;
                value = day && Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === v ? v : '';
            }, get value() {return value;}};
        }},
        fetch(url) { calls.push(url); return response ? response(url) : Promise.resolve({ok:true, json:async()=>({value:1})}); }
    };
    vm.createContext(sandbox);
    vm.runInContext(early, sandbox);
    vm.runInContext(dashboard, sandbox);
    return {sandbox, calls};
}

(async () => {
    let t = setup({search:'?date=2026-12-02&focus=SEA%20TV', saved:'2026-11-01'});
    const url = '/dx/layer2/api/stats/?date=2026-12-02&section=null_validation&table=SEA%20TV';
    assert.deepStrictEqual(t.calls, [url]);
    assert.strictEqual((await t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', 'SEA TV')).value, 1);
    assert.deepStrictEqual(t.calls, [url], 'early response is consumed without a second request');
    await t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', 'SEA TV');
    assert.strictEqual(t.calls.length, 2, 'early response is one-use');

    t = setup({saved:'2026-11-30'});
    assert(t.calls[0].includes('date=2026-11-30&section=null_validation'));
    await t.sandbox.fetchLayer2StatsSection('2026-12-01', 'null_validation', null);
    assert.strictEqual(t.calls.length, 2, 'changed date must issue its own request');
    assert(t.calls[1].includes('date=2026-12-01'));

    t = setup({search:'?date=2026-12-02&focus=SEA%20TV'});
    await t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', 'SEA REF');
    assert.strictEqual(t.calls.length, 2, 'changed focus must issue its own request');
    assert(t.calls[1].includes('table=SEA%20REF'));

    t = setup({search:'?date=invalid'});
    assert.strictEqual(t.calls.length, 0);
    t = setup({search:'?date=2026-02-30'});
    assert.strictEqual(t.calls.length, 0);
    t = setup({search:'?date=2026-12-02', storageError:true});
    assert.strictEqual(t.calls.length, 0);
    await t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', null);
    assert.strictEqual(t.calls.length, 1);

    t = setup({search:'?date=2026-12-02', response:()=>Promise.resolve({ok:false,status:503})});
    await assert.rejects(t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', null), /503/);
    assert.strictEqual(t.calls.length, 1, 'HTTP failure must not trigger an implicit retry');
    t = setup({search:'?date=2026-12-02', response:()=>Promise.resolve({ok:true,json:async()=>({error:'fixture error'})})});
    await assert.rejects(t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', null), /fixture error/);
    assert.strictEqual(t.calls.length, 1);
    t = setup({search:'?date=2026-12-02', response:()=>Promise.reject(Error('network'))});
    await assert.rejects(t.sandbox.fetchLayer2StatsSection('2026-12-02', 'null_validation', null), /network/);
    assert.strictEqual(t.calls.length, 1);
    console.log('Layer2 NULL early request: date, focus, one-use, fallback and failures passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
