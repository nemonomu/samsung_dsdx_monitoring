// The desktop launcher verifies the signature before asking Windows to connect.
$('dx-console').append($('remote-help'),$('remote-next'));
$('open-editor').before($('remote-info'));
$('remote-info').onclick=()=>$('remote-help').showModal();
$('remote-close').onclick=()=>$('remote-help').close();

// Browsers do not report whether Windows handled the link. Offer a direct
// user click as well, then discard the short-lived link without retrying it.
let retryTimer;
function closeRemoteHelp(){
  clearTimeout(retryTimer);
  $('remote-next').hidden=true;
  $('remote-retry').hidden=true;
  $('remote-retry').removeAttribute('href');
}
$('remote-dismiss').onclick=closeRemoteHelp;
window.addEventListener('pagehide',closeRemoteHelp);

function openRemote(view,cloud,key){
  const url=view.launch_url;
  if(typeof url!=='string'||!url.startsWith('dx-monitor-rdp://connect/v1/'+cloud+'/')||
     !/^dx-monitor-rdp:\/\/connect\/v1\/(aws|gcp)\/([0-9]{1,3}\.){3}[0-9]{1,3}\/[0-9]{10}\/[A-Za-z0-9_-]{342}\/[A-Za-z0-9_-]{342}$/.test(url)){
    return {ok:false,message:'원격 접속 링크를 확인할 수 없습니다. 페이지를 새로고침해 주세요.'};
  }
  closeRemoteHelp();
  const link=$('remote-retry');
  link.href=url;
  link.title=cloud.toUpperCase()+' · '+JSON.parse(key).pop();
  link.hidden=false;
  $('remote-next').hidden=false;
  retryTimer=setTimeout(closeRemoteHelp,60000);
  link.click();
  return {ok:true,message:''};
}

// Use the website session and CSRF token. Cloud accounts are configured on the host.
async function request(path,body) {
  const root=$('dx-web');
  const options={cache:'no-store',mode:'same-origin',redirect:'error'};
  if(body!==undefined){
    options.method='POST';
    options.headers={'Content-Type':'application/json',
      'X-CSRFToken':root.querySelector('[name=csrfmiddlewaretoken]').value};
    options.body=JSON.stringify(body);
  }
  if(path==='control')path='aws/control';
  if(body?.action || path.endsWith('/logout'))closeRemoteHelp();
  const response=await fetch(root.dataset.api+path+'/',options);
  if(!response.ok)throw new Error('DX request failed');
  const view=await response.json();
  if(view.ok && body?.action==='rdp')return openRemote(view,path.split('/')[0],body.key);
  if(path!=='session')return view;
  // Poll only a transition started in this DX session.
  for(const cloud of ['aws','gcp']){
    const part=cloud==='aws'?view:view.gcp;
    if(!Object.values(part.servers||{}).some(row=>row.watching))continue;
    const update=await request(cloud+'/progress',{});
    if(!update.ok){
      view.restore_errors??={};
      view.restore_errors[cloud]=update.message;
    }
    if(cloud==='aws')Object.assign(view,update);
    else view.gcp=update;
  }
  return view;
}

async function webConnection(cloud,disconnect=false) {
  if(loginBusy||gcpBusy||inFlight.size)return;
  ++revision;
  const google=cloud==='gcp';
  const keys=google?[...new Set(rows.filter(r=>r.cloud==='GCP').map(serverKey).filter(k=>gcpZones[k]))]
                   :screenTargets().map(t=>t.key);
  if(!disconnect && !keys.length){message('등록된 서버가 없습니다.','warn');return;}
  toggleMenu(false);
  if(google)gcpBusy=true;else loginBusy=true;
  draw();
  message(disconnect?'연결을 해제하고 있습니다.':cloud.toUpperCase()+' 서버를 확인하고 있습니다.');
  try{
    const data=await request(cloud+(disconnect?'/logout':'/status'),disconnect?{}:{keys});
    if(google)gcpView=data;else applyView(data);
    const missing=Object.values(data.servers||{}).filter(row=>['not_found','unknown','ambiguous','denied','service_auth','lookup_failed'].includes(row.state)).length;
    if(!data.ok)message(data.message,'error');
    else if(missing)message('등록된 서버 중 '+missing+'대의 상태를 확인하지 못했습니다.','warn');
    else message(disconnect?cloud.toUpperCase()+' 연결을 해제했습니다.':'');
  }catch{
    if(google)gcpView={};else applyView({});
    message('홈페이지 연결을 확인한 후 다시 시도해 주세요.','error');
  }finally{
    loginBusy=gcpBusy=false;
    draw();
    if([...Object.values(realStates),...Object.values(gcpView.servers||{})].some(e=>e.watching)){
      clearTimeout(timer);
      timer=setTimeout(restoreView,1800);
    }
  }
}
for(const cloud of ['aws','gcp']){
  $(cloud+'-login').onclick=$(cloud+'-reload').onclick=()=>webConnection(cloud);
  $(cloud+'-logout').onclick=()=>webConnection(cloud,true);
}
