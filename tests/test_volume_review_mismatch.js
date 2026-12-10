const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

async function check(expected, shown) {
    const nodes = {'[data-close]': {}, '[data-body]': {}, '[data-message]': {}, form: {}};
    const dialog = {open:false, setAttribute(){}, addEventListener(){}, showModal(){this.open=true;},
        querySelector(selector){return nodes[selector];}};
    const data = {batch_id:'batch', counts:[300,100,300,1], inspection_date:'2026-12-10',
        reasons:[], history:[], decision:null, token:'token', revision:0};
    const context = {window:{}, document:{createElement:()=>dialog, body:{appendChild(){}}},
        fetch:async()=>({ok:true,json:async()=>data}), URLSearchParams, CustomEvent:function(){}};
    vm.runInNewContext(fs.readFileSync('apps/dx/dx_layer1/static/dx_layer1/js/volume-review.js','utf8'), context);
    await context.window.CollectionVolumeReview.open({country:'SEA',retailer:'Amazon',product:'TV',metric:'main',source_date:'2026-12-09'}, expected);
    assert.equal(Boolean(nodes.form.onsubmit), shown);
    if (!shown) assert(nodes['[data-message]'].textContent.includes('화면과 현재 수집 결과가 다릅니다'));
}

(async () => {
    await check({batch_id:'batch',counts:[300,100,300,1]}, true);
    await check({batch_id:'batch',counts:[299,100,300,1]}, false);
    await check({batch_id:'batch',counts:[300,100,300,2]}, false);
    await check({batch_id:'old',counts:[300,100,300,1]}, false);
    console.log('Volume review blocks changed counts and batch.');
})().catch(error => {console.error(error); process.exitCode=1;});
