const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,'full-base/apps/dx/dx_layer3/static/dx_layer3/js/common.js'),'utf8');
let badge = null, received = [];
const createBadge = () => ({className:'',textContent:'',attributes:{},setAttribute(key,value){this.attributes[key]=value;}});
const row = {querySelector(){return badge;},appendChild(item){badge=item;}};
const group = {querySelector(){return row;}};
const context = {
  console, URLSearchParams, window:{LAYER3:{section:'dashboard'},location:{search:''}},
  document:{addEventListener(){},querySelector(){return group;},createElement(){return createBadge();}},
  updateSidebarIssueBadges(key,total,items){
    received.push({key,total,items}); badge=total ? createBadge() : null;
    if (badge) {badge.textContent=String(total);badge.setAttribute('aria-label','이상치 건수');}
  }
};
vm.createContext(context);vm.runInContext(source,context);
const category='크로스 필드 검증';
const good={category,detail_code:'seuk_tv',name:'UK',checked:10,failed:3,status:'WARNING'};
const failure={category,detail_code:'sea_ref',name:'SEA',checked:0,failed:0,status:'ERROR'};
context.updateLayer3SidebarIssueBadges({checks:[good,failure]});
assert.equal(received.at(-1).total,3);assert.equal(badge.textContent,'부분 3');
assert.equal(badge.attributes['aria-label'],'일부 검사 조회 실패, 확인된 이상치 3건');
context.updateLayer3SidebarIssueBadges({checks:[failure]});
assert.equal(received.at(-1).total,0);assert.equal(badge.textContent,'조회 실패');
assert.equal(badge.attributes['aria-label'],'검사 조회 실패');
context.updateLayer3SidebarIssueBadges({checks:[good]});
assert.equal(badge.textContent,'3');assert.equal(badge.attributes['aria-label'],'이상치 건수');
console.log('Sidebar: partial errors retain successful issues, show failure and recover accessibly.');
