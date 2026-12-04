// Ego Lite: capture two existing detail views without changing review data.
import {appendFile, mkdir, readFile, writeFile} from 'node:fs/promises';
import {createHash, randomUUID} from 'node:crypto';

const root = new URL('../', import.meta.url);
const reference = JSON.parse(await readFile(new URL('tests/golden/detail_ui_reference.json', root), 'utf8'));
const outputDir = new URL('output/', root);
await mkdir(outputDir, {recursive: true});
const output = new URL(`detail-ui-${randomUUID()}.jsonl`, outputDir);
await writeFile(output, '', {flag: 'wx'});
const task = await taskSpace('DX 상세 화면 비교');
const page = task.page('p1');
const hash = value => createHash('sha256').update(value).digest('hex');
let failed = false;

async function dismissNotice() {
    const visible = await page.evaluate(() => [...document.querySelectorAll('button')]
        .some(button => button.innerText.trim() === '계속 조회' && button.getClientRects().length));
    if (visible) await page.click('loc=role:button[name="계속 조회"]');
}

async function l2() {
    await page.goto('http://3.38.110.234/dx/layer2/?date=' + reference.date, {timeout: 60000});
    await page.waitForFunction(() => document.querySelector('#dx-validation-container .validation-header')
        ?.innerText.includes('NULL 검증'), undefined, {timeout: 150000});
    await dismissNotice();
    await page.click('css=#dx-validation-container .validation-header >> nth=0');
    await page.waitForSelector('#dx-validation-container .table-header');
    await page.click('css=#dx-validation-container .table-header >> nth=0');
    await page.click('css=#dashboard-null-group-0-sea .table-header >> nth=0');
    await page.waitForSelector('#dx-detail-0-0 .retailer-card-main');
    const label = await page.evaluate(() => document.querySelector('#dx-detail-0-0 .retailer-card-main')?.innerText);
    if (!label?.startsWith('Amazon')) throw new Error('Expected the SEA TV Amazon card');
    await page.click('css=#dx-detail-0-0 .retailer-card-main >> nth=0');
    await page.waitForSelector('.null-field-card[onclick*="screen_size"]');
    await page.click('loc=css:.null-field-card[onclick*="screen_size"]');
    await page.waitForFunction(() => {
        const row = document.querySelector('#detail-table-area table tbody tr');
        return /^\d+$/.test(row?.cells[1]?.innerText.trim() || '');
    }, undefined, {timeout: 150000});
    return readTable('#detail-table-area table', 1);
}

async function l3() {
    await page.goto('http://3.38.110.234/dx/layer3/?date=' + reference.date, {timeout: 60000});
    await page.waitForFunction(() => {
        const badge = document.querySelector('#badge-tv-Bestbuy')?.innerText.trim();
        return badge && /\d/.test(badge);
    }, undefined, {timeout: 150000});
    await dismissNotice();
    await page.click('#field-missing-section .category-header');
    await page.click('loc=css:.field-missing-retailer-card[data-retailer="Bestbuy"] .btn-view-summary');
    await page.waitForSelector('loc=css:tr[onclick*="viewFieldMissingDetail"][onclick*="offer"]');
    await page.click('loc=css:tr[onclick*="viewFieldMissingDetail"][onclick*="offer"]');
    await page.waitForFunction(() => {
        const row = document.querySelector('.app-modal__body table tbody tr');
        return /^\d+$/.test(row?.cells[0]?.innerText.trim() || '');
    }, undefined, {timeout: 150000});
    return readTable('.app-modal__body table', 0);
}

async function readTable(selector, idIndex) {
    return page.evaluate(({selector, idIndex}) => {
        const table = document.querySelector(selector);
        const rows = [...table.querySelectorAll('tbody tr')].map(row =>
            [...row.cells].map(cell => cell.innerText.trim()));
        return {
            date: document.querySelector('input[type=date]')?.value || null,
            headers: [...table.querySelectorAll('thead th')].map(cell => cell.innerText.trim()),
            rows,
            ids: rows.map(row => row[idIndex]),
        };
    }, {selector, idIndex});
}

try {
    for (const [name, open] of [['l2_null_amazon_screen_size', l2], ['l3_missing_bestbuy_offer', l3]]) {
        let entry;
        try {
            const data = await open();
            if (data.date !== reference.date || !data.ids.length || data.ids.some(id => !/^\d+$/.test(id))) {
                throw new Error('Date or displayed row IDs are invalid');
            }
            const initial = reference.cases[name];
            const idSha256 = hash(data.ids.join('\n') + '\n');
            const cellsSha256 = hash(JSON.stringify({headers: data.headers, rows: data.rows}));
            entry = {case: name, date: data.date, rowCount: data.ids.length, idSha256, cellsSha256,
                matchesInitialIds: data.ids.length === initial.initial_row_count && idSha256 === initial.initial_id_sha256,
                matchesValueReference: initial.value_reference
                    ? cellsSha256 === initial.value_reference.cells_sha256 : null,
                headers: data.headers, rows: data.rows};
            if (!entry.matchesInitialIds || entry.matchesValueReference !== true) failed = true;
        } catch (error) {
            failed = true;
            entry = {case: name, error: error.message};
        }
        await appendFile(output, JSON.stringify(entry) + '\n', 'utf8');
        console.log(JSON.stringify({...entry, rows: undefined}));
    }
} finally {
    await task.finish({keep: []});
}
if (failed) process.exitCode = 1;
