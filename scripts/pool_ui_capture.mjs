// Run through Ego Lite against the isolated local fixture only.
import {appendFile, readFile, writeFile} from 'node:fs/promises';
import {join, resolve} from 'node:path';

const query = new URL(import.meta.url).searchParams;
const fixture = resolve(query.get('fixture') || '');
const run = query.get('run') || '';
const port = Number(query.get('port'));
if (!/^[A-Za-z0-9_-]{1,40}$/.test(run) || !Number.isInteger(port) || port < 1024 || port > 65535) {
    throw new Error('Provide fixture, run and loopback port in the module URL');
}
const info = JSON.parse(await readFile(join(fixture, 'info.json'), 'utf8'));
if (resolve(info.root) !== fixture) throw new Error('Fixture metadata does not match the path');
const dir = join(fixture, 'run-' + run);
const log = join(dir, 'physical-connect.jsonl');
const output = join(dir, 'browser.jsonl');
await writeFile(output, '', {flag: 'wx'});

async function connections() {
    try { return (await readFile(log, 'utf8')).split('\n').filter(Boolean).map(JSON.parse); }
    catch (error) { if (error.code === 'ENOENT') return []; throw error; }
}

const specs = [
    {name: 'l2_dashboard', url: '/dx/layer2/?date=2026-12-02',
        selectors: {total:'#dx-totalIssues', null:'#dx-nullIssues', format:'#dx-formatIssues',
            duplicate:'#dx-duplicateIssues', body:'#dx-validation-container'}},
    {name: 'l2_null_fixture', url: '/dx/layer2/null/?date=2026-12-02&focus=fixture',
        selectors: {body:'#dx-validation-container'}},
    {name: 'l3_dashboard', url: '/dx/layer3/?date=2026-12-02',
        selectors: {total:'#total-checked', passed:'#total-passed', failed:'#total-failed',
            rate:'#pass-rate', missing:'#field-missing-section', body:'#categories-container'}},
];
const task = await taskSpace('DX local pool UI measurement');
const page = task.page('p1');
let completed = false;
try {
    await page.cdp('Network.setCacheDisabled', {cacheDisabled: true});
    for (const spec of specs) {
        const before = (await connections()).length;
        const {identifier} = await page.cdp('Page.addScriptToEvaluateOnNewDocument', {
            source: `(() => {
                const prior = {};
                const selectors = ${JSON.stringify(spec.selectors)};
                window.__ui = [];
                window.__fetches = [];
                window.__lastActivity = performance.now();
                const original = window.fetch;
                window.fetch = function(input, init) {
                    const u = new URL(typeof input === 'string' ? input : input.url, location.href);
                    if (u.origin !== location.origin) throw new Error('Non-local fetch blocked');
                    const entry = {path:u.pathname, section:u.searchParams.get('section'),
                        retailer:u.searchParams.get('retailer'), start:Math.round(performance.now())};
                    window.__fetches.push(entry);
                    window.__lastActivity = performance.now();
                    return original.apply(this, arguments).then(response => {
                        entry.status = response.status;
                        entry.end = Math.round(performance.now());
                        window.__lastActivity = performance.now();
                        if ((u.pathname === '/dx/layer2/api/stats/' && u.searchParams.get('section') === 'null_validation')
                            || (u.pathname === '/layer3/api/stats/' && u.searchParams.get('section') === 'cross_field')
                            || u.pathname === '/layer3/api/field-missing/') {
                            entry.parsing = true;
                            response.clone().json().then(data => {
                                entry.payload = {error:data.error || null, success:data.success ?? null,
                                    summary:data.summary || null, types:Array.isArray(data.validation_types)
                                        ? data.validation_types.map(type => ({type:type.type, status:type.status,
                                            tables:(type.tables || []).map(table => ({table:table.table,
                                                status:table.status, total_records:table.total_records,
                                                total_issues:table.total_issues}))})) : null};
                            }).catch(() => {}).finally(() => {
                                entry.parsing = false;
                                window.__lastActivity = performance.now();
                            });
                        }
                        return response;
                    }, error => {
                        entry.error = error.message;
                        entry.end = Math.round(performance.now());
                        window.__lastActivity = performance.now();
                        throw error;
                    });
                };
                new MutationObserver(() => {
                    for (const [name, selector] of Object.entries(selectors)) {
                        const element = document.querySelector(selector);
                        if (!element) continue;
                        const text = element.innerText.trim();
                        if (prior[name] === text) continue;
                        prior[name] = text;
                        window.__lastActivity = performance.now();
                        window.__ui.push({name, ms:Math.round(performance.now()), text:text.slice(0, 3000)});
                    }
                }).observe(document, {subtree:true, childList:true, characterData:true});
            })();`,
        });
        try {
            await page.goto('http://127.0.0.1:' + port + spec.url, {timeout: 60000});
            const marker = await page.evaluate(() => performance.getEntriesByType('navigation')[0]
                ?.serverTiming.find(item => item.name === 'local-fixture')?.description);
            if (marker !== run) throw new Error('HTTP server is not the expected local fixture');
            let settled = true;
            try {
                await page.waitForFunction(() => performance.now() >= 5000 && window.__fetches.length > 0
                    && window.__fetches.every(entry => entry.end !== undefined && !entry.parsing)
                    && performance.now() - window.__lastActivity >= 1000, undefined, {timeout: 15000});
            } catch (_) {
                settled = false;
            }
            const data = await page.evaluate(selectors => ({
                date: document.querySelector('input[type=date]')?.value || null,
                elapsedMs: Math.round(performance.now()),
                marks: window.__ui,
                fetches: window.__fetches,
                display: Object.fromEntries(Object.entries(selectors)
                    .map(([name, selector]) => [name, document.querySelector(selector)?.innerText.trim() ?? null])),
            }), spec.selectors);
            data.name = spec.name;
            data.settled = settled;
            data.physicalConnections = (await connections()).slice(before);
            await appendFile(output, JSON.stringify(data) + '\n', 'utf8');
            console.log(JSON.stringify({name:data.name, date:data.date, display:data.display,
                connections:data.physicalConnections.length, pending:data.fetches.filter(x => x.end === undefined).length}));
        } finally {
            await page.cdp('Page.removeScriptToEvaluateOnNewDocument', {identifier});
        }
    }
    completed = true;
} finally {
    if (completed) await task.finish({keep: []});
}
