'use strict';
const {app,BrowserWindow,WebContentsView,ipcMain,session,shell}=require('electron');
const path=require('path');const fs=require('fs');const crypto=require('crypto');const {pathToFileURL}=require('url');
const {allowedBrokerURL,localOrigin,parseCommand,chartTradeURL}=require('./policy.cjs');const {chartDOM}=require('./chart-dom.cjs');
const {pageOrigin,navigationDetails,enforceView}=require('./navigation.cjs');
const {chartContextDOM}=require('./chart-context.cjs');const {localBridge}=require('./local-bridge.cjs');
const {tradeObservationDOM}=require('./trade-observation.cjs');
const {touchMemoryDOM}=require('./touch-memory-dom.cjs');
const {attachReceivedQuotes}=require('./browser-quotes.cjs');
const {OpportunityMonitor,foregroundOutcomePlan}=require('./opportunity-monitor.cjs');
const {QuoteBook}=require('./quote-book.cjs');
const {FeedRecovery,ChartStartupRecovery,recoveryAccount}=require('./feed-recovery.cjs');const {pairCatalogDOM,pairMenuDOM}=require('./pair-catalog.cjs');const {scanCatalog,allowedCatalogURL}=require('./catalog-scan.cjs');const {catalogActionDOM}=require('./catalog-actions.cjs');const recovery=new FeedRecovery(),startupRecovery=new ChartStartupRecovery();
const {accountBadgeDOM,readAccountBadge}=require('./account-badge.cjs');
const {readAccountObservation,parseBadgeMoney}=require('./account-observation.cjs');const {brokerPreparationDOM}=require('./broker-preparation.cjs');const {prepareFields,sameCurrency}=require('./smart-preparation.cjs');
const {payoutDOM}=require('./payout-dom.cjs');const {durationDOM}=require('./duration-dom.cjs');const {syncDuration}=require('./duration-sync-controller.cjs');const {pairSwitchDOM}=require('./pair-switch.cjs');const {switchPair}=require('./pair-switch-controller.cjs');
const {VisualController,allowedMockURL}=require('./visual-controller.cjs');
const args=process.argv.slice(1);const getArg=(key,fallback)=>{const value=args.find(x=>x.startsWith(key+'='));return value?value.slice(key.length+1):fallback};
const origin=localOrigin(getArg('--bot-origin','http://127.0.0.1:8765'));
const store=path.resolve(getArg('--workspace-data',path.join(__dirname,'..','runtime','workspace')));
app.setPath('userData',path.join(store,'browser-profile'));app.enableSandbox();
let win,broker,bot,mock,visual,contextTimer,contextBusy=false,toolsOpen=false,showMock=false,mockGeneration=1,visualRunBusy=false;let state={status:'not_opened',url:null,lastObservation:null,lastAction:null,error:null,navigationWarning:null,visual_mode:false};
let catalogBusy=false,catalogAutoRequested=false,catalogGeneration=1;
let chartPickerPending=false,chartPickerBlocking=false,nextChartPickerReload=0;
let chartPickerOwner=null,chartDocumentGeneration=0,chartInputGeneration=0;
let foregroundOutcomeInFlight=null;
let touchBusy=false,lastObservedAccountMode=null,lastVerifiedTrade=null;
let maintenanceBusy=false,controlsBusy=false,nextMaintenanceAt=0;
let chartSettled=Promise.resolve();
const CHART_POLL_MS=500, MAINTENANCE_MS=2000;
let historyWaitingKey=null,historyWaitingSince=0;
const historyReloaded=new Set();
const bridge=localBridge(origin);
const {allowedPocketURL}=require('./policy.cjs');
const {installPocketGoogleLogin}=require('./pocket-auth.cjs');
let pocket,showPocket=false;
let googleLoginOpening=false;
function openPocketGoogleInBrowser(){
 if(!showPocket||!pocket||!allowedPocketURL(pocket.webContents.getURL())||googleLoginOpening)return;
 googleLoginOpening=true;
 // Google does not support sign-in inside embedded app browsers. Start a fresh,
 // fixed official Pocket Option login in the user's normal browser. Never copy
 // a third-party OAuth URL, query token, cookie or session into diagnostics.
 state.status='google_browser_login';state.error=null;publish();
 audit('pocket_google_browser_open',{origin:'https://pocketoption.com'});
 void shell.openExternal('https://pocketoption.com/en/login?social=Google').catch(()=>{
  state.status='load_failed';state.error='google_browser_open_failed';publish();
 }).finally(()=>{googleLoginOpening=false});
}
const localeCatalog=JSON.parse(fs.readFileSync(path.join(__dirname,'../localbot/assets/locales.json'),'utf8'));
state.preferences={language:'ar',theme:'dark'};state.labels=localeCatalog.ar;
let committedBroker={status:'not_opened',error:null};
let receivedQuotes=null;const receivedTicks=new Map();const quoteBook=new QuoteBook();
const shellURL=pathToFileURL(path.join(__dirname,'shell.html')).href;
const adapterDigest=(()=>{const hash=crypto.createHash('sha256');for(const name of ['main.cjs','policy.cjs','pocket-auth.cjs','chart-dom.cjs','navigation.cjs','chart-context.cjs','trade-observation.cjs','touch-memory-dom.cjs','local-bridge.cjs','browser-quotes.cjs','quote-book.cjs','account-badge.cjs','feed-recovery.cjs','pair-catalog.cjs','pair-switch.cjs','pair-switch-controller.cjs','duration-dom.cjs','duration-sync-controller.cjs','catalog-scan.cjs','catalog-actions.cjs','account-observation.cjs','broker-preparation.cjs','smart-preparation.cjs','payout-dom.cjs','visual-controller.cjs','visual-recognition.cjs','opportunity-monitor.cjs','radar-chart-controls.cjs'])hash.update(name).update(fs.readFileSync(path.join(__dirname,name)));return hash.digest('hex')})();
const opportunityMonitor=new OpportunityMonitor(bridge,adapterDigest,audit);
const radarArchiveMonitor=new OpportunityMonitor({
 outcomeObservation:(value,job)=>bridge.radar(job.archived?'archive-outcome':'outcome',value)
},adapterDigest,(kind,value)=>audit(kind,{...value,source:'radar_outcome_aux'}),
{partition:'persist:quotex-market-radar'});
const marketRadar=new OpportunityMonitor({
 radarOpen:()=>bridge.radar('open',{}),radarPlan:value=>bridge.radar('plan',value),
 radarCatalog:value=>bridge.radar('catalog',value),opportunityObservation:value=>bridge.radar('observation',value),
 outcomeObservation:value=>bridge.radar('outcome',value),reportHealth:bridge.reportHealth
},adapterDigest,audit,{radar:true,archiveMonitor:radarArchiveMonitor,
 studyDir:path.join(store,'radar-study'),coverageFile:path.join(store,'radar-coverage.json')});
function publish(){if(win&&!win.isDestroyed())win.webContents.send('workspace:state',state)}
function assertSender(event){if(!win||event.sender!==win.webContents||event.senderFrame.url!==shellURL)throw Error('untrusted_sender')}
function audit(kind,result){fs.mkdirSync(store,{recursive:true});fs.appendFileSync(path.join(store,'actions.jsonl'),JSON.stringify({at:new Date().toISOString(),kind,result,adapter_sha256:adapterDigest,electron_version:process.versions.electron})+'\n')}
function navigationBlocked(warning){
 state.navigationWarning=warning;
 // did-start-navigation fires before a link is cancelled; restore the document
 // that stayed visible rather than leaving the whole workspace on 'loading'.
 if(warning.view==='broker'&&warning.frame==='main'&&warning.current_page_allowed){state.status=committedBroker.status;state.error=committedBroker.error}
 audit('navigation_blocked',warning);publish();
}
function layout(){if(!win)return;const [width,height]=win.getContentSize(),top=70,bottom=toolsOpen?220:42,side=Math.min(620,Math.floor(width*.44));
 bot.setVisible(!showMock);broker.setVisible(!showMock&&!showPocket);
 if(pocket){pocket.setVisible(!showMock&&showPocket);pocket.setBounds({x:0,y:top,width:width-side,height:Math.max(100,height-top-bottom)});}
 if(mock){mock.setVisible(showMock);mock.setBounds({x:0,y:top,width,height:Math.max(100,height-top-bottom)});}
 bot.setBounds({x:width-side,y:top,width:side,height:Math.max(100,height-top-bottom)});
 broker.setBounds({x:0,y:top,width:width-side,height:Math.max(100,height-top-bottom)});
}
async function observe(request={action:'observe'}){
 if(showPocket)return {state:'observation_unavailable',reason:'pocket_market_adapter_pending',controls:[],can_read_candles:false};
 if(state.status==='site_access_blocked'||state.status==='load_failed')return {state:state.status,controls:[],can_read_candles:false};
 if(!broker||!allowedBrokerURL(broker.webContents.getURL()))return {state:'broker_not_open',page_origin:broker?pageOrigin(broker.webContents.getURL()):null,controls:[],can_read_candles:false};
 const code=`(${chartDOM.toString()})(${JSON.stringify(request)})`;
 const result=await Promise.race([broker.webContents.executeJavaScriptInIsolatedWorld(1001,[{code}]),new Promise((_,reject)=>setTimeout(()=>reject(Error('observation_timeout')),6000))]);
 return {...result,page_origin:pageOrigin(broker.webContents.getURL())};
}
async function chartPickerCall(code){
 let timer;
 const deadline=Date.now()+2500;
 try{
  return await Promise.race([
   broker.webContents.executeJavaScriptInIsolatedWorld(1004,[{code:`Date.now()<${deadline} ? (${code}) : null`}]),
   new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('chart_picker_timeout')),2500);}),
  ]);
 }finally{clearTimeout(timer);}
}
async function chartPickerAction(action,scroll=null){
 const current={url:broker.webContents.getURL(),document:chartDocumentGeneration,input:chartInputGeneration};
 const restoreOwner=action==='auto_recover'&&chartPickerOwner?.url===current.url&&
  chartPickerOwner.document===current.document&&chartPickerOwner.input===current.input;
 if(action==='auto_open')chartPickerPending=chartPickerBlocking=true;
 const run=`(${catalogActionDOM.toString()})`;
 const call=`${run}(${JSON.stringify(action)},${JSON.stringify(scroll)},${restoreOwner})`;
 const result=await chartPickerCall(action.startsWith('auto_')?call:`${run}('auto_active') && ${call}`);
 if(action==='auto_open'&&result===true&&current.document===chartDocumentGeneration&&current.input===chartInputGeneration)chartPickerOwner=current;
 if(action==='auto_release'||action==='auto_recover'&&result==='clear')chartPickerOwner=null;
 return result;
}
async function recoverChartPicker(){
 const url=broker.webContents.getURL();
 const generation=catalogGeneration;
 const outcome=await chartPickerAction('auto_recover');
 if(['clear','recovered','idle'].includes(outcome)){
  chartPickerBlocking=false;
  if(outcome==='clear')chartPickerPending=false;
  if(outcome==='recovered')audit('pair_picker_recovery',{state:'closed'});
  return true;
 }
 chartPickerBlocking=true;
 if(outcome==='reload'&&Date.now()>=nextChartPickerReload&&
    generation===catalogGeneration&&lastVerifiedTrade?.url===url&&
    !showMock&&!showPocket&&broker.webContents.getURL()===url&&
    !['site_access_blocked','load_failed'].includes(state.status)){
  nextChartPickerReload=Date.now()+60000;
  bridge.reportHealth('chart','retrying');
  audit('feed_recovery',{state:'bounded_chart_reload',reason:'owned_pair_picker_stuck'});
  broker.webContents.reload();
 }
 return false;
}
async function refreshCatalog(){
 if(catalogBusy||chartPickerBlocking||showMock||!broker||broker.webContents.isDestroyed()||!allowedCatalogURL(broker.webContents.getURL()))return;
 let job;try{let claim=await bridge.catalogClaim();job=claim.job;if(!job&&!catalogAutoRequested){catalogAutoRequested=true;const d=claim.inventory?.discovery;if(claim.inventory?.pairs?.length>1||d?.source==='visible_asset_menu'&&d.complete&&!d.stale)return;await bridge.catalogRequest();job=(await bridge.catalogClaim()).job;}if(!job)return;}catch{return;}
 catalogBusy=true;catalogAutoRequested=true;const page=new URL(broker.webContents.getURL());
 try{const result=await scanCatalog({context:()=>({url:broker.webContents.getURL(),generation:catalogGeneration}),cancelled:()=>showMock||!win||win.isDestroyed()||broker.webContents.isDestroyed(),inspect:()=>chartPickerCall(`(${pairMenuDOM.toString()})(true)`),act:(action,scroll)=>chartPickerAction(action==='open'?'auto_open':action==='close'?'auto_close':action,scroll),pause:ms=>new Promise(resolve=>setTimeout(resolve,ms))},{respectOpenPicker:true});
  await bridge.pairs({pairs:result.pairs,adapter_sha256:adapterDigest,discovery:{source:'visible_asset_menu',complete:result.complete,reason:result.reason,page_origin:page.origin,page_path:page.pathname,scanned_rows:result.pairs.length}});
  await bridge.catalogFinish({id:job.id,state:result.complete?'complete':result.pairs.length?'partial':'failed',reason:result.reason,count:result.pairs.length});audit('pair_catalog_scan',{job_id:job.id,...result,source_origin:page.origin,source_path:page.pathname});
 }catch{try{await bridge.catalogFinish({id:job.id,state:'failed',reason:'interrupted',count:0});}catch{}}finally{catalogBusy=false;}
}
async function syncRequestedPair(){
 if(showMock||showPocket||controlsBusy||catalogBusy||touchBusy||!win||win.isDestroyed()||
    !broker||broker.webContents.isDestroyed()||broker.webContents.isLoading()||
    ['site_access_blocked','load_failed'].includes(state.status)||!allowedCatalogURL(broker.webContents.getURL()))return;
 catalogBusy=true;
 let job;
 try{
  if(chartPickerPending&&!await recoverChartPicker())return;
  job=(await bridge.pairSwitchClaim()).job;
  if(!job)return;
  const minimumPayoutBps=8000;
  const result=await switchPair({
   context:()=>({url:broker.webContents.getURL(),generation:catalogGeneration}),
   cancelled:()=>showMock||showPocket||!win||win.isDestroyed()||broker.webContents.isDestroyed(),
   status:()=>bridge.pairSwitchStatus(),
   trace:(stage,details)=>audit('pair_switch_trace',{id:job.id,stage,...details}),
   inspect:()=>chartPickerCall(`(${pairMenuDOM.toString()})(true)`),
   open:()=>chartPickerAction('auto_open'),
   close:()=>chartPickerAction('auto_close'),
   act:(action,asset,previousSearch)=>chartPickerCall(
    `(${catalogActionDOM.toString()})('auto_active') ?
      (${pairSwitchDOM.toString()})(${JSON.stringify(action)},${JSON.stringify(asset)},${JSON.stringify(job.duration_seconds)},${JSON.stringify(previousSearch)},${JSON.stringify(minimumPayoutBps)}) :
      ({state:'interrupted',reason:'picker_not_owned'})`),
   pause:ms=>new Promise(resolve=>setTimeout(resolve,ms)),
  },job);
  await bridge.pairSwitchFinish({id:job.id,...result});
  audit('pair_switch',{id:job.id,asset:job.asset,source:job.radar_expires_at!=null?'radar':job.rotation_from?'rotation':'manual',...result});
  if(result.state==='complete'&&chartPickerPending&&await chartPickerAction('auto_release'))chartPickerPending=chartPickerBlocking=false;
 }catch(error){
  if(job)try{await bridge.pairSwitchFinish({id:job.id,state:'failed',reason:error.message==='chart_picker_timeout'?'timeout':'unavailable'});}catch{}
 }finally{catalogBusy=false;}
}
async function syncRequestedDuration(){
 if(showMock||catalogBusy||touchBusy||!broker||broker.webContents.isDestroyed()||!allowedCatalogURL(broker.webContents.getURL()))return;
 let job;try{job=(await bridge.durationClaim()).job;if(!job)return;}catch{return;}
 catalogBusy=true;
 const call=(action,seconds=job.seconds)=>broker.webContents.executeJavaScriptInIsolatedWorld(1006,[{code:`(${durationDOM.toString()})(${JSON.stringify(action)},${seconds})`}]);
 const adapter={
  context:()=>({url:broker.webContents.getURL(),generation:catalogGeneration}),
  cancelled:()=>showMock||!win||win.isDestroyed()||broker.webContents.isDestroyed(),
  status:()=>bridge.durationStatus(),
  trace:details=>audit('duration_sync_preflight',{seconds:job.seconds,...details}),
  inspect:async()=>{
   const readInvestment=job.settings?`,investment:(${brokerPreparationDOM.toString()})()`:'';
   const raw=await broker.webContents.executeJavaScriptInIsolatedWorld(1006,[{code:`({context:(${chartContextDOM.toString()})(),visibleExpiry:(${payoutDOM.toString()})(false,true),badge:(${accountBadgeDOM.toString()})(),field:(${durationDOM.toString()})('inspect',${job.seconds})${readInvestment}})`}]);
   const cash=job.settings?await readAccountObservation(broker.webContents,raw.badge):null;
   const account=raw.context.account_mode!=='unknown'?raw.context.account_mode:cash?.state==='observed'?cash.account_mode:await readAccountBadge(broker.webContents,raw.badge);
   return {asset:raw.field.asset||null,account,candles:raw.context.step_seconds,expiry:raw.visibleExpiry??raw.field.expiry,
           expiry_editable:raw.field.state==='observed'&&raw.field.expiry_editable,
           expiry_picker:raw.field.state==='observed'&&raw.field.expiry_picker,cash,investment:raw.investment};
  },
  openCandles:async()=>{
   for(let i=0;i<4;i++){
    if((await call('menu')).state==='open')return true;
    if(!['opened','open'].includes((await call('open')).state))return false;
    await new Promise(resolve=>setTimeout(resolve,250));
   }
   return (await call('menu')).state==='open';
  },
  selectCandles:async seconds=>(await call('select',seconds)).state==='clicked',
  setExpiry:async(seconds,verify)=>{
   if(!await verify())return false;
   const direct=await call('expiry',seconds);
   if(direct.state==='written')return true;
   if(direct.state!=='expiry_locked'||!win.isFocused())return false;
   const before=adapter.context(),bounds=broker.getBounds();
   const target=await call('expiry-target',seconds);
   const current=adapter.context(),view=broker.getBounds();
   if(adapter.cancelled()||!win.isFocused()||current.url!==before.url||current.generation!==before.generation||
      view.width!==bounds.width||view.height!==bounds.height)return false;
   if(target.state==='timer_target'){
    const {x,y}=target;
    if(!Number.isInteger(x)||!Number.isInteger(y)||x<0||y<0||x>=view.width||y>=view.height)return false;
    const contents=broker.webContents;
    contents.focus();
    contents.sendInputEvent({type:'mouseDown',x,y,button:'left',clickCount:1});
    contents.sendInputEvent({type:'mouseUp',x,y,button:'left',clickCount:1});
   }else if(target.state!=='picker_open')return false;
   for(let i=0;i<6;i++){
    await adapter.pause(150);
    if(!await verify())return false;
    if((await call('expiry-select',seconds)).state==='clicked')return true;
   }
   return false;
  },
  fillAmount:fillBrokerAmount,
  pause:ms=>new Promise(resolve=>setTimeout(resolve,ms))
 };
 try{const result=await syncDuration(adapter,job);await bridge.durationFinish({id:job.id,...result});audit('duration_sync',{id:job.id,seconds:job.seconds,...result});}
 catch{try{await bridge.durationFinish({id:job.id,state:'failed',reason:'unavailable'});}catch{}}finally{catalogBusy=false;}
}
async function fillBrokerAmount(amount){
 const result=await broker.webContents.executeJavaScriptInIsolatedWorld(1005,[{code:`(${brokerPreparationDOM.toString()})('fill_amount',${JSON.stringify(amount)})`}]);
 return result.state==='amount_field_observed';
}
async function touchInspection(){
 const raw=await broker.webContents.executeJavaScriptInIsolatedWorld(1005,[{code:`({context:(${chartContextDOM.toString()})(),quote:(${payoutDOM.toString()})(),field:(${brokerPreparationDOM.toString()})(),badge:(${accountBadgeDOM.toString()})()})`}]);
 raw.account=await readAccountObservation(broker.webContents,raw.badge);if(raw.context.account_mode==='unknown'&&raw.account.state==='observed')raw.context.account_mode=raw.account.account_mode;return raw;
}
async function prepareTouchJob(){
 if(touchBusy||showMock||catalogBusy||!broker||broker.webContents.isDestroyed()||!allowedCatalogURL(broker.webContents.getURL()))return;
 let job;try{job=(await bridge.touchClaim()).job;if(!job)return;}catch{return;}
 touchBusy=true;
 try{const result=await prepareFields({context:()=>{const b=broker.getBounds();return {url:broker.webContents.getURL(),generation:catalogGeneration,width:b.width,height:b.height};},inspect:touchInspection,status:()=>bridge.touchStatus(),fillAmount:async(_point,amount)=>{if(!await fillBrokerAmount(amount))throw Error('touch_fields_unverified');await new Promise(r=>setTimeout(r,120));},highlight:async vote=>{
  const marked=await broker.webContents.executeJavaScriptInIsolatedWorld(1005,[{code:`(${brokerPreparationDOM.toString()})('highlight',${JSON.stringify(vote)})`}]);
  return marked.state==='amount_field_observed';
 }},job);
  await bridge.touchFinish({id:job.id,state:result.state,reason:result.reason});audit('smart_touch_preparation',{job_id:job.id,state:result.state,order_clicked:false});
 }catch(error){try{await bridge.touchFinish({id:job.id,state:'blocked',reason:['touch_plan_changed','touch_signal_expired'].includes(error.message)?error.message:'touch_fields_unverified'});}catch{}}finally{touchBusy=false;}
}
async function syncChartContext(){
 if(showPocket||showMock){bridge.reportHealth('chart','manual');opportunityMonitor.close();return;}
 if(showMock||catalogBusy||controlsBusy||contextBusy||!win||win.isDestroyed())return;
 contextBusy=true;
 let settleChart;
 chartSettled=new Promise(resolve=>{settleChart=resolve;});
 try{
  let value={state:'unavailable',asset:null,otc:null,step_seconds:null,account_mode:'unknown',page_origin:null},account=null;
  let accountDiagnostic=null,controls=null,inspection={quote:null,reason:'account_required'};
  const url=broker.webContents.getURL(),generation=catalogGeneration;
  const sameChart=()=>!showMock&&!showPocket&&win&&!win.isDestroyed()&&!broker.webContents.isDestroyed()&&
   broker.webContents.getURL()===url&&catalogGeneration===generation;
  if(allowedBrokerURL(url)&&state.status!=='site_access_blocked'&&state.status!=='load_failed'){
   const observed=await broker.webContents.executeJavaScriptInIsolatedWorld(1002,[{code:`({context:(${chartContextDOM.toString()})(),badge:(${accountBadgeDOM.toString()})(),payout:(${payoutDOM.toString()})(true),timer:(${durationDOM.toString()})('inspect',60),investment:(${brokerPreparationDOM.toString()})()})`}]);
   value=observed.context;
   if(observed.badge)account=await readAccountObservation(broker.webContents,observed.badge,d=>{accountDiagnostic=d;});
   if(value.account_mode==='unknown'&&observed.badge)value.account_mode=account?.state==='observed'?account.account_mode:await readAccountBadge(broker.webContents,observed.badge);
   if(account?.state==='observed'&&value.account_mode!==account.account_mode)value.account_mode='unknown';
   if(['demo','real'].includes(value.account_mode))inspection=observed.payout;
   const expected=value.asset+(value.otc?' (OTC)':'');
   if(account?.state==='observed'&&account.account_mode===value.account_mode&&observed.timer.asset===expected){
    const investment=observed.investment.state==='amount_field_observed'?parseBadgeMoney(observed.investment.value):null;
    controls={timer:observed.timer.expiry>0?observed.timer.expiry:null,amount:investment&&sameCurrency(investment.currency,account.currency)?investment.balance:null};
   }
   if(!sameChart())return;
  }
  if(value.state==='observed'&&value.asset&&['demo','real'].includes(value.account_mode)&&allowedCatalogURL(url)){
   lastVerifiedTrade={url,accountMode:value.account_mode,at:Date.now()};
  }
  if(lastObservedAccountMode!==null&&lastObservedAccountMode!==value.account_mode){
   quoteBook.clear({keepHistory:!['demo','real'].includes(value.account_mode)||!['demo','real'].includes(lastObservedAccountMode)});
   receivedTicks.clear();
  }
  if(lastObservedAccountMode!==null||['demo','real'].includes(value.account_mode))lastObservedAccountMode=value.account_mode;
  const previous=state.chartContext;
  const receipt=await bridge.update(value);
  if(!sameChart())return;
  const changed=previous?.context_id!==receipt.context?.context_id||state.contextBridge!=='connected';
  state.chartContext=receipt.context;state.contextBridge='connected';if(changed)publish();
  if(previous?.context_id!==receipt.context?.context_id&&previous?.state==='observed'&&['state','asset','otc','step_seconds','account_mode','page_origin'].every(key=>previous[key]===value[key])){
   quoteBook.clear({keepHistory:true});receivedTicks.clear();
  }
  const context_id=receipt.context?.context_id||null;
  await bridge.accountObservation({context_id,observation:account,adapter_sha256:adapterDigest,...(controls&&{controls})});
  if(!sameChart())return;
  if(receipt.context)await bridge.payout({context_id,quote:inspection.quote,adapter_sha256:adapterDigest});
  if(!sameChart())return;
  const stats=receivedQuotes?.status();
  const connected=!!(stats?.attached&&stats.approved_sockets>0);
  let market=null;
  if(stats){
   quoteBook.observe(receipt.context);
   market=quoteBook.snapshot(receipt.context,connected);
   if(market.context_id)await bridge.market({...market,adapter_sha256:adapterDigest}).catch(()=>{});
  }
  if(sameChart()){
   const outcome=receipt.outcome_followup;
   const recoveryPlan=foregroundOutcomePlan(quoteBook,value,outcome);
   if(recoveryPlan.evidence&&!foregroundOutcomeInFlight){
    foregroundOutcomeInFlight=outcome.id;
    void bridge.outcomeObservation({id:outcome.id,context:value,
     market:{...recoveryPlan.evidence,adapter_sha256:adapterDigest}}).then(result=>{
     if(result?.accepted)audit('outcome_followup_verified',{asset:outcome.asset,source:'chart_trade_cache',
      period:recoveryPlan.evidence.period,bars:recoveryPlan.evidence.bars.length});
    }).catch(()=>{}).finally(()=>{foregroundOutcomeInFlight=null;});
   }
   if(sameChart())opportunityMonitor.update(receipt.opportunity_monitor,url,value.state==='observed',
    connected&&market?.last_tick!=null&&Date.now()/1000-market.last_tick<10,recoveryPlan.background);
  }
  if(value.state!=='observed'||!['demo','real'].includes(value.account_mode)){
   const pathname=allowedBrokerURL(url)?new URL(url).pathname:'';
   bridge.reportHealth('chart',state.status==='site_access_blocked'?'blocked':
    state.status==='load_failed'?'unavailable':/sign-in|login/.test(pathname)?'login':'waiting');
  }
  if(!maintenanceBusy&&Date.now()>=nextMaintenanceAt){
   nextMaintenanceAt=Date.now()+MAINTENANCE_MS;
   void maintainChart({receipt,value,url,sameChart,stats,connected,market,inspection,accountDiagnostic});
  }
 }catch{if(state.contextBridge!=='unavailable'){state.contextBridge='unavailable';publish();}}
 finally{contextBusy=false;settleChart();}
}
async function maintainChart({receipt,value,url,sameChart,stats,connected,market,inspection,accountDiagnostic}){
 maintenanceBusy=true;
 try{
  try{const pref=await bridge.preferences();if(JSON.stringify(pref)!==JSON.stringify(state.preferences)&&localeCatalog[pref.language]&&['dark','light'].includes(pref.theme)){state.preferences=pref;state.labels=localeCatalog[pref.language];publish()}}catch{}
  if(!sameChart()||receipt.context?.context_id!==state.chartContext?.context_id)return;
  fs.mkdirSync(store,{recursive:true});
  const at=new Date().toISOString();
  if(accountDiagnostic)fs.writeFileSync(path.join(store,'account-observation-status.json'),JSON.stringify({at,...accountDiagnostic}));
  if(receipt.context)fs.writeFileSync(path.join(store,'visible-payout-status.json'),JSON.stringify({at,...inspection}));
  let tradePanelOpen=false,tradeViewObserved=false;
  if(receipt.context?.state==='observed'&&['demo','real'].includes(value.account_mode)&&allowedCatalogURL(url)&&broker.webContents.getURL()===url){
   try{
    const trades=await broker.webContents.executeJavaScriptInIsolatedWorld(1007,[{code:`(${tradeObservationDOM.toString()})()`}]);
    tradePanelOpen=trades.state!=='panel_closed';
    tradeViewObserved=trades.state==='observed'||trades.state==='no_visible_rows';
    if(sameChart())await bridge.tradeObservation({context_id:receipt.context.context_id,...trades});
   }catch{}
   if(receipt.touch_learning){
    try{
     const inventory=await broker.webContents.executeJavaScriptInIsolatedWorld(1007,[{code:`(${touchMemoryDOM.toString()})()`}]);
     if(inventory&&inventory.visible_count>0&&sameChart())
      await bridge.touchMemory({context_id:receipt.context.context_id,...inventory,view:tradeViewObserved?'trades':inventory.view});
    }catch{}
   }
  }
  if(!sameChart()||receipt.context?.context_id!==state.chartContext?.context_id)return;
if(stats&&market){
	   const latest=quoteBook.snapshot(receipt.context,connected);
	   const now=Date.now();
	   const recent=connected&&latest.last_tick!==null&&now/1000-latest.last_tick<10;
	   const hasCompletedCandles=latest.state==='ready';
	   const needsHistory=recent&&!hasCompletedCandles&&['demo','real'].includes(value.account_mode)&&value.asset;
	   const historyKey=needsHistory?JSON.stringify([url,value.asset,value.otc,value.step_seconds]):null;
	   if(historyKey!==historyWaitingKey){historyWaitingKey=historyKey;historyWaitingSince=now;}
	   const historyStalled=historyKey&&now-historyWaitingSince>=30000&&!historyReloaded.has(historyKey);
	   // Feed is healthy when ticks are streaming; only recover if ticks are dead or history genuinely stalled
	   // Live ticks are the transport health signal. Missing local history is an
	   // analysis warm-up condition and must never reload a healthy broker page.
	   const identified=value.state==='observed'&&!!value.asset&&['demo','real'].includes(value.account_mode);
	   const feedHealthy=recent&&identified;
	   let loginVisible=!identified,protectedPage=null,pickerOpen=null;
	   if(!identified&&!win.isMinimized()&&allowedCatalogURL(url)&&!catalogBusy&&!broker.webContents.isLoading()){
	    try{
	     const {picker,gate}=await chartPickerCall(`({
	      picker:(${pairMenuDOM.toString()})(true),
	      gate:document.querySelector('iframe[src*=challenge],iframe[src*=captcha],#challenge-running,#challenge-form')
	       ? 'site_access_blocked' : (${chartDOM.toString()})().state
	     })`);
	     if(!sameChart())return;
	     protectedPage=gate==='site_access_blocked'||gate==='login_required'||picker.reason==='login_visible';
	     pickerOpen=picker.open===true?true:picker.reason==='picker_not_visible'?false:null;
	     loginVisible=protectedPage||typeof pickerOpen!=='boolean';
	     tradePanelOpen||=pickerOpen===true;
	     if(protectedPage)bridge.reportHealth('chart',gate==='site_access_blocked'?'blocked':'login');
	    }catch{}
	   }
	   if(startupRecovery.check({url,identified,
	    allowed:!win.isMinimized()&&!chartPickerBlocking&&!catalogBusy&&!touchBusy&&allowedCatalogURL(url)&&state.status==='page_loaded_unverified',
	    loading:broker.webContents.isLoading(),protectedPage,pickerOpen},now)){
	    bridge.reportHealth('chart','retrying');
	    audit('feed_recovery',{state:'bounded_chart_reload',reason:'chart_boot_wait'});
	    broker.webContents.reload();return;
	   }
	   const accountForRecovery=recoveryAccount(value.account_mode,lastVerifiedTrade,url,loginVisible,now);
	   const retryAllowed=!win.isMinimized()&&!chartPickerBlocking&&!catalogBusy&&!touchBusy&&
	    state.status!=='site_access_blocked'&&allowedBrokerURL(url)&&['/en/demo-trade','/en/trade'].includes(new URL(url).pathname);
	   if(recovery.check({connected:feedHealthy,accountMode:accountForRecovery,allowed:retryAllowed,
	    loading:broker.webContents.isLoading(),loginVisible,tradePanelOpen})){
	    if(historyStalled)historyReloaded.add(historyKey);
	    bridge.reportHealth('chart','retrying');
	    audit('feed_recovery',{state:'bounded_chart_reload',account_mode:accountForRecovery,reason:identified?'stale_feed':'lost_chart_identity'});broker.webContents.reload();return;
	   }
state.feedRecovery=recovery.last;
	   if(value.state==='observed'&&['demo','real'].includes(value.account_mode)){
	    bridge.reportHealth('chart',feedHealthy?(hasCompletedCandles?'healthy':'warming'):tradePanelOpen?'manual':
	     recovery.last==='recovery_limit'?'limit':'stale');
	   }
	   fs.writeFileSync(path.join(store,'received-market-status.json'),JSON.stringify({at,stats,ticks:[...receivedTicks.values()],closed_bars:market.bars.length},null,2));
	   // Run AI AUTO shadow analysis if enabled
	   if(bridge.autoStrategyAnalyze) {
	       const latestSnapshot = quoteBook.snapshot(receipt.context, true);
	       const candles = latestSnapshot.bars || latestSnapshot.chart || [];
	       const asset = value.asset + (value.otc ? ' (OTC)' : '');
	       const timeframe = value.step_seconds || 60;
	       // Only analyze if we have completed candles
       if (['ready', 'history_only', 'observing'].includes(latestSnapshot.state) && candles.length > 0) {
           const lastCandle = candles[candles.length - 1];
           if (lastCandle && lastCandle.time) {
               await bridge.autoStrategyAnalyze({
                   candles: candles,
                   period_seconds: timeframe,
                   asset: asset
               }).catch(err => {
                   console.error('Shadow analysis error:', err);
               });
           }
       }
	   }
	  }
  if(allowedCatalogURL(url)&&!broker.webContents.isLoading()){
   const catalog=await broker.webContents.executeJavaScriptInIsolatedWorld(1002,[{code:`(${pairCatalogDOM.toString()})()`}]);
   if(!sameChart()||receipt.context?.context_id!==state.chartContext?.context_id)return;
   if(catalog.length)await bridge.pairs({pairs:catalog,adapter_sha256:adapterDigest});
   if(market?.context_id&&['demo','real'].includes(receipt.context.account_mode))
    await bridge.watch({context_id:receipt.context.context_id,books:quoteBook.snapshots(receipt.context,connected),catalog,adapter_sha256:adapterDigest});
  }
  if(!sameChart())return;
  controlsBusy=true;
  try{
   await chartSettled;
   if(!sameChart()||receipt.context?.context_id!==state.chartContext?.context_id)return;
   if(allowedCatalogURL(url)&&!broker.webContents.isLoading()&&!['site_access_blocked','load_failed'].includes(state.status))await refreshCatalog();
   await syncRequestedDuration();
   await prepareTouchJob();
  }finally{controlsBusy=false;}
 }catch{/* The next maintenance pass retries independently of market observation. */}
 finally{maintenanceBusy=false;}
}
app.whenReady().then(async()=>{
 win=new BrowserWindow({width:1500,height:1050,minWidth:1050,minHeight:760,title:'SNIPER PRO · Quotex',icon:path.join(__dirname,'../localbot/assets/sniper-logo.png'),show:false,webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
 win.setMenuBarVisibility(false);
 bot=new WebContentsView({webPreferences:{contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
 broker=new WebContentsView({webPreferences:{partition:'persist:quotex-manual',contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
 broker.setBackgroundColor('#111418');
 pocket=new WebContentsView({webPreferences:{partition:'persist:pocketoption-manual',contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
 pocket.setBackgroundColor('#111418');
 win.contentView.addChildView(pocket);
 pocket.webContents.session.setPermissionRequestHandler((_contents,_permission,callback)=>callback(false));
 pocket.webContents.session.setPermissionCheckHandler(()=>false);
 enforceView(pocket.webContents,allowedPocketURL,'pocket_option',navigationBlocked);
 installPocketGoogleLogin(pocket.webContents,openPocketGoogleInBrowser);
 pocket.webContents.on('did-navigate',(_event,url,status)=>{
  audit('pocket_main_response',{origin:pageOrigin(url),status});
  if(showPocket){state.status=status>=400?'site_access_blocked':'page_loaded_unverified';state.error=status>=400?'HTTP '+status:null;publish();}
 });
 pocket.webContents.on('did-fail-load',(_event,code,_description,_url,main)=>{
  if(main&&code!==-3&&showPocket){state.status='load_failed';state.error='navigation_failed_'+code;publish();}
 });
 ipcMain.handle('workspace:open-pocket',async event=>{
  assertSender(event);
  if(contextBusy||catalogBusy||touchBusy||controlsBusy)throw Error('workspace_busy');
  visual.stop();showMock=false;showPocket=true;catalogGeneration++;
  quoteBook.clear();receivedTicks.clear();
  state={...state,status:'loading',error:null,visual_mode:false,lastObservation:null,lastAction:null};
  await bridge.update({state:'unavailable',asset:null,otc:null,step_seconds:null,account_mode:'unknown',page_origin:null});
  layout();publish();
  if(!allowedPocketURL(pocket.webContents.getURL()))pocket.webContents.loadURL('https://pocketoption.com/en/').catch(()=>{
   if(showPocket){state.status='load_failed';state.error='pocket_load_failed';publish();}
  });
  return {state:'pocket_open',market_analysis:'pending_verified_adapter'};
 });

 mock=new WebContentsView({webPreferences:{partition:'sniper-visual-owned',contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
 // The native shell owns the app branding. Standalone pages retain their own header.
 bot.webContents.on('dom-ready',()=>{if(bot.webContents.getURL()===origin+'/')bot.webContents.insertCSS('.topbar > .brand{display:none!important}').catch(()=>{});});
 mock.webContents.on('dom-ready',()=>{if(allowedMockURL(mock.webContents.getURL(),origin))mock.webContents.insertCSS('body > header > img,body > header > div{display:none!important}body > header{padding:6px 18px;min-height:44px}').then(()=>{if(allowedMockURL(mock.webContents.getURL(),origin))return mock.webContents.executeJavaScript('dispatchEvent(new Event("resize"))');}).catch(()=>{});});
 if(getArg('--chart-context','on')!=='off')receivedQuotes=attachReceivedQuotes(broker.webContents,value=>{
  quoteBook.accept(value);
  if(value.kind==='history'){fs.mkdirSync(store,{recursive:true});fs.writeFileSync(path.join(store,'received-candles.json'),JSON.stringify(value))}
  else for(const tick of value.ticks){receivedTicks.set(tick.symbol,tick);if(receivedTicks.size>6)receivedTicks.delete(receivedTicks.keys().next().value)}
 },()=>allowedBrokerURL(broker.webContents.getURL()),()=>{quoteBook.clear({keepHistory:true});receivedTicks.clear();void syncChartContext();});
 for(const view of [bot,broker,mock])win.contentView.addChildView(view);
 // No permissions, certificate overrides, private quote endpoints, header removal or session extraction.
 for(const s of new Set([broker.webContents.session,bot.webContents.session,mock.webContents.session,win.webContents.session])){
  s.setPermissionRequestHandler((_wc,_permission,callback)=>callback(false));s.setPermissionCheckHandler(()=>false);
 }
 enforceView(bot.webContents,url=>{try{return new URL(url).origin===origin}catch{return false}},'local_bot',navigationBlocked);
 enforceView(broker.webContents,allowedBrokerURL,'broker',navigationBlocked);enforceView(win.webContents,url=>url===shellURL,'shell',navigationBlocked);
 broker.webContents.session.webRequest.onBeforeRequest((details,callback)=>{
  if(details.resourceType==='mainFrame'&&!allowedBrokerURL(details.url)){
   if(details.webContentsId===opportunityMonitor.session?.contents.id)opportunityMonitor.session.state='site_access_blocked';
   else if(details.webContentsId===broker.webContents.id)navigationBlocked({state:'navigation_not_allowlisted',view:'broker',event:'onBeforeRequest',frame:'main',target_origin:pageOrigin(details.url),current_origin:pageOrigin(broker.webContents.getURL()),current_page_allowed:allowedBrokerURL(broker.webContents.getURL())});
   return callback({cancel:true});
  }
  callback({cancel:false});
 });
 broker.webContents.session.webRequest.onHeadersReceived((details,callback)=>{
  const auxiliary=details.webContentsId===opportunityMonitor.session?.contents.id;
  const primary=details.webContentsId===broker.webContents.id;
  if(details.resourceType==='mainFrame'&&primary)audit('broker_main_response',{origin:pageOrigin(details.url),status:details.statusCode});
  if(details.resourceType==='mainFrame'&&details.statusCode>=200&&details.statusCode<300){
   const hdrs=details.responseHeaders||{};
   const key=Object.keys(hdrs).find(k=>k.toLowerCase()==='content-type');
   const rawCt=key&&Array.isArray(hdrs[key])?String(hdrs[key][0]||''):'';
   const ct=rawCt.split(';')[0].trim().toLowerCase();
   if(ct&&ct!=='text/html'&&ct!=='application/xhtml+xml'){
    if(auxiliary)opportunityMonitor.session.state='site_access_blocked';
    else if(primary){
     state.status='site_access_blocked';state.error='unexpected_content_type';
     audit('navigation_blocked',{state:'unexpected_main_frame_content_type',view:'broker',target_origin:pageOrigin(details.url),content_type:ct});
     publish();
    }
    return callback({cancel:true});
   }
  }
  callback({cancel:false});
 });
 enforceView(mock.webContents,url=>allowedMockURL(url,origin),'owned_visual_mock',navigationBlocked);
 mock.webContents.session.webRequest.onBeforeRequest((details,callback)=>{let allowed=false;try{const u=new URL(details.url);allowed=u.origin===origin&&!u.search&&!u.hash&&(u.pathname==='/visual-mock'||u.pathname.startsWith('/api/visual-mock/')||['/api/ui/preferences','/assets/visual-mock.css','/assets/visual-mock.js','/assets/visual-recognition.cjs','/assets/locales.json','/assets/sniper-logo.png'].includes(u.pathname));}catch{}callback({cancel:!allowed});});
 mock.webContents.on('did-start-navigation',()=>{mockGeneration++;visual?.stop()});
 const mockPointer=point=>{mock.webContents.focus();for(const type of ['mouseMove','mouseDown','mouseUp'])mock.webContents.sendInputEvent({type,x:point.x,y:point.y,button:'left',clickCount:1});};
 const mockKey=(keyCode,modifiers=[])=>{mock.webContents.sendInputEvent({type:'keyDown',keyCode,modifiers});mock.webContents.sendInputEvent({type:'keyUp',keyCode,modifiers});};
 const mockFillAt=async(point,text)=>{mockPointer(point);await new Promise(r=>setTimeout(r,30));mockKey('Home');mockKey('End',['shift']);mockKey('Backspace');await mock.webContents.insertText(text);mockKey('Return');await new Promise(r=>setTimeout(r,150));};
 visual=new VisualController({context:()=>{const b=mock.getBounds();return {url:showMock?mock.webContents.getURL():'',viewId:mock.webContents.id,generation:mockGeneration,width:b.width,height:b.height}},capture:async()=>{const n=await mock.webContents.capturePage(undefined,{stayAwake:true});const size=n.getSize(1),data=n.toBitmap({scaleFactor:1});if(data.length!==size.width*size.height*4)throw Error('visual_bitmap_size');return {...size,data,format:'bgra',capturedAt:Date.now(),sha256:crypto.createHash('sha256').update(data).digest('hex')};},fillAt:mockFillAt,click:async point=>{mockPointer(point);await new Promise(r=>setTimeout(r,120));},pause:ms=>new Promise(r=>setTimeout(r,ms)),status:()=>bridge.mock('status')},{origin,audit:event=>audit('visual_mock',event),onEvent:event=>{
  state.visual_lifecycle=[...(state.visual_lifecycle||[]),event].slice(-20);
  publish();
 }});
 broker.webContents.on('did-start-navigation',(event,url,isSameDocument,isMainFrame)=>{const details=navigationDetails(event,url,isSameDocument,isMainFrame);if(details.isMainFrame===true&&!details.isSameDocument){state.status='loading';state.error=null;publish()}});
 broker.webContents.on('did-start-navigation',(event,url,isSameDocument,isMainFrame)=>{const details=navigationDetails(event,url,isSameDocument,isMainFrame);if(details.isMainFrame===true&&!details.isSameDocument){catalogGeneration++;chartDocumentGeneration++;chartPickerOwner=null;}});
 broker.webContents.on('before-input-event',(_event,input)=>{if(input.type==='keyDown'||input.type==='rawKeyDown')chartInputGeneration++;});
 broker.webContents.on('before-mouse-event',(_event,input)=>{if(input.type==='mouseDown'||input.type==='mouseWheel')chartInputGeneration++;});
 broker.webContents.on('did-finish-load',()=>{if(state.status!=='site_access_blocked')state.status='page_loaded_unverified';state.url=pageOrigin(broker.webContents.getURL());committedBroker={status:state.status,error:state.error};publish()});
 broker.webContents.on('did-fail-load',(_event,code,description,url,main)=>{
  if(!main)return;
  audit('broker_load_failed',{origin:pageOrigin(url),code});
  if(code!==-3&&state.status!=='site_access_blocked'){state.status='load_failed';state.error=description;publish();}
 });
 broker.webContents.on('render-process-gone',(_event,{reason,exitCode})=>{
  audit('broker_renderer_gone',{reason,exitCode});
  state.status='load_failed';state.error='renderer_'+reason;publish();
 });
 broker.webContents.on('did-navigate',(_event,url,httpCode)=>{state.url=pageOrigin(url);if(httpCode>=400){state.status='site_access_blocked';state.error=`HTTP ${httpCode}`}else if(allowedBrokerURL(url)){state.status='page_loaded_unverified';state.error=null}committedBroker={status:state.status,error:state.error};publish()});
 let nextRadarStart=0,startingRadar=false;
 const tickRadar=()=>{
  if(marketRadar.session){void marketRadar.tickRadar();return;}
  if(process.env.SNIPER_RADAR_BACKGROUND==='0'||startingRadar||Date.now()<nextRadarStart)return;
  nextRadarStart=Date.now()+15000;startingRadar=true;
  void marketRadar.startRadar().catch(()=>{
   bridge.reportHealth('radar','unavailable');
   audit('opportunity_monitor',{state:'unavailable',source:'radar'});
  }).finally(()=>{startingRadar=false;});
 };
 const radarTimer=setInterval(tickRadar,1600);
 const pairSwitchTimer=setInterval(()=>void syncRequestedPair(),1000);
 win.once('closed',()=>clearInterval(pairSwitchTimer));
 win.on('resize',()=>{catalogGeneration++;mockGeneration++;visual?.stop();layout()});win.on('closed',()=>{catalogGeneration++;visual?.stop();clearInterval(contextTimer);clearInterval(radarTimer);opportunityMonitor.close();marketRadar.close();for(const view of [bot,broker,mock,pocket])if(view&&!view.webContents.isDestroyed())view.webContents.close();win=null});
 ipcMain.handle('workspace:visual-open',async event=>{assertSender(event);visual.stop();toolsOpen=false;showMock=true;state.visual_mode=true;mockGeneration++;layout();if(!allowedMockURL(mock.webContents.getURL(),origin))await mock.webContents.loadURL(origin+'/visual-mock');publish();return {state:'visual_lab_open',basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',broker_execution_enabled:false}});
 ipcMain.handle('workspace:visual-back',event=>{assertSender(event);visual.stop();showMock=false;state.visual_mode=false;mockGeneration++;layout();publish();return {state:'visual_lab_hidden'}});
 ipcMain.handle('workspace:visual-stop',async event=>{assertSender(event);visual.stop();return {state:'visual_lab_stopped',mock:await bridge.mock('stop')}});
 ipcMain.handle('workspace:visual-inspect',async event=>{assertSender(event);return {state:'visual_image_verified',vision:await visual.inspect()}});
 ipcMain.handle('workspace:visual-run',async event=>{
  assertSender(event);if(!showMock||visual.busy||visualRunBusy)throw Error('visual_owned_surface_required');visualRunBusy=true;state.visual_lifecycle=[];const epoch=visual.epoch;
  try{const c=visual.context();let s=await bridge.mock('status');if(!s.enabled&&!s.active)s=await bridge.mock('start');if(!s.active)s=await bridge.mock('seek');visual.same(c);if(epoch!==visual.epoch)throw Error('visual_cancelled');mock.webContents.focus();mockKey('Escape');mockKey('Home',['control']);await new Promise(r=>setTimeout(r,850));if(epoch!==visual.epoch)throw Error('visual_cancelled');
   let opened;if(s.active?.phase==='OPEN')opened={trade_id:s.active.id,state:'recovered_existing_open'};else{if(!s.plan)throw Error(s.reason||'visual_no_plan');opened=await visual.execute({...s.plan,revision:s.revision});}
   const settled=await bridge.mock('settle');await new Promise(r=>setTimeout(r,850));const result=await visual.verifyResult(settled.trades.find(t=>t.id===opened.trade_id));return {state:'visual_cycle_verified',basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',opened,result,virtual_time:settled.virtual_time_iso,ledger:settled.ledger,lifecycle:state.visual_lifecycle,broker_execution_enabled:false};
  }finally{try{const last=await bridge.mock('status');if(last.active?.phase==='OPEN')await bridge.mock('settle');await bridge.mock('stop');}finally{visualRunBusy=false}}
 });
 ipcMain.handle('workspace:status',event=>{assertSender(event);return state});
 ipcMain.handle('workspace:open-radar',event=>{assertSender(event);return marketRadar.showRadar()});
 ipcMain.handle('workspace:tools-open',(event,value)=>{assertSender(event);if(typeof value!=='boolean')throw Error('invalid_tools_state');toolsOpen=value;layout();return toolsOpen});
ipcMain.handle('workspace:open',async event=>{assertSender(event);showPocket=false;layout();state={...state,status:'loading',error:null};publish();broker.webContents.loadURL('https://quotex.com/').catch(error=>{if(state.status==='site_access_blocked'||error.code==='ERR_ABORTED')return;state.status='load_failed';state.error=error.code||'navigation_failed';publish()});return state});
 ipcMain.handle('workspace:open-demo',async event=>{
  assertSender(event);showPocket=false;layout();
  const current=broker.webContents.getURL(),target=chartTradeURL(current);
  if(target===current&&broker.webContents.isLoading())return state;
  if(target===current&&state.status==='page_loaded_unverified'&&state.chartContext?.state==='observed'){
   const stats=receivedQuotes?.status();
   const feed=quoteBook.snapshot(state.chartContext,!!stats?.approved_sockets);
   if(feed.last_tick!==null&&Math.abs(Date.now()/1000-feed.last_tick)<10)return state;
  }
  state={...state,status:'loading',error:null};publish();
  broker.webContents.loadURL(target).catch(error=>{
   if(state.status==='site_access_blocked'||error.code==='ERR_ABORTED')return;
   state.status='load_failed';state.error=error.code||'navigation_failed';publish();
  });
  return state
 });
 ipcMain.handle('workspace:observe',async event=>{assertSender(event);try{const result=await observe();state.lastObservation=result;if(result.state==='site_access_blocked')state.status='site_access_blocked';if(result.state==='visible_ui_observed')state.error=null;audit('observe',result);publish();return {...result,navigation_warning:state.navigationWarning}}catch{state.error='observation_unavailable';publish();return {state:'observation_unavailable'}}});
 ipcMain.handle('workspace:capture',async event=>{assertSender(event);
  for(let attempt=0;attempt<2;attempt++){
   const observation=await observe();if(['login_required','site_access_blocked','load_failed','broker_not_open'].includes(observation.state))return observation;
   try{
    const bounds=broker.getBounds();
    const image=await broker.webContents.capturePage({x:0,y:0,width:bounds.width,height:bounds.height},{stayAwake:true});
    const png=image.toPNG(),size=image.getSize();
    if(png.length<24||size.width<50||size.height<50)throw Error('empty_capture');
    const pixels=image.toBitmap();const step=Math.max(4,Math.floor(pixels.length/4000/4)*4);const colors=new Set();let varied=0;
    for(let i=step;i+3<pixels.length;i+=step){colors.add(`${pixels[i]>>3},${pixels[i+1]>>3},${pixels[i+2]>>3}`);if(Math.abs(pixels[i]-pixels[0])+Math.abs(pixels[i+1]-pixels[1])+Math.abs(pixels[i+2]-pixels[2])>20)varied++;}
    if(varied<20||colors.size<8)throw Error('uniform_or_unpainted_capture');
    const after=await observe();if(['login_required','site_access_blocked','load_failed','broker_not_open'].includes(after.state))return after;
    const id=crypto.randomBytes(12).toString('hex');const folder=path.join(store,'captures');fs.mkdirSync(folder,{recursive:true});fs.writeFileSync(path.join(folder,id+'.png'),png);
    audit('capture',{id,method:'broker_visible_rect',width:size.width,height:size.height,sha256:crypto.createHash('sha256').update(png).digest('hex')});return {state:'captured_locally',id,image:image.toDataURL(),automatic_vision_analysis:false};
   }catch{if(attempt===0)await new Promise(resolve=>setTimeout(resolve,250))}
  }return {state:'capture_unavailable'};
 });
 ipcMain.handle('workspace:command',async(event,payload)=>{assertSender(event);if(!payload||payload.confirmedDemo!==true)return {state:'demo_confirmation_required'};
  let command;try{command=parseCommand(payload.text)}catch{return {state:'unsupported_command'}}
  try{const before=await observe();if(['login_required','site_access_blocked','broker_not_open'].includes(before.state))return before;
   let result=await observe(command);const steps=[result];
   if(command.action==='open_indicators'&&result.state==='chart_tools_expanded'){
    await new Promise(resolve=>setTimeout(resolve,200));
    result=await observe({...command,menuOnly:true});steps.push(result);
   }
   await new Promise(resolve=>setTimeout(resolve,200));
   const after=await observe();state.lastAction={command,result,steps};state.lastObservation=after;audit('indicator_command',{command,result,steps,after});publish();return {state:result.state,result,steps,after};
  }catch{return {state:'observation_unavailable'}}
 });
 await win.loadFile(path.join(__dirname,'shell.html'));layout();win.show();publish();bot.webContents.loadURL(origin).catch(()=>{state.error='local_bot_unavailable';publish()});
 if(getArg('--chart-context','on')!=='off'){contextTimer=setInterval(syncChartContext,CHART_POLL_MS);syncChartContext();}
 tickRadar();
});
app.on('window-all-closed',()=>app.quit());
