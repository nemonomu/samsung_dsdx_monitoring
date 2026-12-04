// Run with ego-browser nodejs. Only L3's normal dashboard is opened.
const fs = await import('node:fs/promises');
const path = await import('node:path');
const {fileURLToPath} = await import('node:url');
const stamp = new Date().toISOString().replace(/[:.]/g, '-');
const target = path.join(path.dirname(fileURLToPath(import.meta.url)), 'l3_dashboard_' + stamp + '.json');
const originalStarts = ['2026-09-12', '2026-09-20', '2026-10-04', '2026-10-09', '2026-10-12',
  '2026-10-15', '2026-10-17', '2026-10-18', '2026-10-25', '2026-10-26', '2026-11-27'];
const allStarts = [...originalStarts, '2026-10-11', '2026-10-29', '2026-10-30', '2026-11-01', '2026-11-22'];
const params = new URL(import.meta.url).searchParams;
const starts = params.get('additional') === '1'
  ? ['2026-10-11', '2026-10-29', '2026-10-30', '2026-11-01', '2026-11-22'] : allStarts;
const expand = input => [...new Set(input.flatMap(start => [-1, 0, 1].map(offset => {
  const date = new Date(start + 'T00:00:00Z');
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
})))];
const selected = params.get('dates')?.split(',') || (params.get('date') ? [params.get('date')] : null);
if (selected && (new Set(selected).size !== selected.length || selected.some(day => !expand(allStarts).includes(day))))
  throw Error('duplicate date or date outside fixed baseline');
const days = selected || expand(starts).filter(day => starts === allStarts || !expand(originalStarts).includes(day)).sort();
const statedCommit = params.get('sha');
if (statedCommit && !/^[a-f0-9]{40}$/.test(statedCommit)) throw Error('invalid commit SHA');
const task = await taskSpace('L3 transition date baseline');
const page = task.page('p1');
const snapshot = {provenance: {kind: 'live_dom_observation', page: '/dx/layer3/',
  deployed_commit: statedCommit || 'unknown',
  commit_evidence: statedCommit ? 'operator supplied; not verified per request' : 'not supplied or verified',
  cache_state: 'unknown', inputs: 'live mutable production data'}, results: {}};
await fs.writeFile(target, JSON.stringify(snapshot, null, 2) + '\n', {encoding: 'utf8', flag: 'wx'});
console.log(JSON.stringify({space: task.spaceId, dates: days.length, target}));
let needsUser = false;
for (const day of days) {
  const started = Date.now();
  try {
    await page.goto('http://3.38.110.234/dx/layer3/?date=' + day, {timeout: 60000});
    const url = await page.url();
    if (!url.includes('/dx/layer3/')) throw Error('not on dashboard: ' + url);
    let ready = true;
    try {
      await page.waitForFunction(() => {
        const c = document.querySelector('#categories-container')?.innerText || '';
        const f = document.querySelector('#field-missing-total')?.innerText;
        return c.includes('크로스 필드') && c.includes('카테고리별 특성') && f && f !== '-';
      }, undefined, {timeout: selected ? 120000 : 60000});
    } catch (_) { ready = false; }
    const observed = await page.evaluate(() => ({
      selected_date: document.querySelector('input[type=date]')?.value || null,
      summary: ['total-checked', 'total-passed', 'total-failed', 'pass-rate']
        .map(id => document.getElementById(id)?.innerText ?? null),
      field_missing: document.querySelector('#field-missing-section')?.innerText || null,
      categories: document.querySelector('#categories-container')?.innerText || null,
      badges: ['Amazon', 'Bestbuy', 'Walmart'].map(name => ({name,
        value: document.getElementById('badge-tv-' + name)?.textContent?.trim() ?? null})),
    }));
    const {badges, ...dom} = observed;
    snapshot.results[day] = {ready: ready && dom.selected_date === day, captured_at: new Date().toISOString(), dom,
      quality: {field_missing_badges: badges,
        field_missing_partial: badges.some(b => !b.value || b.value === '-'),
        section_error_displayed: /데이터 로딩 실패|데이터 로드 실패|조회 실패/.test(dom.categories || ''),
        suspicious_crossfield_zero_critical: /크로스 필드 검증\s*▶\s*0\s*검사\s*0\s*이상치\s*CRITICAL/.test(dom.categories || '')}};
  } catch (error) {
    snapshot.results[day] = {ready: false, captured_at: new Date().toISOString(), error: String(error)};
  }
  await fs.writeFile(target, JSON.stringify(snapshot, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify({date: day, ready: snapshot.results[day].ready, elapsed_ms: Date.now() - started}));
  if (snapshot.results[day].error?.includes('not on dashboard')) { needsUser = true; break; }
}
if (needsUser) await task.handOff();
else await task.finish({keep: []});
