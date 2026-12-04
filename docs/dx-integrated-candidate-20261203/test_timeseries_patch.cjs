const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname,'full-base/apps/dx/dx_layer3/static/dx_layer3/js/common.js'),'utf8');
const start=src.indexOf('async function loadDashboardTimeSeries()');
const end=src.indexOf('// 기존 API/규칙 식별자는',start);
assert(start>=0 && end>start);
const req=[]; let state='idle';
const ctx={window:{LAYER3:{section:'dashboard'}}, getSelectedDate:()=> '2026-12-02',
 renderData:()=>{}, mergeLayer3Stats:(target,source)=>{target.checks=source.checks},
 markLayer3SectionError:target=>{target.error=true},
 fetchAPI:url=>new Promise((resolve,reject)=>req.push({url,resolve,reject}))};
vm.createContext(ctx);
vm.runInContext("let dashboardTimeSeriesState='idle'; let layer3StatsRequestId=0; let currentData={checks:[]};\n"+src.slice(start,end),ctx);
(async()=>{
 let p=ctx.loadDashboardTimeSeries();assert(!req.at(-1).url.includes('refresh=1'));
 await ctx.loadDashboardTimeSeries();assert.equal(req.length,1);
 req.at(-1).resolve({checks:[{status:'ERROR'}]});await p;
 assert.equal(vm.runInContext('dashboardTimeSeriesState',ctx),'error');
 p=ctx.loadDashboardTimeSeries();assert(req.at(-1).url.includes('refresh=1'));
 req.at(-1).resolve({checks:[{status:'OK'}]});await p;
 assert.equal(vm.runInContext('dashboardTimeSeriesState',ctx),'complete');
 vm.runInContext("dashboardTimeSeriesState='idle'",ctx);
 p=ctx.loadDashboardTimeSeries();req.at(-1).reject(Error('test'));await p;
 assert.equal(vm.runInContext('dashboardTimeSeriesState',ctx),'error');
 p=ctx.loadDashboardTimeSeries();assert(req.at(-1).url.includes('refresh=1'));
 req.at(-1).resolve({checks:[]});await p;
 assert.equal(vm.runInContext('dashboardTimeSeriesState',ctx),'complete');
 assert(src.includes('시계열 다시 조회'));
 console.log('time-series retry: initial, duplicate, error, retry and recovery passed');
})().catch(e=>{console.error(e);process.exitCode=1});
