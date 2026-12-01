'use strict';
const {test,before,after}=require('node:test'),assert=require('node:assert/strict'),path=require('path');
const {tradeObservationDOM}=require('../trade-observation.cjs');
let playwright;try{playwright=require('playwright')}catch{playwright=require(path.join(require('os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
let browser,page;
before(async()=>{browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});page=await browser.newPage({viewport:{width:1000,height:800}});});
after(async()=>{await browser?.close();});
const id='a0123456-1234-1234-1234-123456789abc';
const details=`<ul><li><label>ID</label>: ${id}</li><li><label>Close Time</label>: 2026-11-15 08:00:02.196</li></ul>`;
const stylesheet='<style>aside{width:240px;height:220px;overflow-y:auto;background:white}article{margin-block:10px}.summary{display:grid;grid-template-columns:1fr 1fr}li{margin-block:4px}</style>';
const row=(asset,receipt='')=>`<article><div class="summary"><b>${asset}</b><span>00:01:00</span><span>5 $</span><span>0.00 $</span></div>${receipt}</article>`;
const panel=(body,attributes='')=>`<aside ${attributes}><div>Trades <span>0</span></div>${body}</aside>`;

test('only expanded receipt verifies a close; zero displayed cash does not imply a loss',async()=>{
 await page.setContent(stylesheet+panel(row('EUR/GBP (OTC)',details)+row('USD/JPY')));
 const value=await page.evaluate(tradeObservationDOM);
 assert.equal(value.state,'observed');
 assert.deepEqual(value.rows,[
  {asset:'EUR/GBP (OTC)',duration:'00:01:00',stake:'5 $',shown_amount:'0.00 $',trade_id:id,closed_at:'2026-11-15 08:00:02.196'},
  {asset:'USD/JPY',duration:'00:01:00',stake:'5 $',shown_amount:'0.00 $',trade_id:null,closed_at:null}
 ]);
});

test('hidden and scroll-clipped trades and collapsed receipt fields are ignored',async()=>{
 await page.setContent(stylesheet+panel(row('EUR/GBP','<div hidden>'+details+'</div>')+'<div style="height:400px"></div>'+row('USD/JPY',details)));
 const value=await page.evaluate(tradeObservationDOM);
 assert.equal(value.rows.length,1);assert.equal(value.rows[0].trade_id,null);
 await page.setContent(stylesheet+panel(row('EUR/GBP',details),'hidden'));
 assert.deepEqual(await page.evaluate(tradeObservationDOM),{state:'panel_closed',rows:[]});
});

test('lookalike market widgets and unrelated funds are not collected',async()=>{
 await page.setContent(stylesheet+'<main>Trades'+row('EUR/GBP',details)+'</main>'+panel('<button>Deposit</button><span>17 $</span>'));
 assert.deepEqual(await page.evaluate(tradeObservationDOM),{state:'no_visible_rows',rows:[]});
});
