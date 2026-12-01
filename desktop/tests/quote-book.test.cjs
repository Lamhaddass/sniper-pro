'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');const {QuoteBook}=require('../quote-book.cjs');const {project}=require('../browser-quotes.cjs');
const now=1793188802,context={asset:'EUR/USD',otc:true,step_seconds:60,context_id:'ctx'};
function seed(){return {kind:'history',symbol:'EURUSD_otc',period:60,event:'history/list/v2',schema:'v2_time_open_close_high_low',bars:[{time:now-62,open:1,high:2,low:.9,close:1.5}],ticks:[{symbol:'EURUSD_otc',time:now-.5,price:1.4}]}}

test('an auxiliary history book retains a complete older page across a subsequent packet',()=>{
 const book=new QuoteBook({keepBrokerPages:true});
 const sample=seed(), stamp=sample.bars[0].time-60*720;
 const old={...sample,bars:[{...sample.bars[0],time:stamp}]};
 const context={state:'observed',account_mode:'real',asset:'EUR/USD',otc:true,step_seconds:60};
 book.accept(old,now);
 book.accept(sample,now);
 assert.deepEqual(book.closedBrokerHistory(context,stamp,stamp+60,true).bars,old.bars);
 assert.deepEqual(book.closedBrokerHistory(context,stamp,stamp+60).bars,[]);
 book.clear();
 assert.equal(book.closedBrokerHistory(context,stamp,stamp+60,true),null);
});
function tick(book,time,price=1.6){book.accept({kind:'ticks',ticks:[{symbol:'EURUSD_otc',time,price}]},time)}
test('observed v2 seven-column rows discard metadata and validate OHLC',()=>{const v=project({asset:'EURUSD_otc',period:60,candles:[[now-62,1,1.5,2,.9,50,123]],history:[[now-.5,1.4,0]]},'history/list/v2');assert.equal(v.bars[0].close,1.5);assert.equal(v.ticks.length,1);assert.deepEqual(Object.keys(v.bars[0]).sort(),['close','high','low','open','time'])});
test('matching chart gets closed bars only; wrong asset OTC or period gets none',()=>{const b=new QuoteBook();b.accept(seed(),now);assert.equal(b.snapshot(context,true,now).bars.length,1);for(const c of [{...context,otc:false},{...context,asset:'USD/JPY'},{...context,step_seconds:300}])assert.equal(b.snapshot(c,true,now).state,'waiting')});
test('ready chart exposes the latest live price separately from closed analysis bars',()=>{
 const b=new QuoteBook();b.accept(seed(),now);
 const before=b.snapshot(context,true,now);
 tick(b,now+1,1.75);
 const after=b.snapshot(context,true,now+1);
 assert.equal(after.state,'ready');
 assert.equal(after.last_price,1.75);
 assert.equal(after.forming.close,1.75);
 assert.deepEqual(after.bars,before.bars);
 assert.equal(b.snapshot(context,false,now+1).last_price,undefined);
});
test('forming initial tick bucket is excluded; next fully observed bucket closes causally',()=>{const b=new QuoteBook();b.accept(seed(),now);for(let t=now+1;t<=now+119;t++)tick(b,t);const v=b.snapshot(context,true,now+119);assert.equal(v.bars.at(-1).time,now+58);assert(v.bars.every(c=>c.time+60<=now+119))});
test('disconnect, silent quotes, clearing and future ticks cannot keep an old decision alive',()=>{const b=new QuoteBook();b.accept(seed(),now);assert.equal(b.snapshot(context,false,now).state,'waiting');assert.equal(b.snapshot(context,true,now+11).state,'waiting');tick(b,now+1000);assert.equal(b.snapshot(context,true,now).state,'waiting');b.clear();assert.equal(b.snapshot(context,true,now).state,'waiting')});
test('a gap never fabricates missing OHLC; only the contiguous suffix is used',()=>{const b=new QuoteBook(),s=seed();s.bars.unshift({...s.bars[0],time:now-182});b.accept(s,now);assert.equal(b.snapshot(context,true,now).bars.length,1);for(let t=now+30;t<now+61;t++)tick(b,t);assert.equal(b.snapshot(context,true,now+60).bars.at(-1).time,now-62)});
test('a forming history row cannot become a stale closed candle just because wall time crosses a minute',()=>{
 const b=new QuoteBook(),start=now-2,s=seed();s.bars.push({time:start,open:1.4,high:1.4,low:1.4,close:1.4});s.ticks=[{symbol:'EURUSD_otc',time:start+55,price:1.5}];b.accept(s,start+55);
 tick(b,start+58,1.6);
 assert.equal(b.snapshot(context,true,start+60.2).bars.at(-1).time,start-60);
 tick(b,start+60.5,1.7);const closed=b.snapshot(context,true,start+60.5).bars.at(-1);
 assert.equal(closed.time,start);assert.equal(closed.open,1.4);assert.equal(closed.close,1.6);assert.equal(closed.high,1.6);
});
test('ticks alone populate only a chart preview, starting with the first complete observed minute',()=>{
 const b=new QuoteBook(),c={...context,state:'observed',account_mode:'real'},boundary=now+58;
 b.observe(c);tick(b,now);assert.equal(b.snapshot(c,true,now).last_price,1.6);
 assert.deepEqual(b.snapshot(c,true,now).bars,[]);
 assert.deepEqual(b.snapshot(c,true,now).forming,{time:now-2,open:1.6,high:1.6,low:1.6,close:1.6});
 for(let t=now+1;t<=boundary+60;t++)tick(b,t,t===boundary?1.2:t===boundary+59?1.8:1.6);
 const observed=b.snapshot(c,true,boundary+60);
 assert.equal(observed.state,'observing');
 assert.deepEqual(observed.bars,[{time:boundary,open:1.2,high:1.8,low:1.2,close:1.8}]);
 assert.deepEqual(b.snapshots(c,true,boundary+60),[]);
 b.observe({...c,account_mode:'demo',context_id:'next'});
 assert.equal(b.snapshot(c,true,boundary+60).state,'waiting');
});
test('tick-only chart rejects a gap at the end of a minute',()=>{
 const b=new QuoteBook(),c={...context,state:'observed',account_mode:'demo'},boundary=now+58;
 b.observe(c);
 for(let t=now;t<=boundary+52;t++)tick(b,t);
 tick(b,boundary+60);
 assert.deepEqual(b.snapshot(c,true,boundary+60).bars,[]);
 assert.equal(b.snapshot(c,true,boundary+60).forming.time,boundary+60);
});
test('old broker candles stay available as historical display without promoting later ticks',()=>{
 const book=new QuoteBook(),old=seed();old.bars[0].time-=3600;old.ticks=[];
 book.accept(old,now);
 let chart=book.snapshot(context,true,now);
 assert.equal(chart.state,'history_only');
 assert.deepEqual(chart.bars,old.bars);
 assert.equal(chart.last_price,null);
 tick(book,now,1.9);
 chart=book.snapshot(context,true,now);
 assert.deepEqual(chart.bars,old.bars);
 assert.equal(chart.last_price,1.9);
 assert.deepEqual(book.snapshots(context,true,now),[]);
 assert.equal(book.snapshot(context,false,now).state,'waiting');
});
test('reconnect combines matching closed chart history with fresh live ticks',()=>{
 const book=new QuoteBook();
 const demo={...context,state:'observed',account_mode:'demo',page_origin:'https://quotex.com'};
 book.observe(demo);book.accept(seed(),now);
 assert.equal(book.snapshot(demo,true,now).state,'ready');
 book.clear({keepHistory:true});book.observe(demo);
 assert.equal(book.snapshot(demo,false,now).state,'history_only');
 tick(book,now+1,1.9);
 const view=book.snapshot(demo,true,now+1);
 assert.equal(view.state,'ready');
 assert.deepEqual(view.bars,seed().bars);
 assert.equal(view.last_price,1.9);
 const watched=book.snapshots(demo,true,now+1);assert.equal(watched.length,1);assert.equal(watched[0].state,'ready');assert.equal(watched[0].bars.length,1);
 const real={...demo,account_mode:'real',context_id:'real'};
 book.clear();book.observe(real);
 assert.equal(book.snapshot(real,true,now+1).state,'waiting');
});
test('same-account context refresh preserves broker history and discards only tick-only partial books',()=>{
 const book=new QuoteBook(),demo={...context,state:'observed',account_mode:'demo',page_origin:'https://quotex.com'};
 book.observe(demo);book.accept(seed(),now);assert.equal(book.snapshot(demo,true,now).bars.length,1);
 const other={...demo,context_id:'new-context'};book.clear({keepHistory:true});book.observe(other);tick(book,now+1,1.9);
 const restored=book.snapshot(other,true,now+1);assert.equal(restored.state,'ready');assert.equal(restored.bars.length,1);assert.equal(restored.last_price,1.9);
 book.clear();book.observe({...other,account_mode:'real',context_id:'real'});assert.equal(book.snapshot({...other,account_mode:'real',context_id:'real'},true,now+1).state,'waiting');
});
test('old history can recover only when complete observed candles join the last broker candle',()=>{
 const start=now-2;
 const incoming=seed();
 incoming.bars=[{time:start-240,open:1,high:2,low:.9,close:1.5}];
 incoming.ticks=Array.from({length:299},(_,i)=>({symbol:incoming.symbol,time:start-181+i,price:1.5}));
 const received=start+120;
 for(const missingGap of [false,true]){
  const book=new QuoteBook();
  book.accept({...incoming,ticks:incoming.ticks.filter(t=>!missingGap||t.time<start-120||t.time>=start-108)},received);
  const view=book.snapshot(context,true,received);
  assert.equal(view.state,missingGap?'history_only':'ready');
  assert.equal(view.bars[0].time,start-240);
  if(!missingGap)assert.equal(view.bars.at(-1).time,start);
 }
});
