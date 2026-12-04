const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('apps/dx/dx_layer2/static/dx_layer2/js/null_validation.js', 'utf8');

async function run({ back = false, summaryFails = false, newRequest = null } = {}) {
    const requests = new Map();
    const rendered = [];
    const toasts = [];
    let body = {};
    const sandbox = {
        console, URLSearchParams, getSelectedDate: () => '2026-09-13',
        isInlineMode: () => true, ViewStack: {}, getDetailBody: () => body,
        showToast: message => toasts.push(message),
        fetch(url) {
            const path = url.split('?')[0];
            return new Promise((resolve, reject) => requests.set(path, { resolve, reject }));
        }
    };
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);
    vm.runInContext(`modalState.tableParam = 'sem_ref_retail';
        modalState.retailer = 'Retailer A';
        modalState.selectedField = 'ref_capacity';
        modalState.nullFieldsData = { date: '2026-09-13' };`, sandbox);
    sandbox.renderNullFieldDetailView = (field, data, push) => rendered.push([field, data, push]);
    sandbox.renderNullFieldSummary = data => rendered.push(['summary', data.field_counts]);

    const updating = sandbox.refreshNullReviewDetail();
    assert.deepEqual([...requests.keys()], ['/dx/layer2/api/null-detail/', '/dx/layer2/api/detail/']);
    const summary = requests.get('/dx/layer2/api/detail/');
    const detail = requests.get('/dx/layer2/api/null-detail/');
    assert.ok(summary && detail, 'both reads start before either response');
    assert.equal(sandbox.ViewStack.nullReviewStatsDirty, true);

    if (back) {
        body = {};
        vm.runInContext('modalState.selectedField = null;', sandbox);
    }

    if (newRequest === 'date') {
        vm.runInContext("modalState.nullFieldsData.date = '2026-09-14';", sandbox);
    }
    if (newRequest) {
        const current = newRequest === 'save'
            ? sandbox.refreshNullReviewDetail()
            : sandbox.showNullFieldDetail('ref_capacity', false);
        const latestDetail = { results: [{ id: 14, ref_capacity: null }] };
        requests.get('/dx/layer2/api/null-detail/').resolve({ ok: true, json: async () => latestDetail });
        if (newRequest === 'save') {
            requests.get('/dx/layer2/api/detail/').resolve({ ok: true, json: async () => ({
                supports_null_auto_review: true, field_counts: { ref_capacity: 2 }
            }) });
        }
        await current;
        assert.deepEqual(rendered, [['ref_capacity', latestDetail, false]]);
    }

    const detailData = { results: [{ id: 13, ref_capacity: null }] };
    detail.resolve({ ok: true, json: async () => detailData });
    await new Promise(resolve => setImmediate(resolve));
    if (newRequest) assert.equal(rendered.length, 1);
    else assert.deepEqual(rendered, back ? [] : [['ref_capacity', detailData, false]]);

    const summaryData = { supports_null_auto_review: true, field_counts: { ref_capacity: 0 } };
    if (summaryFails) summary.reject(Error('fixture summary failure'));
    else summary.resolve({ ok: true, json: async () => summaryData });
    await updating;
    assert.equal(toasts.length, summaryFails ? 1 : 0);
    if (newRequest === 'date') {
        assert.equal(vm.runInContext('modalState.nullFieldsData.date', sandbox), '2026-09-14');
        assert.equal(vm.runInContext('modalState.nullFieldsData.field_counts', sandbox), undefined);
    } else if (newRequest === 'save') {
        assert.equal(vm.runInContext('modalState.nullFieldsData.field_counts.ref_capacity', sandbox), 2);
    } else if (!summaryFails) {
        assert.equal(vm.runInContext('modalState.nullFieldsData.field_counts.ref_capacity', sandbox), 0);
    }
    if (back) assert.deepEqual(rendered, [['summary', summaryData.field_counts]]);
}

(async () => {
    await run();
    await run({ back: true });
    await run({ summaryFails: true });
    await run({ newRequest: 'save' });
    await run({ newRequest: 'date' });
    console.log('Layer2 NULL post-save reads run together and preserve the active view.');
})().catch(error => { console.error(error); process.exitCode = 1; });
