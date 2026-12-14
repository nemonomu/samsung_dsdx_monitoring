const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const elements = new Proxy({}, {get: (o, key) => o[key] ??= {before() {}}});
let intervals = 0;
const context = vm.createContext({
  $: key => elements[key], document: {hidden:false},
  setInterval: () => intervals++,
  connected:true, loginBusy:false, gcpBusy:false, inFlight:new Map(), realStates:{a:{state:'stopped'}}
});
vm.runInContext(fs.readFileSync('local_dx_readonly/web_login.js', 'utf8'), context);
assert.equal(intervals, 0);

const source = fs.readFileSync('local_dx_readonly/monitor.js', 'utf8');
const restore = source.slice(source.indexOf('async function restoreView()'), source.indexOf("document.addEventListener('click'"));
let refreshes = 0;
const state = vm.createContext({
  loginBusy:false, gcpBusy:false, inFlight:new Map(), revision:0, firstSession:true,
  connected:true, restoring:false, webMode:true, realStates:{}, gcpView:{},
  request: async () => ({connected:true, servers:{a:{state:'stopped'}}}),
  applyView: view => { state.realStates = view.servers; },
  webConnection: async cloud => { assert.equal(cloud, 'aws'); refreshes++; state.realStates.a.state = 'running'; },
  message() {}
});
vm.runInContext(restore, state);
state.restoreView().then(async () => {
  assert.equal(state.realStates.a.state, 'running');
  assert.equal(refreshes, 1);
  state.realStates.a.watching = true;
  await state.restoreView();
  assert.equal(state.realStates.a.state, 'running');
  assert.equal(refreshes, 2);
  state.realStates.a.watching = true;
  state.request = async () => ({connected:true, servers:{a:{state:'pending', watching:true}}});
  await state.restoreView();
  assert.equal(refreshes, 2);
  console.log('AWS refresh on page open and completed action passed; no periodic timer');
}).catch(error => { console.error(error); process.exitCode = 1; });
