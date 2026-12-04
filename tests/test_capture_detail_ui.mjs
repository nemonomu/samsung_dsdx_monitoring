import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {copyFile, mkdir, mkdtemp, readFile, readdir, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

const temp = await mkdtemp(join(tmpdir(), 'detail-ui-test-'));
const oldLog = console.log;
const hash = s => createHash('sha256').update(s).digest('hex');
try {
    await mkdir(join(temp, 'scripts'));
    await mkdir(join(temp, 'tests', 'golden'), {recursive: true});
    const script = join(temp, 'scripts', 'capture_detail_ui.mjs');
    await copyFile(new URL('../scripts/capture_detail_ui.mjs', import.meta.url), script);
    const headers = ['id', 'value'];
    const rows = [['123', 'old']];
    const fixture = {
        date: '2026-12-02',
        cases: Object.fromEntries(['l2_null_amazon_screen_size', 'l3_missing_bestbuy_offer']
            .map(name => [name, {initial_row_count: 1, initial_id_sha256: hash('123\n'),
                value_reference: {cells_sha256: hash(JSON.stringify({headers, rows}))}}])),
    };
    await writeFile(join(temp, 'tests', 'golden', 'detail_ui_reference.json'), JSON.stringify(fixture));
    let displayed = 'old';
    let displayedId = '123';
    let finished = 0;
    const page = {
        async goto() {}, async waitForFunction() {}, async waitForSelector() {}, async click() {},
        async evaluate(fn, arg) {
            if (arg?.selector) return {date: fixture.date, headers, rows: [[displayedId, displayed]], ids: [displayedId]};
            return fn.toString().includes('querySelectorAll') ? false : 'Amazon';
        },
    };
    globalThis.taskSpace = async () => ({page: () => page, async finish() { finished++; }});
    console.log = () => {};

    await import(pathToFileURL(script).href + '?first');
    displayed = 'changed';
    await import(pathToFileURL(script).href + '?second');
    assert.equal(process.exitCode, 1);
    process.exitCode = 0;
    displayed = 'old';
    displayedId = '124';
    await import(pathToFileURL(script).href + '?third');
    assert.equal(process.exitCode, 1);
    process.exitCode = 0;
    assert.equal(finished, 3);
    const files = await readdir(join(temp, 'output'));
    assert.equal(files.length, 3);
    const captures = await Promise.all(files.map(async file => (await readFile(join(temp, 'output', file), 'utf8'))
        .trimEnd().split('\n').map(JSON.parse)));
    assert(captures.every(entries => entries.length === 2));
    assert.deepEqual(captures.map(entries => entries[0].matchesInitialIds).sort(), [false, true, true]);
    assert.deepEqual(captures.map(entries => entries[0].matchesValueReference).sort(), [false, false, true]);
} finally {
    console.log = oldLog;
    await rm(temp, {recursive: true, force: true});
}
console.log('Detail comparison detects a displayed value change.');
