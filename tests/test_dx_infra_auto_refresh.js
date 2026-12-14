const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const elements = new Proxy({}, {get: (o, key) => o[key] ??= {before() {}}});
let tick, refreshes = 0;
const context = vm.createContext({
  $: key => elements[key], document: {hidden:false},
  setInterval: (fn, ms) => { assert.equal(ms, 30000); tick = fn; },
  connected:true, loginBusy:false, gcpBusy:false, inFlight:new Map(), realStates:{a:{state:'stopped'}}
});
vm.runInContext(fs.readFileSync('local_dx_readonly/web_login.js', 'utf8'), context);
context.recordRefresh = () => refreshes++;
vm.runInContext("webConnection = cloud => { if (cloud === 'aws') recordRefresh(); }", context);
tick();
assert.equal(refreshes, 1);
context.document.hidden = true; tick();
context.document.hidden = false; context.inFlight.set('a', 'stop'); tick();
context.inFlight.clear(); context.realStates.a.watching = true; tick();
context.realStates.a.watching = false; context.connected = false; tick();
assert.equal(refreshes, 1);

const source = fs.readFileSync('local_dx_readonly/monitor.js', 'utf8');
const restore = source.slice(source.indexOf('async function restoreView()'), source.indexOf("document.addEventListener('click'"));
const state = vm.createContext({
  loginBusy:false, gcpBusy:false, inFlight:new Map(), revision:0, firstSession:true,
  connected:true, restoring:false, webMode:true, realStates:{}, gcpView:{},
  request: async () => ({connected:true, servers:{a:{state:'stopped'}}}),
  applyView: view => { state.realStates = view.servers; },
  webConnection: async cloud => { assert.equal(cloud, 'aws'); state.realStates.a.state = 'running'; },
  message() {}
});
vm.runInContext(restore, state);
state.restoreView().then(() => {
  assert.equal(state.realStates.a.state, 'running');
  console.log('AWS refresh on restore and timer guards passed');
}).catch(error => { console.error(error); process.exitCode = 1; });
