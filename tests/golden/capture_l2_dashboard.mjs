// Capture data already rendered by the normal L2 dashboard. No direct API calls.
const fs = await import('node:fs/promises');
const crypto = await import('node:crypto');
const path = await import('node:path');
const {fileURLToPath} = await import('node:url');
const dir = path.dirname(fileURLToPath(import.meta.url));
const scope = JSON.parse(await fs.readFile(path.join(dir,'coverage.json'),'utf8'));
const dates = new Set(['2026-12-02']);
for (const d of scope.date_matrix.transitions) {
    for (const offset of [-1,0,1]) {
        const date = new Date(d+'T12:00:00Z');
        date.setUTCDate(date.getUTCDate()+offset);
        dates.add(date.toISOString().slice(0,10));
    }
}
const requested = new URL(import.meta.url).searchParams.get('days');
const selected = requested ? [...new Set(requested.split(','))] : [...dates];
if (selected.some(day => !dates.has(day))) throw Error('Date outside baseline scope');
const stamp = new Date().toISOString().replace(/[:.]/g,'-');
const output = path.join(dir,`l2_candidate_${stamp}.json`);
await fs.writeFile(output,'{}\n',{flag:'wx'});
const task = await taskSpace('DX 0단계 L2 정상 화면 기록');
const page = task.page('p1');
const expected = {};
for (const day of selected.sort()) {
    await page.goto('http://3.38.110.234/dx/layer2/?date='+day, {timeout:90000});
    try {
        await page.waitForFunction(day => typeof dxData !== 'undefined' && dxData?.date===day &&
            ['null','duplicate'].every(t=>dxData.validation_types?.some(s=>s.type===t)) &&
            document.querySelector('#dx-validation-container')?.children.length>0, day, {timeout:90000});
        const result=await page.evaluate(() => {
            const compact = data => {
                if (Array.isArray(data)) return data.map(compact);
                if (data && typeof data==='object') return Object.fromEntries(Object.keys(data).sort().map(k=>[k,compact(data[k])]));
                return data;
            };
            return dxData.validation_types.filter(s=>['null','duplicate'].includes(s.type)).map(s=>({
                type:s.type,status:s.status,total:s.total_issues,
                tables:(s.tables||[]).map(t=>({name:t.table||t.table_name,count:t.total_issues,
                    status:t.status,content:JSON.stringify(compact(t))}))
            }));
        });
        for (const section of result) for (const t of section.tables){
            t.sha256=crypto.createHash('sha256').update(t.content).digest('hex');
            delete t.content;
        }
        expected[day]=result;
    } catch(e) {
        expected[day]={error:String(e).slice(0,250)};
    }
    console.log(JSON.stringify({day,sections:Array.isArray(expected[day])?expected[day].map(s=>[s.type,s.status,s.tables.length]):expected[day]}));
    await fs.writeFile(output,JSON.stringify(expected,null,2)+'\n');
}
console.log(output);
await task.finish({keep:[]});
