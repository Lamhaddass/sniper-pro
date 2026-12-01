'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {parseBadgeMoney,readAccountObservation}=require('../account-observation.cjs');
const {prepareFields}=require('../smart-preparation.cjs');

test('visible money formats are parsed conservatively without assuming an ISO currency',()=>{
 for(const [text,balance,currency] of [['$7.47','7.47','$'],['1.234,56 EUR','1234.56','EUR'],['GBP 1,234.56','1234.56','GBP'],['7,47 €','7.47','€'],['USD 1','1.00','USD']])assert.deepEqual(parseBadgeMoney(text),{balance,currency});
 for(const text of ['$1,234','$-1.00','$NaN','100','1,2 $','USD 1000000001.00','$1 €'])assert.equal(parseBadgeMoney(text),null,text);
});
function badge({mode='DEMO',cash='$7.47',hidden=false,secondCash=false,outside=false}={}){
 const texts=[mode,cash,...secondCash?['$99.00']:[]];const node={nodeType:1,nodeName:'QX-USERMENU-TRIGGER',backendNodeId:1,children:texts.map((t,i)=>({nodeType:1,backendNodeId:2+i,children:[{nodeType:3,nodeValue:t}]}))};
 return {debugger:{isAttached:()=>true,sendCommand:async(method,p)=>{
  if(method==='DOM.getDocument')return {root:{nodeId:1}};
  if(method==='DOM.querySelectorAll')return {nodeIds:[1]};
  if(method==='DOM.describeNode')return {node};
  if(method==='DOM.pushNodesByBackendIdsToFrontend')return {nodeIds:p.backendNodeIds};
  if(method==='CSS.getComputedStyleForNode')return {computedStyle:[{name:'display',value:hidden&&p.nodeId===1?'none':'block'},{name:'visibility',value:'visible'},{name:'opacity',value:'1'}]};
  if(method==='DOM.getBoxModel')return {model:{border:outside?[500,0,550,0,550,20,500,20]:[0,0,100,0,100,20,0,20]}};
  return {};
 }}};
}
test('account reader uses only the visible selected badge and rejects ambiguity',async()=>{
 const bounds={x:0,y:0,width:200,height:30};const ok=await readAccountObservation(badge(),bounds);assert.equal(ok.state,'observed');assert.equal(ok.balance,'7.47');assert.equal(ok.account_mode,'demo');
 for(const cfg of [{mode:'Savings'},{hidden:true},{secondCash:true},{outside:true}])assert.equal((await readAccountObservation(badge(cfg),bounds)).state,'unavailable');
 assert.equal((await readAccountObservation(badge({mode:'REAL'}),bounds)).account_mode,'real');
});
function fixture(){
 const now=Date.parse('2026-11-01T12:00:00Z'),plan={id:'plan',account_mode:'demo',vote:'UP',asset:'EUR/USD (OTC)',currency:'$',amount:'2.00',observed_balance:'100',duration_seconds:60,payout_bps:9000,entry_at:new Date(now+60000).toISOString(),broker_execution_enabled:false};
 const context={url:'https://qxbroker.com/en/demo-trade/',generation:1,width:1000,height:800};
 const observation={context:{asset:'EUR/USD',otc:true,account_mode:'demo'},account:{state:'observed',account_mode:'demo',currency:'$',balance:'100'},quote:{asset:plan.asset,duration_seconds:60,payout_bps:9000},field:{state:'amount_field_observed',value:'$1.00',bounds:{x:10,y:20,width:100,height:30}}};
 const job={id:'job',plan,state:'running'},status={config:{preparation_enabled:true,execution_mode:'confirmation'},job,plan};let writes=0,highlights=0,clicks=0;
 const adapter={context:()=>context,inspect:async()=>structuredClone(observation),status:async()=>status,fillAmount:async(_,amount)=>{writes++;observation.field.value='$'+amount;},highlight:async()=>{highlights++;},clickTrade:async()=>{clicks++;}};
 return {now,plan,context,observation,job,status,adapter,counts:()=>({writes,highlights,clicks})};
}
test('confirmation prepares amount and highlights direction without any order action',async()=>{
 const f=fixture(),r=await prepareFields(f.adapter,f.job,{clock:()=>f.now});assert.equal(r.order_clicked,false);assert.deepEqual(f.counts(),{writes:1,highlights:1,clicks:0});
});
test('REAL preparation requires confirmation and preserves account mode',async()=>{
 const f=fixture();f.context.url='https://qxbroker.com/en/trade/';
 f.plan.account_mode=f.observation.context.account_mode=f.observation.account.account_mode='real';
 f.status.config.preparation_enabled=false;
 await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now}),/plan_changed/);
 assert.deepEqual(f.counts(),{writes:0,highlights:0,clicks:0});
 f.status.config.preparation_enabled=true;
 assert.equal((await prepareFields(f.adapter,f.job,{clock:()=>f.now})).order_clicked,false);
 assert.equal(f.observation.account.account_mode,'real');
 assert.deepEqual(f.counts(),{writes:1,highlights:1,clicks:0});
});
test('an in-page account switch during the server check stops REAL preparation before the next action',async()=>{
 for(const switchOnCheck of [1,2]){
  const f=fixture();f.context.url='https://qxbroker.com/en/trade/';
  f.plan.account_mode=f.observation.context.account_mode=f.observation.account.account_mode='real';
  let checks=0;
  f.adapter.status=async()=>{
   if(++checks===switchOnCheck)f.observation.context.account_mode=f.observation.account.account_mode='demo';
   return f.status;
  };
  await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now}),/plan_changed/);
  assert.deepEqual(f.counts(),{writes:switchOnCheck-1,highlights:0,clicks:0});
 }
});
test('the minimum payout of exactly 75 percent is accepted for preparation',async()=>{
 const f=fixture();f.plan.payout_bps=7500;f.observation.quote.payout_bps=7500;const r=await prepareFields(f.adapter,f.job,{clock:()=>f.now});assert.equal(r.order_clicked,false);assert.equal(f.counts().writes,1);
});
test('automatic and OFF states stop before modifying fields',async()=>{
 for(const cfg of [{execution_mode:'automatic'},{preparation_enabled:false}]){const f=fixture();Object.assign(f.status.config,cfg);await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now}),/plan_changed/);assert.equal(f.counts().writes,0);}
});
test('account, asset, quote and viewport must match the confirmed plan',async()=>{
 for(const change of [f=>f.observation.account.balance='90',f=>f.observation.account.account_mode='real',f=>f.observation.account.currency='EUR',f=>f.observation.context.asset='USD/JPY',f=>f.observation.quote.payout_bps=7499,f=>f.observation.quote.duration_seconds=300,f=>f.observation.field.bounds.x=-1,f=>f.context.url='https://example.org/trade']){
  const f=fixture();change(f);await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now}));assert.equal(f.counts().writes,0);
 }
});
test('stop or mode change during preparation never reaches a Buy or Sell action',async()=>{
 for(const change of [f=>f.status.config.preparation_enabled=false,f=>f.status.config.execution_mode='automatic',f=>f.context.generation++,f=>f.observation.account.balance='99']){
  const f=fixture(),fill=f.adapter.fillAmount;f.adapter.fillAmount=async(...a)=>{await fill(...a);change(f);};await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now}));assert.equal(f.counts().clicks,0);assert.equal(f.counts().highlights,0);
 }
});
test('late signal and unconfirmed field value cannot be presented as prepared',async()=>{
 const f=fixture();await assert.rejects(prepareFields(f.adapter,f.job,{clock:()=>f.now+57000}),/signal_expired/);assert.equal(f.counts().writes,0);
 const g=fixture();g.adapter.fillAmount=async()=>{};await assert.rejects(prepareFields(g.adapter,g.job,{clock:()=>g.now}),/fields_unverified/);assert.equal(g.counts().clicks,0);
});
