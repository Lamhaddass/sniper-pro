'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');const {FeedRecovery,ChartStartupRecovery,recoveryAccount}=require('../feed-recovery.cjs');
const {EventEmitter}=require('node:events');const {attachReceivedQuotes}=require('../browser-quotes.cjs');const {QuoteBook}=require('../quote-book.cjs');
const ready={connected:false,accountMode:'demo',allowed:true,loading:false,loginVisible:false};
test('cold chart retries its normal shell once after 30 seconds and guards manual surfaces',()=>{
 const chart={url:'https://quotex.com/en/trade',identified:false,allowed:true,loading:false,protectedPage:false,pickerOpen:false};
 const startup=new ChartStartupRecovery();
 assert.equal(startup.check(chart,0),false);
 assert.equal(startup.check(chart,29999),false);
 assert.equal(startup.check(chart,30000),true);
 assert.equal(startup.check(chart,90000),false);
 for(const patch of [{protectedPage:null},{protectedPage:true},{pickerOpen:true},{allowed:false},{loading:true}]){
  const guarded=new ChartStartupRecovery();
  guarded.check(chart,0);
  assert.equal(guarded.check({...chart,...patch},45000),false);
  assert.equal(guarded.check(chart,46000),false);
 }
 const observed=new ChartStartupRecovery();
 observed.check({...chart,identified:true},0);
 assert.equal(observed.check(chart,90000),false);
});
test('bounded chart recovery waits, rate limits and stops after two attempts',()=>{const r=new FeedRecovery();assert.equal(r.check(ready,0),false);assert.equal(r.check(ready,44999),false);assert.equal(r.check(ready,45000),true);assert.equal(r.check(ready,46000),false);assert.equal(r.check(ready,345000),true);assert.equal(r.check(ready,700000),false);assert.equal(r.last,'recovery_limit');assert.equal(r.check({...ready,connected:true},701000),false);assert.equal(r.last,'connected')});
test('REAL chart can reload without switching account, while login and unknown states cannot',()=>{const r=new FeedRecovery();assert.equal(r.check({...ready,accountMode:'real'},0),false);assert.equal(r.check({...ready,accountMode:'real'},45000),true);for(const patch of [{accountMode:'unknown'},{allowed:false},{loading:true},{loginVisible:true}]){const other=new FeedRecovery();other.check({...ready,...patch},0);assert.equal(other.check({...ready,...patch},60000),false);assert.equal(other.attempts.length,0)}});
test('an open trade panel postpones reload and closing it starts a new wait',()=>{const r=new FeedRecovery();r.check(ready,0);assert.equal(r.check({...ready,tradePanelOpen:true},50000),false);assert.equal(r.check({...ready,tradePanelOpen:true},70000),false);assert.equal(r.check(ready,71000),false);assert.equal(r.check(ready,115999),false);assert.equal(r.check(ready,116000),true)});
test('a blank chart can recover only on the same recently verified trade page',()=>{
 const url='https://quotex.com/en/trade',verified={url,accountMode:'real',at:1000};
 assert.equal(recoveryAccount('unknown',verified,url,false,46000),'real');
 assert.equal(recoveryAccount('unknown',verified,url,true,46000),'unknown');
 assert.equal(recoveryAccount('unknown',verified,url,undefined,46000),'unknown');
 assert.equal(recoveryAccount('unknown',verified,'https://quotex.com/en/demo-trade',false,46000),'unknown');
 assert.equal(recoveryAccount('unknown',verified,url,false,901001),'unknown');
});
test('closing one approved socket cannot clear another live socket feed',async()=>{const debug=new EventEmitter();let drops=0;Object.assign(debug,{attach(){},isAttached:()=>true,detach(){},sendCommand:async()=>{}});const adapter=attachReceivedQuotes({debugger:debug},()=>{},()=>true,()=>drops++);await new Promise(r=>setImmediate(r));for(const id of ['one','two'])debug.emit('message',{},'Network.webSocketCreated',{requestId:id,url:'wss://ws2.qxbroker.com/socket.io/'});debug.emit('message',{},'Network.webSocketClosed',{requestId:'one'});assert.equal(drops,0);assert.equal(adapter.status().approved_sockets,1);debug.emit('message',{},'Network.webSocketClosed',{requestId:'two'});assert.equal(drops,1);adapter.close()});
test('pair snapshots expose a separate observed forming candle without including it in closed bars',()=>{const b=new QuoteBook(),now=1793188802;b.accept({kind:'history',symbol:'EURUSD_otc',period:60,event:'history/list/v2',schema:'v2_time_open_close_high_low',bars:[{time:now-62,open:1,high:2,low:.9,close:1.2}],ticks:[{symbol:'EURUSD_otc',time:now-.1,price:1.3}]},now);const rows=b.snapshots({context_id:'ctx'},true,now);assert.equal(rows.length,1);assert.equal(rows[0].bars.length,1);assert.equal(rows[0].live.time,now-2);assert.equal(rows[0].live.complete_open_observed,false);assert(rows[0].bars.every(c=>c.time+60<=now));assert.equal(b.snapshots({context_id:'ctx'},false,now)[0].live,null)});
test('fresh matching ticks restore analyzable broker closed bars after a chart context reload',()=>{
 const b=new QuoteBook(),now=1793188862,context={state:'observed',context_id:'ctx',asset:'EUR/USD',otc:true,step_seconds:60,page_origin:'https://quotex.com',account_mode:'real'};
 b.observe(context);
 b.accept({kind:'history',symbol:'EURUSD_otc',period:60,event:'history/list/v2',schema:'v2_time_open_close_high_low',bars:[{time:now-122,open:1,high:1.2,low:.9,close:1.1},{time:now-62,open:1.1,high:1.3,low:1,close:1.2}],ticks:[]},now);
 assert.equal(b.snapshot(context,true,now).state,'history_only');
 b.clear({keepHistory:true});b.observe(context);
 b.accept({kind:'ticks',ticks:[{symbol:'EURUSD_otc',time:now-.2,price:1.25}]},now);
 const restored=b.snapshot(context,true,now);assert.equal(restored.state,'ready');assert.equal(restored.bars.length,2);assert(restored.forming);assert(restored.bars.every(row=>row.time+60<=now));
});
