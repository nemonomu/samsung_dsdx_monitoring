const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8');
const calls = [];
let fail = false;
const sandbox = {
    URLSearchParams, Map, console,
    window: { LAYER3:{phase2:true}, location: { search: '', pathname: '/' } },
    document: { addEventListener() {} },
    fetchAPI: async url => { calls.push(url); if (fail) throw Error('injected'); return {ok:true}; },
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);
(async () => {
    await sandbox.layer3FetchAPI('/layer3/api/cross-field-detail/?type=tv');
    sandbox.markLayer3Changed();
    await sandbox.layer3FetchAPI('/layer3/api/cross-field-detail/?type=tv');
    await sandbox.layer3FetchAPI('/layer3/api/cross-field-detail/?type=tv');
    assert.deepStrictEqual(calls, ['/layer3/api/cross-field-detail/?type=tv',
        '/layer3/api/cross-field-detail/?type=tv&refresh=1', '/layer3/api/cross-field-detail/?type=tv']);
    sandbox.markLayer3Changed();
    fail = true;
    await assert.rejects(sandbox.layer3FetchAPI('/layer3/api/cross-field-detail/?type=tv'));
    fail = false;
    await sandbox.layer3FetchAPI('/layer3/api/cross-field-detail/?type=tv');
    assert(calls.at(-1).endsWith('&refresh=1'), 'failed refresh must be retried');
    await sandbox.layer3FetchAPI('/layer3/api/stats/?section=time_series', true);
    assert(calls.at(-1).endsWith('&refresh=1'), 'explicit retry forces refresh');
    sandbox.window.LAYER3.phase2 = false;
    await sandbox.layer3FetchAPI('/layer3/api/stats/?section=time_series', true);
    assert(calls.at(-1).endsWith('&refresh=1'), 'explicit retry also bypasses cache when phase 2 is off');
    console.log('L3 cache refresh after successful writes: passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
