'use strict';
// Pure local raster + fake native adapter contracts. No browser, network or broker.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {VisualController,allowedMockURL,planValid}=require('../visual-controller.cjs');
const {renderRaster,BOXES}=require('../visual-recognition.cjs');
const ORIGIN='http://127.0.0.1:8765';
const ID='abcdef012345abcdef012345',SESSION='123456abcdef123456abcdef';
const clone=v=>structuredClone(v);
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r});return {promise,resolve};};

function fixture(options={}){
 const p={id:ID,session_id:SESSION,asset:'EUR/USD',vote:'UP',stake:'2.50',duration_seconds:60,payout_bps:8500,account_mode:'PAPER',revision:7,...options.plan};
 const context={url:ORIGIN+'/visual-mock',viewId:41,generation:1,width:960,height:640,...options.context};
 const pixels={asset:p.asset,account:'PAPER',payout_bps:p.payout_bps,amount:'1.00',duration_seconds:300,phase:'READY',direction:p.vote,result:'NONE',error:'NONE',plan_id:p.id,trade_id:'NONE',...options.pixels};
 const calls={captures:0,fills:[],clicks:[],pauses:0,status:0,audit:[]};
 const active={id:p.id,session_id:p.session_id,cycle_id:'c'.repeat(24),stage:0,base_stake:p.stake,asset:p.asset,vote:p.vote,stake:p.stake,duration_seconds:p.duration_seconds,entry_at:'2026-10-30T08:01:00+00:00',expiry_at:'2026-10-30T08:02:00+00:00',signal_id:'d'.repeat(64),source_sha256:'e'.repeat(64),policy:{},phase:'OPEN',state:'OPEN',source_kind:'LOCAL_SYNTHETIC',capital_before:'100.00',entry_price:'1.20000',entry_observed_at:'2026-10-30T08:01:00+00:00',payout_bps:p.payout_bps};
 const status={basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',account_mode:'PAPER',synthetic:true,broker_execution_enabled:false,enabled:true,revision:p.revision,session_id:p.session_id,plan:clone(p),active:null,trades:[],ledger:{account_type:'LOCAL_PAPER',active:null,reserved:'0',balance:'100.00',settlement_count:0}};
 const hooks={};
 const adapter={
  context:()=>clone(context),
  async capture(){calls.captures++;if(hooks.capture)await hooks.capture(calls.captures);const dpr=options.dpr||1;return {...renderRaster(pixels,{scale:dpr,width:context.width*dpr,height:context.height*dpr}),capturedAt:options.capturedAt??10000,sha256:'f'.repeat(64)};},
  async fillAt(point,value){calls.fills.push({point:clone(point),value});assert(point.x>=0&&point.x<context.width&&point.y>=0&&point.y<context.height);if(point.y<235){if(!options.ignoreAmount)pixels.amount=Number(value).toFixed(2);}else if(!options.ignoreDuration)pixels.duration_seconds=Number(value)*60;if(hooks.fill)await hooks.fill(calls.fills.length);},
  async click(point){calls.clicks.push(clone(point));assert(point.x>=0&&point.x<context.width&&point.y>=0&&point.y<context.height);if(hooks.click)return hooks.click(point);const vote=point.y<410?'UP':'DOWN';pixels.phase='OPEN';pixels.trade_id=p.id;pixels.direction=vote;status.plan=null;status.active={...clone(active),vote};status.ledger.active={trade_id:p.id,amount:p.stake,payout_bps:p.payout_bps,context:clone(status.active)};status.ledger.reserved=p.stake;},
  async status(){calls.status++;if(hooks.status)await hooks.status(calls.status);return clone(status);},
  async pause(){calls.pauses++;}
 };
 const controller=new VisualController(adapter,{origin:ORIGIN,clock:()=>10000,audit:event=>calls.audit.push(clone(event))});
 function close(result='WIN'){
  const isWin=result==='WIN',isLoss=result==='LOSS';
  const net=isWin?'2.13':isLoss?'-2.50':'0.00',after=isWin?'102.13':isLoss?'97.50':'100.00';
  const exit=result==='DRAW'?'1.20000':(isWin===(p.vote==='UP'))?'1.20100':'1.19900';
  const trade={...clone(active),phase:'CLOSED',state:result,exit_price:exit,exit_observed_at:'2026-10-30T08:02:00+00:00',net,capital_after:after};
  Object.assign(pixels,{amount:p.stake,duration_seconds:p.duration_seconds,phase:'CLOSED',direction:p.vote,result,trade_id:p.id,plan_id:p.id});
  Object.assign(status,{active:null,plan:null,trades:[clone(trade)]});Object.assign(status.ledger,{active:null,reserved:'0',balance:after,settlement_count:1});return trade;
 }
 return {p,context,pixels,status,calls,hooks,adapter,controller,close};
}

test('owned mock URL is exact and rejects external, altered, credentialed and aliased targets',()=>{
 assert.equal(allowedMockURL(ORIGIN+'/visual-mock',ORIGIN),true);
 for(const value of ['https://quotex.com/en/demo-trade','https://127.0.0.1:8765/visual-mock','http://localhost:8765/visual-mock',ORIGIN+'/visual-mock/',ORIGIN+'/visual-mock?x=1',ORIGIN+'/visual-mock#x',ORIGIN+'/visual-mock/other','http://user:pass@127.0.0.1:8765/visual-mock','http://127.0.0.1:8766/visual-mock'])assert.equal(allowedMockURL(value,ORIGIN),false,value);
 for(const origin of ['https://quotex.com',ORIGIN+'/',ORIGIN+'?a=1','http://localhost:8765','http://127.0.0.1:99999'])assert.equal(allowedMockURL(origin+'/visual-mock',origin),false,origin);
});
test('execution plan requires bounded values, complete identities and integer revision',()=>{
 const {p}=fixture();assert.equal(planValid(p),true);
 for(const change of [{id:'short'},{session_id:'not-a-session'},{asset:'EURUSD'},{vote:'CALL'},{stake:'0.99'},{stake:'1000.01'},{account_mode:'REAL'},{duration_seconds:180},{payout_bps:7999},{payout_bps:10001},{revision:undefined},{revision:-1},{revision:true}])assert.equal(planValid({...p,...change}),false,JSON.stringify(change));
});
for(const vote of ['UP','DOWN'])test(vote+' actual pixel target is clicked only after both edited fields and ledger reservation are verified',async()=>{
 const f=fixture({plan:{vote}});const result=await f.controller.execute(f.p);assert.equal(result.state,'visual_open_verified');assert.equal(result.trade_id,f.p.id);assert.equal(f.calls.fills.length,2);assert.equal(f.calls.clicks.length,1);assert.equal(f.pixels.amount,'2.50');assert.equal(f.pixels.duration_seconds,60);assert.equal(f.status.active.vote,vote);assert.equal(f.status.ledger.active.amount,'2.50');assert(f.calls.audit.some(x=>x.kind==='OPEN_CONFIRMED'));
 const b=BOXES[vote==='UP'?'up':'down'];assert(Math.abs(f.calls.clicks[0].x-(b.x+b.width/2))<=2);assert(Math.abs(f.calls.clicks[0].y-(b.y+b.height/2))<=2);
});
for(const dpr of [1.25,1.5,2])test('physical raster at DPI '+dpr+' is converted to native DIP input coordinates',async()=>{
 const f=fixture({dpr});await f.controller.execute(f.p);assert(Math.abs(f.calls.fills[0].point.x-812)<=2);assert(Math.abs(f.calls.fills[0].point.y-191)<=2);assert(Math.abs(f.calls.clicks[0].x-812)<=2);assert(Math.abs(f.calls.clicks[0].y-370)<=2);
});
for(const capturedAt of [7999,10001])test('stale or future screenshot is rejected before inputs: '+capturedAt,async()=>{
 const f=fixture({capturedAt});await assert.rejects(f.controller.execute(f.p),/visual_stale_capture/);assert.equal(f.calls.fills.length,0);assert.equal(f.calls.clicks.length,0);
});
test('non-owned target is rejected before screenshot capture or input',async()=>{
 const f=fixture({context:{url:'https://quotex.com/en/demo-trade'}});await assert.rejects(f.controller.execute(f.p),/visual_owned_surface_required/);assert.equal(f.calls.captures,0);assert.equal(f.calls.clicks.length,0);
});
for(const field of ['generation','url','width','viewId'])test('surface '+field+' change during edit cancels financial click',async()=>{
 const f=fixture();f.hooks.fill=()=>{f.context[field]=field==='url'?ORIGIN+'/different':f.context[field]+1;};await assert.rejects(f.controller.execute(f.p),/visual_surface_changed|visual_owned_surface_required/);assert.equal(f.calls.clicks.length,0);
});
test('amount edit that is not rendered prevents duration edit and order click',async()=>{
 const f=fixture({ignoreAmount:true});await assert.rejects(f.controller.execute(f.p),/visual_amount_not_applied/);assert.equal(f.calls.fills.length,1);assert.equal(f.calls.clicks.length,0);
});
test('expiration edit that is not rendered prevents order click',async()=>{
 const f=fixture({ignoreDuration:true});await assert.rejects(f.controller.execute(f.p),/visual_fields_mismatch|visual_duration_not_applied/);assert.equal(f.calls.fills.length,2);assert.equal(f.calls.clicks.length,0);
});
for(const change of [{account:'REAL'},{payout_bps:7900},{payout_bps:9000},{error:'REJECTED'},{asset:'USD/JPY'},{direction:'DOWN'},{plan_id:'b'.repeat(24)},{phase:'OPEN'}])test('pixel preflight mismatch fails closed: '+JSON.stringify(change),async()=>{
 const f=fixture({pixels:change});await assert.rejects(f.controller.execute(f.p),/visual_preflight_mismatch|visual_not_recognized|text_|visual_mock_rejected/);assert.equal(f.calls.fills.length,0);assert.equal(f.calls.clicks.length,0);
});
for(const change of [{revision:8},{session_id:'b'.repeat(24)},{enabled:false},{plan:{id:'b'.repeat(24)}},{active:{phase:'OPEN'}}])test('changed authoritative plan blocks click: '+JSON.stringify(change),async()=>{
 const f=fixture();Object.assign(f.status,change);await assert.rejects(f.controller.execute(f.p),/visual_plan_changed/);assert.equal(f.calls.clicks.length,0);
});
for(const change of [{asset:'USD/JPY'},{vote:'DOWN'},{stake:'3.00'},{payout_bps:9000},{duration_seconds:300},{session_id:'b'.repeat(24)},{account_mode:'REAL'}])test('same-ID authoritative plan contract mutation blocks click: '+JSON.stringify(change),async()=>{
 const f=fixture();Object.assign(f.status.plan,change);await assert.rejects(f.controller.execute(f.p),/visual_plan_changed/);assert.equal(f.calls.clicks.length,0);
});
for(const change of [{basis:'OBSERVED_DEMO'},{account_mode:'REAL'},{synthetic:false},{broker_execution_enabled:true},{error:'visual_storage_invalid'}])test('authoritative source/error provenance mismatch blocks click: '+JSON.stringify(change),async()=>{
 const f=fixture();Object.assign(f.status,change);await assert.rejects(f.controller.execute(f.p),/visual_plan_changed/);assert.equal(f.calls.clicks.length,0);
});
test('concurrent execute cannot race a second click while capture is pending',async()=>{
 const f=fixture(),gate=deferred(),entered=deferred();f.hooks.capture=async n=>{if(n===1){entered.resolve();await gate.promise;}};const first=f.controller.execute(f.p);await entered.promise;await assert.rejects(f.controller.execute(f.p),/visual_controller_busy/);gate.resolve();await first;assert.equal(f.calls.clicks.length,1);
});
test('STOP during pending screenshot cancels before any native input',async()=>{
 const f=fixture(),gate=deferred(),entered=deferred();f.hooks.capture=async n=>{if(n===1){entered.resolve();await gate.promise;}};const run=f.controller.execute(f.p);await entered.promise;f.controller.stop();gate.resolve();await assert.rejects(run,/visual_cancelled/);assert.equal(f.calls.fills.length,0);assert.equal(f.calls.clicks.length,0);
});
test('duplicate successful execution is rejected without a second click',async()=>{
 const f=fixture();await f.controller.execute(f.p);await assert.rejects(f.controller.execute(f.p),/visual_click_already_attempted/);assert.equal(f.calls.clicks.length,1);
});
test('ambiguous native click error is not retried for same plan',async()=>{
 const f=fixture();f.hooks.click=()=>{throw Error('native_click_timeout')};await assert.rejects(f.controller.execute(f.p),/native_click_timeout/);await assert.rejects(f.controller.execute(f.p),/visual_click_already_attempted/);assert.equal(f.calls.clicks.length,1);
});
test('click without visible acknowledgement becomes unknown and is never blindly repeated',async()=>{
 const f=fixture();f.hooks.click=()=>{};await assert.rejects(f.controller.execute(f.p),/visual_click_outcome_unknown/);await assert.rejects(f.controller.execute(f.p),/visual_click_already_attempted/);assert.equal(f.calls.clicks.length,1);
 assert.deepEqual(f.calls.audit.filter(e=>e.kind==='LIFECYCLE').map(e=>e.state),
  ['SIGNAL_APPROVED','PREPARING','READY','EXECUTION_REQUESTED','PENDING_CONFIRMATION','UNKNOWN']);
});
test('visible failure is authoritative only with the matching sandbox rejection receipt',async()=>{
 for(const known of [false,true]){
  const f=fixture();
  f.hooks.click=()=>{
   f.pixels.error='REJECTED';
   if(known)f.status.last_rejection={session_id:f.p.session_id,plan_id:f.p.id,revision:f.p.revision,reason:'visual_plan_mismatch'};
  };
  await assert.rejects(f.controller.execute(f.p),/visual_mock_rejected/);
  assert.equal(f.calls.audit.at(-1).state,known?'ORDER_REJECTED':'UNKNOWN');
 }
});
test('a sandbox risk hold blocks submission before the pointer is used',async()=>{
 const f=fixture();
 f.status.risk={block_reason:'visual_daily_loss_limit'};
 await assert.rejects(f.controller.execute(f.p),/visual_daily_loss_limit/);
 assert.equal(f.calls.clicks.length,0);
 assert.equal(f.calls.audit.at(-1).state,'BLOCKED');
});
test('STOP while final ledger acknowledgement waits cannot return verified OPEN',async()=>{
 const f=fixture(),gate=deferred(),entered=deferred();f.hooks.status=async n=>{if(n===2){entered.resolve();await gate.promise;}};const run=f.controller.execute(f.p);await entered.promise;f.controller.stop();gate.resolve();await assert.rejects(run,/visual_cancelled/);assert.equal(f.calls.clicks.length,1);assert(!f.calls.audit.some(x=>x.kind==='OPEN_CONFIRMED'));
});
test('surface switch while final ledger acknowledgement waits is rejected',async()=>{
 const f=fixture();f.hooks.status=n=>{if(n===2)f.context.generation++;};await assert.rejects(f.controller.execute(f.p),/visual_surface_changed/);assert.equal(f.calls.clicks.length,1);
});
for(const mutation of [s=>{s.active.vote='DOWN';},s=>{s.active.stake='3.00';},s=>{s.active.asset='USD/JPY';},s=>{s.active.session_id='b'.repeat(24);},s=>{s.ledger.active.amount='3.00';},s=>{s.ledger.active.payout_bps=8000;},s=>{s.ledger.active.context.vote='DOWN';}])test('OPEN acknowledgement requires identical engine and capital reservation contract '+mutation.toString(),async()=>{
 const f=fixture();f.hooks.status=n=>{if(n===2)mutation(f.status);};await assert.rejects(f.controller.execute(f.p),/visual_open_not_confirmed/);assert.equal(f.calls.clicks.length,1);
});
for(const result of ['WIN','LOSS','DRAW'])test('result '+result+' is checked against visible pixels and authoritative closed record',async()=>{
 const f=fixture();const trade=f.close(result);const verified=await f.controller.verifyResult(trade);assert.equal(verified.state,'visual_result_verified');assert.equal(verified.result,result);assert(f.calls.audit.some(x=>x.kind==='RESULT_CONFIRMED'));
});
test('result with matching caller and pixels but no ledger trade is rejected',async()=>{
 const f=fixture(),trade=f.close();f.status.trades=[];await assert.rejects(f.controller.verifyResult(trade),/visual_result_ledger_mismatch/);
});
test('result with incorrect payout arithmetic is rejected even when copied into status',async()=>{
 const f=fixture(),trade=f.close();trade.net='2.14';trade.capital_after='102.14';f.status.trades=[clone(trade)];f.status.ledger.balance='102.14';await assert.rejects(f.controller.verifyResult(trade),/visual_result_arithmetic/);
});
test('WIN contradicted by recorded price direction is rejected independently',async()=>{
 const f=fixture(),trade=f.close();trade.exit_price='1.19900';f.status.trades=[clone(trade)];await assert.rejects(f.controller.verifyResult(trade),/visual_result_/);
});
test('result payout visible in pixels must match settled record payout',async()=>{
 const f=fixture(),trade=f.close();f.pixels.payout_bps=9000;await assert.rejects(f.controller.verifyResult(trade),/visual_result_/);
});
for(const change of [{account:'REAL'},{phase:'OPEN'},{direction:'DOWN'},{asset:'USD/JPY'},{amount:'3.00'},{error:'FAILED'},{trade_id:'b'.repeat(24)},{result:'LOSS'}])test('result visual mismatch is rejected: '+JSON.stringify(change),async()=>{
 const f=fixture(),trade=f.close();Object.assign(f.pixels,change);await assert.rejects(f.controller.verifyResult(trade),/visual_result_not_confirmed/);
});
test('UNKNOWN is not presented as a verified financial settlement',async()=>{
 const f=fixture(),trade=f.close();trade.state='UNKNOWN';f.pixels.result='UNKNOWN';f.status.trades=[clone(trade)];await assert.rejects(f.controller.verifyResult(trade),/visual_result_not_confirmed/);
});
