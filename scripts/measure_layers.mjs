// Run with ego-browser nodejs. Each visit waits 60 seconds and records visible DOM changes.
// A visit can remain incomplete at the deadline; the final entry does not imply success.
import {appendFile, mkdir, writeFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';

const origin = 'http://3.38.110.234';
const requestedDate = new URL(import.meta.url).searchParams.get('date');
if (requestedDate && !/^\d{4}-\d{2}-\d{2}$/.test(requestedDate)) {
    throw Error('Use YYYY-MM-DD for the inspection date.');
}
const selectors = {
    1: {daily: '#daily-checks-list', period: '#period-checks-list',
        dday: '#dday-collection-list', column: '#l1-column-alert-total',
        issues: '#collection-issues-container'},
    2: {total: '#dx-totalIssues', null: '#dx-nullIssues', format: '#dx-formatIssues',
        duplicate: '#dx-duplicateIssues', body: '#dx-validation-container'},
    3: {total: '#total-checked', passed: '#total-passed', failed: '#total-failed',
        rate: '#pass-rate', missing: '#field-missing-section', body: '#categories-container'},
};

const outputDir = new URL('../output/', import.meta.url);
await mkdir(outputDir, {recursive: true});
const outputFile = new URL(`screen-timings-${randomUUID()}.jsonl`, outputDir);
await writeFile(outputFile, '', {flag: 'wx'});

const task = await taskSpace('DX 화면 표시 시간 측정');
const page = task.page('p1');
try {
    for (const layer of [1, 2, 3]) {
        for (const visit of ['first', 'revisit', 'forced-refresh']) {
            const {identifier} = await page.cdp('Page.addScriptToEvaluateOnNewDocument', {
                source: `(() => {
                    performance.setResourceTimingBufferSize(2000);
                    const previous = {};
                    window.__screenTiming = [];
                    const selectors = ${JSON.stringify(selectors[layer])};
                    function sample() {
                        for (const [name, selector] of Object.entries(selectors)) {
                            const element = document.querySelector(selector);
                            if (!element) continue;
                            const text = element.innerText.trim();
                            if (previous[name] === text) continue;
                            previous[name] = text;
                            const rows = name === 'daily'
                                ? [...element.children].map(row => row.innerText.slice(0, 300)) : [];
                            window.__screenTiming.push({
                                name, ms: Math.round(performance.now()), text: text.slice(0, 3000), rows
                            });
                        }
                    }
                    new MutationObserver(sample).observe(document, {
                        childList: true, subtree: true, characterData: true
                    });
                })();`,
            });
            try {
                if (visit === 'forced-refresh') {
                    await page.cdp('Page.reload', {ignoreCache: true});
                } else {
                    const url = new URL('/dx/layer' + layer + '/', origin);
                    if (requestedDate) url.searchParams.set('date', requestedDate);
                    await page.goto(url.href, {timeout: 60000});
                }
                await new Promise(resolve => setTimeout(resolve, 60000));
                const result = await page.evaluate(() => ({
                    path: location.pathname,
                    title: document.title,
                    date: document.querySelector('input[type=date]')?.value || null,
                    elapsedMs: Math.round(performance.now()),
                    records: window.__screenTiming,
                    resources: performance.getEntriesByType('resource').reduce(
                        (total, entry) => ({
                            count: total.count + 1,
                            transferBytes: total.transferBytes + entry.transferSize,
                        }), {count: 0, transferBytes: 0}
                    ),
                    apiResources: performance.getEntriesByType('resource')
                        .filter(entry => new URL(entry.name).pathname.includes('/api/'))
                        .map(entry => ({
                            path: new URL(entry.name).pathname,
                            params: Object.fromEntries(
                                ['section', 'type', 'retailer', 'date']
                                    .filter(key => new URL(entry.name).searchParams.has(key))
                                    .map(key => [key, new URL(entry.name).searchParams.get(key)])
                            ),
                            refresh: new URL(entry.name).searchParams.get('refresh') === '1',
                            durationMs: Math.round(entry.duration),
                            transferBytes: entry.transferSize,
                            encodedBodyBytes: entry.encodedBodySize,
                            decodedBodyBytes: entry.decodedBodySize,
                        })),
                }));
                const line = JSON.stringify({layer, visit, ...(requestedDate ? {requestedDate, dateMatched: result.date === requestedDate} : {}), result});
                await appendFile(outputFile, line + '\n', 'utf8');
                console.log(line);
            } finally {
                await page.cdp('Page.removeScriptToEvaluateOnNewDocument', {identifier});
            }
        }
    }
} finally {
    await task.finish({keep: []});
}
