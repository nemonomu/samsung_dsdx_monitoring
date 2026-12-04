const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let modal = '', inline = {innerHTML:''};
const sandbox = {console, URLSearchParams,
    window:{LAYER3:{section:'dashboard'}, location:{search:''}},
    document:{addEventListener(){}, getElementById(){ return null; }, querySelector(){ return inline; }},
    AppModal:{setTitle(){}, setBody(_, value){ modal = value; }, open(){}, getBody(){ return {innerHTML:''}; }},
    ViewStack:{push(){}}, isCatSpecInline:()=>true, esc:x=>String(x),
    fetchAPI:async()=>({status:'error',error_kind:'timeout'}), getSelectedDate:()=> '2026-12-02'};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js','utf8'),sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/category-spec.js','utf8'),sandbox);
sandbox.isCatSpecInline = () => true;
(async()=>{
    await sandbox.showRulesModal('TV 범위');
    assert.match(modal,/불러오지 못했습니다/);
    sandbox.fetchAPI = async()=> {throw Error('HTTP 500');};
    await sandbox.loadCategorySpecRuleDetail('TV','1','2026-12-02','규칙');
    assert.match(inline.innerHTML,/데이터 로드 실패/);
    console.log('L3 rule timeout and inline detail failure are visible.');
})().catch(e=>{console.error(e);process.exitCode=1;});

