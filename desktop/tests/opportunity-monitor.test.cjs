'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { OpportunityMonitor, scanDeadline,radarSignalDeadline,foregroundOutcomePlan } = require('../opportunity-monitor.cjs');
const { FeedRecovery } = require('../feed-recovery.cjs');

test('radar holds a newly captured pair through a full candle and a send window',()=>{
 assert.equal(radarSignalDeadline(132000,60,60),246000);
 assert.equal(radarSignalDeadline(132000,60,300),306000);
});

test('opening the radar uses a dedicated normal broker window and does not reload an existing login',async()=>{
 const calls=[];
 const radar=new OpportunityMonitor({radarOpen:async()=>calls.push('activate')},'',()=>{},{radar:true});
 radar.open=(key,url)=>{
  calls.push([key,url]);
  return radar.session={window:{show:()=>calls.push('show'),maximize:()=>{}}};
 };
 await radar.showRadar();
 await radar.showRadar();
 assert.deepEqual(calls,['activate',['radar','https://quotex.com/en/trade/'],'show','activate','show']);
});

test('starting radar in the background keeps the login window hidden',async()=>{
 let opened=0;
 const radar=new OpportunityMonitor({radarOpen:async()=>{}},'',()=>{},{radar:true});
 radar.open=()=>{opened++;return radar.session={window:{show:()=>assert.fail('Radar was shown')}};};
 assert.equal(await radar.startRadar(),await radar.startRadar());
 assert.equal(opened,1);
});

test('Radar restores lost local registration without closing its existing chart',async()=>{
 const calls=[];
 let registered=false;
 const radar=new OpportunityMonitor({
  radarPlan:async()=>{if(!registered)throw Error('radar_registration_lost');calls.push('plan');return {};},
  radarOpen:async()=>{calls.push('registered');registered=true;},
 },'',()=>{},{radar:true});
 const session={loaded:false,contents:{isLoading:()=>false}};
 radar.session=session;
 await radar.tickRadar();
 await radar.tickRadar();
 assert.deepEqual(calls,['registered','plan']);
 assert.equal(radar.session,session);
});

test('Radar forwards an archived result to its auxiliary and keeps the live scan active',async()=>{
 const url='https://quotex.com/en/trade',calls=[];
 const archive={id:'old',asset:'EUR/USD',archived:true};
 const request={id:'radar'};
 const radar=new OpportunityMonitor({radarPlan:async()=>({monitor:request,archive_followup:archive})},'',()=>{},{radar:true,
  archiveMonitor:{update:(...args)=>calls.push(args)}});
 radar.session={loaded:true,state:'starting',key:'radar',window:{isVisible:()=>false},
  contents:{getURL:()=>url,isLoading:()=>false}};
 radar.inspect=async()=>({context:{state:'observed',asset:'GBP/USD',account_mode:'real'}});
 radar.poll=async req=>calls.push(req);
 await radar.tickRadar();
 assert.deepEqual(calls,[[null,url,true,true,archive],request]);
 assert.equal(radar.outcome,undefined);
});

test('Radar limits official chart retries and leaves protected pages alone',async()=>{
 let safe=false,reloads=0;
 const radar=new OpportunityMonitor({},'',()=>{},{radar:true});
 const session={loaded:true,state:'starting',window:{isVisible:()=>false},
  contents:{getURL:()=> 'https://quotex.com/en/trade',isLoading:()=>false,
   executeJavaScriptInIsolatedWorld:async()=>safe,reload:()=>reloads++}};
 radar.session=session;
 assert.equal(await radar.retryUnreadyRadar(session,1000),false);
 assert.equal(await radar.retryUnreadyRadar(session,47000),false);
 safe=true;
 assert.equal(await radar.retryUnreadyRadar(session,48000),true);
 session.loaded=true;
 assert.equal(await radar.retryUnreadyRadar(session,95000),false);
 assert.equal(await radar.retryUnreadyRadar(session,168000),true);
 assert.equal(await radar.retryUnreadyRadar(session,900000),false);
 session.state='login_required';
 assert.equal(await radar.retryUnreadyRadar(session,910000,true),false);
 assert.equal(reloads,2);
});

test('a visible Radar window is retried even when its verified trade load never finishes',async()=>{
 let reloads=0;
 const radar=new OpportunityMonitor({},'',()=>{},{radar:true});
 const session={loaded:false,state:'starting',window:{isVisible:()=>true},
  contents:{getURL:()=> 'https://quotex.com/en/trade',isLoading:()=>true,reload:()=>reloads++}};
 radar.session=session;
 assert.equal(await radar.retryUnreadyRadar(session,1000),false);
 assert.equal(await radar.retryUnreadyRadar(session,46000),true);
 assert.equal(await radar.retryUnreadyRadar(session,92000),false);
 assert.equal(reloads,1);
});

test('blank Radar only reopens a known official trade page, never a blocked page',async()=>{
 const opened=[],radar=new OpportunityMonitor({},'',()=>{},{radar:true});
 const session={loaded:false,state:'load_failed',
  contents:{getURL:()=> 'about:blank',loadURL:async url=>opened.push(url)}};
 radar.session=session;
 assert.equal(await radar.retryUnreadyRadar(session,2000,true),false);
 session.lastTradeURL='https://quotex.com/en/trade';
 session.state='site_access_blocked';
 assert.equal(await radar.retryUnreadyRadar(session,2000,true),false);
 session.state='load_failed';
 assert.equal(await radar.retryUnreadyRadar(session,2000,true),true);
 assert.deepEqual(opened,['https://quotex.com/en/trade']);
});

test('exhausted Radar boot reloads reopen only the hidden scanner with bounded backoff',async()=>{
 const calls=[],url='https://quotex.com/en/trade';
 const radar=new OpportunityMonitor({radarPlan:async()=>({monitor:{id:'radar'}}),
  reportHealth:(_target,state)=>calls.push(state),
 },'',()=>{},{radar:true});
 const makeSession=(retryAt)=>({key:'radar',loaded:false,state:'load_failed',
  radarBootRetries:2,radarBootRetryAt:retryAt,
  window:{isVisible:()=>false,isDestroyed:()=>false,destroy:()=>calls.push('destroy-radar')},
  contents:{getURL:()=>url,isLoading:()=>false}});
 const initial=makeSession(Date.now()-240001);
 radar.session=initial;
 radar.open=(key,location)=>{calls.push([key,location]);return radar.session=makeSession(0);};
 await radar.tickRadar();
 assert.notEqual(radar.session,initial);
 assert.deepEqual(calls,['retrying','destroy-radar',['radar',url]]);
 const later=radar.session;
 assert.equal(radar.reopenFailedRadar(later,479999),false);
 later.state='site_access_blocked';
 assert.equal(radar.reopenFailedRadar(later,480001),false);
 later.state='login_required';
 assert.equal(radar.reopenFailedRadar(later,480001),false);
 later.state='load_failed';
 radar.radarHold={kind:'outcome'};
 assert.equal(radar.reopenFailedRadar(later,480001),false);
 radar.radarHold=null;
 assert.equal(radar.reopenFailedRadar(later,480001),true);
});

test('failed Radar inspection releases the scanner loop for recovery',async()=>{
 const radar=new OpportunityMonitor({},'',()=>{},{radar:true});
 const session={loaded:true,state:'starting',generation:1,
  contents:{getURL:()=> 'https://quotex.com/en/trade',isLoading:()=>false}};
 radar.session=session;
 radar.inspect=async()=>{throw Error('renderer unavailable');};
 assert.equal(await radar.inspectRadarBoot(session),null);
 assert.equal(session.state,'load_failed');
 assert.equal(session.loaded,false);
});

test('ready pairs rotate sooner and hold through an imminent closed candle', () => {
 assert.equal(scanDeadline(120000, 60, true), 129000);
 assert.equal(scanDeadline(120000, 60, false), 144000);
 assert.equal(scanDeadline(165000, 60, true), 184000);
 assert.equal(scanDeadline(120000, 300, true), 129000);
});

test('visible payout candidates take priority within the configured watch list', () => {
 const monitor = new OpportunityMonitor(null, '', () => {});
 const request = { pairs: ['EUR/USD (OTC)', 'GBP/JPY (OTC)', 'AUD/CHF'] };
 const session = { shortlist: ['GBP/JPY (OTC)', 'EUR/CHF', 'EUR/USD (OTC)'], tried: new Set() };
 assert.deepEqual(monitor.candidates(session, request, 'AUD/CHF'), ['GBP/JPY (OTC)', 'EUR/USD (OTC)']);
 session.tried.add('GBP/JPY (OTC)');
 assert.deepEqual(monitor.candidates(session, request, 'AUD/CHF'), ['EUR/USD (OTC)']);
});

test('empty and partial discovery retain the last verified Radar payout list',()=>{
 const radar=new OpportunityMonitor(null,'',()=>{},{radar:true});
 const session={shortlist:[],tried:new Set(['GBP/JPY'])};
 radar.rememberRadarPayouts(session,true,['GBP/JPY','AUD/CHF'],['EUR/USD'],1000);
 radar.rememberRadarPayouts(session,false,[],[],3000);
 assert.deepEqual(session.shortlist,['GBP/JPY','AUD/CHF']);
 assert.equal(session.radarPayouts.get('EUR/USD').eligible,false);
 assert.equal(session.catalogAt,1000);
 assert.deepEqual([...session.tried],['GBP/JPY']);
 radar.rememberRadarPayouts(session,false,['EUR/USD'],['AUD/CHF'],4000);
 assert.deepEqual(session.shortlist,['EUR/USD','GBP/JPY']);
});

test('failed Radar targets cool down while fresh eligible alternatives are visited',()=>{
 const radar=new OpportunityMonitor(null,'',()=>{},{radar:true});
 const request={pairs:['EUR/USD','GBP/JPY','AUD/CHF']}, now=Date.now();
 const session={shortlist:['EUR/USD'],tried:new Set(['EUR/USD']),
  retryPairs:new Map([['EUR/USD',now+30000]]),radarPayouts:new Map([['AUD/CHF',{eligible:false,at:now}]])};
 assert.deepEqual(radar.candidates(session,request,null),['GBP/JPY']);
 session.tried.add('GBP/JPY');
 assert.deepEqual(radar.candidates(session,request,'GBP/JPY'),[]);
 session.radarPayouts.get('AUD/CHF').at=now-130000;
 assert.deepEqual(radar.candidates(session,request,'GBP/JPY'),['AUD/CHF']);
});

test('Radar recovers its owned picker before the next attempt',async()=>{
 const events=[];
 const radar=new OpportunityMonitor({},'',(kind,result)=>events.push([kind,result.state]),{radar:true});
 const session={generation:1,pickerArmed:true,window:{isVisible:()=>false},
  contents:{getURL:()=> 'https://quotex.com/en/trade'}};
 radar.session=session;
 const replies=['closing','recovered'];
 radar.radarPickerAction=async()=>replies.shift();
 assert.equal(await radar.recoverRadarPicker(session),false);
 assert.equal(await radar.recoverRadarPicker(session),true);
 assert.deepEqual(events,[['radar_picker_recovery','closed']]);
});

test('Radar coverage counts only unique in-scope pairs and marks old catalogue data',t=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'sniper-radar-coverage-'));
 const file=path.join(dir,'radar-coverage.json');
 t.after(()=>{
  fs.rmSync(file,{force:true});
  fs.rmSync(file+'.tmp',{force:true});
  fs.rmdirSync(dir);
 });
 const radar=new OpportunityMonitor(null,'',()=>{},{radar:true,coverageFile:file});
 const now=130000, scope={pairs:['EUR/USD','AUD/CHF'],account_mode:'real',duration:60};
 const session={scanScope:'60:8000',scanAccount:'real',catalogAt:now-121000,
  radarPayouts:new Map([['EUR/USD',{eligible:true,at:now-500}],['AUD/CHF',{eligible:false,at:now-500}],
   ['GBP/JPY',{eligible:true,at:now-500}]]),
  scannedPairs:new Set(['EUR/USD','EUR/USD','GBP/JPY']),failedPairs:new Set(['AUD/CHF'])};
 radar.publishCoverage(session,{...scope,account_mode:'demo'},now);
 assert.equal(fs.existsSync(file),false);
 radar.publishCoverage(session,scope,now);
 assert.deepEqual(JSON.parse(fs.readFileSync(file,'utf8')),{eligible:1,scanned:1,failed:1,
  catalog_complete:false,duration_seconds:60,account_mode:'real',updated_at:130});
});

test('radar abandons a held pair below 75 percent before reading its market',async()=>{
 const seen=[];
 const radar=new OpportunityMonitor({opportunityObservation:async value=>seen.push(value.state)},'',()=>{},{radar:true});
 const request={id:'radar',pairs:['CAD/CHF (OTC)','EUR/USD (OTC)'],account_mode:'real',duration:60,minimum_payout_bps:7500};
 const session={key:'radar',state:'starting',loaded:true,window:{isVisible:()=>false},tried:new Set(),
  target:'CAD/CHF (OTC)',radarUntil:Date.now()+60000,scanScope:'60:7500',nextDiscovery:Infinity,shortlist:[]};
 radar.session=session;
 radar.inspect=async()=>({context:{asset:'CAD/CHF',otc:true,account_mode:'real',step_seconds:60},
  payout:{quote:{asset:'CAD/CHF (OTC)',duration_seconds:60,payout_bps:7499}}});
 radar.select=async(_session,_request,pairs)=>{
  assert.deepEqual(pairs,['EUR/USD (OTC)']);
  return pairs[0];
 };
 await radar.poll(request,'radar','https://quotex.com/en/trade',true);
 assert.equal(session.target,'EUR/USD (OTC)');
 assert.deepEqual(seen,['selecting']);
});

test('Radar switches to the scheduled frame and timer before scanning a 5M pair',async()=>{
 const calls=[];
 const radar=new OpportunityMonitor({opportunityObservation:async value=>calls.push(value.state)},'',()=>{},{radar:true});
 const url='https://quotex.com/en/trade', asset='CAD/CHF (OTC)';
 const request={id:'radar',pairs:[asset],account_mode:'real',duration:300,minimum_payout_bps:7500};
 radar.session={key:'radar',state:'starting',loaded:true,window:{isVisible:()=>false},
  contents:{getURL:()=>url},book:{snapshot:()=>assert.fail('must wait for matching duration')}};
 const context={asset:'CAD/CHF',otc:true,account_mode:'real',step_seconds:60};
 const quote={asset,duration_seconds:60,payout_bps:9000};
 radar.inspect=async()=>({context,payout:{quote}});
 radar.setRadarTimeframe=async(_session,seconds)=>{calls.push(seconds);context.step_seconds=seconds;};
 radar.run=async(_session,_control,[action,seconds])=>{
  calls.push([action,seconds]);
  return {state:'written'};
 };
 await radar.poll(request,'radar',url,true);
 radar.session.nextFrameAt=0;
 await radar.poll(request,'radar',url,true);
 assert.deepEqual(calls,[300,'radar_payout_wait',['expiry',300],'radar_payout_wait']);
});

test('Radar stays on the accepted signal pair even when the scan timer has expired',async()=>{
 const seen=[],radar=new OpportunityMonitor({opportunityObservation:async value=>{seen.push(value.state);return {accepted:true};}},'',()=>{},{radar:true});
 const url='https://quotex.com/en/trade', asset='CAD/CHF (OTC)';
 const request={id:'radar',pairs:[asset,'EUR/USD'],account_mode:'real',duration:60,minimum_payout_bps:7500};
 const session={key:'radar',state:'starting',loaded:true,window:{isVisible:()=>false},tried:new Set(),nextDiscovery:0,
  target:asset,startedAt:0,book:{observe:()=>{},snapshot:()=>({state:'waiting',last_tick:null})},
  receiver:{status:()=>({attached:true,approved_sockets:1})},feedRecovery:{check:()=>false},
  contents:{getURL:()=>url,isLoading:()=>false}};
 radar.session=session;
 radar.radarHold={id:'receipt',asset,account_mode:'real',kind:'outcome'};
 radar.inspect=async()=>({context:{asset:'CAD/CHF',otc:true,step_seconds:60,account_mode:'real',page_origin:'https://quotex.com'},
  payout:{quote:{asset,duration_seconds:60,payout_bps:7000}}});
 radar.select=()=>assert.fail('a pinned pair must not be replaced by a scan candidate');
 radar.discover=()=>assert.fail('a pinned pair must not launch catalog discovery');
 await radar.poll(request,'radar',url,true);
 assert.deepEqual(seen,['observed']);
});

test('Radar recovers a previously verified stale feed once and reports fresh prices',async()=>{
 const url='https://quotex.com/en/trade',asset='CAD/CHF (OTC)',states=[];
 const radar=new OpportunityMonitor({opportunityObservation:async()=>({accepted:true}),
  reportHealth:(_target,state)=>states.push(state)},'',()=>{},{radar:true});
 const request={id:'radar',pairs:[asset],account_mode:'real',duration:60,minimum_payout_bps:7500};
 let reloads=0,priceTime=Date.now()/1000-80;
 const recovery=new FeedRecovery();recovery.downSince=Date.now()-46000;
 const session={key:'radar',state:'starting',loaded:true,window:{isVisible:()=>false},tried:new Set(),
  contents:{getURL:()=>url,isLoading:()=>false,reload:()=>reloads++},
  receiver:{status:()=>({attached:true,approved_sockets:1})},
  book:{observe:()=>{},snapshot:()=>({state:'ready',last_tick:priceTime,bars:[]})},
  target:asset,startedAt:Date.now(),radarUntil:Date.now()+60000,scanScope:'60:7500',
  feedSeen:true,feedRecovery:recovery,nextDiscovery:Infinity,shortlist:[]};
 radar.session=session;
 radar.inspect=async()=>({context:{asset:'CAD/CHF',otc:true,account_mode:'real',step_seconds:60,
  page_origin:'https://quotex.com'},payout:{quote:{asset,duration_seconds:60,payout_bps:8000}}});
 await radar.poll(request,'radar',url,true);
 assert.equal(reloads,1);
 assert.deepEqual(states,['retrying']);
 session.loaded=true;
 await radar.poll(request,'radar',url,true);
 assert.equal(reloads,1);
 priceTime=Date.now()/1000;
 await radar.poll(request,'radar',url,true);
 assert.equal(states.at(-1),'healthy');
});

test('primary feed loss closes only the auxiliary window and retries after a stable recovery', async () => {
 const states = [];
 const monitor = new OpportunityMonitor({ opportunityObservation: async value => states.push(value.state) }, '', () => {});
 const url = 'https://quotex.com/en/trade';
 const request = { id: 'monitor', pairs: ['EUR/USD (OTC)'], primary: 'NZD/CAD (OTC)', account_mode: 'real', duration: 60 };
 const key = JSON.stringify([request.id, url, request.account_mode, request.duration]);
 let closed = 0, opened = 0;
 monitor.session = { key, window: { isDestroyed: () => false, destroy: () => closed++ },
  lastPrimaryConnected: Date.now() - 11000 };
 monitor.open = () => {
  opened++;
  return { state: 'site_access_blocked', lastPrimaryConnected: Date.now() };
 };

 await monitor.poll(request, key, url, false);
 assert.equal(closed, 1);
 assert.equal(monitor.session, null);
 await monitor.poll(request, key, url, true);
 assert.equal(opened, 0);
 monitor.recovery.retryAt = Date.now() - 1;
 monitor.nextPoll = Infinity;
 monitor.update(request, url, true, true);
 await monitor.poll(request, key, url, true);
 assert.equal(opened, 0);
 monitor.recovery.stableSince -= 6000;
 await monitor.poll(request, key, url, true);
 assert.equal(opened, 1);
 assert.deepEqual(states, ['waiting_primary', 'waiting_primary', 'waiting_primary', 'site_access_blocked']);
});

test('reads original broker bars for the assigned pair and ignores a superseded request', async () => {
 const submissions=[];
 const monitor=new OpportunityMonitor({outcomeObservation:async value=>{submissions.push(value);return {accepted:true};}},'b'.repeat(64),()=>{});
 const job={id:'one',asset:'GBP/NZD (OTC)',account_mode:'demo',page_origin:'https://quotex.com',start:180,end:240,duration:60};
 const chart={state:'observed',asset:'GBP/NZD',otc:true,step_seconds:60,account_mode:'demo',page_origin:job.page_origin};
 const source={symbol:'GBPNZD_otc',period:60,event:'history/load',schema:'named_ohlc',
  bars:[{time:180,open:1,high:2,low:1,close:2}]};
 const session={book:{closedBrokerHistory:()=>source}};
 monitor.session=session;
 monitor.outcome=job;
 await monitor.followResult(session,{},job,chart);
 assert.equal(submissions.length,1);
 assert.deepEqual(submissions[0].market.bars,source.bars);
 monitor.outcome={...job,id:'two'};
 await monitor.followResult(session,{},job,chart);
 assert.equal(submissions.length,1);
});

test('foreground prewarms the auxiliary before expiry and still requires exact closed history',()=>{
 const job={id:'one',asset:'GBP/NZD (OTC)',account_mode:'demo',page_origin:'https://quotex.com',start:180,end:240,duration:60};
 const chart={state:'observed',asset:'GBP/NZD',otc:true,step_seconds:60,account_mode:'demo',page_origin:job.page_origin};
 const history={bars:[{time:180,open:1,close:2}]};
 const book={closedBrokerHistory:()=>history};
 assert.deepEqual(foregroundOutcomePlan(book,chart,job,219000),{background:null,evidence:null});
 assert.deepEqual(foregroundOutcomePlan(book,chart,job,239000),{background:job,evidence:null});
 assert.deepEqual(foregroundOutcomePlan(book,chart,job,240000),{background:null,evidence:history});
 assert.deepEqual(foregroundOutcomePlan({closedBrokerHistory:()=>null},chart,job,252000),{background:job,evidence:null});
 assert.deepEqual(foregroundOutcomePlan(book,{...chart,asset:'EUR/USD'},job,240000),{background:job,evidence:null});
});

test('foreground follow-up can reach the auxiliary chart even while primary prices are stale',async()=>{
 const monitor=new OpportunityMonitor({},'',()=>{});
 const url='https://quotex.com/en/trade',job={id:'job'};
 const request={id:'follow',pairs:['GBP/NZD'],account_mode:'demo',followupOnly:true};
 const context={asset:'GBP/NZD',otc:false,account_mode:'demo'};
 monitor.outcome=job;
 let calls=0;
 monitor.open=()=>monitor.session={state:'starting',loaded:true,contents:{},book:{},lastPrimaryConnected:0};
 monitor.inspect=async()=>({context,payout:{}});
 monitor.followResult=async(_session,_request,outcome)=>{assert.equal(outcome,job);calls++;};
 await monitor.poll(request,'key',url,false);
 assert.equal(calls,1);
});

test('foreground outcome window survives a scheduling gap and is reused on the same account',()=>{
 const monitor=new OpportunityMonitor({},'',()=>{});
 const url='https://quotex.com/en/trade';
 const job={id:'one',asset:'GBP/NZD',account_mode:'demo'};
 const key=JSON.stringify(['outcome-followup',url,'demo',60]);
 let closed=0;
 const session={key,state:'starting',outcomeOnly:true,lastOutcomeUse:Date.now(),
  window:{isDestroyed:()=>false,destroy:()=>closed++}};
 monitor.session=session;
 monitor.nextPoll=Infinity;
 monitor.update(null,url,true,true,null);
 assert.equal(monitor.session,session);
 monitor.update(null,url,false,false,{...job,id:'two'});
 assert.equal(monitor.session,session);
 monitor.update(null,url,true,true,{...job,id:'three',account_mode:'real'});
 assert.equal(closed,1);
 assert.equal(monitor.session,null);
});

test('a new assignment retries an old 403 through the same normal auxiliary window flow',()=>{
 const monitor=new OpportunityMonitor({},'',()=>{});
 const url='https://quotex.com/en/trade';
 let closed=0;
 const before=Date.now()-125000;
 monitor.session={key:JSON.stringify(['outcome-followup',url,'real',60]),state:'site_access_blocked',
  httpStatus:403,followupJobId:'expired',openedAt:before,
  window:{isDestroyed:()=>false,destroy:()=>closed++}};
 monitor.nextPoll=Infinity;
 monitor.update(null,url,true,true,{id:'expired',asset:'GBP/NZD',account_mode:'real'});
 assert.equal(closed,0);
 monitor.update(null,url,true,true,{id:'next',asset:'GBP/NZD',account_mode:'real'});
 assert.equal(closed,1);
});
