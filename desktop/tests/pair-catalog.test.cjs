'use strict';
const {test,before,after}=require('node:test'),assert=require('node:assert/strict'),path=require('path');
const {pairCatalogDOM,pairMenuDOM}=require('../pair-catalog.cjs');
let playwright;try{playwright=require('playwright')}catch{playwright=require(path.join(require('os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
let browser,page;
before(async()=>{browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});page=await browser.newPage({viewport:{width:1000,height:800}})});
after(async()=>{await browser?.close()});
const css='<style>body{margin:0;padding:10px;font:16px Arial}#header-mobile-asset-btn{display:block;width:250px;height:35px}.picker{position:absolute;left:20px;top:60px;width:360px;height:390px;padding:8px;background:#fff;border:1px solid #222;box-sizing:border-box}.list{height:260px;overflow-y:auto}.row{height:42px;display:flex;align-items:center;justify-content:space-between;padding:0 10px}.row b{display:inline-block}input{height:25px;margin:5px 0}button{padding:5px}</style>';
const header='<button id="header-mobile-asset-btn">USD/IDR (OTC) 93%</button>';
const row=(name,extra='')=>'<div class="row"><b>'+name+'</b><span>'+extra+'</span></div>';
async function set(body){await page.setContent(css+header+body)}
const read=details=>page.evaluate(pairCatalogDOM,details);

test('legacy array contract reads selected label, separated payout and normal/OTC labels',async()=>{
 await set('<div>'+row('EUR/USD','92%')+row('USD/JPY (OTC)','88%')+'</div>');
 assert.deepEqual(await read(false),['USD/IDR (OTC)','EUR/USD','USD/JPY (OTC)']);
});
test('visible flags and compact pair/payout text are accepted without catalogue guesses',async()=>{
 await set('<div>🇬🇧 GBP / USD (OTC)95%</div><div>EUR/CHF 80,50%</div><div>unrelated EUR/AUD advice</div>');
 assert.deepEqual(await read(false),['USD/IDR (OTC)','GBP/USD (OTC)','EUR/CHF']);
});
test('split OTC marker is associated only with its compact row',async()=>{
 await set('<section>'+row('EUR/USD','OTC')+row('GBP/USD','95%')+'</section>');
 assert.deepEqual(await read(false),['USD/IDR (OTC)','EUR/USD (OTC)','GBP/USD']);
});
test('hidden OTC marker cannot change a visible ordinary pair',async()=>{
 await set('<div class="row"><b>EUR/USD</b><span style="opacity:0">OTC</span></div>');
 assert.deepEqual(await read(false),['USD/IDR (OTC)','EUR/USD']);
});
test('hidden, transparent, clipped and occluded labels are excluded',async()=>{
 await set('<div hidden>GBP/USD</div><div style="opacity:0">EUR/JPY</div><div style="position:absolute;top:850px">AUD/USD</div><div style="position:absolute;left:500px;top:80px">CAD/JPY</div><div style="position:absolute;left:490px;top:70px;width:160px;height:70px;background:white;z-index:9"></div>');
 assert.deepEqual(await read(false),['USD/IDR (OTC)']);
});
test('visible password/OTP screen blocks catalogue, hidden password does not',async()=>{
 await set(row('EUR/USD')+'<input type="password">');assert.deepEqual(await read(false),[]);assert.equal((await read(true)).reason,'login_visible');
 await set(row('EUR/USD')+'<input type="password" hidden>');assert((await read(false)).includes('EUR/USD'));
 await set('<input autocomplete="one-time-code">');assert.deepEqual(await read(false),[]);
});
test('closed picker metadata is honest and still reports the selected pair',async()=>{
 await set('');const result=await read(true);assert.equal(result.open,false);assert.equal(result.selectedAsset,'USD/IDR (OTC)');assert.equal(result.scroll,null);assert.deepEqual(result.pairs,['USD/IDR (OTC)']);
});
test('semantic asset picker returns visible rows and scroll geometry without moving anything',async()=>{
 await set('<section class="picker" role="dialog"><input type="search" placeholder="Search"><div class="list">'+Array.from({length:14},(_,i)=>row(i%2?'EUR/USD':'GBP/JPY (OTC)','90%')).join('')+'</div></section>');
 const result=await read(true);assert.equal(result.open,true);assert.deepEqual(result.pairs,['GBP/JPY (OTC)','EUR/USD']);assert(result.scroll);assert.equal(result.scroll.scroll_top,0);assert.equal(result.scroll.at_end,false);assert(result.scroll.scroll_height>result.scroll.client_height);
 assert.equal(await page.locator('.list').evaluate(e=>e.scrollTop),0);assert.equal(result.search_value,'');
});
test('tall currency picker is recognized when its lower edge is below the viewport',async()=>{
 await set('<section style="position:absolute;left:20px;top:60px;width:850px;height:900px;background:white"><input placeholder="Search">'+row('EUR/USD (OTC)')+row('GBP/USD (OTC)')+'</section>');
 const result=await read(true);assert.equal(result.open,true);assert(result.pairs.includes('EUR/USD (OTC)'));
});
test('scroll end exposes only actually visible terminal rows and does not fabricate prior rows',async()=>{
 await set('<section class="picker" role="dialog"><input type="search"><div class="list">'+row('EUR/USD')+Array.from({length:12},()=>row('GBP/JPY (OTC)')).join('')+row('USD/ZAR')+'</div></section>');
 await page.locator('.list').evaluate(e=>e.scrollTop=e.scrollHeight);const result=await read(true);assert.equal(result.scroll.at_end,true);assert(result.pairs.includes('USD/ZAR'));assert(!result.pairs.includes('EUR/USD'));
});
test('Select trade pair dialog with separate profit columns excludes scroll-clipped names',async()=>{
 await set('<section class="picker" role="dialog" aria-label="Select trade pair"><h3>Select trade pair</h3><button>Close</button><div><button>CURRENCIES</button><button>CRYPTO</button><button>COMMODITIES</button><button>STOCKS</button></div><input placeholder="Search"><div class="list" style="height:170px">'+row('EUR/NZD(OTC)','-0.09% 92% 91%')+row('CAD/CHF (OTC)','+0.10% 91% 90%')+row('USD/ZAR','+0.04% 83% 82%')+row('EUR/USD','-0.04% 83% 82%')+row('GBP/AUD','+0.02% 82% 81%')+row('AUD/NZD','+0.02% 82% 81%')+'</div></section>');
 const result=await read(true);assert.equal(result.open,true);assert(result.scroll);assert(result.pairs.includes('EUR/NZD (OTC)'));assert(!result.pairs.includes('GBP/AUD'));assert(!result.pairs.includes('AUD/NZD'));assert.equal(result.categoryLabels.find(v=>v.label==='CURRENCIES').label,'CURRENCIES');
});
test('search-labelled generic dropdown is found without a private class selector',async()=>{
 await set('<article class="picker"><input placeholder="Buscar"><div class="list">'+row('EUR/USD')+row('CAD/CHF (OTC)')+'</div></article>');
 const result=await read(true);assert.equal(result.open,true);assert.deepEqual(result.pairs,['EUR/USD','CAD/CHF (OTC)']);
});
test('scanner prioritizes only visible pairs clearing the requested payout column',async()=>{
 const rateRow=(pair,m1,m5)=>'<div class="row"><b>'+pair+'</b><span>-0.30%</span><span>'+m1+'%</span><span>'+m5+'%</span></div>';
 await set('<section class="picker" role="dialog"><input type="search"><div class="list">'+
  rateRow('AUD/NZD (OTC)',80,69)+rateRow('USD/JPY',79.99,92)+rateRow('EUR/USD (OTC)',93,88)+'</div></section>');
 const inspect=period=>page.evaluate('('+pairMenuDOM.toString()+')(true,'+period+')');
 assert.deepEqual((await inspect(60)).payoutCandidates,['EUR/USD (OTC)','AUD/NZD (OTC)']);
 assert.deepEqual((await inspect(300)).payoutCandidates,['USD/JPY','EUR/USD (OTC)']);
 assert.equal(await page.locator('input').inputValue(),'');
});
test('filtered search and selected category are visible facts, not all-pair coverage',async()=>{
 await set('<section class="picker" role="dialog"><div><button role="tab" aria-selected="true">Currencies</button><button role="tab" aria-selected="false">Crypto</button></div><input type="search" value="EUR"><div>'+row('EUR/USD')+'</div></section>');
 const result=await read(true);assert.equal(result.search_value,'EUR');assert.equal(result.categoryLabels.find(v=>v.label==='Currencies').selected,true);assert.equal(result.categoryLabels.find(v=>v.label==='Crypto').selected,false);
});
test('unrelated visible pair text outside a picker is not part of picker rows',async()=>{
 await set('<aside style="position:absolute;left:500px;top:70px">AUD/CAD</aside><section class="picker" role="dialog"><input type="search">'+row('EUR/USD')+'</section>');
 assert((await read(false)).includes('AUD/CAD'));assert.deepEqual((await read(true)).pairs,['EUR/USD']);
});
test('multiple separate visible pickers abstain from scanning geometry',async()=>{
 await set('<section class="picker" role="dialog">'+row('EUR/USD')+'</section><section class="picker" role="dialog" style="left:500px">'+row('GBP/USD')+'</section>');
 const result=await read(true);assert.equal(result.open,false);assert.equal(result.reason,'picker_ambiguous');assert.equal(result.scroll,null);
});
test('open shadow-root picker labels and search are read as rendered UI',async()=>{
 await set('<qx-pair-picker style="display:block;position:absolute;left:20px;top:60px;width:380px;height:400px"></qx-pair-picker>');
 await page.locator('qx-pair-picker').evaluate(e=>e.attachShadow({mode:'open'}).innerHTML='<section role="dialog" style="width:350px;height:350px"><input type="search"><div style="height:35px">EUR/USD (OTC)</div><div style="height:35px">USD/JPY</div></section>');
 assert((await read(false)).includes('EUR/USD (OTC)'));const result=await page.evaluate(pairMenuDOM,true);assert.equal(result.open,true);assert.deepEqual(result.pairs,['EUR/USD (OTC)','USD/JPY']);
});
test('hidden ancestors cannot contribute labels or force OTP blocking',async()=>{
 await set('<section style="opacity:0">'+row('CAD/USD')+'<input autocomplete="one-time-code"></section>');assert.deepEqual(await read(false),['USD/IDR (OTC)']);
});
test('invalid names, repeated rows and unsupported asset formats do not create names',async()=>{
 await set(row('EUR/USD')+row('EUR/USD')+row('ABCDEF')+row('EUR/USDT')+row('AUDUSD')+row('Apple'));assert.deepEqual(await read(false),['USD/IDR (OTC)','EUR/USD']);
});
test('serialized details alias executes with no module globals',async()=>{
 await set('<section class="picker" role="listbox">'+row('EUR/USD')+'</section>');const value=await page.evaluate('('+pairMenuDOM.toString()+')(true)');assert.equal(value.open,true);assert.deepEqual(value.pairs,['EUR/USD']);
});
test('catalogue output is bounded to500 observed labels',async()=>{
 const labels=Array.from({length:600},(_,i)=>{const code=String.fromCharCode(65+Math.floor(i/676),65+Math.floor(i/26)%26,65+i%26);return '<span style="display:block">AAA/'+code+'</span>';}).join('');
 await set('<div style="display:grid;grid-template-columns:repeat(10,90px);font:6px/9px Arial">'+labels+'</div>');const result=await read(false);assert.equal(result.length,500);assert.equal(new Set(result).size,500);
});
