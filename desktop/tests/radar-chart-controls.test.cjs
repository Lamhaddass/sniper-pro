'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {radarChartSurfaceDOM,moveRadarChart,panHistoryChart}=require('../radar-chart-controls.cjs');

test('archived lookup drags only within a verified chart and releases when the request ends',async()=>{
 const events=[];
 const contents={debugger:{isAttached:()=>true,sendCommand:async(method,event)=>events.push([method,event])}};
 const box={x:100,y:150,width:300,height:200};
 assert(await panHistoryChart(contents,box,()=>true));
 assert.equal(events.length,5);
 assert(events.every(([method,event])=>method==='Input.dispatchMouseEvent'&&
  event.x>=box.x&&event.x<=box.x+box.width&&event.y===250));
 assert.equal(events.at(-1)[1].type,'mouseReleased');
 events.length=0;
 assert.equal(await panHistoryChart(contents,box,()=>events.length===0,()=>true),false);
 assert.deepEqual(events.map(([,event])=>event.type),['mousePressed','mouseReleased']);
});
const {durationDOM}=require('../duration-dom.cjs');
let playwright;
try{playwright=require('playwright');}catch{
 playwright=require(path.join(require('os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
}
test('Radar selects rendered 10s and 1d chart controls and rejects an obscured canvas',async()=>{
 const browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 try{
  const page=await browser.newPage({viewport:{width:900,height:700}});
  await page.route('https://quotex.com/**',route=>route.fulfill({contentType:'text/html',
   body:'<main><div id="graph" style="position:relative;width:600px;height:360px"><canvas width="600" height="360"></canvas></div>'+
   '<div style="width:150px"><button>10s</button><button>1m</button><button>2m</button><button>5m</button><button>1d</button></div>'+
   '<button id="trade-button-up">Buy</button></main><script>window.actions=[];document.querySelectorAll("button").forEach(b=>b.onclick=()=>actions.push(b.textContent));</script>'}));
  await page.goto('https://quotex.com/en/trade');
  const surface=await page.evaluate(radarChartSurfaceDOM);
  assert(surface.width>=160);
  for(const period of [10,86400])assert.equal((await page.evaluate('('+durationDOM.toString()+')("select",'+period+')')).state,'clicked');
  assert.deepEqual(await page.evaluate(()=>actions),['10s','1d']);
  await page.evaluate(()=>document.querySelector('#graph').insertAdjacentHTML('beforeend','<button style="position:absolute;inset:0">Overlay</button>'));
  assert.equal(await page.evaluate(radarChartSurfaceDOM),null);
 }finally{await browser.close();}
});

test('radar pointer keeps pan and zoom inside the verified chart rectangle',()=>{
 const events=[],contents={sendInputEvent:event=>events.push(event)};
 const box={x:50,y:80,width:300,height:150};
 for(const action of ['pan-left','pan-right','zoom-in','zoom-out'])assert(moveRadarChart(contents,action,box));
 assert.equal(events.filter(event=>event.type==='mouseDown').length,2);
 assert.equal(events.filter(event=>event.type==='mouseUp').length,2);
 assert(events.every(event=>event.x>50&&event.x<350&&event.y>80&&event.y<230));
 assert.equal(moveRadarChart(contents,'buy',box),false);
});
