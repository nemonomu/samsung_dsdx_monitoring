// Open the tab in the click handler, before the cloud lookup loses user activation.
async function openRemote(send, aws) {
  if(location.protocol!=='https:')return {ok:false,message:'HTTPS로 홈페이지를 다시 열어 주세요.'};
  const tab=window.open('','_blank');
  if(!tab)return {ok:false,message:'이 사이트의 팝업을 허용한 뒤 다시 접속해 주세요.'};
  let opened=false;
  const controller=new AbortController();
  const deadline=Date.now()+90000;
  const timeout=aws?setTimeout(()=>controller.abort(),90000):null;
  const expired={ok:false,message:'90초 동안 원격 접속 준비가 끝나지 않았습니다. 잠시 후 다시 접속해 주세요.'};
  try{
    tab.opener=null;
    tab.document.title='DX 원격 데스크톱';
    tab.document.body.textContent='서버를 확인하고 있습니다…';
    let view=await send(controller.signal);
    while(aws && view.rdp_pending && !tab.closed){
      const left=deadline-Date.now();
      if(left<=0)return expired;
      tab.document.body.textContent=view.message+' 5초마다 다시 확인합니다. 남은 시간 '+Math.ceil(left/1000)+'초. 탭을 닫으면 취소됩니다.';
      await new Promise(resolve=>setTimeout(resolve,Math.min(5000,left)));
      if(tab.closed)break;
      if(Date.now()>=deadline)return expired;
      view=await send(controller.signal);
    }
    if(tab.closed)return {ok:false,message:'원격 접속을 취소했습니다.'};
    if(aws && Date.now()>=deadline)return expired;
    if(!view.ok)return view;
    if(typeof view.launch_url!=='string'||!/^\/guacamole\/#\/\?data=[A-Za-z0-9%]+$/.test(view.launch_url)){
      return {ok:false,message:'원격 접속 주소를 확인할 수 없습니다.'};
    }
    if(!tab.closed){
      tab.location.replace(view.launch_url);
      opened=true;
    }
    return {ok:true,message:''};
  }catch{
    if(controller.signal.aborted)return expired;
    return {ok:false,message:'서버에 접속할 수 없습니다. DX 로그인과 연결 상태를 확인해 주세요.'};
  }finally{
    clearTimeout(timeout);
    if(!opened&&!tab.closed)tab.close();
  }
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
  const send=async signal=>{
    const response=await fetch(root.dataset.api+path+'/',{...options,signal});
    if(!response.ok)throw new Error('DX request failed');
    return response.json();
  };
  if(body?.action==='rdp')return openRemote(send,path==='aws/control');
  const view=await send();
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
