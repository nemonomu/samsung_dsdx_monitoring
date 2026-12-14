async function request(path,body) {
  const options={cache:'no-store'};
  if(path==='gcp/control' && body?.action==='rdp'){
    body={...body,windows_user:gcpRdpUser(body.key)};
  }
  if(body!==undefined) Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const response=await fetch('/api/'+path,options);
  if(!response.ok) throw new Error('Local request failed');
  return response.json();
}

function settings(afterLogin) {
  toggleMenu(false);
  loginAfterSettings=afterLogin;
  $('connection-form').reset();
  $('connection-error').textContent='';
  $('connection-save').textContent=afterLogin?'저장하고 로그인':'저장';
  $('connection-dialog').showModal();
}
async function waitForLogin(prefix='',options={}) {
  const launch=await request(prefix+'login',options);
  message(launch.message);
  if(!launch.ok)return false;
  if(prefix==='gcp/'){gcpView={};draw();}
  for(let i=0;i<180;i++){
    await new Promise(resolve=>setTimeout(resolve,2000));
    const {progress}=await request(prefix+'login-progress');
    if(progress==='complete')return true;
    if(progress!=='waiting')break;
  }
  message((prefix?'GCP':'AWS')+' 로그인이 완료되지 않았습니다. 로그인 창을 확인해 주세요.','warn');
  return false;
}
async function loginGcp(interactive=true,account='') {
  if(gcpBusy)return;
  ++revision;
  const keys=[...new Set(rows.filter(r=>r.cloud==='GCP').map(serverKey).filter(k=>gcpZones[k]))];
  if(!keys.length){message('등록된 GCP 서버가 없습니다.','warn');return;}
  gcpBusy=true;toggleMenu(false);draw();
  message('등록된 GCP 서버를 확인하고 있습니다.');
  try{
    if(account && !await waitForLogin('gcp/',{account}))return;
    let data=await request('gcp/status',{keys});
    if(!account && data.code==='LOGIN_REQUIRED'){
      gcpView=data;draw();
      if(!interactive){
        message('Google 인증이 필요합니다. GCP 로그인을 눌러 주세요.','warn');
        return;
      }
      if(!await waitForLogin('gcp/'))return;
      message('등록된 GCP 서버를 확인하고 있습니다.');
      data=await request('gcp/status',{keys});
    }
    gcpView=data;
    message(data.resume_warning||data.message||'',data.ok?'warn':'error');
  }catch{
    gcpView={};
    message('로컬 DX 프로그램과 GCP 연결을 확인해 주세요.','error');
  }finally{gcpBusy=false;draw();}
}
async function login() {
  if(loginBusy)return;
  ++revision;
  loginBusy=true;toggleMenu(false);draw();
  try {
    const info=await request('connection-settings');
    if(!info.configured){settings(true);return;}
    const targets=screenTargets();
    if(!targets.length){message('등록된 AWS 서버가 없습니다.','warn');return;}
    message('AWS 서버를 확인하고 있습니다.');
    let data=await request('status',{targets});
    if(!data.ok && ['LOGIN_REQUIRED','ACCOUNT_MISMATCH'].includes(data.code)){
      applyView({});
      if(!await waitForLogin())return;
      message('등록된 AWS 서버를 확인하고 있습니다.');
      data=await request('status',{targets});
    }
    applyView(data);
    if(!data.ok){message(data.message,'error');return;}
    const missing=targets.filter(t=>!data.servers?.[t.key]?.aws_name).length;
    message(data.resume_warning||(missing?'등록된 서버 중 '+missing+'대의 상태를 확인하지 못했습니다.':''),'warn');
  }catch{
    applyView({});
    message('로컬 DX 연결을 확인해 주세요.','error');
  }finally{loginBusy=false;draw();}
}
async function disconnect() {
  ++revision;
  toggleMenu(false);
  try{applyView(await request('logout',{}));message('DX에서 로그아웃했습니다. AWS CLI 로그인은 유지됩니다.');}
  catch{applyView({});message('DX 연결 종료를 확인하지 못했습니다.','error');}
}
$('connection-form').onsubmit=async event=>{
  event.preventDefault();
  $('connection-save').disabled=true;
  try{
    const data=await request('connection-settings',{account_id:$('aws-account').value.trim()});
    if(!data.ok){$('connection-error').textContent=data.message;return;}
    $('connection-dialog').close();
    ++revision;applyView({});message();
    if(loginAfterSettings)await login();
  }catch{$('connection-error').textContent='설정을 저장하지 못했습니다. 로컬 DX 연결을 확인해 주세요.';}
  finally{$('connection-save').disabled=false;}
};
$('connection-cancel').onclick=()=>$('connection-dialog').close();
$('connection-dialog').onclose=()=>$('connection-form').reset();
$('connection-settings').onclick=$('aws-settings').onclick=()=>settings(false);
$('aws-login').onclick=$('aws-reload').onclick=login;
$('aws-logout').onclick=disconnect;
$('gcp-login').onclick=$('gcp-reload').onclick=()=>loginGcp();
$('gcp-logout').onclick=async()=>{
  if(gcpBusy)return;
  ++revision;
  toggleMenu(false);
  gcpBusy=true;draw();
  try{
    gcpView=await request('gcp/logout',{});
    message('DX의 GCP 연결을 해제했습니다. Google Cloud CLI 로그인은 유지됩니다.');
  }catch{message('GCP 연결 해제에 실패했습니다.','error');}
  finally{gcpBusy=false;draw();}
};
function openGcpSettings(){
  toggleMenu(false);
  $('gcp-form').reset();
  $('gcp-dialog').showModal();
}
$('gcp-settings').onclick=$('gcp-connection-settings').onclick=openGcpSettings;
$('gcp-cancel').onclick=()=>$('gcp-dialog').close();
$('gcp-dialog').onclose=()=>$('gcp-form').reset();
$('gcp-form').onsubmit=async event=>{
  event.preventDefault();
  if(gcpBusy)return;
  const account=$('gcp-account').value.trim();
  $('gcp-dialog').close();
  await loginGcp(true,account);
};
