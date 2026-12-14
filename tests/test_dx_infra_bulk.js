const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync('local_dx_readonly/monitor.js', 'utf8');
const handlers = source.slice(source.indexOf("$('dx-result').onchange="), source.indexOf("$('stop-cancel').onclick="));
const elements = new Proxy({}, {get: (o, key) => o[key] ??= {showModal(){}, close(){}, hidden:false}});
const rows = [
  {region:'SEA', retailer:'Bestbuy', server:'shared', cloud:'AWS'},
  {region:'SEA', retailer:'Lowes', server:'shared', cloud:'AWS'},
  {region:'SEA', retailer:'Amazon', server:'second', cloud:'AWS'}
];
const calls = [];
const context = vm.createContext({
  $: key=>elements[key], rows, selectedServers:new Set(), bulkAction:null, bulkBusy:false,
  inFlight:new Map(), realStates:{shared:{state:'stopped',region:'r'}, second:{state:'stopped',region:'r'}},
  gcpView:{}, regionMeta:{SEA:{country:'미국'}}, esc:s=>s, serverKey:r=>r.server,
  current:r=>context.realStates[r.server], canControl:(r,a)=>a==='start' && context.realStates[r.server].state==='stopped',
  draw(){}, restoreView:async()=>{},
  request:async (path, data)=>{ calls.push(data.key); return data.key==='shared' ? {ok:false,message:'권한 오류'} : {ok:true,state:'pending',keys:['second']}; }
});
vm.runInContext(handlers, context);
context.selectedServers.add('shared');
context.selectedServers.add('shared');
context.selectedServers.add('second');
elements['bulk-start'].onclick();
assert.match(elements['bulk-list'].innerHTML, /Bestbuy, Lowes/);
elements['bulk-confirm'].onclick().then(()=>{
  assert.deepEqual(calls, ['shared','second']);
  assert.match(elements['bulk-result'].innerHTML, /shared.*권한 오류/);
  assert.match(elements['bulk-result'].innerHTML, /second.*요청됨/);
  assert.equal(context.realStates.second.state, 'pending');
  assert.equal(context.selectedServers.size, 0);
  console.log('Shared server deduplication and partial failure handling passed');
}).catch(error=>{console.error(error);process.exitCode=1;});
