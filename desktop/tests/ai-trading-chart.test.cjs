'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const path=require('node:path');
let playwright;
try{playwright=require('playwright');}catch{
 playwright=require(path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
}
const assets=path.resolve(__dirname,'../../localbot/assets');

test('AI chart renders and toggles projections without changing the manual canvas',async()=>{
 const browser=await playwright.chromium.launch({headless:true,executablePath:process.env.SNIPER_CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 try{
  const page=await browser.newPage();
  await page.clock.install({time:new Date()});
  const now=Math.floor(Date.now()/300000)*300;
  const chart=Array.from({length:20},(_,i)=>({
   time:new Date((now-(20-i)*60)*1000).toISOString(),open:100,close:100.2,high:101,low:99
  }));
  const frame=period=>({state:'ready',asset:'EUR/USD',direction:'UP',score:42,source_close:now,expires_at:now+period,
   reference_price:100.2,remaining_seconds:10,agents:{regime:{state:'strong_uptrend'}},indicators:{bands:[99,100,101]},
   points:[1,2,3].map(n=>({time:now+n*period,close:100.2+n*.3,low:99,high:102}))});
  let engine='ai-auto';
  let decision={vote:'UP'};
  let monitorEnabled=false;
  let radarShortlist=false;
  const fresh={id:'review-1',asset:'GBP/JPY (OTC)',direction:'DOWN',state:'review',period_seconds:60,
   observed_at:Date.now()/1000,expires_at:Date.now()/1000+120,score:42,payout_reason:'payout_identity_mismatch',payout_bps:null};
  const old={...fresh,id:'past-1',asset:'USD/CHF (OTC)',expires_at:Date.now()/1000-1};
  const discarded={...old,id:'discarded',asset:'EUR/JPY (OTC)',detected_at:Date.now()/1000-181};
  let incoming=[fresh],recent=[old,discarded];
  const pairRequests=[];
  const counts={win:3,loss:1,draw:0,unknown:1,pending:0,win_rate:.75,loss_rate:.25};
  const results={direct:counts,gale_1:{...counts,win:0,loss:1,win_rate:0,loss_rate:1},
   gale_2:{...counts,win:0,loss:0,win_rate:null,loss_rate:null},final:counts};
  const previousReport={start:'2026-11-27T00:00:00+00:00',end:'2026-11-28T00:00:00+00:00',
   results,entry_timing_study:{sample:5,keep:results,wait:results},
   entry_stability_study:{counts:{keep:2,wait:2,insufficient:1},entry_rechecks:3,wait:results},
   direct_quality_study:{counts:{keep:2,wait:2,insufficient:1},evidence:'insufficient',
    baseline:{...counts,decided:4},keep:{...counts,win:1,decided:2,win_rate:.5},wait:counts},
   strategies:[{strategy:{engine:'manual',version:'1.2-balanced-fast',duration_seconds:60,
    indicators:['EMA','RSI','MACD']},account_mode:'real',sample:5,evidence:'insufficient',results}]};
  const market=()=>({active_pair:'EUR/USD',server_time:new Date(now*1000).toISOString(),inventory:{pairs:['EUR/USD']},
   market_opportunities:{available:1,scanned:1,coverage:radarShortlist?{eligible:18,scanned:8,failed:2,catalog_complete:true}:null,
    monitor:{enabled:monitorEnabled,state:'observed',
    asset:'GBP/JPY (OTC)',bars:25,tick:Date.now()/1000},opportunities:incoming,recent,radar_shortlist:radarShortlist},
   pairs:[{asset:'EUR/USD',chart_period:60,connected:true,price_observed:true,data_status:'broker_observed',observed_chart:chart,
    snapshot:{asset:'EUR/USD',data:{kind:'fixture'},available_at:new Date(now*1000).toISOString(),
     chart,ai_trading:{60:frame(60),300:frame(300)},decision}}]});
  await page.route('http://sniper.test/**',route=>{
   const url=new URL(route.request().url());
   if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:readFileSync(path.join(assets,'index.html'),'utf8'),
    headers:{'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:"}});
   if(url.pathname.startsWith('/assets/'))return route.fulfill({path:path.join(assets,path.basename(url.pathname))});
   if(url.pathname==='/api/workspace/opportunities/settings'){
    monitorEnabled=route.request().postDataJSON().enabled;
    return route.fulfill({json:{enabled:monitorEnabled}});
   }
   if(url.pathname==='/api/workspace/pair-switch/request')pairRequests.push(route.request().postDataJSON());
   const responses={'/api/workspace/health':{states:{chart:'healthy',radar:'warming',switch:'timeout',bot:'paused',channel:'healthy'},
     events:[{target:'channel',state:'recovered',operation:'edit',at:new Date(now*1000).toISOString()}]},
    '/api/ui/preferences':{language:'en',theme:'dark'},'/api/workspace/analysis-engine':{engine,delivery_mode:'shadow'},
    '/api/workspace/strategy-learning':{history:[previousReport],
     entry_timing_followups:{[Date.parse(previousReport.start)/1000]:{reconfirmed:1,hypothetical_loss:1}}},
    '/api/market/overview':market(),'/api/status':{jobs:[]}};
   return route.fulfill({json:responses[url.pathname]||{}});
  });
  await page.goto('http://sniper.test/');
  await page.locator('#ai-trading-summary').filter({hasText:'42/100'}).waitFor({timeout:5000});
  assert.equal(await page.locator('#five-minute-context').textContent(),'Analysis timeframe M1');
  decision={vote:'ABSTAIN',evidence:{entry_timing:{state:'fresh_impulse',direction:'DOWN'}}};
  await page.locator('#research-why').filter({hasText:'Early impulse to watch'}).waitFor();
  decision={vote:'ABSTAIN',reasons:['alert_timeframe_confirmation'],
   evidence:{timeframe_confirmation:{frame:'60',cause:'late_extension'}}};
  await page.locator('#research-why').filter({hasText:'Weak break after an extended move'}).waitFor();
  decision={vote:'UP'};
  const canvas=page.locator('#live-candles');
  const before=await canvas.evaluate(c=>c.toDataURL());
  await page.locator('#ai-trading-timeframe').selectOption('300');
  assert.notEqual(await canvas.evaluate(c=>c.toDataURL()),before);
  const m5=await canvas.evaluate(c=>c.toDataURL());
  await page.locator('#ai-trading-path').uncheck();
  assert.notEqual(await canvas.evaluate(c=>c.toDataURL()),m5);
  const tab=page.locator('[data-page="opportunities"]');
  const badge=page.locator('#opportunity-count');
  assert.equal(await tab.locator('.opportunity-bell').isVisible(),true);
  assert.equal(await badge.isHidden(),true);
  fresh.state='qualified';
  await badge.waitFor({state:'visible'});
  assert.equal(await badge.textContent(),'1');
  assert.equal(await tab.getAttribute('aria-label'),'Market opportunities · unread opportunities 1');
  assert.equal(await tab.evaluate(button=>button.classList.contains('opportunity-arrived')),true);
  await tab.click();
  assert.equal(await page.locator('#opportunity-list').getByText('EUR/JPY (OTC)').count(),0);
  await page.locator('#opportunity-monitor').check();
  await page.locator('#opportunity-monitor-status').filter({hasText:'Closed candles 25'}).waitFor();
  assert.deepEqual(pairRequests,[]);
  await page.locator('#opportunity-monitor').uncheck();
  await page.locator('#opportunity-monitor-status').waitFor({state:'hidden'});
  incoming=[];
  recent=[old,discarded,{...fresh,expires_at:Date.now()/1000-1}];
  const first=page.locator('#opportunity-list button').filter({hasText:'GBP/JPY'});
  await first.getByText('Expired').waitFor();
  assert.equal(await badge.isHidden(),true);
  await first.click();
  assert.equal(await page.locator('#opportunity-asset').textContent(),'GBP/JPY (OTC)');
  assert.deepEqual(pairRequests,[]);
  assert.equal(await badge.isHidden(),true);
  assert.equal(await tab.evaluate(button=>button.classList.contains('has-unread')),false);
  recent=[discarded,{...fresh,detected_at:Date.now()/1000-181,expires_at:Date.now()/1000-1}];
  await page.clock.fastForward(181000);
  assert.equal(await first.isVisible(),true);
  const request=page.waitForRequest('**/api/workspace/pair-switch/request');
  await page.locator('#opportunity-open').click();
  await request;
  assert.deepEqual(pairRequests,[{asset:'GBP/JPY (OTC)'}]);
  radarShortlist=true;
  const radarNow=await page.evaluate(()=>Date.now()/1000);
  const aging={...fresh,id:'radar-1',asset:'USD/ARS (OTC)',detected_at:radarNow-170,expires_at:radarNow+60,
   radar_reason:'radarReasonBreakout',radar_ma_state:'aligned'};
  const second={...aging,id:'radar-2',asset:'CAD/CHF (OTC)',detected_at:radarNow};
  const third={...second,id:'radar-3',asset:'EUR/NZD (OTC)'};
  const promoted={...second,id:'radar-4',asset:'USD/COP (OTC)'};
  recent=[aging,second,third];
  await tab.click();
  await page.locator('#opportunity-coverage').filter({hasText:'Payout-eligible 18'}).waitFor();
  assert.match(await page.locator('#opportunity-coverage').textContent(),/Scanned this round 8.*Could not open this round 2/);
  const radarCards=page.locator('#opportunity-list .watch-pair');
  await radarCards.filter({hasText:'USD/ARS'}).click();
  assert.equal(await page.locator('#opportunity-reason').textContent(),'Two closes beyond the level');
  assert.equal(await page.locator('#opportunity-ma').textContent(),'EMA 9/21/50 · Aligned order and slopes');
  assert.equal(await radarCards.count(),3);
  assert.match(await radarCards.first().textContent(),/USD\/ARS/);
  await page.clock.fastForward(11000);
  await radarCards.filter({hasText:'USD/ARS'}).waitFor({state:'hidden'});
  assert.equal(await radarCards.count(),2);
  recent=[second,third,promoted];
  await radarCards.filter({hasText:'USD/COP'}).waitFor();
  assert.equal(await radarCards.count(),3);
  const control=page.locator('[data-page="control"]');
  await control.click();
  await page.getByText('Switch request timed out').waitFor();
  await page.locator('#health-history summary').click();
  await page.getByText('Telegram channel · Result edit · Recovered').waitFor();
  await page.locator('#learning-period option').nth(1).waitFor({state:'attached'});
  await page.locator('#learning-period').selectOption(previousReport.start);
  const learning=page.locator('#learning-panel');
  await page.locator('#learning-direct-quality > summary').click();
  await learning.getByText(/DIRECT after the trial filter 1 \/ 2/).waitFor();
  await page.locator('#learning-timing > summary').click();
  await page.locator('#learning-timing-summary').filter({hasText:/Direct losses that would be avoided 1/}).waitFor();
  await learning.getByText(/Break reconfirmed 1/).waitFor();
  await page.locator('#learning-stability > summary').click();
  await learning.getByText(/Wait for stability 2/).waitFor();
  await learning.getByText(/Rechecked before entry 3/).waitFor();
  assert.equal(await page.locator('#learning-results').getByText('GALE 2',{exact:true}).count(),0);
  assert.match(await page.locator('#learning-results').textContent(),/75%/);
  await learning.getByText(/1\.2-balanced-fast.*Insufficient sample/).click();
  assert.equal(await page.locator('#learning-strategies details').getAttribute('open'),'');
  assert.match(await control.evaluate(button=>getComputedStyle(button,'::before').maskImage),/data:image\/svg/);
  await page.setViewportSize({width:360,height:760});
  assert.equal(await page.locator('#health-panel').evaluate(p=>p.scrollWidth<=p.clientWidth),true);
  assert.equal(await learning.evaluate(p=>p.scrollWidth<=p.clientWidth),true);
  engine='manual';
  await page.reload();
  await page.locator('#ai-trading-chart-controls').waitFor({state:'hidden'});
  assert.equal(await page.locator('#analysis-engine-selector').inputValue(),'manual');
 }finally{await browser.close();}
});
