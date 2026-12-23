const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const source = fs.readFileSync('local_dx_readonly/web_login.js', 'utf8');
const pending = {ok:false, rdp_pending:true, message:'서버 준비 중'};
const ready = {ok:true, launch_url:'/guacamole/#/?data=example'};

async function run(replies, {close=false, path='control'}={}) {
  let now=0, calls=0, opens=0, destination;
  const tab = {
    document:{body:{}}, closed:false, close(){this.closed=true;},
    location:{replace(url){destination=url;}},
  };
  const root = {dataset:{api:'/dx/infra/api/'}, querySelector:()=>({value:'test'})};
  const context = vm.createContext({
    $:()=>root, window:{open(){ opens++; return tab; }}, location:{protocol:'https:'},
    Date:{now:()=>now}, AbortController,
    setTimeout(callback, ms){
      if(ms===90000)return 1;
      now+=ms;
      if(close)tab.close();
      callback();
    },
    clearTimeout(){},
    fetch:async (url, options)=>{
      assert.equal(JSON.parse(options.body).action,'rdp');
      const reply = replies[Math.min(calls++, replies.length-1)];
      assert.ok(calls<=25);
      return {ok:true,json:async()=>reply};
    },
  });
  vm.runInContext(source,context);
  const result=await context.request(path,{action:'rdp',key:'fixture'});
  assert.equal(opens,1);
  return {result, calls, now, destination, tab};
}

test('one tab waits for AWS boot evidence and opens exactly once',async()=>{
  const {result,calls,destination,tab}=await run([pending,pending,ready]);
  assert.equal(result.ok,true);
  assert.equal(calls,3);
  assert.equal(destination,ready.launch_url);
  assert.equal(tab.closed,false);
});
test('stop after 90 seconds or on close',async()=>{
  const end=await run([pending]);
  assert.equal(end.now,90000);
  assert.equal(end.tab.closed,true);
  assert.equal(end.result.ok,false);
  assert.equal(end.destination,undefined);
  const cancelled=await run([pending,ready],{close:true});
  assert.equal(cancelled.calls,1);
  assert.equal(cancelled.destination,undefined);
});
test('no retries on errors, password requests, or GCP',async()=>{
  for(const first of [{ok:false,message:'지문 불일치'},{ok:false,password_required:true}]){
    const {result,calls}=await run([first,ready]);
    assert.equal(calls,1);
    assert.equal(result,first);
  }
  assert.equal((await run([pending,ready],{path:'gcp/control'})).calls,1);
});
