// Real L2 focused UI on the isolated localhost fixture, never a replacement screen.
import {appendFile, readFile, writeFile} from 'node:fs/promises';
import {join, resolve} from 'node:path';

const query = new URL(import.meta.url).searchParams;
const fixture = resolve(query.get('fixture') || '');
const run = query.get('run') || '';
const port = Number(query.get('port'));
if (!/^[A-Za-z0-9_-]{1,40}$/.test(run) || !Number.isInteger(port) || port < 1024 || port > 65535)
    throw new Error('Provide fixture, run and loopback port in the module URL');
const info = JSON.parse(await readFile(join(fixture, 'info.json'), 'utf8'));
if (resolve(info.root) !== fixture) throw new Error('Fixture metadata does not match the path');
const dir = join(fixture, 'run-' + run), log = join(dir, 'physical-connect.jsonl');
const output = join(dir, 'detail-browser.jsonl');
await writeFile(output, '', {flag:'wx'});
async function connections() {
    try { return (await readFile(log, 'utf8')).split('\n').filter(Boolean).map(JSON.parse); }
    catch (error) { if (error.code === 'ENOENT') return []; throw error; }
}
async function tableRows() {
    return page.evaluate(() => {
        const table = document.querySelector('#detail-table-area table');
        if (!table) return {headers:[], rows:[], logicalRows:[], invalidSpans:false};
        const headers = [...table.querySelectorAll('thead th')].map(cell => cell.innerText.trim());
        const trs = [...table.querySelectorAll('tbody tr')];
        const rows = trs.map(row => [...row.cells].map(cell => cell.innerText.trim()));
        const carry = Array(headers.length).fill(null);
        let invalidSpans = false;
        const logicalRows = trs.map(row => {
            let index = 0;
            const logical = headers.map((_, column) => {
                if (carry[column]) {
                    const value = carry[column].value;
                    if (--carry[column].left === 0) carry[column] = null;
                    return value;
                }
                const cell = row.cells[index++];
                if (!cell || cell.colSpan !== 1) { invalidSpans = true; return ''; }
                const value = cell.innerText.trim();
                if (cell.rowSpan > 1) carry[column] = {value, left:cell.rowSpan - 1};
                return value;
            });
            if (index !== row.cells.length) invalidSpans = true;
            return logical;
        });
        return {headers, rows, logicalRows, invalidSpans};
    });
}

const task = await taskSpace('Local L2 NULL before after');
const page = task.page('p1');
let completed = false;
try {
    await page.cdp('Network.setCacheDisabled', {cacheDisabled:true});
    const {identifier} = await page.cdp('Page.addScriptToEvaluateOnNewDocument', {source:`(() => {
        window.__events = []; window.__fetches = []; window.__clickStart = null;
        window.__summaryMs = null; window.__fieldSummaryMs = null; window.__openStart = null;
        window.__itemLabelMs = null; window.__itemOpenStart = null; window.__itemOpenMs = null;
        document.addEventListener('click', event => {
            if (event.target.closest('.retailer-card-main[data-retailer="Amazon"]'))
                window.__openStart = performance.now();
            if (event.target.closest('.null-field-card[onclick*="screen_size"]')) {
                window.__clickStart = performance.now();
                window.__lastRows = null;
            }
            if (event.target.closest('.item-toggle-header')) window.__itemOpenStart = performance.now();
        }, true);
        const original = window.fetch;
        window.fetch = function(input, init) {
            const u = new URL(typeof input === 'string' ? input : input.url, location.href);
            if (u.origin !== location.origin) throw new Error('Non-local fetch blocked');
            const rec = {path:u.pathname, section:u.searchParams.get('section'), table:u.searchParams.get('table'),
                start:Math.round(performance.now())};
            window.__fetches.push(rec);
            return original.apply(this, arguments).then(response => {
                rec.status = response.status; rec.end = Math.round(performance.now());
                if (u.pathname === '/dx/layer2/api/null-detail/' ||
                    (u.pathname === '/dx/layer2/api/stats/' && u.searchParams.get('section') === 'null_validation')) {
                    rec.parsing = true;
                    response.clone().json().then(data => {
                        rec.payload = {error:data.error || null, summary:data.summary || null};
                    }).catch(() => {}).finally(() => {rec.parsing = false;});
                }
                return response;
            }, error => {rec.error = error.message; rec.end = Math.round(performance.now()); throw error;});
        };
        let previous = '';
        new MutationObserver(mutations => {
            if (window.__summaryMs === null) {
                const card = [...document.querySelectorAll('.retailer-card-main')]
                    .find(item => item.dataset.retailer?.toLowerCase() === 'amazon' && item.getClientRects().length);
                if (card) window.__summaryMs = Math.round(performance.now());
            }
            if (window.__openStart !== null && window.__fieldSummaryMs === null) {
                const field = document.querySelector('.null-field-card[onclick*="screen_size"]');
                if (field?.getClientRects().length)
                    window.__fieldSummaryMs = Math.round(performance.now() - window.__openStart);
            }
            if (window.__clickStart !== null && window.__itemLabelMs === null) {
                const label = document.querySelector('.item-toggle-header');
                if (label?.getClientRects().length)
                    window.__itemLabelMs = Math.round(performance.now() - window.__clickStart);
            }
            if (window.__itemOpenStart !== null && window.__itemOpenMs === null) {
                const list = document.querySelector('.item-toggle-content .item-copy-content');
                if (list?.getClientRects().length)
                    window.__itemOpenMs = Math.round(performance.now() - window.__itemOpenStart);
            }
            const rows = [...document.querySelectorAll('#detail-table-area table tbody tr')];
            const first = rows[0]?.cells[1]?.innerText.trim() || '';
            const body = document.querySelector('#detail-table-area table tbody');
            if (window.__clickStart !== null && rows.length && body
                && mutations.some(mutation => body.contains(mutation.target) || mutation.target.contains(body))) {
                window.__lastRows = performance.now();
                const key = rows.length + ':' + first;
                if (key !== previous) {
                    previous = key;
                    window.__events.push({ms:Math.round(performance.now()-window.__clickStart),
                        count:rows.length, firstId:first});
                }
            }
        }).observe(document, {subtree:true, childList:true, characterData:true, attributes:true});
    })();`});
    try {
        const before = (await connections()).length;
        await page.goto('http://127.0.0.1:' + port + '/dx/layer2/null/?date=2026-12-02&focus=tv_retail',
            {timeout:60000});
        const marker = await page.evaluate(() => performance.getEntriesByType('navigation')[0]
            ?.serverTiming.find(item => item.name === 'local-fixture')?.description);
        if (marker !== run) throw new Error('HTTP server is not the expected local fixture');
        await page.waitForFunction(() => [...document.querySelectorAll('.retailer-card-main')]
            .some(card => card.dataset.retailer?.toLowerCase() === 'amazon' && card.getClientRects().length),
            undefined, {timeout:90000});
        const summary = await page.evaluate(() => ({
            date:document.querySelector('input[type=date]')?.value || null,
            ms:window.__summaryMs,
            navigation:(() => {
                const entry = performance.getEntriesByType('navigation')[0];
                return entry ? {requestStart:Math.round(entry.requestStart),
                    responseStart:Math.round(entry.responseStart), responseEnd:Math.round(entry.responseEnd),
                    domInteractive:Math.round(entry.domInteractive),
                    domContentLoaded:Math.round(entry.domContentLoadedEventEnd),
                    loadEnd:Math.round(entry.loadEventEnd)} : null;
            })(),
            text:[...document.querySelectorAll('.retailer-card-main')]
                .find(card => card.dataset.retailer?.toLowerCase() === 'amazon')?.innerText.trim() || null,
            cards:[...document.querySelectorAll('.retailer-card-main')]
                .filter(card => card.getClientRects().length)
                .map(card => ({retailer:card.dataset.retailer || null, text:card.innerText.trim()})),
            fetches:window.__fetches,
            resources:performance.getEntriesByType('resource').filter(entry => {
                const u = new URL(entry.name);
                return u.pathname === '/dx/layer2/api/stats/' && u.searchParams.get('section') === 'null_validation';
            }).map(entry => {
                const u = new URL(entry.name);
                return {path:u.pathname, table:u.searchParams.get('table'), startMs:Math.round(entry.startTime),
                    durationMs:Math.round(entry.duration), transferBytes:entry.transferSize,
                    encodedBodyBytes:entry.encodedBodySize, decodedBodyBytes:entry.decodedBodySize};
            }),
        }));
        summary.physicalConnections = (await connections()).slice(before);
        await appendFile(output, JSON.stringify({stage:'summary', ...summary}) + '\n', 'utf8');
        // A second navigation reuses the same Django process, application cache and browser space.
        await page.goto('http://127.0.0.1:' + port + '/dx/layer2/null/?date=2026-12-02&focus=tv_retail', {timeout:60000});
        await page.waitForFunction(() => [...document.querySelectorAll('.retailer-card-main')]
            .some(card => card.dataset.retailer?.toLowerCase() === 'amazon' && card.getClientRects().length),
            undefined, {timeout:90000});
        const revisit = await page.evaluate(() => ({
            ms:window.__summaryMs,
            navigation:(() => { const e=performance.getEntriesByType('navigation')[0];
                return {requestStart:Math.round(e.requestStart), responseStart:Math.round(e.responseStart),
                    domContentLoaded:Math.round(e.domContentLoadedEventEnd)}; })(),
            text:[...document.querySelectorAll('.retailer-card-main')].find(c => c.dataset.retailer?.toLowerCase() === 'amazon')?.innerText.trim(),
            resources:performance.getEntriesByType('resource').filter(e => {const u=new URL(e.name); return u.pathname === '/dx/layer2/api/stats/' && u.searchParams.get('section') === 'null_validation';}).map(e => ({startMs:Math.round(e.startTime), durationMs:Math.round(e.duration)})),
            fetches:window.__fetches
        }));
        await writeFile(join(dir, 'revisit-browser.json'), JSON.stringify(revisit), {flag:'wx'});

        const notice = await page.evaluate(() => [...document.querySelectorAll('button')]
            .some(button => button.innerText.trim() === '계속 조회' && button.getClientRects().length));
        if (notice) await page.click('loc=role:button[name="계속 조회"]');
        const fieldBefore = (await connections()).length;
        await page.click('loc=css:.retailer-card-main[data-retailer="Amazon"]');
        await page.waitForSelector('loc=css:.null-field-card[onclick*="screen_size"]', {timeout:90000});
        const fieldSummary = await page.evaluate(() => ({
            ms:window.__fieldSummaryMs,
            text:document.querySelector('.null-field-card[onclick*="screen_size"]')?.innerText.trim() || null,
        }));
        fieldSummary.physicalConnections = (await connections()).slice(fieldBefore);
        await appendFile(output, JSON.stringify({stage:'field_summary', ...fieldSummary}) + '\n', 'utf8');
        const detailBefore = (await connections()).length;
        await page.click('loc=css:.null-field-card[onclick*="screen_size"]');
        let settled = true;
        try {
            await page.waitForFunction(() => {
                const rows = document.querySelectorAll('#detail-table-area table tbody tr');
                return rows.length === 100 && window.__events.some(e => e.count === 100)
                    && window.__fetches.every(entry => entry.end !== undefined && !entry.parsing)
                    && window.__lastRows !== null && performance.now() - window.__lastRows >= 1000;
            }, undefined, {timeout:90000});
        } catch (_) { settled = false; }
        const detail = await page.evaluate(() => {
            return {elapsedMs:Math.round(performance.now()-window.__clickStart),
                itemLabelMs:window.__itemLabelMs,
                itemLabel:document.querySelector('.item-toggle-header')?.innerText.trim() || null,
                lastRowMutationMs:window.__lastRows === null ? null : Math.round(window.__lastRows-window.__clickStart),
                settledEvents:window.__events,
                text:document.querySelector('.app-modal__body')?.innerText.slice(0,5000) || null,
                fetches:window.__fetches,
                resources:performance.getEntriesByType('resource').filter(entry =>
                    entry.startTime >= window.__clickStart
                    && new URL(entry.name).pathname === '/dx/layer2/api/null-detail/'
                ).map(entry => ({path:new URL(entry.name).pathname, durationMs:Math.round(entry.duration),
                    transferBytes:entry.transferSize, encodedBodyBytes:entry.encodedBodySize,
                    decodedBodyBytes:entry.decodedBodySize}))};
        });
        Object.assign(detail, await tableRows());
        detail.settled = settled;
        detail.physicalConnections = (await connections()).slice(detailBefore);
        await appendFile(output, JSON.stringify({stage:'detail', ...detail}) + '\n', 'utf8');
        console.log(JSON.stringify({summaryMs:summary.ms, fieldSummaryMs:fieldSummary.ms, detailMs:detail.elapsedMs,
            settled, rows:detail.rows.length, events:detail.settledEvents}));
        let itemList;
        try {
            await page.click('loc=css:.item-toggle-header');
            await page.waitForSelector('loc=css:.item-toggle-content .item-copy-content',
                {state:'visible', timeout:30000});
            itemList = await page.evaluate(() => ({
                ms:window.__itemOpenMs,
                label:document.querySelector('.item-toggle-header')?.innerText.trim() || null,
                items:(document.querySelector('.item-toggle-content .item-copy-content')?.innerText || '')
                    .split(',').map(item => item.trim()).filter(Boolean),
            }));
        } catch (error) {
            itemList = {error:error.message};
        }
        await appendFile(output, JSON.stringify({stage:'item_list', ...itemList}) + '\n', 'utf8');
        let lastPage;
        try {
            await page.click('loc=css:#detail-pagination button[data-page="3"]');
            await page.waitForFunction(() => {
                const body = document.querySelector('#detail-table-area table tbody');
                return body?.querySelectorAll('tr').length === 100 && body.innerText.includes('SYNTH-001')
                    && body.innerText.includes('수동확인');
            }, undefined, {timeout:30000});
            lastPage = await tableRows();
            lastPage.info = await page.evaluate(() => document.querySelector('#detail-pagination .pagination-info')?.innerText || null);
        } catch (error) {
            lastPage = {error:error.message};
        }
        await appendFile(output, JSON.stringify({stage:'last_page', ...lastPage}) + '\n', 'utf8');
    } finally {
        await page.cdp('Page.removeScriptToEvaluateOnNewDocument', {identifier});
    }
    completed = true;
} finally {
    if (completed) await task.finish({keep:[]});
}
