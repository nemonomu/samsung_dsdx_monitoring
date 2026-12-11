"""Create a local read-only view from the user's selected desktop mockup."""
import re
from pathlib import Path

source = Path.home() / 'OneDrive' / 'Desktop' / 'DX_리테일러별_서버_시안.html'
target = Path(__file__).resolve().parent / 'index.html'
html = source.read_text(encoding='utf-8')

def replace_once(old, new):
    global html
    if html.count(old) != 1:
        raise RuntimeError('선택한 시안의 형식이 달라 화면을 만들 수 없습니다.')
    html = html.replace(old, new, 1)

html = html.replace('화면 시안', '내 PC 전용')
replace_once("add('SEDA','Magalu','TV,REF,LDY','GCP','magalu / magalu v2','','서버별 제품 연결 확인 필요');",
             "add('SEDA','Magalu','TV,REF,LDY','GCP','dx-seda-magalu-v2','','기존 Magalu 서버와 제품별 연결 확인 필요');")
replace_once("add('SEDA','Casas Bahia','TV,REF,LDY','GCP','casasbahia','','');",
             "add('SEDA','Casas Bahia','TV,REF,LDY','GCP','dx-seda-casas-bahia-cj','','제품별 서버 연결 확인 필요');")
replace_once("add('SIEL','Flipkart','TV','GCP','fpkt-tv','','');",
             "add('SIEL','Flipkart','TV','GCP','dx-siel-fpkt-tv','','TV · REF · LDY 공용');")
replace_once("add('SIEL','Flipkart','REF,LDY','GCP','','','서버 이름 확인 필요');",
             "add('SIEL','Flipkart','REF,LDY','GCP','dx-siel-fpkt-tv','','TV · REF · LDY 공용');")
replace_once("add('SEIB','MediaMarkt','TV,REF','AWS','dx_seib_mmkt_tv,ref','00:50 ~ 06:00','MediaMarkt TV / REF · 일정 연결 확인 필요');",
             "add('SEIB','MediaMarkt','TV,REF','AWS','dx_seib_mmkt_tv,ref','00:50 ~ 06:00','TV · REF · LDY · DRYER 공용');")
replace_once("add('SEIB','MediaMarkt','LDY,DRYER','AWS','','','MediaMarkt LDY / DRYER 서버 확인 필요');",
             "add('SEIB','MediaMarkt','LDY,DRYER','AWS','dx_seib_mmkt_tv,ref','00:50 ~ 06:00','TV · REF · LDY · DRYER 공용');")
replace_once("add('SEIB','Carrefour','TV','AWS','','','TV 서버 확인 필요');",
             "add('SEIB','Carrefour','TV','AWS','seib_ldy,dryer (Carrefour)','00:50 ~ 06:00','TV · LDY · DRYER 공용');")
replace_once("add('SEIB','Carrefour','LDY,DRYER','AWS','seib_ldy,dryer (Carrefour)','00:50 ~ 06:00','Carrefour LDY / DRYER · 일정 연결 확인 필요');",
             "add('SEIB','Carrefour','LDY,DRYER','AWS','seib_ldy,dryer (Carrefour)','00:50 ~ 06:00','TV · LDY · DRYER 공용');")
replace_once('실제 AWS에 연결되지 않은 시안', 'AWS 읽기 전용 연결')
replace_once('<strong style="font-size:18px;margin-top:9px">확인 전</strong>',
             '<strong id="connection-label" style="font-size:18px;margin-top:9px">연결 전</strong>')
replace_once('</style>', '''
.readonly-notice{background:#edf6ff;border:1px solid #cce1f6;color:#194c79;padding:14px 16px;border-radius:9px;margin-bottom:18px}
.status-button{border:0;background:#2563eb;color:#fff;padding:8px 14px;border-radius:7px;cursor:pointer;font-weight:600}
.status-button:disabled{opacity:.6;cursor:default}
.hero{background:linear-gradient(112deg,#19335a 0%,#1b5260 100%)}
.login-button{border:0;background:#137b73;color:#fff;padding:9px 15px;border-radius:7px;cursor:pointer;font-weight:700}
.connection-settings-button{border:0;background:transparent;color:#41647b;padding:9px 12px;cursor:pointer;font-weight:600}
.schedule-button{border:0;background:#edf5fb;color:#285c7c;padding:5px 10px;border-radius:6px;cursor:pointer;margin-left:8px;font-size:12px;font-weight:600}
.auto-label{display:flex;align-items:center;gap:5px;font-size:12px;color:#53667a;margin-right:8px}
.schedule-dialog{width:min(440px,calc(100vw - 36px));border:0;border-radius:14px;padding:24px;box-shadow:0 20px 60px #0f172a40}
.schedule-dialog::backdrop{background:#0f172a66}
.schedule-dialog h3{margin:0 0 8px;color:#17395a;font-size:19px}
.schedule-dialog p{color:#52677e;font-size:13px;margin:8px 0 16px}
.schedule-dialog label{display:block;color:#405872;font-size:13px;font-weight:600;margin-top:12px}
.schedule-dialog input,.schedule-dialog select{display:block;width:100%;padding:9px;margin-top:5px;border:1px solid #cbd5e1;border-radius:7px;font:inherit}
.schedule-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:20px}
.schedule-actions button{border:0;border-radius:7px;padding:9px 14px;cursor:pointer;font-weight:600}
.schedule-actions .primary{background:#137b73;color:white}.schedule-actions .secondary{background:#eef3f8;color:#31526d}
.schedule-warning{border-radius:8px;background:#eff8f7;padding:10px 12px}
.schedule-error{color:#b42318!important;margin:8px 0 0!important;min-height:18px}
.readonly-state{display:inline-block;border-radius:999px;padding:3px 9px;background:#edf2f7;color:#53667a;font-size:12px;font-weight:600}
.readonly-state.running{background:#dcfce7;color:#16803d}.readonly-state.stopped{background:#fee2e2;color:#b42318}
.stats{grid-template-columns:repeat(5,minmax(0,1fr))}
@media(max-width:1100px){.stats{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:650px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
''' + (target.parent / 'edit_mode.css').read_text(encoding='utf-8') + '</style>')
html, count = re.subn(r'<div class="notice">.*?</div><div class="box">',
    '<div class="readonly-notice" id="connection-message" role="status">AWS 로그인은 공식 로그인 창에서 직접 진행합니다. 시간 편집은 이 PC에만 저장됩니다.</div><div class="box">', html, count=1)
if count != 1:
    raise RuntimeError('안내 영역을 찾을 수 없습니다.')
replace_once('<div class="legend"><span class="badge running">● 실행 중</span> 표시 예시</div>',
             '<div class="legend"><button class="connection-settings-button" id="connection-settings" type="button">연결 설정</button><button class="login-button" id="aws-login" type="button">AWS 로그인</button></div>')
replace_once('<td><span class="badge">확인 전</span></td><td>\'+btn',
             '<td>\'+statusBadge(x)+\'</td><td>\'+btn')
html, count = re.subn(r"btn=x\.cloud===.*?;return '<tr>",
    "btn='<button class=\"btn\" disabled>읽기 전용</button>';return '<tr>", html, count=1)
if count != 1:
    raise RuntimeError('제어 버튼 영역을 찾을 수 없습니다.')
replace_once('<details class="retailer"\'+',
             '<details class="retailer" data-key="\'+esc(region+\'|\'+first.retailer)+\'"\'+')
replace_once('(x.time?esc(x.time)+\'<span class="sub">시간대 확인 필요</span>\':\'<span class="sub">일정 확인 필요</span>\')',
             'scheduleCell(x)')
html, count = re.subn(r'<p class="foot">.*?</p></main>',
    '<p class="foot">• 이 화면과 수정한 시간은 현재 PC의 이 브라우저에만 저장됩니다.<br>• 시간 편집은 실제 AWS EventBridge 일정을 변경하지 않습니다.<br>• 실제 AWS 서버의 시작·중지 및 접속 기능은 연결되어 있지 않습니다.</p></main>', html, count=1)
if count != 1:
    raise RuntimeError('하단 안내 영역을 찾을 수 없습니다.')

html, count = re.subn(r'<div class="stats">.*?</div><div class="readonly-notice"',
    '''<div id="monitor-view"><div class="stats">
    <div class="stat"><small>AWS 전체 서버</small><strong id="summary-total">—</strong><p id="summary-scope">연결된 DX 서버 기준</p></div>
    <div class="stat"><small>AWS 실행 중</small><strong id="summary-running" class="stat-running">—</strong><p>로그인 후 확인</p></div>
    <div class="stat"><small>AWS 중지됨</small><strong id="summary-stopped" class="stat-stopped">—</strong><p>로그인 후 확인</p></div>
    <div class="stat"><small>GCP 실행 중</small><strong class="stat-running">—</strong><p>아직 연결하지 않음</p></div>
    <div class="stat"><small>GCP 중지됨</small><strong class="stat-stopped">—</strong><p>아직 연결하지 않음</p></div>
    </div><div class="readonly-notice"''', html, count=1)
if count != 1:
    raise RuntimeError('현황 영역을 찾을 수 없습니다.')
replace_once('</p></main>', '</p></div>' + (target.parent / 'edit_mode.html').read_text(encoding='utf-8') + '</main>')

replace_once('</dialog><script>', '''</dialog>
<dialog id="schedule-dialog" class="schedule-dialog" aria-labelledby="schedule-title">
 <h3 id="schedule-title">시작·중지 시간 편집</h3>
 <p id="schedule-target"></p>
 <p class="schedule-warning">내 PC 화면에만 저장됩니다. AWS EventBridge의 실제 일정은 변경되지 않습니다.</p>
 <form id="schedule-form">
  <label>시작 시간<input id="schedule-start" type="time" required></label>
  <label>중지 시간<input id="schedule-stop" type="time" required></label>
  <label>시간 기준 (선택)<select id="schedule-zone"><option value="">선택 안 함</option><option value="Asia/Seoul">한국 시간 (KST)</option><option value="UTC">UTC</option><option value="local">서버 현지 시간</option></select></label>
  <p id="schedule-error" class="schedule-error" role="alert"></p>
  <div class="schedule-actions"><button class="secondary" id="schedule-reset" type="button">원래대로</button><button class="secondary" id="schedule-cancel" type="button">취소</button><button class="primary" type="submit">저장</button></div>
 </form>
</dialog>
<dialog id="connection-dialog" class="schedule-dialog" aria-labelledby="connection-title">
 <h3 id="connection-title">AWS 조회 연결 설정</h3>
 <p>DX 서버가 있는 AWS 계정 번호를 입력해 주세요.</p>
 <p class="schedule-warning">계정 번호는 이 PC에 저장됩니다. 아이디와 비밀번호는 AWS 공식 로그인 창에 직접 입력해 주세요.</p>
 <form id="connection-form" autocomplete="off">
  <label>AWS 계정 번호<input id="aws-account" type="password" inputmode="numeric" pattern="[0-9]{12}" maxlength="12" autocomplete="off" spellcheck="false" required></label>
  <p>이 화면은 서버 상태만 조회합니다.</p>
  <p id="connection-error" class="schedule-error" role="alert"></p>
  <div class="schedule-actions"><button class="secondary" id="connection-cancel" type="button">취소</button><button class="primary" id="connection-save" type="submit">저장</button></div>
 </form>
</dialog><script>''')

frontend = '''
let realStates = {};
let loginAfterSettings = false;
const scheduleStorageKey = 'dx-local-schedule-v1';
let schedules = {};
let editedRow = null;
try { schedules = JSON.parse(localStorage.getItem(scheduleStorageKey) || '{}') || {}; } catch (error) { schedules = {}; }
function scheduleKey(row) { return JSON.stringify([row.region, row.cloud, row.server]); }
function scheduleCell(row) {
  const value = row.server ? schedules[scheduleKey(row)] : null;
  const time = value && value.start && value.stop ? value.start+' ~ '+value.stop : row.time;
  const label = time ? esc(time) : '<span class="sub">일정 없음</span>';
  return label;
}
function openSchedule(row) {
  editedRow = row;
  const value = schedules[scheduleKey(row)] || {};
  const existing = (row.time || '').match(/(\\d{2}:\\d{2})\\s*~\\s*(\\d{2}:\\d{2})/);
  $('schedule-target').textContent = row.retailer+' · '+row.server+' (공유 서버의 표시 시간은 함께 변경됩니다)';
  $('schedule-start').value = value.start || (existing ? existing[1] : '');
  $('schedule-stop').value = value.stop || (existing ? existing[2] : '');
  $('schedule-zone').value = value.zone || '';
  $('schedule-error').textContent = '';
  $('schedule-dialog').showModal();
}
function saveSchedules() {
  try { localStorage.setItem(scheduleStorageKey, JSON.stringify(schedules)); return true; }
  catch (error) { $('schedule-error').textContent = '이 브라우저에 시간을 저장하지 못했습니다.'; return false; }
}
function statusBadge(row) {
  if (row.cloud === 'GCP') return '<span class="readonly-state">적용 전</span>';
  if (!row.server) return '<span class="readonly-state">서버 확인 필요</span>';
  const entry = realStates[row.server];
  if (!entry) return '<span class="readonly-state">확인 전</span>';
  const labels = {running:'● 실행 중', stopped:'● 중지됨', pending:'● 시작 중', stopping:'● 중지 중',
                  terminated:'종료됨', shutting-down:'종료 중', not_found:'서버를 찾지 못함',
                  ambiguous:'이름 중복 확인 필요', unknown:'상태 확인 필요'};
  const state = entry.state;
  return '<span class="readonly-state '+(state === 'running' ? 'running' : state === 'stopped' ? 'stopped' : '')+'">'+esc(labels[state] || '상태 확인 필요')+'</span>';
}
function drawPreservingOpen() {
  const opened = [...document.querySelectorAll('details.retailer[open]')].map(item => item.dataset.key);
  draw();
  document.querySelectorAll('details.retailer').forEach(item => {item.open = opened.includes(item.dataset.key);});
}
function clearConnectedStatus() {
  realStates = {};
  ['summary-total','summary-running','summary-stopped'].forEach(id => { $(id).textContent='—'; });
  $('summary-scope').textContent='연결된 DX 서버 기준';
  drawPreservingOpen();
}
function openConnectionSettings(startLogin) {
  loginAfterSettings = startLogin;
  $('connection-form').reset();
  $('connection-error').textContent='';
  $('connection-save').textContent=startLogin ? '저장하고 로그인' : '저장';
  $('connection-dialog').showModal();
}
async function showConnectedStatus() {
  try {
    const response=await fetch('/api/status',{cache:'no-store'});
    const data=await response.json();
    if(!data.ok){ clearConnectedStatus(); $('connection-message').textContent=data.message; return data; }
    realStates=data.servers;
    const values=Object.values(realStates);
    const matched=values.filter(item=>['running','stopped','pending','stopping'].includes(item.state));
    $('summary-total').textContent=String(matched.length);
    $('summary-running').textContent=String(matched.filter(item=>item.state==='running').length);
    $('summary-stopped').textContent=String(matched.filter(item=>item.state==='stopped').length);
    $('summary-scope').textContent='등록 대상 '+values.length+'대 중 확인';
    $('connection-message').textContent='AWS 로그인 후 등록된 DX 서버의 상태를 확인했습니다. 등록되지 않은 서버는 집계되지 않습니다.';
    drawPreservingOpen();
    return data;
  } catch(error) { clearConnectedStatus(); $('connection-message').textContent='AWS에 연결된 서버 상태를 가져오지 못했습니다.'; return {ok:false,code:'READ_FAILED'}; }
}
async function waitForLogin() {
  for(let i=0;i<180;i++){
    await new Promise(resolve=>setTimeout(resolve,2000));
    try {
      const response=await fetch('/api/login-progress',{cache:'no-store'});
      const data=await response.json();
      if(data.progress==='complete'){ await showConnectedStatus(); return; }
      if(data.progress==='failed'){ $('connection-message').textContent='AWS 로그인이 완료되지 않았습니다. 로그인 창을 확인해 주세요.'; return; }
      if(data.progress==='not_started'){ $('connection-message').textContent='로그인 프로그램이 시작되지 않았습니다. 화면을 다시 열어 주세요.'; return; }
    } catch(error){ $('connection-message').textContent='AWS 로그인 진행 상태를 확인하지 못했습니다.'; return; }
  }
  $('connection-message').textContent='AWS 로그인 대기 시간이 지났습니다. 필요한 경우 다시 로그인해 주세요.';
}
async function openAwsLogin() {
  const button = $('aws-login');
  button.disabled = true;
  try {
    const configResponse = await fetch('/api/connection-settings',{cache:'no-store'});
    if(!configResponse.ok) throw new Error('local settings unavailable');
    const settings = await configResponse.json();
    if(!settings.configured){ openConnectionSettings(true); return; }
    $('connection-message').textContent = '기존 AWS 로그인 세션을 확인하고 있습니다.';
    const existing = await showConnectedStatus();
    if(existing.ok || !['LOGIN_REQUIRED','ACCOUNT_MISMATCH'].includes(existing.code)) return;
    const response = await fetch('/api/login', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    if(!response.ok){ $('connection-message').textContent='AWS 로그인 요청이 차단됐습니다. 로컬 화면을 다시 열어 주세요. (오류 '+response.status+')'; return; }
    const data = await response.json();
    $('connection-message').textContent = data.message;
    if(data.ok) await waitForLogin();
  } catch (error) { $('connection-message').textContent = '이 PC의 로컬 프로그램에 연결하지 못했습니다. 화면을 다시 열어 주세요.'; }
  finally { button.disabled = false; }
}
'''
# Property names with hyphens must be quoted in JavaScript object literals.
frontend = frontend.replace("shutting-down:", "'shutting-down':")
replace_once('function draw(){', frontend + '\nfunction draw(){')
replace_once("$('close').onclick=()=>$('dialog').close();", 'const allCountries = ' + (target.parent / 'country_codes.json').read_text(encoding='utf-8') + ';\n' + (target.parent / 'edit_mode.js').read_text(encoding='utf-8') + "\n$('close').onclick=()=>$('dialog').close();")
replace_once("$('close').onclick=()=>$('dialog').close();draw();",
             """$('close').onclick=()=>$('dialog').close();
$('aws-login').onclick=openAwsLogin;
$('connection-settings').onclick=()=>openConnectionSettings(false);
$('connection-cancel').onclick=()=>{ $('connection-form').reset(); $('connection-dialog').close(); };
$('connection-dialog').addEventListener('close',()=>$('connection-form').reset());
$('connection-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const button=$('connection-save');
  button.disabled=true;
  $('connection-error').textContent='';
  try {
    const response=await fetch('/api/connection-settings',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({account_id:$('aws-account').value.trim()})});
    if(!response.ok) throw new Error('local settings unavailable');
    const data=await response.json();
    if(!data.ok){ $('connection-error').textContent=data.message; return; }
    const shouldLogin=loginAfterSettings;
    $('connection-form').reset();
    $('connection-dialog').close();
    clearConnectedStatus();
    $('connection-message').textContent=data.message;
    if(shouldLogin) await openAwsLogin();
  } catch(error){ $('connection-error').textContent='로컬 프로그램에 연결하지 못했습니다. 로컬 화면을 다시 열어 주세요.'; }
  finally { button.disabled=false; }
});
$('list').addEventListener('click', event => { const button=event.target.closest('button[data-edit-index]'); if(button) { const row=rows[Number(button.dataset.editIndex)]; if(row && row.cloud==='AWS' && row.server) openSchedule(row); } });
$('schedule-cancel').onclick=()=>$('schedule-dialog').close();
$('schedule-reset').onclick=()=>{ if(!editedRow)return; delete schedules[scheduleKey(editedRow)]; if(saveSchedules()){$('schedule-dialog').close();drawPreservingOpen();} };
$('schedule-form').addEventListener('submit',event=>{ event.preventDefault(); if(!editedRow)return; const start=$('schedule-start').value,stop=$('schedule-stop').value; if(!start||!stop||start===stop){$('schedule-error').textContent='서로 다른 시작 시간과 중지 시간을 입력해 주세요.';return;} schedules[scheduleKey(editedRow)]={start,stop,zone:$('schedule-zone').value}; if(saveSchedules()){$('schedule-dialog').close();drawPreservingOpen();} });
draw();initEditor();""")
target.write_text(html, encoding='utf-8', newline='')
