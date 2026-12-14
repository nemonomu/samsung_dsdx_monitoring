const catalogStorageKey = 'dx-local-infrastructure-v1';
let regionMeta = {
  SEA:{continent:'북미',country:'미국',countryCode:'US'}, SEDA:{continent:'남미',country:'브라질',countryCode:'BR'},
  SIEL:{continent:'아시아',country:'인도',countryCode:'IN'}, SEG:{continent:'유럽',country:'독일',countryCode:'DE'},
  SEM:{continent:'북미',country:'멕시코',countryCode:'MX'}, TSE:{continent:'아시아',country:'태국',countryCode:'TH'},
  SEIB:{continent:'유럽',country:'스페인',countryCode:'ES'}, SEUK:{continent:'유럽',country:'영국',countryCode:'GB'}
};
const defaultCountryCodes = Object.fromEntries(Object.entries(regionMeta).map(([key,value])=>[key,value.countryCode]));
const countryFlag = code => flagIcons[code] ? '<img class="flag-image" alt="" src="data:image/svg+xml;base64,'+flagIcons[code]+'">' : (/^[A-Z]{2}$/.test(code || '') ? String.fromCodePoint(...[...code].map(c=>127397+c.charCodeAt(0))) : '');
const regions = {};
const correctedAwsNames = {
  'SEA|SEA_AMZN_TV':'2. dx_SEA_AMZN_TV',
  'SEA|sea_bby_lowes':'1. dx_SEA_BBY_LOWES',
  'SEA|dx_sea_wmart_tv':'3. DX_SEA_WMART_TV_DS_BBY',
  'SEA|dx_sea_homedepot, costco':'dx_homedepot_costco',
  'SIEL|dx_siel_amzn_JIOMART':'DX_SIEL_JIOMART',
  'SEM|dx_sem_Liverpool':'Liverpool,HomeDepot',
  'SEM|dx_sem_Coppel':'dx_Coppel'
};
let dashboardTitle = '인프라 모니터링';
let editMode = false;
let editingIndex = null;

function restoreLocalCatalog() {
  try {
    const saved = JSON.parse(localStorage.getItem(catalogStorageKey) || 'null');
    if (!saved || !Array.isArray(saved.rows) || !saved.regions || typeof saved.regions !== 'object') return;
    const safeRegions = {};
    Object.entries(saved.regions).forEach(([code, item]) => {
      if (/^[A-Z0-9_-]{1,16}$/.test(code) && item && typeof item.country === 'string' && typeof item.continent === 'string') safeRegions[code] = {...item,countryCode:item.countryCode || defaultCountryCodes[code] || ''};
    });
    if (!Object.keys(safeRegions).length) return;
    const safeRows = saved.rows.filter(row => row && safeRegions[row.region] &&
      typeof row.retailer === 'string' && ['TV','REF','LDY','DRYER','미설정'].includes(row.product) &&
      ['AWS','GCP',''].includes(row.cloud) && typeof row.server === 'string' && typeof row.time === 'string');
    // Also cover catalogs saved before ECI TV was added, without undoing later edits.
    if (!saved.catalogVersion) {
      const isEci = row => row.region === 'SEIB' && row.retailer === 'ECI';
      const index = safeRows.findIndex(row => isEci(row) && row.cloud === 'AWS' && row.server === 'DX_SEIB_ECI');
      if (index >= 0 && !safeRows.some(row => isEci(row) && row.product === 'TV')) {
        safeRows.splice(index, 0, {...safeRows[index], product:'TV'});
      }
    }
    // Update only the original aliases; preserve any names the user edited.
    safeRows.forEach(row => {
      let replacement = row.cloud==='AWS' ? (correctedAwsNames[row.region+'|'+row.server] || '') : '';

      if(row.region==='SEDA' && row.retailer==='Casas Bahia' && row.server==='casasbahia') {
        replacement='dx-seda-casas-bahia-cj';
      } else if(row.region==='SEDA' && row.retailer==='Magalu' && row.server==='magalu / magalu v2') {
        replacement='dx-seda-magalu-v2';
      } else if(row.region==='SIEL' && row.retailer==='Flipkart' && row.product==='TV' && row.server==='fpkt-tv') {
        replacement='dx-siel-fpkt-tv';
      } else if(row.region==='SIEL' && row.retailer==='Flipkart' && ['REF','LDY'].includes(row.product) && row.cloud==='GCP' && !row.server) {
        replacement='dx-siel-fpkt-tv';
      } else if(row.region==='SEIB' && row.retailer==='MediaMarkt' && ['LDY','DRYER'].includes(row.product) && row.cloud==='AWS' && !row.server) {
        replacement='dx_seib_mmkt_tv,ref';
        if(!row.time) row.time='00:50 ~ 06:00';
      } else if(row.region==='SEIB' && row.retailer==='Carrefour' && row.product==='TV' && row.cloud==='AWS' && !row.server) {
        replacement='seib_ldy,dryer (Carrefour)';
        if(!row.time) row.time='00:50 ~ 06:00';
      }
      if(replacement){
        const oldKey=scheduleKey(row), newKey=scheduleKey({...row,server:replacement});
        if(schedules[oldKey] && !schedules[newKey]) schedules[newKey]=schedules[oldKey];
        row.server=replacement;
      }
    });
    try { localStorage.setItem(scheduleStorageKey,JSON.stringify(schedules)); } catch(error) {}
    regionMeta = safeRegions;
    rows.splice(0, rows.length, ...safeRows);
    if (typeof saved.title === 'string' && saved.title.trim()) dashboardTitle = saved.title;
  } catch (error) { /* Keep the original, local-only view. */ }
}
function synchronizeRegions() {
  Object.keys(regions).forEach(code => delete regions[code]);
  Object.entries(regionMeta).forEach(([code, info]) => {
    regions[code] = (info.countryCode ? info.countryCode+' ' : '') + code+' · '+info.country;
  });
}
function saveLocalCatalog(message) {
  try {
    localStorage.setItem(catalogStorageKey, JSON.stringify({catalogVersion:2, title:dashboardTitle, regions:regionMeta, rows}));
    synchronizeRegions();
    if (!regionMeta[area]) area = '전체';
    document.querySelector('.hero h1').textContent = dashboardTitle;
    renderSide(); refreshEditor(); draw();
    $('editor-message').textContent = message;
    return true;
  } catch (error) { $('editor-message').textContent = '이 브라우저에 저장하지 못했습니다.'; return false; }
}
function showMonitor(code) {
  editMode = false;
  area = code && regionMeta[code] ? code : '전체';
  $('monitor-view').hidden = false;
  $('edit-view').hidden = true;
  $('open-editor').hidden = false;
  renderSide();
  draw();
}
function showEditor() {
  editMode = true;
  $('monitor-view').hidden = true; $('edit-view').hidden = false;
  $('open-editor').hidden = true;
  $('title-input').value = dashboardTitle;
  refreshEditor();
  if (regionMeta[area]) {
    ['geo-select', 'rename-region', 'record-region'].forEach(id => { $(id).value=area; $(id).onchange(); });
  }
  renderSide();
}
const continents = ['북미','남미','아시아','유럽','오세아니아','아프리카','기타'];
function orderedRegions() {
  return continents.flatMap(part => Object.keys(regionMeta).filter(code => regionMeta[code].continent === part));
}
function renderSide() {
  const aside=$('dx-areas');
  let content = '<button type="button" aria-current="'+(!editMode && area==='전체')+'" data-nav="전체">'+icon('globe')+'전체 지역</button>';
  let options = '<option value="전체">전체 지역</option>';
  let part = '';
  orderedRegions().forEach(code => {
    const meta=regionMeta[code];
    if (part!==meta.continent) {
      part=meta.continent;
      content+='<div class="continent">'+esc(part)+'</div>';
    }
    content+='<button type="button" aria-current="'+(!editMode && area===code)+'" data-nav="'+esc(code)+'"><span class="flag" aria-hidden="true">'+countryFlag(meta.countryCode)+'</span>'+esc(meta.country)+'<span class="unit">'+esc(code)+'</span></button>';
    options+='<option value="'+esc(code)+'">'+esc(meta.countryCode+' · '+meta.country)+'</option>';
  });
  aside.innerHTML=content;
  $('dx-area').innerHTML=options;
  $('dx-area').value=area;
}
function refreshEditor() {
  const codes = Object.keys(regionMeta);
  const options = codes.map(code => '<option value="'+esc(code)+'">'+esc(regions[code])+'</option>').join('');
  ['rename-region','record-region'].forEach(id => {
    const previous = $(id).value; $(id).innerHTML = options;
    if (codes.includes(previous)) $(id).value = previous;
  });
  const geo = $('geo-select').value;
  $('geo-select').innerHTML = '<option value="">새 국가 추가</option>'+options;
  if (codes.includes(geo)) $('geo-select').value = geo;
  refreshRetailers(); renderRecords();
}
function refreshRetailers() {
  const region = $('rename-region').value;
  const names = [...new Set(rows.filter(row => row.region===region).map(row => row.retailer))];
  $('rename-current').innerHTML = names.map(name=>'<option value="'+esc(name)+'">'+esc(name)+'</option>').join('');
}
function renderRecords() {
  const region = $('record-region').value;
  const selected = rows.map((row,index)=>({row,index})).filter(item=>item.row.region===region && item.row.product!=='미설정');
  if (!selected.length) { $('editor-records').innerHTML='<p>이 국가에 등록된 제품·서버 항목이 없습니다.</p>'; return; }
  $('editor-records').innerHTML = '<table class="edit-table"><thead><tr><th>리테일러</th><th>제품군</th><th>서버 종류</th><th>서버</th><th>시작 ~ 중지</th><th>관리</th></tr></thead><tbody>'+selected.map(({row,index})=>{
    const saved = row.server ? schedules[scheduleKey(row)] : null;
    const time = saved && saved.start && saved.stop ? saved.start+' ~ '+saved.stop : row.time;
    return '<tr><td>'+esc(row.retailer)+'</td><td>'+esc(row.product)+'</td><td>'+esc(row.cloud)+'</td><td>'+esc(row.server || '미확인')+'</td><td>'+esc(time || '미입력')+'</td><td><button type="button" class="edit-row-btn" data-row-edit="'+index+'">수정</button><button type="button" class="edit-row-btn remove" data-row-delete="'+index+'">삭제</button></td></tr>';
  }).join('')+'</tbody></table>';
}
function resetRecord() {
  editingIndex = null;
  $('record-retailer').value = ''; $('record-server').value = '';
  $('record-start').value = ''; $('record-stop').value = ''; $('record-product').value = 'TV'; $('record-cloud').value='AWS'; $('record-save').textContent='서버 항목 추가';
}
function initEditor() {
  restoreLocalCatalog(); synchronizeRegions();

  $('geo-country-select').innerHTML='<option value="">국가 선택</option>'+allCountries.map(item=>'<option value="'+esc(item.code)+'">'+esc(item.name)+' ('+esc(item.code)+')</option>').join('');
  document.querySelector('.hero h1').textContent = dashboardTitle;
  renderSide(); refreshEditor(); draw();
  if ($('back-monitor')) $('back-monitor').onclick = event => { event.preventDefault(); if(editMode) showMonitor(area); };
  $('editor-close').onclick = () => showMonitor(area);
  $('open-editor').onclick = showEditor;
  $('dx-areas').onclick = event => {
    const button = event.target.closest('[data-nav]');
    if (button) selectArea(button.dataset.nav);
  };
  $('dx-area').onchange = () => selectArea($('dx-area').value);
  $('title-form').onsubmit = event => { event.preventDefault(); dashboardTitle=$('title-input').value.trim(); if(dashboardTitle) saveLocalCatalog('화면 이름을 이 PC에 저장했습니다.'); };
  $('geo-select').onchange = () => {
    const code=$('geo-select').value, info=regionMeta[code];
    $('geo-code').value=code; $('geo-code').readOnly=!!code;
    $('geo-country').value=info ? info.country : '';
    $('geo-country-code').value=info ? info.countryCode : '';
    $('geo-country-select').value=info ? info.countryCode : '';
    $('geo-save').textContent=info ? '변경 저장' : '국가 추가';
    $('geo-continent').value=info ? info.continent : '북미';
  };
  $('geo-country-select').onchange = () => {
    const country=allCountries.find(item=>item.code===$('geo-country-select').value);
    $('geo-country-code').value=country ? country.code : '';
    $('geo-country').value=country ? country.name : '';
  };
  $('geo-form').onsubmit = event => {
    event.preventDefault(); const selected=$('geo-select').value, code=$('geo-code').value.trim().toUpperCase();
    const country=$('geo-country').value.trim(), continent=$('geo-continent').value, countryCode=$('geo-country-code').value;
    if(!/^[A-Z0-9_-]{1,16}$/.test(code) || !country || !allCountries.some(item=>item.code===countryCode)) { $('editor-message').textContent='국가와 지역 코드를 확인해 주세요.'; return; }
    if(!selected && regionMeta[code]) { $('editor-message').textContent='이미 사용 중인 지역 코드입니다.'; return; }
    regionMeta[code]={country,continent,countryCode}; saveLocalCatalog('국가 정보를 이 PC에 저장했습니다.'); $('geo-select').value=code; $('geo-code').readOnly=true; $('geo-save').textContent='변경 저장';
  };
  $('geo-delete').onclick=()=>{
    const code=$('geo-select').value;
    if(!code){$('editor-message').textContent='삭제할 국가를 먼저 선택해 주세요.';return;}
    if(Object.keys(regionMeta).length<=1){$('editor-message').textContent='마지막 국가는 삭제할 수 없습니다.';return;}
    if(!confirm('이 PC 화면에서 선택한 국가와 해당 리테일러를 삭제할까요? 실제 AWS·GCP에는 영향을 주지 않습니다.'))return;
    delete regionMeta[code]; for(let i=rows.length-1;i>=0;i--)if(rows[i].region===code)rows.splice(i,1);
    $('geo-code').value=''; $('geo-country').value=''; $('geo-country-code').value=''; $('geo-country-select').value=''; $('geo-code').readOnly=false;
    saveLocalCatalog('국가를 이 PC 화면에서 삭제했습니다.');
  };
  $('rename-region').onchange = refreshRetailers;
  $('retailer-rename-form').onsubmit = event => {
    event.preventDefault(); const region=$('rename-region').value, previous=$('rename-current').value, name=$('rename-value').value.trim();
    if(!previous || !name) return;
    if(rows.some(row=>row.region===region && row.retailer===name && name!==previous)){ $('editor-message').textContent='같은 국가에 이미 있는 리테일러 이름입니다.'; return; }
    rows.forEach(row=>{if(row.region===region && row.retailer===previous) row.retailer=name;});
    $('rename-value').value=''; saveLocalCatalog('리테일러 이름을 이 PC에 저장했습니다.');
  };
  $('retailer-add').onclick=()=>{
    const region=$('rename-region').value, name=$('rename-value').value.trim();
    if(!region || !name){$('editor-message').textContent='국가와 추가할 리테일러 이름을 입력해 주세요.';return;}
    if(rows.some(row=>row.region===region && row.retailer===name)){$('editor-message').textContent='이미 등록된 리테일러입니다.';return;}
    rows.push({region,retailer:name,product:'미설정',cloud:'',server:'',time:''});
    $('rename-value').value=''; saveLocalCatalog('리테일러를 추가했습니다. 제품·서버를 등록해 주세요.');
  };
  $('retailer-delete').onclick=()=>{
    const region=$('rename-region').value, name=$('rename-current').value;
    if(!name){$('editor-message').textContent='삭제할 리테일러를 선택해 주세요.';return;}
    if(!confirm('이 PC 화면에서 선택한 리테일러와 모든 제품을 삭제할까요? 실제 AWS·GCP에는 영향을 주지 않습니다.'))return;
    for(let i=rows.length-1;i>=0;i--)if(rows[i].region===region && rows[i].retailer===name)rows.splice(i,1);
    saveLocalCatalog('리테일러를 이 PC 화면에서 삭제했습니다.');
  };
  $('record-region').onchange = () => { resetRecord(); renderRecords(); };
  $('record-cancel').onclick = resetRecord;
  $('record-form').onsubmit = event => {
    event.preventDefault(); const region=$('record-region').value, retailer=$('record-retailer').value.trim(), product=$('record-product').value;
    const server=$('record-server').value.trim(), start=$('record-start').value, stop=$('record-stop').value, cloud=$('record-cloud').value;
    if(!region || !retailer || (start && !stop) || (!start && stop) || (start && start===stop)) { $('editor-message').textContent='리테일러와 서로 다른 시작·중지 시간을 확인해 주세요.'; return; }
    if(rows.some((row,index)=>index!==editingIndex && row.region===region && row.retailer===retailer && row.product===product && row.cloud===cloud)) { $('editor-message').textContent='같은 리테일러와 제품군이 이미 있습니다. 목록에서 수정해 주세요.'; return; }
    const entry={region,retailer,product,cloud,server,time:start ? start+' ~ '+stop : ''};
    if(editingIndex===null) rows.push(entry); else rows[editingIndex]=entry;
    for(let i=rows.length-1;i>=0;i--)if(rows[i].region===region && rows[i].retailer===retailer && rows[i].product==='미설정')rows.splice(i,1);
    if(server) { if(start && stop) schedules[scheduleKey(entry)]={start,stop,zone:''}; else delete schedules[scheduleKey(entry)]; try {localStorage.setItem(scheduleStorageKey,JSON.stringify(schedules));} catch(error) {$('editor-message').textContent='시간을 저장하지 못했습니다.';return;} }
    resetRecord(); saveLocalCatalog('서버와 표시 시간을 이 PC에 저장했습니다.');
  };
  $('editor-records').onclick = event => {
    const edit=event.target.closest('[data-row-edit]'), remove=event.target.closest('[data-row-delete]');
    const index=Number((edit || remove)?.dataset.rowEdit ?? (edit || remove)?.dataset.rowDelete);
    if ((!edit && !remove) || !Number.isInteger(index) || !rows[index]) return;
    if(remove) { if(confirm('이 PC 화면에서만 해당 항목을 삭제할까요?')) { rows.splice(index,1); resetRecord(); saveLocalCatalog('항목을 이 PC 화면에서 삭제했습니다.'); } return; }
    const row=rows[index]; editingIndex=index; $('record-region').value=row.region; $('record-retailer').value=row.retailer;
    $('record-product').value=row.product; $('record-server').value=row.server; $('record-cloud').value=row.cloud; $('record-save').textContent='변경 저장';
    const saved=row.server ? schedules[scheduleKey(row)] : null, match=(row.time || '').match(/(\d{2}:\d{2})\s*~\s*(\d{2}:\d{2})/);
    $('record-start').value=saved?.start || (match ? match[1] : ''); $('record-stop').value=saved?.stop || (match ? match[2] : '');
    $('record-form').scrollIntoView({behavior:'smooth',block:'center'});
  };
}
