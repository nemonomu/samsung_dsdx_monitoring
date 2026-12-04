import assert from 'node:assert/strict';
import {copyFile, mkdir, mkdtemp, readFile, readdir, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

const temp = await mkdtemp(join(tmpdir(), 'screen-timing-test-'));
const originalLog = console.log;
const originalTimeout = globalThis.setTimeout;
try {
    const scripts = join(temp, 'scripts');
    await mkdir(scripts);
    const script = join(scripts, 'measure_layers.mjs');
    await copyFile(new URL('../scripts/measure_layers.mjs', import.meta.url), script);

    let navigations = 0;
    let finished = false;
    const printed = [];
    const page = {
        async cdp() { return {identifier: 'probe'}; },
        async goto() {
            if (++navigations === 3) throw new Error('simulated navigation failure');
        },
        async evaluate() { return {date: '2026-12-02', records: []}; },
    };
    globalThis.taskSpace = async () => ({
        page: () => page,
        async finish() { finished = true; },
    });
    globalThis.setTimeout = fn => { fn(); return 0; };
    console.log = line => printed.push(line);

    await assert.rejects(import(pathToFileURL(script).href), /simulated navigation failure/);
    assert.equal(finished, true);
    assert.equal(printed.length, 3);
    const files = await readdir(join(temp, 'output'));
    assert.equal(files.length, 1);
    assert.match(files[0], /^screen-timings-[0-9a-f-]+\.jsonl$/);
    const lines = (await readFile(join(temp, 'output', files[0]), 'utf8')).trimEnd().split('\n');
    assert.deepEqual(lines, printed);
    assert.deepEqual(lines.map(line => JSON.parse(line).visit), ['first', 'revisit', 'forced-refresh']);
} finally {
    console.log = originalLog;
    globalThis.setTimeout = originalTimeout;
    await rm(temp, {recursive: true, force: true});
}
console.log('Completed visits survive a later navigation failure.');
