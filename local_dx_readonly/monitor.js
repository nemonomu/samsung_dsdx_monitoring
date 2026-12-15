// The catalog and schedule edits are per browser. Cloud credentials stay on the backend.
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[c]);
const icon = name => '<svg class="icon" aria-hidden="true"><use href="#ic-'+name+'"></use></svg>';
const rows = catalog.flatMap(([region, retailer, types, cloud, server, time]) =>
  types.split(',').map(product => ({region, retailer, product, cloud, server, time})));
const scheduleStorageKey = 'dx-local-schedule-v1';
const scheduleKey = row => JSON.stringify([row.region, row.cloud, row.server]);
const serverKey = row => JSON.stringify(row.cloud==='GCP' ? ['GCP',row.region,row.server] : [row.region,row.server]);
let schedules = {};
try { schedules = JSON.parse(localStorage.getItem(scheduleStorageKey) || '{}') || {}; } catch {}
let area = '전체';
let connected = false, realStates = {}, loginBusy = false, loginAfterSettings = false;
let gcpView = {}, gcpBusy = false, restoring = false;
let timer, pendingStop, lastSync = 0;
const inFlight = new Map();
const selectedServers = new Set();
let bulkAction = null, bulkBusy = false;
const commands = {start:'시작', stop:'중지', rdp:'접속', collect:'재수집', logs:'로그'};
const labels = {
  running:['green','실행 중'], stopped:['red','중지됨'], pending:['yellow','시작 중'],
  stopping:['yellow','중지 중'], 'shutting-down':['yellow','종료 중'], terminated:['off','종료됨'],
  not_found:['off','서버 없음'], ambiguous:['off','이름 중복'], region_required:['off','리전 미등록'],
  login_required:['yellow','재로그인 필요'], service_auth:['yellow','연결 인증 필요'],
  denied:['off','조회 권한 없음'], lookup_failed:['off','조회 실패'],
  unknown:['off','확인 불가'], unlinked:['off','미연결'], no_server:['off','미등록'],
  suspended:['off','일시중지'], suspending:['yellow','일시중지 중'], repairing:['yellow','복구 중']
};

function screenTargets() {
  const targets = new Map();
  for (const row of rows) {
    const key = serverKey(row);
    if (row.cloud !== 'AWS' || !row.server || targets.has(key) || !monitorRegions[key]) continue;
    const names = [row.server];
    // The SEM name in AWS may have a trailing space.
    if (row.region === 'SEM' && row.server === 'Liverpool,HomeDepot') names.push(row.server+' ');
    targets.set(key, {key, region:monitorRegions[key], names});
  }
  return [...targets.values()];
}

function current(row) {
  if (!row.server) return {state:'no_server'};
  const key = serverKey(row);
  const google = row.cloud==='GCP';
  if (google ? !gcpZones[key] : !monitorRegions[key]) return {state:'region_required'};
  const entry = google ? gcpView.servers?.[key] : connected && realStates[key];
  if (!entry) return {state:'unlinked'};
  const action = inFlight.get(key);
  if (action === 'start' || action === 'stop') {
    return {...entry, state:action === 'start' ? 'pending' : 'stopping', control:false};
  }
  return entry;
}

function summary() {
  const servers = new Map();
  const google = new Map();
  for (const row of rows) {
    const entry = current(row);
    if (row.cloud==='GCP' && entry.region && ['running','stopped','pending','stopping','suspended','suspending','repairing'].includes(entry.state)) {
      google.set(serverKey(row),entry.state);
    }
    if (entry.aws_name && entry.region && ['running','stopped','pending','stopping'].includes(entry.state)) {
      servers.set(JSON.stringify([entry.region,entry.aws_name]),entry.state);
    }
  }
  const states = [...servers.values()];
  const on = states.filter(s=>s==='running').length, off = states.filter(s=>s==='stopped').length;
  const values = {total:states.length, on, off, wait:states.length-on-off};
  for (const [key,count] of Object.entries(values)) {
    $('dx-'+key).innerHTML = connected && states.length ? count+'<small>대</small>' : '—';
  }
  $('aws-connected').hidden = !connected;
  $('aws-disconnected').hidden = connected;
  $('aws-login').disabled = loginBusy || restoring;
  $('aws-login').textContent = restoring ? 'AWS 복원 중…' : loginBusy ? '연결 중…' : webMode ? 'AWS 연결' : 'AWS 로그인';
  $('aws-reload').disabled = loginBusy || inFlight.size>0 || Object.values(realStates).some(e=>e.watching);
  if(!webMode) $('connection-settings').disabled = loginBusy || restoring;
  $('checked-at').textContent = connected && lastSync
    ? new Date(lastSync*1000).toLocaleTimeString('ko-KR',{hour12:false})+' 기준' : '';
  const gcpStates = [...google.values()];
  $('gcp-count').textContent = gcpBusy ? '연결 중' : gcpView.connected ? google.size+'대' : '미연결';
  $('gcp-time').textContent = gcpView.connected && gcpView.checked_at
    ? new Date(gcpView.checked_at*1000).toLocaleTimeString('ko-KR',{hour12:false})+' 기준' : '';
  $('gcp-on').textContent = google.size ? gcpStates.filter(s=>s==='running').length : '—';
  $('gcp-off').textContent = google.size ? gcpStates.filter(s=>s==='stopped').length : '—';
  const instances=Object.values(gcpView.servers||{});
  const signedIn=!!gcpView.connected && !instances.some(e=>e.state==='login_required');
  const busy=restoring || gcpBusy || (webMode && loginBusy) || inFlight.size>0 || instances.some(e=>e.watching);
  $('gcp-connected').hidden=!signedIn;
  $('gcp-disconnected').hidden=signedIn;
  $('gcp-login').textContent=restoring?'GCP 복원 중…':gcpBusy?'GCP 연결 중…':webMode?'GCP 연결':'GCP 로그인';
  $('gcp-login').disabled=$('gcp-reload').disabled=$('gcp-logout').disabled=busy;
  if(!webMode)$('gcp-settings').disabled=$('gcp-connection-settings').disabled=busy;
  if(!signedIn && !$('gcp-menu').hidden)toggleMenu(false);
  if(webMode){
    const busy=loginBusy || gcpBusy || inFlight.size>0;
    $('aws-login').disabled=busy;
    $('aws-logout').disabled=busy;
    if(busy)$('aws-reload').disabled=true;
  }
}

function canControl(row,action) {
  if(bulkBusy)return false;
  if(webMode && (loginBusy || gcpBusy || inFlight.size))return false;
  const entry = current(row);
  if (!entry.control || (row.cloud==='GCP' ? gcpBusy : loginBusy) || inFlight.has(serverKey(row))) return false;
  return action === 'start' ? entry.state === 'stopped' :
    (action === 'stop' || action === 'rdp' || action === 'password') && entry.state === 'running';
}

function controls(row) {
  const key = esc(serverKey(row));
  return Object.entries(commands).map(([name,label])=>{
    const title = {rdp:'Windows 원격 데스크톱 접속',collect:'재수집 경로 미설정',logs:'로그 경로 미설정'}[name];
    return '<button type="button" class="cmd" data-act="'+name+'" data-key="'+key+'" '+
      'aria-label="'+esc(row.retailer)+' '+esc(row.server)+' '+label+'"'+(title?' title="'+title+'"':'')+
      (canControl(row,name)?'':' disabled')+'>'+(title?icon(name):'')+label+'</button>'+
      (name==='stop'?'<span class="divide" aria-hidden="true"></span>':'');
  }).join('');
}

function serverRow(group) {
  const row = group[0], entry = current(row);
  const key = serverKey(row), selectable = entry.control && !bulkBusy && !loginBusy && !gcpBusy && !inFlight.size;
  const [tone,label] = labels[entry.state] || labels.unknown;
  const products = ['TV','REF','LDY','DRYER'].filter(p=>group.some(x=>x.product===p));
  const saved = schedules[scheduleKey(row)];
  const time = saved?.start && saved.stop ? saved.start+' ~ '+saved.stop : row.time;
  const region = row.cloud==='GCP' ? ['GCP',gcpZones[serverKey(row)]].filter(Boolean).join(' · ') : monitorRegions[serverKey(row)];
  const meta = (time?'<span class="tz">'+esc(time)+'</span>':'')+
    (region?'<span'+(time?' class="region-name"':'')+'>'+esc(region)+'</span>':'');
  return '<div class="layout data">'+
    '<div class="identity"><div class="retailer"><input type="checkbox" class="server-select" data-select="'+esc(key)+'" aria-label="'+esc(row.server)+' 선택"'+(selectedServers.has(key)?' checked':'')+(selectable?'':' disabled')+'>'+esc(row.retailer)+'</div>'+
    '<div class="subline">'+(products.join(' · ')||'제품군 미설정')+'</div></div>'+
    '<div class="technical"><div class="name">'+esc(row.server||'서버 미등록')+'</div><div class="subline">'+meta+'</div>'+
    (webMode?'<button type="button" class="basic" data-act="password" data-key="'+esc(key)+'"'+(canControl(row,'password')?'':' disabled')+'>접속 암호 설정</button>':'')+'</div>'+
    '<div class="status" data-light="'+tone+'">'+label+'</div><div class="actions">'+controls(row)+'</div>'+
    '</div>';
}

function draw() {
  summary();
  const chosen=[...selectedServers].map(key=>rows.find(row=>serverKey(row)===key)).filter(Boolean);
  const mixed=chosen.some(row=>current(row).state!==current(chosen[0]).state);
  $('bulk-count').textContent=chosen.length ? '서버 '+chosen.length+'대 선택됨'+(mixed?' · 같은 상태의 서버를 선택하세요':'') : '서버를 선택하세요';
  $('bulk-clear').disabled=bulkBusy || !chosen.length;
  for(const action of ['start','stop']) $('bulk-'+action).disabled=bulkBusy || !chosen.length || !chosen.every(row=>canControl(row,action));
  const query = $('dx-find').value.trim().toLowerCase(), type = $('dx-type').value;
  const retailerMatch = query && rows.some(r => r.retailer.toLowerCase() === query);
  const retailers = new Map();
  for (const region of orderedRegions()) {
    if (area!=='전체' && area!==region) continue;
    for (const row of rows) {
      if (row.region!==region || (type && row.product!==type)) continue;
      const searchable = retailerMatch ? row.retailer : [regions[region],row.retailer,row.server,row.cloud,monitorRegions[serverKey(row)]||gcpZones[serverKey(row)]].join(' ');
      if (query && !searchable.toLowerCase().includes(query)) continue;
      const retailerKey = JSON.stringify([region,row.retailer]);
      if (!retailers.has(retailerKey)) retailers.set(retailerKey,{region, name:row.retailer, servers:new Map()});
      const {servers} = retailers.get(retailerKey);
      const key = scheduleKey(row);
      if (!servers.has(key)) servers.set(key,[]);
      servers.get(key).push(row);
    }
  }
  let prev='', html='';
  for (const {region:code,name,servers} of retailers.values()) {
    const meta = regionMeta[code];
    if (prev!==code) {
      html+='<div class="country"><span class="flag" aria-hidden="true">'+countryFlag(meta.countryCode)+'</span><strong>'+esc(meta.country)+'</strong><span class="country-code">'+esc(code)+'</span></div>';
      prev=code;
    }
    html+='<article class="item" aria-label="'+esc(name)+'">'+
      Array.from(servers.values(),serverRow).join('')+'</article>';
  }
  $('dx-result').innerHTML = html || '<div class="empty">일치하는 서버가 없습니다. <button type="button" id="reset-filter">필터 초기화</button></div>';
  $('dx-count').textContent = '국가별 리테일러 '+retailers.size+'개';
}
function selectArea(region) {
  $('dx-find').value=''; $('dx-type').value=''; showMonitor(region);
}
function message(value='',tone='') {
  $('dx-msg').textContent=value;
  $('dx-msg').className='message '+tone;
}
function toggleMenu(show,provider='aws') {
  for(const cloud of ['aws','gcp']){
    const opened=show && provider===cloud;
    $(cloud+'-menu').hidden=!opened;
    $(cloud+'-connected').setAttribute('aria-expanded',String(opened));
  }
}
for(const cloud of ['aws','gcp']){
  $(cloud+'-connected').onclick=()=>toggleMenu($(cloud+'-menu').hidden,cloud);
}
// <connection-script>
let revision=0;
let firstSession=true;
function applyView(view) {
  clearTimeout(timer);
  restoring=!!view.restoring;
  if(view.gcp)gcpView=view.gcp;
  connected=!!view.connected;
  lastSync=view.checked_at||0;
  realStates=connected?view.servers:{};
  if(!connected && !$('aws-menu').hidden)toggleMenu(false);
  draw();
  if(restoring)timer=setTimeout(restoreView,800);
  else if([...Object.values(realStates),...Object.values(gcpView.servers||{})].some(e=>e.watching))timer=setTimeout(restoreView,1800);
  else if(view.expires_at)timer=setTimeout(restoreView,Math.max(1000,view.expires_at*1000-Date.now()+100));
}
async function restoreView() {
  // Returning from another page restores the last snapshot.
  if(loginBusy||gcpBusy||inFlight.size)return;
  const version=++revision;
  const awsWasWatching=Object.values(realStates).some(e=>e.watching);
  try {
    const view=await request('session');
    if(version!==revision)return;
    const errors=Object.entries(view.restore_errors||{});
    if(!view.restoring && errors.length) message(errors.map(([key,msg])=>key.toUpperCase()+' · '+msg).join(' '),'warn');
    else if(!view.restoring && connected && !view.connected) message(webMode?'AWS 연결이 해제되었습니다.':'AWS에 다시 로그인해 주세요.');
    else if(restoring && !view.restoring) message();
    applyView(view);
    if(webMode && awsWasWatching && view.connected && !view.restore_errors?.aws &&
       !Object.values(realStates).some(e=>e.watching)) await webConnection('aws');
    if(firstSession && !restoring){
      firstSession=false;
      if(webMode && view.connected && !awsWasWatching && !Object.values(realStates).some(e=>e.watching)){
        await webConnection('aws');
      }
      if(view.gcp_auto_connect && !gcpView.connected && !view.restore_errors?.gcp){
        if(webMode)await webConnection('gcp');
        else await loginGcp(false);
      }
    }
  } catch {
    if(version!==revision)return;
    applyView({gcp:{}});
    message(webMode?'DX 연결이 끊어졌습니다. 페이지를 다시 열어 주세요.':'로컬 DX 프로그램에 연결할 수 없습니다. 프로그램을 다시 열어 주세요.','error');
  }
}
document.addEventListener('click',event=>{if(!event.target.closest('.login'))toggleMenu(false);});
document.addEventListener('keydown',event=>{if(event.key==='Escape')toggleMenu(false);});
$('dx-find').oninput=$('dx-type').onchange=draw;

// Honor an existing per-VM preference without opening an account dialog.
function gcpRdpUser(key) {
  const scope='local';
  try{
    const name=localStorage.getItem('dx-gcp-rdp-v1:'+scope+':'+gcpZones[key]+':'+key);
    if(name && name.length<=256 && !/[:\p{C}\p{Zl}\p{Zp}]/u.test(name))return name;
  }catch{}
  return 'Administrator';
}
async function perform(row,action) {
  if(!canControl(row,action))return;
  const entry=current(row), key=serverKey(row);
  ++revision;
  inFlight.set(key,action);message();draw();
  let remoteOpened=false;
  try{
    const google=row.cloud==='GCP';
    const result=await request(google?'gcp/control':'control',{key,action,region:entry.region,confirmed:true});
    if(result.password_required && action==='rdp'){
      promptPassword(row,true);
      remoteOpened=true;
    }else if(!result.ok)message(result.message,'error');
    if(result.ok && action==='rdp'){
      remoteOpened=webMode;
      message(result.message);
    }
    if(result.ok && result.state){
      const states=google?gcpView.servers:realStates;
      for(const k of result.keys||[key]){
        if(states?.[k]) Object.assign(states[k],{state:result.state,watching:true,control:false});
      }
    }
  }catch{message('요청 결과를 확인하지 못했습니다. 다시 연결해 주세요.','error');}
  finally{
    inFlight.delete(key);
    if(remoteOpened){
      draw();
      if([...Object.values(realStates),...Object.values(gcpView.servers||{})].some(e=>e.watching)){
        clearTimeout(timer);
        timer=setTimeout(restoreView,1800);
      }
    }else await restoreView();
  }
}
$('dx-result').onclick=event=>{
  if(event.target.id==='reset-filter'){selectArea(area);return;}
  const button=event.target.closest('button[data-act]');
  if(!button||button.disabled)return;
  const {key,act}=button.dataset;
  const items=rows.filter(r=>['AWS','GCP'].includes(r.cloud) && serverKey(r)===key);
  if(!items.length||!canControl(items[0],act))return;
  if(act==='password'){
    promptPassword(items[0],false); return;
  }
  if(act!=='stop'){perform(items[0],act);return;}
  pendingStop=items[0];
  const entry=current(pendingStop);
  $('stop-title').textContent=pendingStop.cloud+' 서버를 중지할까요?';
  $('stop-name').textContent=pendingStop.server+' · '+entry.region;
  $('stop-scope').textContent=[...new Set(items.map(r=>r.retailer+' '+r.product))].join(', ');
  $('stop-dialog').showModal();
};
let pendingPassword=null;
function promptPassword(row,connect){
  pendingPassword={row,connect};
  $('rdp-password-name').textContent=row.server;
  $('rdp-password-save').textContent=connect?'인증 후 접속':'인증 후 저장';
  $('rdp-password').value=''; $('rdp-password-error').textContent='';
  $('rdp-password-dialog').showModal();
}
$('rdp-password-cancel').onclick=()=>$('rdp-password-dialog').close();
$('rdp-password-dialog').onclose=()=>{pendingPassword=null; $('rdp-password').value='';};
$('rdp-password-form').onsubmit=async event=>{
  event.preventDefault();
  if(!pendingPassword || $('rdp-password-save').disabled)return;
  const {row,connect}=pendingPassword;
  if(!canControl(row,'password'))return;
  const entry=current(row), key=serverKey(row), save=$('rdp-password-save');
  const password=$('rdp-password').value;
  $('rdp-password').value='';
  save.disabled=true; $('rdp-password-error').textContent='';
  try{
    const result=await request(row.cloud==='GCP'?'gcp/control':'control',
      {key,action:connect?'rdp':'password',region:entry.region,confirmed:true,password});
    if(!result.ok){$('rdp-password-error').textContent=result.message;return;}
    $('rdp-password-dialog').close(); message('접속 암호를 저장했습니다.');
  }catch{$('rdp-password-error').textContent='암호를 저장하지 못했습니다. 다시 시도해 주세요.';}
  finally{save.disabled=false;}
};
$('dx-result').onchange=event=>{
  const input=event.target.closest('input[data-select]');
  if(!input)return;
  if(input.checked)selectedServers.add(input.dataset.select);else selectedServers.delete(input.dataset.select);
  draw();
};
$('bulk-clear').onclick=()=>{selectedServers.clear();draw();};
for(const action of ['start','stop']) $('bulk-'+action).onclick=()=>{
  const chosen=[...selectedServers].map(key=>rows.find(row=>serverKey(row)===key)).filter(Boolean);
  if(!chosen.length || !chosen.every(row=>canControl(row,action)))return;
  bulkAction=action;
  $('bulk-title').textContent='서버 '+chosen.length+'대를 '+(action==='start'?'시작':'중지')+'할까요?';
  $('bulk-list').innerHTML=chosen.map(row=>{
    const retailers=[...new Set(rows.filter(item=>serverKey(item)===serverKey(row)).map(item=>item.retailer))];
    return '<li><strong>'+esc(regionMeta[row.region]?.country||row.region)+' · '+esc(row.server)+'</strong><span>'+esc(retailers.join(', '))+'</span></li>';
  }).join('');
  $('bulk-warning').hidden=action!=='stop';
  $('bulk-confirm').className=action==='stop'?'danger':'strong';
  $('bulk-confirm').textContent=action==='stop'?'중지하기':'시작하기';
  $('bulk-dialog').showModal();
};
$('bulk-cancel').onclick=()=>$('bulk-dialog').close();
$('bulk-confirm').onclick=async()=>{
  const action=bulkAction;
  const chosen=[...selectedServers].map(key=>rows.find(row=>serverKey(row)===key)).filter(Boolean);
  $('bulk-dialog').close();
  if(!action || !chosen.length || !chosen.every(row=>canControl(row,action)))return;
  bulkBusy=true;
  const results=[];
  for(const row of chosen)inFlight.set(serverKey(row),'bulk');
  draw();
  for(const row of chosen){
    const key=serverKey(row), google=row.cloud==='GCP', entry=current(row);
    inFlight.set(key,action);draw();
    try{
      const result=await request(google?'gcp/control':'control',{key,action,region:entry.region,confirmed:true});
      if(result.ok && result.state){
        const states=google?gcpView.servers:realStates;
        for(const k of result.keys||[key]) if(states?.[k])Object.assign(states[k],{state:result.state,watching:true,control:false});
        results.push({name:row.server, text:'요청됨'});
      }else results.push({name:row.server, text:result.message||'요청 실패'});
    }catch{results.push({name:row.server,text:'응답을 확인하지 못했습니다'});}
    inFlight.delete(key);
  }
  selectedServers.clear();bulkBusy=false;
  await restoreView();
  $('bulk-result').innerHTML=results.map(item=>'<div><strong>'+esc(item.name)+'</strong> · '+esc(item.text)+'</div>').join('');
  $('bulk-result').hidden=false;
  draw();
};
$('stop-cancel').onclick=()=>$('stop-dialog').close();
$('confirm-stop').onclick=()=>{
  $('stop-dialog').close();
  if(pendingStop)perform(pendingStop,'stop');
};
$('stop-dialog').onclose=()=>{pendingStop=null;};
initEditor();
restoreView();
window.addEventListener('pageshow',event=>{if(event.persisted)restoreView();});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)restoreView();});
