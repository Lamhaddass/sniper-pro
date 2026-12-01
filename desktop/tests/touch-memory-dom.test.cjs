'use strict';
const {test,before,after}=require('node:test'),assert=require('node:assert/strict'),path=require('path');
const {touchMemoryDOM}=require('../touch-memory-dom.cjs');
let playwright;try{playwright=require('playwright')}catch{playwright=require(path.join(require('os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
let browser,page;
before(async()=>{browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});page=await browser.newPage()});
after(async()=>{await browser?.close()});
test('inventory recognizes controls without clicking or returning private labels or positions',async()=>{
 await page.setContent('<button id="trade-button-up">Buy</button><button>Deposit</button><button>Trades</button><button>Private fixture name</button><button hidden>Withdraw</button>');
 await page.evaluate(()=>{window.clickCount=0;document.addEventListener('click',()=>window.clickCount++)});
 const result=await page.evaluate(touchMemoryDOM);
 assert.deepEqual(result,{controls:['buy','deposit','trades'],visible_count:4,unknown_count:1,view:'chart'});
 assert.equal(await page.evaluate(()=>window.clickCount),0);
});
test('discovering the indicator section returns fixed control types only',async()=>{
 await page.setContent('<button>Indicators</button><button>RSI</button><button>5m</button>');
 assert.deepEqual(await page.evaluate(touchMemoryDOM),{controls:['indicator_option','indicators','timeframe'],visible_count:3,unknown_count:0,view:'chart_tools'});
});
test('login controls stop observation',async()=>{
 await page.setContent('<input type=password><button>Buy</button>');
 assert.equal(await page.evaluate(touchMemoryDOM),null);
});
