'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

test('startup SmartTouch clicks only the trusted Chart Trade button once',()=>{
 const source=fs.readFileSync(path.join(__dirname,'..','shell.js'),'utf8');
 const startup=source.match(/requestAnimationFrame\(\(\)=>\$\('open-demo'\)\.click\(\)\)/g)||[];
 assert.equal(startup.length,1);
 assert.equal(source.includes("$('open-demo').onclick=()=>call($('open-demo'),()=>window.workspace.openDemo())"),true);
 assert.equal(/requestAnimationFrame[^\n]*(?:trade-button|Buy|Sell|buy|sell)/.test(source),false);
});

test('main process does not race the renderer startup with a second chart load',()=>{
 const source=fs.readFileSync(path.join(__dirname,'..','main.cjs'),'utf8');
 const handler=source.match(/ipcMain\.handle\('workspace:open-demo'[\s\S]*?(?=\s*ipcMain\.handle\('workspace:observe')/);
 assert(handler);
 assert.equal(handler[0].includes('target=chartTradeURL(current)'),true);
 assert.equal(handler[0].includes('broker.webContents.loadURL(target)'),true);
 assert.equal((source.match(/broker\.webContents\.loadURL\(target\)/g)||[]).length,1);
});

test('desktop starts the separate Radar by default and forwards its health',()=>{
 const source=fs.readFileSync(path.join(__dirname,'..','main.cjs'),'utf8');
 assert.match(source,/SNIPER_RADAR_BACKGROUND==='0'[^\n]+return/);
 assert.match(source,/nextRadarStart=Date.now\(\)\+15000/);
 assert.match(source,/outcomeObservation:[^\n]+reportHealth:bridge\.reportHealth/);
});

test('pair switching polls independently of chart maintenance',()=>{
 const source=fs.readFileSync(path.join(__dirname,'..','main.cjs'),'utf8');
 assert.match(source,/setInterval\(\(\)=>void syncRequestedPair\(\),1000\)/);
 assert.match(source,/clearInterval\(pairSwitchTimer\)/);
 assert.doesNotMatch(source,/await syncRequestedPair\(\)/);
});

test('Chart Trade retries a stalled same-URL chart and preserves a healthy chart',async()=>{
 const source=fs.readFileSync(path.join(__dirname,'..','main.cjs'),'utf8');
 const handler=source.match(/ipcMain\.handle\('workspace:open-demo'[\s\S]*?(?=\s*ipcMain\.handle\('workspace:observe')/)[0];
 const url='https://quotex.com/en/trade';
 let callback, loads=0, loading=false, lastTick=null;
 const webContents={getURL:()=>url,isLoading:()=>loading,loadURL:async()=>{loads++;}};
 const vm=require('node:vm');
 const context={ipcMain:{handle:(_,handler)=>{callback=handler;}},assertSender(){},layout(){},publish(){},
  broker:{webContents},chartTradeURL:current=>current,showPocket:false,
  receivedQuotes:{status:()=>({approved_sockets:1})},quoteBook:{snapshot:()=>({last_tick:lastTick})},
  state:{status:'page_loaded_unverified',chartContext:{state:'observed'}}};
 vm.runInNewContext(handler,context);
 lastTick=Date.now()/1000;
 await callback({});
 assert.equal(loads,0);
 lastTick=null;
 await callback({});
 assert.equal(loads,1);
 loading=true;
 await callback({});
 assert.equal(loads,1);
});
