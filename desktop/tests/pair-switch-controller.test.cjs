'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');const {switchPair}=require('../pair-switch-controller.cjs');
function fixture(){
 const job={id:'job',asset:'EUR/USD (OTC)'},ctx={url:'https://quotex.com/en/demo-trade',generation:1},calls=[];let status={id:'job',state:'running'},phase=0;
 const adapter={context:()=>ctx,cancelled:()=>false,status:async()=>status,inspect:async()=>phase===0?{open:false,selectedAsset:'USD/JPY',reason:'closed'}:phase===1?{open:true,selectedAsset:'USD/JPY',search_value:''}:phase===2?{open:true,selectedAsset:'USD/JPY',search_value:'EUR/USD'}:{open:false,selectedAsset:job.asset},open:async()=>{calls.push('open');phase=1;return true},act:async(a)=>{calls.push(a);phase=a==='search'?2:3;return {state:a==='search'?'searching':'clicked'}},pause:async()=>{}};
 return {job,ctx,calls,adapter,cancel:()=>status={id:'job',state:'failed'}};
}
test('changes only the explicitly requested pair and requires visible confirmation',async()=>{const f=fixture();assert.deepEqual(await switchPair(f.adapter,f.job),{state:'complete',reason:'selected'});assert.deepEqual(f.calls,['open','search','select']);});
test('already selected pair is not clicked again',async()=>{const f=fixture();f.adapter.inspect=async()=>({open:false,selectedAsset:f.job.asset});assert.equal((await switchPair(f.adapter,f.job)).reason,'already_selected');assert.deepEqual(f.calls,[]);});
test('selected header can be occluded by the open picker',async()=>{const f=fixture(),inspect=f.adapter.inspect;f.adapter.inspect=async()=>{const r=await inspect();return r.open?{...r,selectedAsset:null}:r;};assert.equal((await switchPair(f.adapter,f.job)).reason,'selected');});
test('background monitor chooses from the opened picker before searching or clicking',async()=>{
 const f=fixture(), act=f.adapter.act, target=f.job.asset;
 f.job.asset='GBP/JPY';
 f.adapter.chooseTarget=menu=>{assert.equal(menu.open,true);return target;};
 f.adapter.act=(action,asset)=>{assert.equal(asset,target);if(action==='select')f.job.asset=target;return act(action);};
 assert.equal((await switchPair(f.adapter,f.job)).reason,'selected');
 assert.deepEqual(f.calls,['open','search','select']);
});
test('background direct selection waits for the selected pair identity without searching twice',async()=>{
 const f=fixture(),inspect=f.adapter.inspect;
 let selected=false;
 f.adapter.inspect=async()=>selected?{open:false,selectedAsset:f.job.asset}:
  {...await inspect(),payoutCandidates:[f.job.asset]};
 f.adapter.selectVisible=async asset=>{
  assert.equal(asset,f.job.asset);
  f.calls.push('visible');
  selected=true;
  return {state:'clicked'};
 };
 assert.equal((await switchPair(f.adapter,f.job)).reason,'selected');
 assert.deepEqual(f.calls,['open','visible']);
});
test('automatic rotation can leave an explicitly unrecognized visible asset',async()=>{const f=fixture(),inspect=f.adapter.inspect;f.job.allow_unrecognized_current=true;f.adapter.inspect=async()=>{const r=await inspect();return r.selectedAsset===f.job.asset?r:{...r,selectedAsset:null};};assert.equal((await switchPair(f.adapter,f.job)).reason,'selected');});
test('user cancel before search or select prevents further actions',async()=>{for(const at of [1,2]){const f=fixture(),pause=f.adapter.pause;let n=0;f.adapter.pause=async ms=>{await pause(ms);if(++n===at)f.cancel();};assert.equal((await switchPair(f.adapter,f.job)).reason,'interrupted');assert(!f.calls.includes('select'));}});
test('an expiring Radar opportunity closes its picker before selection',async()=>{
 const f=fixture(),pause=f.adapter.pause;
 f.job.radar_expires_at=Date.now()/1000+30;
 f.adapter.pause=async ms=>{await pause(ms);f.job.radar_expires_at=Date.now()/1000-1;};
 f.adapter.close=async()=>{f.calls.push('close');return true;};
 assert.equal((await switchPair(f.adapter,f.job)).reason,'interrupted');
 assert.deepEqual(f.calls,['open','close']);
});
test('interrupted job closes its own filtered picker and leaves a different query open',async()=>{
 for(const manual of [false,true]){
  const f=fixture(),inspect=f.adapter.inspect;
  let waits=0;
  f.adapter.pause=async()=>{if(++waits===2)f.cancel();};
  f.adapter.inspect=async()=>{const p=await inspect();return manual&&waits>=2?{...p,search_value:'GBP/USD'}:p;};
  f.adapter.close=async()=>{f.calls.push('close');return true;};
  assert.equal((await switchPair(f.adapter,f.job)).reason,'interrupted');
  assert.deepEqual(f.calls,manual?['open','search']:['open','search','close']);
 }
});
test('unknown, changed, or unconfirmed surfaces never report success',async()=>{for(const mutation of [f=>f.ctx.url='https://evil.test/trade',f=>f.adapter.inspect=async()=>({open:true,selectedAsset:'USD/JPY'}),f=>f.adapter.act=async a=>({state:a==='search'?'searching':'ambiguous'}),f=>{const old=f.adapter.pause;f.adapter.pause=async ms=>{await old(ms);f.ctx.generation++}}]){const f=fixture();mutation(f);assert.equal((await switchPair(f.adapter,f.job)).state,'failed');}});
test('failed automatic picker detection closes only the same active picker',async()=>{const f=fixture();f.adapter.inspect=async()=>({open:false,selectedAsset:'USD/JPY',reason:'picker_not_visible'});f.adapter.close=async()=>{f.calls.push('close');return true};assert.equal((await switchPair(f.adapter,f.job)).state,'failed');assert.deepEqual(f.calls,['open','close']);});
test('Radar can select a picker that opens after the short Chart Trade budget',async()=>{
 const f=fixture(),inspect=f.adapter.inspect;
 let reads=0;
 f.adapter.openAttempts=28;
 f.adapter.inspect=async()=>{
  const observed=await inspect();
  if(observed.open&&reads++<18)return {open:false,selectedAsset:'USD/JPY',reason:'picker_not_visible'};
  return observed;
 };
 assert.equal((await switchPair(f.adapter,f.job)).reason,'selected');
 assert.deepEqual(f.calls,['open','search','select']);
});
test('unsupported asset selection closes its picker and never reaches an order',async()=>{const f=fixture(),act=f.adapter.act;f.adapter.act=async action=>action==='search'?act(action):(f.calls.push(action),{state:'unavailable'});f.adapter.close=async()=>{f.calls.push('close');return true};assert.deepEqual(await switchPair(f.adapter,f.job),{state:'failed',reason:'unavailable'});assert.deepEqual(f.calls,['open','search','select','close']);});
test('waits for a delayed filtered row before selecting it',async()=>{
 const f=fixture(),act=f.adapter.act;let misses=0;
 f.adapter.act=async action=>{
  if(action==='search')return act(action);
  f.calls.push(action);
  if(misses++<2)return {state:'not_found'};
  return act(action);
 };
 assert.deepEqual(await switchPair(f.adapter,f.job),{state:'complete',reason:'selected'});
 assert.equal(misses,3);
});
test('waits for the broker header to confirm a slow successful selection',async()=>{
 const f=fixture(),inspect=f.adapter.inspect;let confirmations=0;
 f.adapter.inspect=async()=>{const r=await inspect();if(!r.open&&r.selectedAsset===f.job.asset&&confirmations++<12)return {...r,selectedAsset:'USD/JPY'};return r;};
 assert.deepEqual(await switchPair(f.adapter,f.job),{state:'complete',reason:'selected'});assert.equal(confirmations,13);
});
