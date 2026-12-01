'use strict';
// Synthetic picker pages and scroll observations; no website, prices or orders.
const {test}=require('node:test');const assert=require('node:assert/strict');
const {scanCatalog,allowedCatalogURL}=require('../catalog-scan.cjs');
function name(i){const letters='ABCDEFGHIJKLMNOPQRSTUVWXYZ';return 'AAA/'+letters[Math.floor(i/676)%26]+letters[Math.floor(i/26)%26]+letters[i%26]+(i%3===0?' (OTC)':'')}
function fixture(options={}){
 let now=1000,top=options.initialTop||0,open=options.open!==false,category=false,endReads=0;
 const names=Array.from({length:options.count??44},(_,i)=>name(i));const calls=[],context={url:'https://quotex.com/en/demo-trade',generation:1};let isCancelled=false;
 const hooks={};
 const viewport=11*40,maxTop=()=>Math.max(0,names.length*40-viewport);
 function frame(){
  if(options.lazy&&top>=maxTop()&&endReads++===1){for(let i=names.length,n=i+4;i<n;i++)names.push(name(i))}
  return {open,pairs:open?names.slice(Math.floor(top/40),Math.floor(top/40)+11):['USD/IDR (OTC)'],selectedAsset:open?null:'USD/IDR (OTC)',categoryLabels:open?[{label:'CURRENCIES',selected:category}]:[],search_value:options.search||'',reason:options.login?'login_visible':'visible_picker_labels_only',scroll:open&&!options.noScroll&&names.length>11?{x:10,y:110,width:400,height:viewport,scroll_top:top,scroll_height:names.length*40,client_height:viewport,at_end:top+viewport>=names.length*40-2}:null};
 }
 const adapter={context:()=>({...context}),clock:()=>now,cancelled:()=>isCancelled,
  async inspect(){calls.push({action:'inspect'});let f=frame();if(hooks.inspect)f=await hooks.inspect(f)||f;return f},
  async pause(ms){calls.push({action:'pause',ms});now+=ms;if(hooks.pause)await hooks.pause(ms)},
  async act(action,scroll){calls.push({action,scroll:scroll?{...scroll}:null});if(hooks.act){const result=await hooks.act(action,scroll);if(result!==undefined)return result}
   if(action==='open'){if(options.openRejected)return false;open=true;return true}
   if(action==='currencies'){if(options.noCurrencies)return false;category=true;return true}
   if(action==='top'){if(!options.ignoreTop)top=0;return true}
   if(action==='next'){if(!options.stall)top=Math.min(maxTop(),top+8*40);return true}
   if(action==='close'){if(options.closeRejected)return false;open=false;return true}
   throw Error('unapproved action')
  }
 };
 return {adapter,names,calls,context,hooks,cancel:()=>{isCancelled=true},get top(){return top},get open(){return open}};
}
test('only exact approved chart URLs are eligible',()=>{
 for(const url of ['https://quotex.com/en/demo-trade','https://qxbroker.com/en/trade','https://www.quotex.com/fr/demo-trade/','https://quotex.com/demo-trade'])assert.equal(allowedCatalogURL(url),true,url);
 for(const url of ['https://evil.test/en/demo-trade','http://quotex.com/en/demo-trade','https://quotex.com.evil.test/en/demo-trade','https://user:secret@quotex.com/en/demo-trade','https://quotex.com/en/demo-trade?foo=1','https://quotex.com/en/demo-trade#other','https://quotex.com/en/account','file:///en/demo-trade','https://quotex.com:8443/en/demo-trade'])assert.equal(allowedCatalogURL(url),false,url);
});
test('all44 names are read through11-row windows with overlap and stable end confirmation',async()=>{
 const f=fixture(),result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(result.reason,'end_reached');assert.deepEqual(result.pairs,[...f.names].sort());assert(f.calls.filter(c=>c.action==='next').length>=4);assert.equal(f.open,false);assert.equal(f.calls.filter(c=>c.action==='close').length,1);assert(f.calls.every(c=>['inspect','pause','open','currencies','top','next','close'].includes(c.action)));
});
test('closed picker is explicitly opened and currency category selected before reading',async()=>{
 const f=fixture({open:false});const result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(f.calls.filter(c=>c.action==='open').length,1);assert(f.calls.findIndex(c=>c.action==='currencies')>f.calls.findIndex(c=>c.action==='open'));
});
test('Chart Trade catalog scan leaves an already open manual picker alone',async()=>{
 const f=fixture(),result=await scanCatalog(f.adapter,{respectOpenPicker:true});
 assert.equal(result.detail,'picker_already_open');
 assert.equal(f.open,true);
 assert.deepEqual(f.calls.map(call=>call.action),['inspect']);
});
test('starting at bottom resets to top rather than calling the partial list complete',async()=>{
 const f=fixture({initialTop:1320});const result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(result.pairs.length,44);assert(result.pairs.includes(name(0)));assert(f.calls.some(c=>c.action==='top'));
});
test('top movement that does not apply prevents complete status',async()=>{
 const f=fixture({initialTop:1320,ignoreTop:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.reason,'interrupted');assert.equal(result.detail,'scroll_top_not_reached');assert.equal(result.pairs.length,11);assert(!f.calls.some(c=>c.action==='next'));
});
test('new rows appended at the apparent bottom must be traversed before completion',async()=>{
 const f=fixture({lazy:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(result.pairs.length,48);assert.deepEqual(result.pairs,[...f.names].sort());
});
test('one small non-scrolling list still needs stable second observation',async()=>{
 const f=fixture({count:5,noScroll:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(result.pairs.length,5);assert.equal(f.calls.filter(c=>c.action==='next').length,0);assert(f.calls.filter(c=>c.action==='inspect').length>=3);
});
test('end labels that keep changing cannot be declared a stable completed list',async()=>{
 const f=fixture({count:5,noScroll:true});let round=0;f.hooks.inspect=frame=>({...frame,pairs:[name(round++)]});const result=await scanCatalog(f.adapter,{maxSteps:3});assert.equal(result.complete,false);assert.equal(result.reason,'scroll_limit');assert(result.pairs.length>=3);
});
test('empty picker does not manufacture a catalogue or success',async()=>{
 const f=fixture({count:0,noScroll:true});const result=await scanCatalog(f.adapter,{maxSteps:2});assert.equal(result.complete,false);assert.equal(result.reason,'menu_unavailable');assert.deepEqual(result.pairs,[]);
});
test('active search is rejected without clearing or changing currency category',async()=>{
 const f=fixture({search:'EUR'});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.detail,'search_active');assert.equal(result.reason,'interrupted');assert.deepEqual(result.pairs,[]);assert(!f.calls.some(c=>c.action==='currencies'));assert.equal(f.open,true);
});
test('missing currency tab blocks scanning another category',async()=>{
 const f=fixture({noCurrencies:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.detail,'currency_tab_unavailable');assert.deepEqual(result.pairs,[]);assert(!f.calls.some(c=>c.action==='top'||c.action==='next'));
});
test('visible login blocks opening the asset picker',async()=>{
 const f=fixture({open:false,login:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.detail,'login_visible');assert(!f.calls.some(c=>c.action==='open'||c.action==='close'));
});
test('rejected picker opening is reported without unrelated cleanup clicks',async()=>{
 const f=fixture({open:false,openRejected:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.detail,'picker_open_rejected');assert(!f.calls.some(c=>c.action==='close'));
});
test('a picker opened by the scan is cleaned up even when inspection cannot see it',async()=>{
 const f=fixture({open:false});
 f.hooks.inspect=frame=>({...frame,open:false,reason:'picker_not_visible'});
 const result=await scanCatalog(f.adapter);
 assert.equal(result.complete,false);
 assert.equal(f.open,false);
 assert.equal(f.calls.filter(c=>c.action==='close').length,1);
});
test('three unchanged scroll attempts return partial evidence',async()=>{
 const f=fixture({stall:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.reason,'no_new_rows');assert.equal(result.pairs.length,11);assert.equal(f.calls.filter(c=>c.action==='next').length,3);assert.equal(f.open,false);
});
test('step limit is enforced while preserving names actually observed',async()=>{
 const f=fixture({count:100});const result=await scanCatalog(f.adapter,{maxSteps:2});assert.equal(result.complete,false);assert.equal(result.reason,'scroll_limit');assert.equal(result.steps,2);assert(result.pairs.length>11&&result.pairs.length<100);
});
test('virtual clock timeout closes the same picker and leaves incomplete evidence',async()=>{
 const f=fixture();const result=await scanCatalog(f.adapter,{maxMs:200});assert.equal(result.complete,false);assert.equal(result.reason,'timeout');assert.equal(f.open,false);
});
test('a hanging read is bounded by an actual deadline',async()=>{
 const f=fixture();f.hooks.inspect=()=>new Promise(()=>{});const started=Date.now(),result=await scanCatalog(f.adapter,{maxMs:25});assert.equal(result.reason,'timeout');assert.equal(result.detail,'adapter_deadline');assert(Date.now()-started<1000);assert(!f.calls.some(c=>c.action==='next'));
});
for(const field of ['url','generation'])test('changed '+field+' cancels input and never cleans up a different document',async()=>{
 const f=fixture();f.hooks.act=action=>{if(action==='next')f.context[field]=field==='url'?'https://quotex.com/en/trade':2};const result=await scanCatalog(f.adapter);assert.equal(result.reason,'interrupted');assert.equal(result.complete,false);assert.equal(result.pairs.length,11);assert(!f.calls.some(c=>c.action==='close'));
});
test('cancellation during wait prevents all subsequent clicks',async()=>{
 const f=fixture();f.hooks.pause=()=>f.cancel();const result=await scanCatalog(f.adapter);assert.equal(result.reason,'interrupted');assert(!f.calls.some(c=>c.action==='top'||c.action==='next'||c.action==='close'));
});
test('unapproved URL is rejected before reading or opening anything',async()=>{
 const f=fixture();f.context.url='https://evil.test/en/demo-trade';const result=await scanCatalog(f.adapter);assert.equal(result.reason,'interrupted');assert.equal(result.detail,'approved_chart_required');assert.deepEqual(f.calls,[]);
});
test('malformed scroll geometry fails closed rather than claiming the end',async()=>{
 const f=fixture();f.hooks.inspect=frame=>({...frame,scroll:{...frame.scroll,at_end:true}});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.detail,'invalid_scroll_observation');assert(!f.calls.some(c=>c.action==='next'));
});
test('unrecognized names are ignored and duplicate visible names are deduplicated',async()=>{
 const f=fixture({count:5,noScroll:true});f.hooks.inspect=frame=>({...frame,pairs:[...frame.pairs,frame.pairs[0],'BUY','EURUSD','EUR/USD advice']});const result=await scanCatalog(f.adapter);assert.equal(result.complete,true);assert.equal(result.pairs.length,5);
});
test('more than500 distinct observed names stops with a bounded partial catalogue',async()=>{
 const f=fixture({count:550});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.reason,'scroll_limit');assert.equal(result.detail,'catalogue_name_limit');assert.equal(result.pairs.length,500);
});
test('failed cleanup is visible and cannot be presented as an unqualified success',async()=>{
 const f=fixture({count:5,noScroll:true,closeRejected:true});const result=await scanCatalog(f.adapter);assert.equal(result.complete,false);assert.equal(result.reason,'interrupted');assert.equal(result.detail,'picker_close_rejected');assert.equal(result.pairs.length,5);
});
test('invalid adapter options are rejected before any UI access',async()=>{
 const f=fixture();for(const options of [{maxSteps:0},{maxSteps:201},{maxMs:0},{maxMs:60001}])await assert.rejects(scanCatalog(f.adapter,options),/invalid_catalog_scan_adapter/);assert.deepEqual(f.calls,[]);
});
