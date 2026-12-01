'use strict';const {test}=require('node:test'),assert=require('node:assert/strict');const {syncDuration}=require('../duration-sync-controller.cjs');
function fixture(){const job={id:'abc',seconds:300},ctx={url:'https://quotex.com/en/demo-trade',generation:1},state={asset:'EUR/USD',account:'demo',candles:60,expiry:60,expiry_editable:true},calls=[];let status={id:'abc',state:'running'};return {job,ctx,state,calls,cancel:()=>status.state='failed',adapter:{context:()=>ctx,cancelled:()=>false,status:async()=>status,inspect:async()=>({...state}),openCandles:async()=>{calls.push('open');return true},selectCandles:async n=>{calls.push('candles');state.candles=n;return true},setExpiry:async n=>{calls.push('expiry');state.expiry=n;return true},pause:async()=>{}}};}
test('verifies both independent settings before success',async()=>{const f=fixture();assert.equal((await syncDuration(f.adapter,f.job)).reason,'matched');assert.deepEqual(f.calls,['open','candles','expiry']);});
test('locked expiry blocks before changing the chart',async()=>{const f=fixture();f.state.expiry_editable=false;assert.equal((await syncDuration(f.adapter,f.job)).reason,'expiry_locked');assert.deepEqual(f.calls,[]);});
test('a disabled timer with a visible picker still requires matching readback',async()=>{
 const f=fixture();f.state.expiry_editable=false;f.state.expiry_picker=true;
 assert.equal((await syncDuration(f.adapter,f.job)).reason,'matched');
 assert.deepEqual(f.calls,['open','candles','expiry']);
});
test('timer selection guard rejects an account change while the picker opens',async()=>{
 const f=fixture();f.state.expiry_editable=false;f.state.expiry_picker=true;
 f.adapter.setExpiry=async(_seconds,verify)=>{
  assert.equal(await verify(),true);
  f.state.account='real';
  assert.equal(await verify(),false);
  return false;
 };
 assert.equal((await syncDuration(f.adapter,f.job)).state,'failed');
 assert.equal(f.state.expiry,60);
});
test('already matching settings need no write',async()=>{const f=fixture();f.state.expiry=300;f.state.candles=300;f.state.expiry_editable=false;assert.equal((await syncDuration(f.adapter,f.job)).reason,'matched');assert.deepEqual(f.calls,[]);});
test('changing asset or cancellation stops before writing expiry',async()=>{for(const mode of ['asset','cancel']){const f=fixture(),orig=f.adapter.selectCandles;f.adapter.selectCandles=async n=>{await orig(n);if(mode==='asset')f.state.asset='USD/JPY';else f.cancel();return true};assert.equal((await syncDuration(f.adapter,f.job)).state,'failed');assert(!f.calls.includes('expiry'));}});
test('no success without verified timer and chart',async()=>{const f=fixture();f.adapter.setExpiry=async()=>true;assert.equal((await syncDuration(f.adapter,f.job)).state,'failed');});
test('can synchronize from a different valid interval and timer value',async()=>{const f=fixture();f.state.candles=15;f.state.expiry=120;assert.equal((await syncDuration(f.adapter,f.job)).reason,'matched');});
function settingsFixture(){
 const f=fixture();
 f.job.settings={seconds:300,chart_seconds:60,asset:'EUR/USD',account_mode:'demo',balance:'100.00',currency:'$',amount:'2.50'};
 f.state.cash={state:'observed',account_mode:'demo',balance:'100.00',currency:'$'};
 f.state.investment={state:'amount_field_observed',value:'1.00 $'};
 f.adapter.fillAmount=async amount=>{f.calls.push('investment');f.state.investment.value=amount+' $';return true;};
 return f;
}
test('applies selected timer and investment separately and leaves a matching timeframe alone',async()=>{
 const f=settingsFixture();
 assert.deepEqual(await syncDuration(f.adapter,f.job),{state:'complete',reason:'matched',fields:{candles:60,timer:300,investment_matched:true}});
 assert.deepEqual(f.calls,['expiry','investment']);
 assert.equal(f.state.candles,60);
 assert.equal(f.state.expiry,300);
 assert.equal(f.state.investment.value,'2.50 $');
});
test('locked timer allows a separate chart and investment readback without claiming completion',async()=>{
 const locked=settingsFixture();locked.state.expiry_editable=false;locked.job.settings.chart_seconds=300;
 assert.deepEqual(await syncDuration(locked.adapter,locked.job),{state:'failed',reason:'expiry_locked',fields:{candles:300,timer:60,investment_matched:true}});
 assert.deepEqual(locked.calls,['open','candles','investment']);
});
test('a changed account stops before writing investment',async()=>{
 const changed=settingsFixture();
 changed.adapter.setExpiry=async n=>{changed.state.expiry=n;changed.state.account='real';return true;};
 assert.equal((await syncDuration(changed.adapter,changed.job)).reason,'interrupted');
 assert(!changed.calls.includes('investment'));
});
test('a write acknowledgement alone cannot prove that the investment applied',async()=>{
 const f=settingsFixture();f.adapter.fillAmount=async()=>true;
 assert.equal((await syncDuration(f.adapter,f.job)).reason,'amount_unverified');
});
