'use strict';
// Browser-rendered synthetic fixtures intercepted locally; never Quotex network.
const {test,before,after}=require('node:test'),assert=require('node:assert/strict'),path=require('path');
const {catalogActionDOM}=require('../catalog-actions.cjs');
const {pairSwitchDOM}=require('../pair-switch.cjs');
let playwright;try{playwright=require('playwright')}catch{playwright=require(path.join(require('os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
let browser,page,fixtureHTML='';const actions=new Function('args','return ('+catalogActionDOM.toString()+')(args.action,args.scroll,args.restoreOwner)');
before(async()=>{browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});page=await browser.newPage({viewport:{width:1000,height:800}});await page.route('**/*',route=>route.fulfill({status:200,contentType:'text/html',body:fixtureHTML}))});
after(async()=>browser?.close());
const CSS='<style>body{margin:0;font:16px Arial}#header-mobile-asset-btn{position:absolute;left:10px;top:10px;width:250px;height:35px}.picker{position:absolute;left:20px;top:70px;width:420px;height:490px;padding:10px;box-sizing:border-box;background:#fff;border:1px solid black}.picker h3{margin:5px 0}.picker button{padding:5px;margin:4px}.list{height:240px;overflow-y:auto;margin-top:8px;border:1px solid #222}.asset-row{display:block;width:90%;height:40px}.orders{position:absolute;left:680px;top:600px}</style>';
const HEADER='<button id="header-mobile-asset-btn">USD/IDR (OTC) 93%</button>';
function picker({hidden=false,id='picker',left=20,title='Select trade pair',semantic=true}={}){return `<section id="${id}" class="picker" ${semantic?'role="dialog"':''} style="left:${left}px" ${hidden?'hidden':''}><h3>${title}</h3><button data-event="close" aria-label="Close">Close</button><div><button data-event="currencies">CURRENCIES</button><button data-event="crypto">CRYPTO</button><button>COMMODITIES</button><button>STOCKS</button></div><input placeholder="Search"><div class="list">${Array.from({length:18},(_,i)=>`<button class="asset-row" data-event="asset">${i%2?'EUR/USD':'USD/JPY (OTC)'}</button>`).join('')}</div></section>`}
async function set(body,url='https://quotex.com/en/demo-trade'){
 fixtureHTML=CSS+HEADER+body+'<div class="orders"><button data-event="buy" id="trade-button-up">Buy</button><button data-event="sell" id="trade-button-down">Sell</button></div>';
 await page.goto(url);
 await page.evaluate(()=>{window.hit={header:0,currencies:0,crypto:0,close:0,asset:0,buy:0,sell:0};document.querySelector('#header-mobile-asset-btn').addEventListener('click',()=>{window.hit.header++;const menu=document.querySelector('#picker');if(menu)menu.hidden=false});for(const button of document.querySelectorAll('[data-event]'))button.addEventListener('click',()=>{window.hit[button.dataset.event]++;if(button.dataset.event==='close')button.closest('.picker').hidden=true})});
}
const act=(action,scroll=null,restoreOwner=false)=>page.evaluate(actions,{action,scroll,restoreOwner});
const hits=()=>page.evaluate(()=>window.hit);
test('pair selection checks the requested duration payout before the click',async()=>{
 for(const [rates,duration,allowed] of [[['65%','73%'],60,false],[['65%','80%'],300,true],[['70%','90%'],60,false],[['80%','70%'],60,true],[['90%'],300,false]]){
  await set('<section class="picker" role="dialog"><h3>Select trade pair</h3><input placeholder="Search" value="EUR/USD"><div data-event="asset"><b>EUR/USD</b>'+rates.map(rate=>'<span>'+rate+'</span>').join('')+'</div></section>');
  const state=await page.evaluate('('+pairSwitchDOM.toString()+')("select","EUR/USD",'+duration+')');
  assert.equal(state.state==='clicked',allowed);
  assert.equal((await hits()).asset,Number(allowed));
 }
});
test('pair selection recognizes a desktop row whose identity is split across nested spans',async()=>{
 await set('<section class="picker" role="dialog"><h3>Select trade pair</h3><input placeholder="Search" value="AUD/CAD"><div class="asset-row" data-event="asset" role="option"><span>AUD</span><i>/</i><span>CAD</span><small>(OTC)</small><span>82%</span><span>91%</span></div></section>');
 const state=await page.evaluate('('+pairSwitchDOM.toString()+')("select","AUD/CAD (OTC)",60)');
 assert.equal(state.state,'clicked');assert.equal((await hits()).asset,1);
});
test('background selection verifies the visible row and duration before skipping search',async()=>{
 const select=duration=>page.evaluate('('+pairSwitchDOM.toString()+')("select_visible","AUD/CAD (OTC)",'+duration+')');
 const available='<section class="picker" role="dialog"><h3>Select trade pair</h3><input placeholder="Search">'+
  '<button data-event="asset"><b>AUD/CAD (OTC)</b><span>70%</span><span>91%</span></button></section>';
 await set(available);
 assert.notEqual((await select(60)).state,'clicked');
 assert.equal((await select(300)).state,'clicked');
 assert.deepEqual(await hits(),{header:0,currencies:0,crypto:0,close:0,asset:1,buy:0,sell:0});
 await set(available.replace('<input placeholder="Search">','<input placeholder="Search" value="USD/JPY">'));
 assert.equal((await select(300)).state,'interrupted');
 assert.equal((await hits()).asset,0);
});
test('result follow-up only returns to the exact searched pair even when its payout dropped',async()=>{
 await set('<section class="picker" role="dialog"><h3>Select trade pair</h3><input placeholder="Search" value="EUR/USD"><button data-event="asset"><b>EUR/USD</b><span>65%</span><span>69%</span></button></section>');
 const run=action=>page.evaluate('('+pairSwitchDOM.toString()+')('+JSON.stringify(action)+',"EUR/USD",60)');
 assert.notEqual((await run('select')).state,'clicked');
 assert.equal((await run('observe_pair')).state,'clicked');
 const value=await hits();
 assert.equal(value.asset,1);
 assert.equal(value.buy,0);
 assert.equal(value.sell,0);
});
test('radar opens only a row at or above 75 percent for the requested duration',async()=>{
 await set('<section class="picker" role="dialog"><h3>Select trade pair</h3><input placeholder="Search" value="EUR/USD"><button data-event="asset"><b>EUR/USD</b><span>74.99%</span><span>75%</span></button></section>');
 const run=duration=>page.evaluate('('+pairSwitchDOM.toString()+')("select","EUR/USD",'+duration+',null,7500)');
 assert.notEqual((await run(60)).state,'clicked');
 assert.equal((await hits()).asset,0);
 assert.equal((await run(300)).state,'clicked');
 assert.equal((await hits()).asset,1);
});
async function scrollRect(){return page.locator('#picker .list').evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}})}
function noFinancialSelection(value){assert.equal(value.asset,0);assert.equal(value.buy,0);assert.equal(value.sell,0);assert.equal(value.crypto,0)}

test('normal picker flow opens only the asset header, chooses currencies, scrolls and closes without choosing any asset or order',async()=>{
 await set(picker({hidden:true}));assert.equal(await act('open'),true);assert.equal(await page.locator('#picker').isVisible(),true);assert.equal(await act('currencies'),true);
 await page.locator('#picker .list').evaluate(e=>e.scrollTop=300);const r=await scrollRect();assert.equal(await act('top',r),true);assert.equal(await page.locator('#picker .list').evaluate(e=>e.scrollTop),0);assert.equal(await act('next',r),true);assert.equal(await page.locator('#picker .list').evaluate(e=>e.scrollTop),180);
 assert.equal(await act('close'),true);assert.equal(await page.locator('#picker').isVisible(),false);const value=await hits();assert.equal(value.header,1);assert.equal(value.currencies,1);assert.equal(value.close,1);noFinancialSelection(value);
});
test('a named non-FX asset header can open the picker for safe rotation to a verified pair',async()=>{
 await set(picker({hidden:true}));await page.locator('#header-mobile-asset-btn').evaluate(e=>e.textContent='Cosmos (OTC) 92%');
 assert.equal(await act('open'),true);assert.equal(await page.locator('#picker').isVisible(),true);assert.equal((await hits()).header,1);
});
test('tall visible picker can be closed without selecting an asset or order',async()=>{
 await set(picker());await page.locator('#picker').evaluate(e=>e.style.height='900px');
 assert.equal(await act('close'),true);
 const value=await hits();assert.equal(value.close,1);noFinancialSelection(value);
});
test('unique visible picker without a semantic dialog still closes safely',async()=>{
 await set(picker({semantic:false}));await page.locator('#picker').evaluate(e=>e.style.height='900px');
 assert.equal(await act('close'),true);
 assert.equal(await page.locator('#picker').isVisible(),false);
 const value=await hits();assert.equal(value.close,1);noFinancialSelection(value);
});

test('non-semantic picker supports its own currency tab and scrolling',async()=>{
 await set(picker({semantic:false}));
 assert.equal(await act('currencies'),true);
 assert.equal(await act('next',await scrollRect()),true);
 assert.equal(await page.locator('#picker .list').evaluate(e=>e.scrollTop),180);
 noFinancialSelection(await hits());
});
test('an app-opened picker that appears after the switch deadline can be closed without selecting anything',async()=>{
 const html=picker({hidden:true,semantic:false}).replace('<button data-event="close" aria-label="Close">Close</button>',
  '<div class="asset-select__close" data-event="close" style="position:absolute;top:10px;right:12px;width:24px;height:24px"><svg width="16" height="16"></svg></div>');
 await set(html);
 await page.evaluate(()=>document.querySelector('#header-mobile-asset-btn').addEventListener('click',()=>{
  document.querySelector('#picker').hidden=true;
 }));
 assert.equal(await act('auto_open'),true);
 assert.equal(await act('auto_recover'),'pending');
 await page.evaluate(()=>{globalThis.__sniperChartPairPicker.openedAt-=60000;});
 assert.equal(await act('auto_recover'),'idle');
 await page.evaluate(()=>{document.querySelector('#picker').hidden=false;});
 assert.equal(await act('auto_recover'),'closing');
 assert.equal(await page.locator('#picker').isVisible(),false);
 assert.equal((await hits()).close,1);
 noFinancialSelection(await hits());
});
test('automated recovery leaves manual input and a manually opened picker alone',async()=>{
 await set(picker({hidden:true}));
 await page.locator('#header-mobile-asset-btn').click();
 assert.equal(await act('auto_open'),false);
 assert.equal(await act('auto_recover'),'clear');
 assert.equal(await page.locator('#picker').isVisible(),true);
 await set(picker({hidden:true}));
 assert.equal(await act('auto_open'),true);
 await page.getByPlaceholder('Search').pressSequentially('GBP/USD');
 assert.equal(await act('auto_active'),false);
 assert.equal(await act('auto_recover',null,true),'clear');
 assert.equal((await hits()).close,0);
 assert.equal(await page.getByPlaceholder('Search').inputValue(),'GBP/USD');
});
test('a switch owner can still close its late picker if renderer ownership is lost',async()=>{
 await set(picker({hidden:true}));
 assert.equal(await act('auto_open'),true);
 await page.evaluate(()=>globalThis.__sniperChartPairPicker.release());
 assert.equal(await act('auto_recover'),'clear');
 assert.equal(await page.locator('#picker').isVisible(),true);
 assert.equal(await act('auto_recover',null,true),'closing');
 assert.equal(await page.locator('#picker').isVisible(),false);
 noFinancialSelection(await hits());
});
test('only a verified owned picker can request a bounded fallback reload',async()=>{
 await set(picker({hidden:true}).replace('<button data-event="close" aria-label="Close">Close</button>',''));
 assert.equal(await act('auto_open'),true);
 assert.equal(await act('auto_recover'),'pending');
 await page.evaluate(()=>{globalThis.__sniperChartPairPicker.seenAt-=10000;});
 assert.equal(await act('auto_recover'),'reload');
 assert.equal(await act('auto_release'),true);
 assert.equal(await act('auto_recover'),'clear');
 noFinancialSelection(await hits());
});
test('wrong origin, protocol or non-chart path prevents every action before touching the DOM',async()=>{
 for(const url of ['https://evil.test/en/demo-trade','https://quotex.com/en/account']){
  await set(picker(),url);
  for(const action of ['open','currencies','close','top','next'])assert.equal(await act(action,{x:30,y:200,width:350,height:200}),false,url+' '+action);
  assert.deepEqual(await hits(),{header:0,currencies:0,crypto:0,close:0,asset:0,buy:0,sell:0});
 }
 // Chrome can upgrade an HTTP navigation to HTTPS before the fixture sees it.
 // Pass the HTTP location directly to test the protocol guard.
 const insecureLocation={href:'http://quotex.com/en/demo-trade',protocol:'http:',hostname:'quotex.com',pathname:'/en/demo-trade'};
 const runInsecure=new Function('location','action','scroll','return ('+catalogActionDOM.toString()+')(action,scroll)');
 for(const action of ['open','currencies','close','top','next'])assert.equal(runInsecure(insecureLocation,action,{x:30,y:200,width:350,height:200}),false,action);
});
test('visible password or OTP blocks navigation; a hidden password field does not block the ordinary header',async()=>{
 for(const input of ['<input type="password" style="position:absolute;left:600px;top:20px">','<input autocomplete="one-time-code" style="position:absolute;left:600px;top:20px">']){await set(picker()+input);for(const name of ['open','currencies','close'])assert.equal(await act(name),false);noFinancialSelection(await hits());assert.equal((await hits()).header,0)}
 await set(picker({hidden:true})+'<input type="password" hidden>');assert.equal(await act('open'),true);assert.equal((await hits()).header,1);noFinancialSelection(await hits());
});
test('two visible matching dialogs abstain rather than toggling the asset header or selecting a dialog',async()=>{
 await set(picker()+picker({id:'other',left:520,title:'Currency picker'}));for(const name of ['open','currencies','close','top','next'])assert.equal(await act(name,{x:30,y:200,width:350,height:200}),false);assert.deepEqual(await hits(),{header:0,currencies:0,crypto:0,close:0,asset:0,buy:0,sell:0});
});
test('hidden and occluded targets are never clicked',async()=>{
 await set(picker({hidden:true}));await page.locator('#header-mobile-asset-btn').evaluate(e=>e.hidden=true);assert.equal(await act('open'),false);assert.equal((await hits()).header,0);
 await set(picker());await page.locator('[data-event=currencies]').evaluate(e=>e.hidden=true);assert.equal(await act('currencies'),false);assert.equal((await hits()).currencies,0);
 await set(picker()+'<div style="position:fixed;inset:0;background:#777;z-index:99"></div>');for(const name of ['open','currencies','close','top','next'])assert.equal(await act(name,{x:30,y:200,width:350,height:200}),false);assert.deepEqual(await hits(),{header:0,currencies:0,crypto:0,close:0,asset:0,buy:0,sell:0});
});
test('unsupported actions and non-finite or offscreen scroll requests cannot reach asset rows, accounts or trade controls',async()=>{
 await set(picker());for(const name of ['buy','sell','select','account','login','unknown'])assert.equal(await act(name),false);
 for(const r of [null,{x:NaN,y:1,width:100,height:100},{x:1,y:Infinity,width:100,height:100},{x:1100,y:100,width:100,height:100},{x:1,y:900,width:100,height:100}])assert.equal(await act('next',r),false);
 assert.equal(await page.locator('#picker .list').evaluate(e=>e.scrollTop),0);assert.deepEqual(await hits(),{header:0,currencies:0,crypto:0,close:0,asset:0,buy:0,sell:0});
});
