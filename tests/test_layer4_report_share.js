// Daily reports must be saved as complete snapshots without auto-issuing a public token.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const js = path.join(__dirname, '../apps/dx/dx_layer4/static/dx_layer4/js');

function element() {
    return {
        disabled: false, hidden: true, children: [], innerHTML: '', value: '',
        querySelectorAll: () => [], querySelector: () => element(),
        setAttribute(key, value) { this[key] = value; },
        appendChild(child) { this.children.push(child); },
        replaceChildren(...children) { this.children = children; }
    };
}
function setup() {
    const controls = {}, posts = [], downloads = [], toasts = [];
    const el = id => controls[id] ||= element();
    const t = {
        console, AbortController,
        document: {getElementById: el, createElement: element},
        L4: {_sectionHandler: {}, CHECK_SECTION_NAMES: {}},
        date: '2026-12-17',
        getSelectedDate: () => t.date,
        getCsrfToken: () => 'csrf',
        showToast: (message, type) => toasts.push({message, type}),
        DXDailyFile: {download: content => downloads.push(content)},
        fetch: async (url, options) => {
            if (options.method === 'POST') {
                posts.push({url, headers: options.headers, data: JSON.parse(options.body)});
                return {ok: !t.fail, json: async () => t.fail ? {success:false,error:'저장 오류'} :
                    {success:true, document_id:'doc-1'}};
            }
            return {ok:true, json:async () => ({success:true, date:t.date, collection_status:[{section:'retail'}]})};
        }
    };
    t.window = t;
    vm.createContext(t);
    for (const file of ['report_content.js','report.js']) {
        vm.runInContext(fs.readFileSync(path.join(js,file),'utf8'),t);
    }
    return {t,load:t.L4._sectionHandler.report,el,posts,downloads,toasts};
}

async function saveAndDownload() {
    const {t, load, el, posts, downloads, toasts} = setup();
    await t.saveReportToDocument();
    assert.equal(posts.length,0);
    await load();
    t.downloadDailyReport();
    assert.equal(posts.length,0);
    const original = el('report-detail').innerHTML;
    assert(original.includes('dr-detail') && original.includes('dr-summary') && original.includes('dr-compare'));
    el('report-detail').innerHTML = 'filtered view';
    await Promise.all([t.saveReportToDocument(), t.saveReportToDocument()]);
    assert.equal(posts.length,1);
    assert.equal(posts[0].url,'/api/dx/documents/create/');
    assert.equal(posts[0].headers['X-CSRFToken'],'csrf');
    assert.deepStrictEqual(posts[0].data, {category_id:'20260207-0002',title:'2026-12-17 DX 검수 보고서',
        crawl_date:t.date,content:original});
    assert.equal(el('saveReportBtn').disabled,false);
    assert(el('reportStatus').textContent.includes('DOCUMENT'));
    t.downloadDailyReport();
    assert.deepStrictEqual(downloads,[original,original]);
    t.fail = true;
    await t.saveReportToDocument();
    assert.equal(posts.length,2);
    assert.equal(toasts.at(-1).type,'error');
    assert.equal(el('saveReportBtn').disabled,false);
    assert.equal(el('downloadReportBtn').disabled,false);
    t.date = '2026-12-18';
    t.downloadDailyReport();
    await t.saveReportToDocument();
    assert.equal(posts.length,2);
    assert.equal(downloads.length,2);
}

async function retryAndDateChange() {
    const {t, load, el, posts} = setup();
    const requests = [];
    t.fetch = (url,{signal}) => new Promise(resolve => requests.push({url,signal,resolve}));
    const first = load();
    await load();
    assert.equal(requests.length,1);
    assert(requests[0].url.includes('view=daily'));
    const view = el('report-detail');
    assert.equal(view.children[0].role,'status');
    requests[0].resolve({ok:false,status:504,json:async () => {throw new SyntaxError();}});
    await first;
    assert.equal(view.children[0].role,'alert');
    assert(view.children[0].children[0].textContent.includes('HTTP 504'));
    const retry = view.children[0].children[1].onclick();
    t.date = '2026-12-18';
    const next = load();
    assert(requests[1].signal.aborted);
    requests[1].resolve({ok:true,json:async () => ({success:true,date:'2026-12-17'})});
    await retry;
    assert(view.children[0].children[0].textContent.includes(t.date));
    requests[2].resolve({ok:true,json:async () => ({success:true,date:t.date})});
    await next;
    assert(view.children[0].children[0].textContent.includes('검수 기록이 없습니다'));
    assert(el('saveReportBtn').disabled && el('downloadReportBtn').disabled);
    const refresh = load();
    assert(requests[3].url.endsWith('&refresh=1'));
    requests[3].resolve({ok:true,json:async () => ({success:true,date:'2026-12-17'})});
    await refresh;
    await t.saveReportToDocument();
    assert.equal(posts.length,0);
    assert.equal(requests.length,4);
}

Promise.all([saveAndDownload(),retryAndDateChange()]).then(() =>
    console.log('PASS: document snapshot, independent download, no public token, retry and stale date handling.')
).catch(error => { console.error(error); process.exitCode = 1; });
