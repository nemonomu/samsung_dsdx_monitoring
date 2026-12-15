const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('local_dx_readonly/monitor.js', 'utf8');
const handlers = source.slice(source.indexOf("$('dx-result').onclick="), source.indexOf("$('dx-result').onchange="));
const elements = new Proxy({}, {get: (obj, key) => obj[key] ??= {
  value: '', textContent: '', disabled: false,
  showModal(){ this.open = true; }, close(){ this.open = false; this.onclose?.(); }
}});
const row = {server:'fixture', cloud:'AWS'};
let submitted;
let reply={ok:true};
const context = vm.createContext({
  $: key=>elements[key], rows:[row], serverKey:r=>r.server,
  current:()=>({state:'running', region:'test-region'}), canControl:()=>true,
  request:async (path, body)=>{ submitted={path, body}; return reply; },
  message(){}, perform(){}, clearTimeout(){}, setTimeout(){},
});
vm.runInContext(handlers, context);
const button = {dataset:{key:'fixture', act:'password'}, disabled:false};
elements['dx-result'].onclick({target:{id:'', closest:()=>button}});
assert.equal(elements['rdp-password-dialog'].open, true);
elements['rdp-password'].value = 'dummy-secret';
elements['rdp-password-form'].onsubmit({preventDefault(){}}).then(async()=>{
  assert.equal(submitted.path, 'control');
  assert.equal(submitted.body.password, 'dummy-secret');
  assert.equal(submitted.body.action, 'password');
  assert.equal(elements['rdp-password-dialog'].open, false);
  assert.equal(elements['rdp-password'].value, '');
  vm.runInContext('promptPassword(rows[0],true)',context);
  elements['rdp-password'].value = 'invalid';
  reply={ok:false,message:'인증 실패'};
  await elements['rdp-password-form'].onsubmit({preventDefault(){}});
  assert.equal(submitted.body.action, 'rdp');
  assert.equal(elements['rdp-password-dialog'].open, true);
  assert.equal(elements['rdp-password'].value, '');
  assert.equal(elements['rdp-password-error'].textContent, '인증 실패');
  elements['rdp-password'].value = 'valid';
  reply={ok:true};
  await elements['rdp-password-form'].onsubmit({preventDefault(){}});
  assert.equal(elements['rdp-password-dialog'].open, false);
  console.log('Shared RDP password form passed');
}).catch(error=>{console.error(error); process.exitCode=1;});
