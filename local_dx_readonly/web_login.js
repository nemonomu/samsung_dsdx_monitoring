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
  const response=await fetch(root.dataset.api+path+'/',options);
  if(!response.ok)throw new Error('DX request failed');
  if(body?.action==='rdp' && response.headers.get('Content-Type')==='application/x-rdp'){
    const file=document.createElement('a');
    let blob=await response.blob();
    const name=path==='gcp/control'?gcpRdpUser(body.key):'';
    if(name){
      // Append one UTF-16LE line to the server's RDP file, entirely in the browser.
      const line='username:s:'+name+'\r\n';
      const bytes=new DataView(new ArrayBuffer(line.length*2));
      for(let i=0;i<line.length;i++)bytes.setUint16(i*2,line.charCodeAt(i),true);
      blob=new Blob([blob,bytes],{type:'application/x-rdp'});
    }
    file.href=URL.createObjectURL(blob);
    file.download=path.startsWith('gcp/')?'DX-gcp.rdp':'DX-aws.rdp';
    document.body.appendChild(file);
    file.click();
    file.remove();
    setTimeout(()=>URL.revokeObjectURL(file.href),30000);
    return {ok:true,message:'다운로드한 RDP 파일을 열고 Windows 보안 창의 암호 칸에 붙여넣은 뒤 Enter를 누르세요.'};
  }
  const view=await response.json();
  if(path!=='session')return view;
  // Poll only a transition started in this DX session. Initial GCP connection is handled separately.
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
