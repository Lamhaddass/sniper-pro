'use strict';
const { BrowserWindow, Menu } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { accountBadgeDOM, readAccountBadge } = require('./account-badge.cjs');
const { attachReceivedQuotes } = require('./browser-quotes.cjs');
const { catalogActionDOM } = require('./catalog-actions.cjs');
const { allowedCatalogURL, scanCatalog } = require('./catalog-scan.cjs');
const { chartContextDOM } = require('./chart-context.cjs');
const { durationDOM } = require('./duration-dom.cjs');
const { enforceView, navigationDetails } = require('./navigation.cjs');
const { pairMenuDOM } = require('./pair-catalog.cjs');
const { createPairSwitcher } = require('./pair-switch-controller.cjs');
const { pairSwitchDOM } = require('./pair-switch.cjs');
const { payoutDOM } = require('./payout-dom.cjs');
const { allowedBrokerURL } = require('./policy.cjs');
const { QuoteBook } = require('./quote-book.cjs');
const { FeedRecovery } = require('./feed-recovery.cjs');
const { radarChartSurfaceDOM, moveRadarChart, panHistoryChart } = require('./radar-chart-controls.cjs');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const pairName = chart => chart.asset && chart.asset + (chart.otc ? ' (OTC)' : '');
const PRIMARY_OUTAGE_MS = 10000;
const RECOVERY_WAIT_MS = 30000;
const PRIMARY_STABLE_MS = 5000;
const RADAR_PAIR_RETRY_MS = 30000;
const RADAR_PAYOUT_MAX_AGE_MS = 120000;
const RADAR_START_URL = 'https://quotex.com/en/trade/';
const RADAR_BOOT_WAIT_MS = 45000;
const RADAR_SECOND_BOOT_WAIT_MS = 120000;
const RADAR_REOPEN_WAIT_MS = 240000;
const RADAR_MAX_REOPEN_WAIT_MS = 900000;
const RADAR_INSPECTION_TIMEOUT_MS = 5000;
const RADAR_PERIODS = [5,10,15,30,60,120,180,300,600,900,1800,3600,14400,86400];
const OUTCOME_AUX_PREFETCH_MS = 20000;
const OUTCOME_CLOSED_REFRESH_MS = 1000;
const OUTCOME_WINDOW_IDLE_MS = 120000;
const OUTCOME_WINDOW_RETRY_MS = 120000;
const ARCHIVE_PAN_LIMIT = 40;
const DEEP_ARCHIVE_PAN_LIMIT = 86;

function matchesOutcomeChart(context,job){
 return context?.state==='observed'&&pairName(context)===job.asset&&context.account_mode===job.account_mode&&context.page_origin===job.page_origin;
}

function closedOutcomeHistory(book,context,job,now=Date.now()){
 const period=context?.step_seconds;
 if(!matchesOutcomeChart(context,job)||![60,300].includes(period)||job.start%period||job.duration%period||now<job.end*1000)return null;
 const evidence=book.closedBrokerHistory(context,job.start,job.end,Boolean(job.archived));
 return evidence?.bars.length===(job.end-job.start)/period&&evidence.bars.every((bar,i)=>bar.time===job.start+i*period)?evidence:null;
}

function foregroundOutcomePlan(book,context,job,now=Date.now()){
 if(!job)return {background:null,evidence:null};
 const evidence=closedOutcomeHistory(book,context,job,now);
 if(evidence)return {background:null,evidence};
 return {evidence:null,background:matchesOutcomeChart(context,job)&&now<job.end*1000-OUTCOME_AUX_PREFETCH_MS?null:job};
}

function scanDeadline(startedAt, duration, ready) {
 const earliest = startedAt + (ready ? 9000 : 24000);
 const period = duration * 1000;
 const close = Math.ceil(earliest / period) * period;
 return close - earliest <= 10000 ? close + 4000 : earliest;
}

function radarSignalDeadline(observedAt, period, duration){
 const span=Math.max(period,duration)*1000;
 return Math.ceil((observedAt+period*1000)/span)*span+6000;
}

function radarBootSurfaceDOM(){
 const visible=e=>e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden';
 const challenge=[...document.querySelectorAll('iframe[src*=challenge],iframe[src*=captcha],#challenge-running,#challenge-form')].some(visible);
 const login=[...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code]')].some(visible);
 return {state:challenge?'site_access_blocked':login?'login_required':'starting',
  graph:!!document.querySelector('#graph'), compactAsset:!!document.querySelector('#header-mobile-asset-btn'),
  width:innerWidth, height:innerHeight};
}

class OpportunityMonitor {
 constructor(bridge, digest, audit, {radar=false,studyDir=null,coverageFile=null,archiveMonitor=null,
  partition='persist:quotex-manual'}={}) {
  this.bridge = bridge;
  this.digest = digest;
  this.audit = audit;
  this.radar = radar;
  this.studyDir = studyDir;
  this.coverageFile = coverageFile;
  this.archiveMonitor = archiveMonitor;
  this.partition = partition;
 }

 minimumPayout(request){
  return request.minimum_payout_bps??8000;
 }

 async startRadar(){
  await this.bridge.radarOpen();
  return this.session||this.open('radar',RADAR_START_URL);
 }

 async showRadar(){
  const session=await this.startRadar();
  if(session.window.isVisible?.()){
   this.hideRadar(session.window);
   return {state:'radar_background'};
  }
  session.window.show();
  session.window.maximize();
  return {state:'radar_opened'};
 }

 hideRadar(window){
  window.unmaximize();
  window.setSize(1000,800);
  window.hide();
 }

 async setRadarTimeframe(session,seconds,context){
  const url=session.contents.getURL(), generation=session.generation;
  const current=()=>this.session===session&&session.generation===generation&&
   session.contents.getURL()===url&&allowedCatalogURL(url);
  if(context.step_seconds===seconds||!current())return context.step_seconds===seconds;
  const run=action=>this.run(session,durationDOM,[action,seconds]);
  const menu=await run('menu');
  if(menu.state!=='open'){
   if(menu.state!=='closed'||!current())return false;
   const opened=await run('open');
   if(!['open','opened'].includes(opened.state))return false;
   for(let retry=0;retry<4&&current();retry++){
    await pause(180);
    if((await run('menu')).state==='open')break;
   }
  }
  if(!current()||(await run('select')).state!=='clicked')return false;
  for(let retry=0;retry<5&&current();retry++){
   await pause(180);
   if(!current())return false;
   const observed=(await this.inspect(session)).context;
   if(observed.asset!==context.asset||observed.otc!==context.otc||
      observed.account_mode!==context.account_mode)return false;
   if(observed.step_seconds===seconds)return true;
  }
  return false;
 }

 async radarChartAction(action,seconds){
  const session=this.session;
  if(!this.radar||!session||this.busy||!session.window.isVisible()||
     !allowedCatalogURL(session.contents.getURL()))return;
  this.busy=true;
  try{
   const context=(await this.inspect(session)).context;
   if(this.session!==session||context.state!=='observed'||!context.asset||
      !['real','demo'].includes(context.account_mode))return;
   let moved=false;
   if(action==='timeframe'&&RADAR_PERIODS.includes(seconds)){
    moved=await this.setRadarTimeframe(session,seconds,context);
   }else{
    const url=session.contents.getURL(), generation=session.generation;
    const box=await this.run(session,radarChartSurfaceDOM);
    if(box&&this.session===session&&session.generation===generation&&
       session.contents.getURL()===url&&session.window.isVisible()&&session.window.isFocused())
     moved=moveRadarChart(session.contents,action,box);
   }
   this.audit('radar_chart_control',{action,seconds:seconds??null,state:moved?'applied':'unavailable'});
  }catch{
   this.audit('radar_chart_control',{action,state:'unavailable'});
  }finally{this.busy=false;}
 }

 async captureRadarStudy(session,context,market){
  const candle=market.bars.at(-1);
  if(!this.studyDir||!candle||!/^([A-Z]{6})(?:_otc)?$/.test(market.symbol)||
     ![60,300].includes(market.period)||!Number.isInteger(candle.time))return;
  const name=market.symbol+'-'+market.period+'-'+candle.time+'.png';
  const file=path.join(this.studyDir,name), generation=session.generation, url=session.contents.getURL();
  const current=()=>this.session===session&&session.generation===generation&&
   session.contents.getURL()===url&&!session.window.isVisible();
  if(fs.existsSync(file)||!current()||context.page_origin!==new URL(url).origin)return;
  let timer;
  try{
   const box=await this.run(session,radarChartSurfaceDOM);
   if(!box||!current())return;
   const image=await Promise.race([session.contents.capturePage(box,{stayAwake:true}),
    new Promise(resolve=>{timer=setTimeout(()=>resolve(null),850)})]);
   if(!image||image.isEmpty()||!current())return;
   const pixels=image.toBitmap();
   const shades=new Set();
   for(let i=0;i+3<pixels.length;i+=Math.max(4,Math.floor(pixels.length/800/4)*4))
    shades.add((pixels[i]>>4)+16*(pixels[i+1]>>4)+256*(pixels[i+2]>>4));
   if(shades.size<5)return;
   const png=image.toPNG();
   fs.mkdirSync(this.studyDir,{recursive:true});
   fs.writeFileSync(file,png);
   const pictures=fs.readdirSync(this.studyDir).filter(name=>/^[A-Z]{6}(?:_otc)?-(?:60|300)-\d+\.png$/.test(name));
   pictures.sort((a,b)=>fs.statSync(path.join(this.studyDir,a)).mtimeMs-fs.statSync(path.join(this.studyDir,b)).mtimeMs);
   for(const item of pictures.slice(0,-48))fs.unlinkSync(path.join(this.studyDir,item));
   this.audit('radar_study_frame',{asset:pairName(context),period:market.period,candle_start:candle.time,file:name});
  }catch{
   // Capture is supplementary. Keep the price stream and scanner running.
  }finally{clearTimeout(timer);}
 }

 async tickRadar(){
  const session=this.session;
  if(!session||this.busy)return;
  this.busy=true;
  try{
   const pickerReady=(!session.loaded||session.window.isVisible()||!allowedCatalogURL(session.contents.getURL())||
    ['site_access_blocked','login_required','load_failed'].includes(session.state)||await this.recoverRadarPicker(session));
   const inspection=await this.inspectRadarBoot(session);
   const context=inspection?.context||
    {state:'unavailable',asset:null,otc:null,step_seconds:null,account_mode:'unknown',page_origin:null};
   if(this.session!==session)return;
   if((!context.asset||context.account_mode==='unknown')&&inspection?.surface){
    const surface=inspection.surface;
    if(['login_required','site_access_blocked'].includes(surface.state))session.state=surface.state;
    if(session.bootSurfaceGeneration!==session.generation&&session.radarBootWait!=null&&
       Date.now()-session.radarBootWait>=RADAR_BOOT_WAIT_MS){
     session.bootSurfaceGeneration=session.generation;
     this.audit('radar_boot_surface',{...surface,asset_present:!!context.asset,account_mode:context.account_mode});
    }
   }
   const plan=await this.bridge.radarPlan(context);
   if(this.session!==session)return;
   if(this.archiveMonitor){
    const url=session.contents.getURL();
    const ready=session.loaded&&context.state==='observed'&&!session.window.isVisible();
    const live=ready?foregroundOutcomePlan(session.book,context,plan.followup).background:null;
    this.archiveMonitor.update(null,url,ready,ready,ready?(live||(!plan.followup&&plan.archive_followup)||null):null);
   }
   this.outcome=plan.followup;
   if(plan.hold&&(this.radarHold?.id!==plan.hold.id||this.radarHold?.kind!==plan.hold.kind)){
    this.audit('radar_signal_hold',{asset:plan.hold.asset,state:plan.hold.kind});
   }else if(!plan.hold&&this.radarHold){
    this.audit('radar_signal_hold',{asset:this.radarHold.asset,state:'released'});
   }
   this.radarHold=plan.hold;
   const target=plan.hold||plan.followup;
   const request=plan.monitor||(target&&{id:'radar-followup',pairs:[target.asset],
    account_mode:target.account_mode,duration:target.duration||60,followupOnly:true});
   if(!request)return;
   if(!session.loaded||context.account_mode==='unknown'||!context.asset){
    if(await this.retryUnreadyRadar(session))return;
    if(this.reopenFailedRadar(session))return;
    const failedRetry=session.radarBootRetries>=2&&Date.now()-(session.radarBootRetryAt||0)>=RADAR_BOOT_WAIT_MS;
    await this.report(request,failedRetry&&session.state==='starting'?'load_failed':session.state);
    return;
   }
   session.radarBootWait=null;
   session.radarBootRetries=0;
   if(session.window.isVisible()){
    session.radarUntil=null;
    if(session.pickerArmed)await this.radarPickerAction(session,'auto_release');
    await this.report(request,'radar_manual');
    return;
   }
   if(!pickerReady)return;
   if(plan.followup||plan.hold)this.bridge.reportHealth?.('radar','following');
   await this.poll(request,session.key,session.contents.getURL(),true);
  }catch(error){
   if(error.message==='radar_registration_lost'&&this.session===session&&Date.now()>=(session.nextRegisterAt||0)){
    session.nextRegisterAt=Date.now()+10000;
    this.bridge.reportHealth?.('radar','retrying');
    try{
     await this.bridge.radarOpen();
     this.audit('opportunity_monitor',{state:'registered_again',source:'radar'});
    }catch{/* Retry after the local service returns. */}
   }
  }finally{this.busy=false;}
 }

 async inspectRadarBoot(session){
  if(!session.loaded||session.contents.isLoading()||!allowedCatalogURL(session.contents.getURL()))return null;
  let timer;
  const generation=session.generation;
  try{
   return await Promise.race([
    this.inspect(session),
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('radar_inspection_timeout')),RADAR_INSPECTION_TIMEOUT_MS);})
   ]);
  }catch{
   if(this.session===session&&session.generation===generation&&!['login_required','site_access_blocked'].includes(session.state)){
    session.loaded=false;
    session.state='load_failed';
    this.audit('feed_recovery',{state:'inspection_failed',source:'radar'});
   }
   return null;
  }finally{clearTimeout(timer);}
 }

 reopenFailedRadar(session,now=Date.now()){
  if(this.session!==session||session.window.isVisible()||!['starting','load_failed'].includes(session.state)||
     this.radarHold||this.outcome||(session.radarBootRetries||0)<2)return false;
  const attempts=this.radarReopenAttempts||0;
  const wait=Math.min(RADAR_REOPEN_WAIT_MS*2**attempts,RADAR_MAX_REOPEN_WAIT_MS);
  if(now-session.radarBootRetryAt<wait)return false;
  const url=session.contents.getURL();
  const target=!url||url==='about:blank'||url.startsWith('chrome-error:')?session.lastTradeURL:url;
  if(!allowedCatalogURL(target))return false;
  this.radarReopenAttempts=attempts+1;
  this.bridge.reportHealth?.('radar','retrying');
  this.audit('feed_recovery',{state:'radar_window_reopened',source:'radar',reason:'boot_retries_exhausted',attempt:attempts+1});
  this.close();
  this.open(session.key,target);
  return true;
 }

 async retryUnreadyRadar(session,now=Date.now(),manual=false){
  const {contents}=session;
  if(this.session!==session||session.state==='site_access_blocked'||session.state==='login_required')return false;
  const url=contents.getURL();
  const blank=!url||url==='about:blank'||(session.state==='load_failed'&&url.startsWith('chrome-error:'));
  const target=blank?session.lastTradeURL:url;
  if(!allowedCatalogURL(target)||(!manual&&!['starting','load_failed'].includes(session.state)))return false;
  session.radarBootWait??=now;
  const retries=session.radarBootRetries||0;
  if(!manual&&(retries>=2||now-session.radarBootWait<RADAR_BOOT_WAIT_MS||
      retries===1&&now-session.radarBootRetryAt<RADAR_SECOND_BOOT_WAIT_MS))return false;
  if(!blank&&session.loaded){
   let timer;
   try{
    const safe=await Promise.race([contents.executeJavaScriptInIsolatedWorld(1010,[{code:
     '!document.querySelector("input[type=password], input[autocomplete=one-time-code], iframe[src*=challenge], iframe[src*=captcha], #challenge-running, #challenge-form")'}]),
     new Promise(resolve=>{timer=setTimeout(()=>resolve(false),1400)})]);
    if(!safe)return false;
   }catch{return false;}
   finally{clearTimeout(timer);}
  }
  if(this.session!==session||contents.getURL()!==url||session.state==='site_access_blocked'||session.state==='login_required')return false;
  if(!manual)session.radarBootRetries=retries+1;
  session.radarBootRetryAt=now;
  session.loaded=false;
  session.state='starting';
  this.bridge.reportHealth?.('radar','retrying');
  this.audit('feed_recovery',{state:'bounded_chart_reload',source:'radar',reason:manual?'manual_reload':'chart_boot_wait'});
  if(blank)void contents.loadURL(target).catch(()=>{if(session.state==='starting')session.state='load_failed';});
  else contents.reload();
  return true;
 }

 close() {
  this.archiveMonitor?.close();
  const former = this.session;
  this.session = null;
  if (former && !former.window.isDestroyed()) former.window.destroy();
 }

 update(request, primaryURL, available, connected, outcome=null) {
  this.outcome = outcome;
  const now = Date.now();
  if (!request && outcome) {
   request = { id: 'outcome-followup', primary: outcome.asset, pairs: [outcome.asset],
    account_mode: outcome.account_mode, duration: 60, followupOnly: true };
  }
  if (!request) {
   if(this.session?.outcomeOnly&&this.session.state==='starting'&&
      now-this.session.lastOutcomeUse<OUTCOME_WINDOW_IDLE_MS)return;
   this.recovery = null;
   return this.close();
  }
  const eligible = (available||request.followupOnly) && request.primary && ['demo', 'real'].includes(request.account_mode)
   && allowedCatalogURL(primaryURL);
  const key = eligible ? JSON.stringify([request.id, primaryURL, request.account_mode, request.duration]) : null;
  if (this.session?.key !== key) this.close();
  if(this.session&&request.followupOnly){
   const session=this.session;
   const retryable=session.state==='load_failed'||(session.state==='site_access_blocked'&&session.httpStatus===403);
   if(retryable&&session.followupJobId!==outcome?.id&&now-session.openedAt>=OUTCOME_WINDOW_RETRY_MS){
    this.close();
   }else{
    session.lastOutcomeUse=now;
    session.followupJobId=outcome?.id;
   }
  }
  if (this.recovery && (request.followupOnly || this.recovery.key !== key && key)) this.recovery = null;
  if (this.recovery) {
   if (!connected || !key) this.recovery.stableSince = null;
   else this.recovery.stableSince ??= now;
  }
  if (now < (this.nextPoll || 0) || this.busy) return;
  this.nextPoll = now + 1600;
  this.busy = true;
  void this.poll(request, key, primaryURL, connected)
   .catch(() => this.report(request, 'unavailable').catch(() => {}))
   .finally(() => { this.busy = false; });
 }

 report(request, state, evidence) {
  if(this.radar){
   const labels={starting:'waiting',selecting:'waiting',no_pairs:'waiting',waiting_primary:'waiting',
    account_mismatch:'blocked',site_access_blocked:'blocked',load_failed:'unavailable',
    login_required:'login',following_outcome:'following',radar_manual:'manual',radar_payout_wait:'payout',
    unavailable:'unavailable'};
   if(state!=='observed')this.bridge.reportHealth?.('radar',labels[state]||'waiting');
  }
  if (request.followupOnly) return Promise.resolve({accepted:false});
  if(this.radar&&this.session)this.publishCoverage(this.session,request);
  const stamp = state + ':' + (evidence?.context.asset || '');
  if (this.lastReport !== stamp) {
   this.lastReport = stamp;
   this.audit('opportunity_monitor', { state, asset: evidence?.context.asset || null,
    source: this.radar ? 'radar' : 'foreground_followup' });
  }
  return this.bridge.opportunityObservation({ id: request.id, state, ...evidence });
 }

 open(key, url) {
  const window = new BrowserWindow({
   show: false, width: 1000, height: 800,
   webPreferences: { partition: this.radar?'persist:quotex-market-radar':this.partition, contextIsolation: true,
    nodeIntegration: false, sandbox: true, backgroundThrottling: false, focusOnNavigation: false }
  });
  const contents = window.webContents;
  const book = new QuoteBook({keepBrokerPages:!this.radar});
  const session = { key, window, contents, book, generation: 0, tried: new Set(), shortlist: [], nextDiscovery: 0, state: 'starting',
   loaded: false, switchPair: createPairSwitcher(), openedAt: Date.now(), lastPrimaryConnected: Date.now(),
   feedRecovery: new FeedRecovery(), feedSeen: false };
  this.session = session;
  const blocked = () => { session.state = 'site_access_blocked'; };
  if(this.radar){
   if(typeof Menu?.buildFromTemplate==='function'){
    const action=(label,name,seconds)=>({label,click:()=>void this.radarChartAction(name,seconds)});
    const frames=RADAR_PERIODS.map(seconds=>action(seconds<60?seconds+'s':seconds<3600?seconds/60+'m':
     seconds<86400?seconds/3600+'h':'1d','timeframe',seconds));
    window.setMenu(Menu.buildFromTemplate([{label:'SmartTouch · Radar',submenu:[
     {label:'إعادة تحميل الرادار',accelerator:'F5',click:()=>void this.retryUnreadyRadar(session,Date.now(),true)},
     {type:'separator'},
     action('حرّك الشارت لليسار','pan-left'),action('حرّك الشارت لليمين','pan-right'),
     action('كبّر الشارت','zoom-in'),action('صغّر الشارت','zoom-out'),
     {label:'الأطر الزمنية',submenu:frames}
    ]}]));
   }
   const partition=contents.session;
   partition.setPermissionRequestHandler((_contents,_permission,reply)=>reply(false));
   partition.setPermissionCheckHandler(()=>false);
   partition.webRequest.onBeforeRequest((details,reply)=>{
    const denied=details.resourceType==='mainFrame'&&!allowedBrokerURL(details.url);
    if(denied&&details.webContentsId===contents.id)blocked();
    reply({cancel:denied});
   });
   partition.webRequest.onHeadersReceived((details,reply)=>{
    const header=Object.entries(details.responseHeaders||{}).find(([key])=>key.toLowerCase()==='content-type');
    const type=header?.[1]?.[0]?.split(';')[0]?.trim().toLowerCase();
    const denied=details.resourceType==='mainFrame'&&details.statusCode>=200&&details.statusCode<300&&
     !!type&&!['text/html','application/xhtml+xml'].includes(type);
    if(denied&&details.webContentsId===contents.id)blocked();
    reply({cancel:denied});
   });
   window.on('close',event=>{
    event.preventDefault();
    this.hideRadar(window);
   });
  }
  enforceView(contents, allowedBrokerURL, 'opportunity_monitor', warning => { if (warning.frame !== 'subframe') blocked(); });
  contents.on('did-start-navigation', (event, url, inPlace, mainFrame) => {
   const nav = navigationDetails(event, url, inPlace, mainFrame);
   if (!nav.isMainFrame || nav.isSameDocument) return;
   book.clear();
   session.generation++;
   session.pickerOwner=null;
   session.loaded = false;
   if(this.radar&&allowedCatalogURL(nav.url)){
    session.lastTradeURL=nav.url;
    if(!session.radarBootRetries)session.radarBootWait=Date.now();
   }
   session.radarUntil=null;
   session.captured=false;
  });
  if(this.radar){
   const invalidatePicker=(_event,input)=>{
    if(['keyDown','rawKeyDown','mouseDown','mouseWheel'].includes(input.type))session.pickerOwner=null;
   };
   contents.on('before-input-event',invalidatePicker);
   contents.on('before-mouse-event',invalidatePicker);
  }
  contents.on('did-navigate', (_event, url, code) => {
   session.httpStatus=code;
   this.audit('opportunity_monitor_navigation', { code, chart_page: allowedCatalogURL(url),
    ...(this.radar&&{source:'radar'}) });
   if (code === 401 || code === 403 || code === 429) blocked();
   else if (code >= 400) session.state = 'load_failed';
   else if (!allowedCatalogURL(url)) session.state = 'login_required';
   else {session.state='starting';session.loaded=true;if(this.radar)session.lastTradeURL=url;}
  });
  contents.on('did-fail-load',(_event,code,_description,failedURL,mainFrame)=>{
   if(!this.radar||!mainFrame||code===-3||session.state==='site_access_blocked')return;
   this.audit('opportunity_monitor_load_failed',{source:'radar',code,chart_page:allowedCatalogURL(failedURL)});
   session.loaded=false;
   session.state='load_failed';
  });
  contents.on('render-process-gone', (_event,{reason}={}) => {
   session.loaded=false;
   if(!['site_access_blocked','login_required'].includes(session.state))session.state='load_failed';
   if(this.radar)this.audit('radar_renderer_gone',{source:'radar',reason});
  });
  session.receiver = attachReceivedQuotes(contents, value => book.accept(value),
   () => allowedCatalogURL(contents.getURL()), () => book.clear({ keepHistory: true }));
  void contents.loadURL(url).catch(() => {
   if (session.state === 'starting') session.state = 'load_failed';
  });
  return session;
 }

 async select(session, request, remaining, outcome=null) {
  const ownsPicker=this.radar||!!outcome;
  const run = (fn, ...args) => ownsPicker
   ?this.runRadarPicker(session,fn,args,fn===pairSwitchDOM)
   :this.run(session,fn,args);
  const minimumPayoutBps=this.minimumPayout(request);
  let target = remaining[0];
  let detail, noEligibleVisible=false;
  const result = await session.switchPair({
   context: () => ({ url: session.contents.getURL(), generation: session.generation }),
   cancelled: () => this.session !== session || (this.radar&&session.window.isVisible()) ||
    (outcome ? this.outcome?.id!==outcome.id&&this.radarHold?.id!==outcome.id : !!this.outcome||!!this.radarHold),
   status: () => ({ id: request.id, state: 'running' }),
   inspect: () => run(pairMenuDOM, true, request.duration, minimumPayoutBps),
   chooseTarget: outcome ? undefined : menu => {
    const visible=menu.payoutCandidates?.find(pair=>remaining.includes(pair));
    if(!this.radar){target=visible||target;return target;}
    const below=new Set(menu.payoutBelowMinimum||[]);
    const payouts=session.radarPayouts??=new Map();
    const now=Date.now();
    for(const pair of below)payouts.set(pair,{eligible:false,at:now});
    for(const pair of menu.payoutCandidates||[])payouts.set(pair,{eligible:true,at:now});
    const chosen=visible||remaining.find(pair=>!below.has(pair));
    if(!chosen){noEligibleVisible=true;return null;}
    target=chosen;
    return target;
   },
   selectVisible: outcome ? undefined : name => run(pairSwitchDOM, 'select_visible', name, request.duration, null, minimumPayoutBps),
   trace: (stage, info) => { if (info.reason) detail = { stage, reason: info.reason }; },
   open: () => ownsPicker?this.radarPickerAction(session,'auto_open'):run(catalogActionDOM,'open'),
   close: () => ownsPicker?this.radarPickerAction(session,'auto_close'):run(catalogActionDOM,'close'),
   ...(ownsPicker&&{openAttempts:28}),
   act: (action, name, previousSearch) => run(pairSwitchDOM, outcome&&action==='select'?'observe_pair':action,
    name, request.duration, previousSearch, minimumPayoutBps),
   pause,
  }, { id: request.id, asset: target, duration_seconds: request.duration }).catch(error=>{
   if(!ownsPicker)throw error;
   return {state:'failed',reason:error.message==='radar_picker_timeout'?'timeout':'unavailable'};
  });
  if(!outcome&&!noEligibleVisible){
   session.tried.add(target);
   if(this.radar&&result.state!=='complete'){
    (session.retryPairs??=new Map()).set(target,Date.now()+RADAR_PAIR_RETRY_MS);
    (session.failedPairs??=new Set()).add(target);
   }
  }
  if(ownsPicker&&result.reason==='selected'&&session.pickerArmed)
   await this.radarPickerAction(session,'auto_release').catch(()=>{});
  this.audit(outcome?'outcome_followup_selection':'opportunity_monitor_selection', { asset: target, state: result.state, reason: result.reason,
   ...(result.state !== 'complete' && detail ? { detail } : {}) });
  return result.state === 'complete' ? target : null;
 }

 async followResult(session, request, job, context) {
  const current = () => this.session === session && this.outcome?.id === job.id&&
   (!this.radar||!session.window.isVisible());
  if (session.followup?.id !== job.id) session.followup = {id:job.id,startedAt:Date.now()};
  const attempt=session.followup;
  if (Date.now() < (attempt.retryAt || 0)) return;
  if (context.page_origin !== job.page_origin) return;
  if (pairName(context) !== job.asset) {
   const selected=await this.select(session, request, [job.asset],job);
   if (!current()) return;
   attempt.retryAt=Date.now()+(selected?1000:3500);
   return;
  }
  const period=context.step_seconds;
  if (![60,300].includes(period)||job.start%period||job.duration%period) {
   if((await this.run(session,durationDOM,['menu',60])).state!=='open'){
    if(!current())return;
    await this.run(session,durationDOM,['open',60]);
    await pause(250);
   }
   if(current())await this.run(session,durationDOM,['select',60]);
   attempt.retryAt=Date.now()+1400;
   return;
  }
  if(Date.now()<job.end*1000)return;
  const evidence=closedOutcomeHistory(session.book,context,job);
  if(evidence){
   if(!current())return;
   const result=await this.bridge.outcomeObservation({id:job.id,context,market:{...evidence,adapter_sha256:this.digest}},job);
   if(result.accepted)this.audit('outcome_followup_verified',{asset:job.asset,period,bars:evidence.bars.length,archived:!!job.archived});
   attempt.retryAt=Date.now()+1400;
   return;
  }
  if(job.archived&&session.outcomeOnly&&!session.window.isVisible()){
   const panLimit=Date.now()-job.end*1000>=8*3600000?DEEP_ARCHIVE_PAN_LIMIT:ARCHIVE_PAN_LIMIT;
   if((attempt.pans||0)>=panLimit)return;
   attempt.pans=(attempt.pans||0)+1;
   attempt.retryAt=Date.now()+1800;
   const generation=session.generation,url=session.contents.getURL();
   let timer;
   let active=true;
   const chartMatches=()=>current()&&!session.window.isVisible()&&
    session.generation===generation&&session.contents.getURL()===url&&allowedCatalogURL(url);
   const chartCurrent=()=>active&&chartMatches();
   const pan=async()=>{
    const box=await this.run(session,radarChartSurfaceDOM);
    return !!box&&chartCurrent()&&await panHistoryChart(session.contents,box,chartCurrent,chartMatches);
   };
   let applied=false;
   try{
    applied=await Promise.race([pan(),new Promise(resolve=>{timer=setTimeout(()=>resolve(false),2500);})]);
   }catch{/* The chart may have changed while the archived request was active. */}
   finally{clearTimeout(timer);active=false;}
   if(attempt.pans===1||attempt.pans%20===0||attempt.pans===panLimit){
    const oldest=session.book.closedBrokerHistory(context,0,Date.now()/1000)?.bars[0]?.time??null;
    this.audit('outcome_archive_search',{asset:job.asset,attempt:attempt.pans,applied,oldest,target:job.start});
   }
   return;
  }
  if(this.radar&&this.archiveMonitor)return;
  const refreshAt=Math.max(attempt.startedAt+3000,job.end*1000+OUTCOME_CLOSED_REFRESH_MS);
  if(!attempt.reloaded&&Date.now()>=refreshAt&&current()){
   attempt.reloaded=true;
   session.loaded=false;
   session.contents.reload();
  }
 }

 async discover(session, request) {
  const names = new Set(), below = new Set(), allowed = new Set(request.pairs);
  const result = await scanCatalog({
   context: () => ({ url: session.contents.getURL(), generation: session.generation }),
   cancelled: () => this.session !== session || !!this.outcome || (this.radar&&session.window.isVisible()),
   inspect: async () => {
    const args=[true,request.duration,this.minimumPayout(request)];
    const menu=await (this.radar?this.runRadarPicker(session,pairMenuDOM,args):this.run(session,pairMenuDOM,args));
    for (const pair of menu.payoutBelowMinimum || []) {below.add(pair);names.delete(pair);}
    for (const pair of menu.payoutCandidates || [])if(this.radar||allowed.has(pair)){below.delete(pair);names.add(pair);}
    return menu;
   },
   act: (action, scroll) => this.radar
    ?this.radarPickerAction(session,action==='open'?'auto_open':action==='close'?'auto_close':action,scroll)
    :this.run(session,catalogActionDOM,[action,scroll]),
   pause,
  }, this.radar?{maxSteps:18,maxMs:12000,respectOpenPicker:true,openAttempts:60}:{maxSteps:18,maxMs:8500});
  if(this.session!==session)return;
  const now=Date.now(), complete=result.complete&&result.pairs.length>0;
  if(this.radar){
   const verified=new Set(result.pairs);
   this.rememberRadarPayouts(session,complete&&result.pairs.every(pair=>names.has(pair)||below.has(pair)),
    [...names].filter(pair=>verified.has(pair)),
    [...below].filter(pair=>verified.has(pair)),now);
   session.nextDiscovery=now+(complete?120000:45000);
   if(complete)await this.bridge.radarCatalog({pairs:result.pairs});
  }else{
   session.shortlist=[...names];
   session.nextDiscovery=now+(names.size?120000:45000);
   for(const pair of names)session.tried.delete(pair);
  }
  this.audit('opportunity_monitor_catalog', {visible:result.pairs.length,eligible:names.size,
   reason:result.reason,...(this.radar&&{retained:session.shortlist.length})});
 }

 rememberRadarPayouts(session,complete,eligible,below,now){
  const payouts=complete?new Map():(session.radarPayouts??=new Map());
  for(const pair of eligible)payouts.set(pair,{eligible:true,at:now});
  for(const pair of below)payouts.set(pair,{eligible:false,at:now});
  session.radarPayouts=payouts;
  if(complete)session.catalogAt=now;
  session.shortlist=[...new Set([...eligible,...(complete?[]:session.shortlist)])]
   .filter(pair=>payouts.get(pair)?.eligible);
 }

 async radarPickerAction(session,action,scroll=null){
  if(session.window.isVisible()&&action!=='auto_release')return false;
  if(action==='auto_open')session.pickerArmed=true;
  const before=session.generation, url=session.contents.getURL();
  const restore=action==='auto_recover'&&session.pickerOwner===before;
  const result=await this.runRadarPicker(session,catalogActionDOM,[action,scroll,restore],!action.startsWith('auto_'));
  if(action==='auto_open'&&result===true&&session.generation===before&&session.contents.getURL()===url)
   session.pickerOwner=before;
  if(action==='auto_release'||action==='auto_recover'&&result==='clear'){
   session.pickerArmed=false;session.pickerOwner=null;
  }
  return result;
 }

 async recoverRadarPicker(session){
  if(!session.pickerArmed)return true;
  const generation=session.generation,url=session.contents.getURL();
  const result=await this.radarPickerAction(session,'auto_recover');
  if(this.session!==session||session.generation!==generation||session.window.isVisible())return false;
  if(result==='recovered')this.audit('radar_picker_recovery',{state:'closed'});
  if(result==='reload'&&allowedCatalogURL(url)&&session.contents.getURL()===url&&
     !this.outcome&&!this.radarHold&&Date.now()>=(session.nextPickerReload||0)){
   session.nextPickerReload=Date.now()+60000;
   session.loaded=false;
   session.state='starting';
   this.bridge.reportHealth?.('radar','retrying');
   this.audit('radar_picker_recovery',{state:'reloading'});
   session.contents.reload();
  }
  return ['clear','idle','recovered'].includes(result);
 }

 publishCoverage(session,request,now=Date.now()){
  if(!this.coverageFile||session.scanScope!==request.duration+':'+this.minimumPayout(request)||
     session.scanAccount!==request.account_mode||request.followupOnly)return;
  const configured=new Set(request.pairs);
  const count=pairs=>[...(pairs||[])].filter(pair=>configured.has(pair)).length;
  const eligible=[...(session.radarPayouts||[])].filter(([pair,value])=>configured.has(pair)&&
   value.eligible&&now-value.at<RADAR_PAYOUT_MAX_AGE_MS).length;
  const value={eligible,scanned:count(session.scannedPairs),failed:count(session.failedPairs),
   catalog_complete:typeof session.catalogAt==='number'&&now-session.catalogAt<RADAR_PAYOUT_MAX_AGE_MS,
   duration_seconds:request.duration, account_mode:request.account_mode};
  const stamp=JSON.stringify(value);
  if(stamp===session.coverageStamp&&now-(session.coverageAt||0)<5000)return;
  try{
   const temp=this.coverageFile+'.tmp';
   fs.writeFileSync(temp,JSON.stringify({...value,updated_at:now/1000}));
   fs.renameSync(temp,this.coverageFile);
   session.coverageStamp=stamp;session.coverageAt=now;
  }catch{/* Coverage is supplementary to scanning. */}
 }

 run(session, fn, args = []) {
  const code = '(' + fn.toString() + ')(...' + JSON.stringify(args) + ')';
  return session.contents.executeJavaScriptInIsolatedWorld(1010, [{code}]);
 }

 async runRadarPicker(session,fn,args,guarded=false){
  if(guarded&&session.window.isVisible())return fn===pairSwitchDOM?{state:'interrupted',reason:'picker_not_owned'}:false;
  let timer;
  const deadline=Date.now()+2500;
  const call='('+fn.toString()+')(...'+JSON.stringify(args)+')';
  const guardedCall=guarded?'('+catalogActionDOM.toString()+')("auto_active") ? '+call+
   ' : '+(fn===pairSwitchDOM?'({state:"interrupted",reason:"picker_not_owned"})':'false'):call;
  try{
   return await Promise.race([
    session.contents.executeJavaScriptInIsolatedWorld(1010,[{code:`Date.now()<${deadline} ? (${guardedCall}) : null`}]),
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('radar_picker_timeout')),2500);}),
   ]);
  }finally{clearTimeout(timer);}
 }

 async inspect(session,allowSidebar=this.radar){
  const {context,badge,payout,surface}=await session.contents.executeJavaScriptInIsolatedWorld(1010,[{
   code:'({context:('+chartContextDOM.toString()+')('+JSON.stringify(allowSidebar)+'),badge:('+accountBadgeDOM.toString()
    +')(),payout:('+payoutDOM.toString()+')(true)'+(this.radar?',surface:('+radarBootSurfaceDOM.toString()+')()':'')+'})'
  }]);
  if(context.account_mode==='unknown'&&badge)context.account_mode=await readAccountBadge(session.contents,badge);
  return {context,payout,surface};
 }

 candidates(session, request, asset) {
  const configured = new Set(request.pairs);
  const now=Date.now();
  const ordered = [...new Set([...session.shortlist.filter(pair => configured.has(pair)), ...request.pairs])]
   .filter(pair=>{
    const payout=session.radarPayouts?.get(pair);
    return !payout||payout.eligible||now-payout.at>=RADAR_PAYOUT_MAX_AGE_MS;
   });
  let remaining = ordered.filter(pair => pair !== asset && !session.tried.has(pair));
  if (!remaining.length) {
   if(this.radar&&!ordered.some(pair=>pair!==asset&&now>=(session.retryPairs?.get(pair)||0)))return [];
   session.tried.clear();
   if(this.radar){session.scannedPairs=new Set();session.failedPairs=new Set();}
   remaining = ordered.filter(pair => pair !== asset);
  }
  if(this.radar)remaining=remaining.filter(pair=>now>=(session.retryPairs?.get(pair)||0));
  return remaining;
 }

 async poll(request, key, url, connected) {
  if (!key) return this.report(request, 'waiting_primary');
  if (!request.pairs.length&&!this.outcome&&!this.radar) {
   this.close();
   return this.report(request, 'no_pairs');
  }
  if (this.recovery?.key === key) {
   const now = Date.now();
   if (!connected || this.recovery.stableSince == null || now < this.recovery.retryAt
       || now - this.recovery.stableSince < PRIMARY_STABLE_MS) return this.report(request, 'waiting_primary');
   this.recovery = null;
  }
  if (!this.session && !connected && !request.followupOnly) return this.report(request, 'waiting_primary');
  const session = this.session || this.open(key, url);
  if(request.followupOnly){
   session.outcomeOnly=true;
   session.lastOutcomeUse=Date.now();
   session.followupJobId=this.outcome?.id;
  }
  if (connected) session.lastPrimaryConnected = Date.now();
  if (!request.followupOnly && Date.now() - session.lastPrimaryConnected > PRIMARY_OUTAGE_MS) {
   this.recovery = { key, retryAt: Date.now() + RECOVERY_WAIT_MS, stableSince: null };
   this.close();
   return this.report(request, 'waiting_primary');
  }
  const timedOut = Date.now() - session.openedAt > 30000;
  if (session.state !== 'starting') return this.report(request, session.state);
  if (!session.loaded) return this.report(request, timedOut ? 'load_failed' : 'starting');

  const { contents, book } = session;
  const generation = session.generation;
  const current = () => this.session === session && session.generation === generation&&
   (!this.radar||!session.window.isVisible());
  if(!this.radar&&this.outcome&&session.pickerArmed&&!await this.recoverRadarPicker(session))return;
  const {context,payout}=await this.inspect(session,this.radar||!!this.outcome);
  if (!current()) return;
  const asset = pairName(context);
  if (!asset) {
   if (!this.radar&&!this.outcome&&await this.run(session, catalogActionDOM, ['close'])) return this.report(request, 'selecting');
   if (timedOut && !session.missingChartLogged) {
    session.missingChartLogged = true;
    const surface = await contents.executeJavaScriptInIsolatedWorld(1010, [{
     code: '({graph:!!document.querySelector("#graph"),selector:!!document.querySelector("#header-mobile-asset-btn"),width:innerWidth,visible:!document.hidden,sign_in:!!document.querySelector("input[type=password]")})'
    }]);
    this.audit('opportunity_monitor_chart', { ...surface, context_state: context.state });
   }
   return this.report(request, timedOut ? 'load_failed' : 'starting');
  }
  if (context.account_mode === 'unknown') {
   if(!this.radar&&!this.outcome)await this.run(session, catalogActionDOM, ['close']);
   return this.report(request, 'selecting');
  }
  if (context.account_mode !== request.account_mode) {
   book.clear();
   return this.report(request, 'account_mismatch');
  }
  const outcome=this.outcome;
  const hold=this.radar?this.radarHold:null;
  if(hold&&asset!==hold.asset){
   this.bridge.reportHealth?.('radar','following');
   if(Date.now()>=(session.holdRetryAt||0)){
    session.holdRetryAt=Date.now()+3500;
    await this.select(session,request,[hold.asset],hold);
   }
   return;
  }
  if(outcome&&(!hold||request.followupOnly)){
   if(session.followup?.id!==outcome.id)await this.report(request,'following_outcome');
   if(current()&&this.outcome?.id===outcome.id)await this.followResult(session,request,outcome,context);
   return;
  }
  if(request.followupOnly)return;
  if(this.radar&&!hold&&(context.step_seconds!==request.duration||
     payout.quote?.duration_seconds!==request.duration)){
   if(Date.now()>=(session.nextFrameAt||0)||session.syncPeriod!==request.duration){
    session.nextFrameAt=Date.now()+8000;
    session.syncPeriod=request.duration;
    if(context.step_seconds!==request.duration){
     await this.setRadarTimeframe(session,request.duration,context);
    }else if(payout.quote?.duration_seconds!==request.duration){
     const call=action=>this.run(session,durationDOM,[action,request.duration]);
     if((await call('expiry')).state==='expiry_locked'&&current()){
      const opened=await call('expiry-open');
      if(['opened','picker_open'].includes(opened.state)){
       for(let attempt=0;attempt<4&&current();attempt++){
        await pause(150);
        if(!current()||(await call('expiry-select')).state==='clicked')break;
       }
      }
     }
    }
   }
   return this.report(request,'radar_payout_wait');
  }
  const minimumPayoutBps=this.minimumPayout(request);
  const payoutAllowed=payout.quote?.asset===asset&&payout.quote.duration_seconds===request.duration&&
   payout.quote.payout_bps>=minimumPayoutBps;
  if(!hold){
   if(this.radar){
    const scope=request.duration+':'+minimumPayoutBps;
    if(session.scanScope!==scope||session.scanAccount&&session.scanAccount!==request.account_mode){
     session.scanScope=scope;
     session.shortlist=[];
     session.radarPayouts=new Map();
     session.retryPairs=new Map();
     session.scannedPairs=new Set();
     session.failedPairs=new Set();
     session.catalogAt=null;
     session.tried.clear();
     session.nextDiscovery=0;
     session.target=null;
     session.radarUntil=null;
     session.retrySelectionAt=0;
    }
    session.scanAccount=request.account_mode;
    if(payout.quote?.asset===asset&&payout.quote.duration_seconds===request.duration)
     (session.radarPayouts??=new Map()).set(asset,{eligible:payoutAllowed,at:Date.now()});
    if(!payoutAllowed&&session.target===asset){
     session.target=null;
     session.radarUntil=null;
    }
    if(!payoutAllowed&&Date.now()<(session.retrySelectionAt||0))return this.report(request,'radar_payout_wait');
   }
   if (!session.target && request.pairs.includes(asset) && payoutAllowed) {
    session.target = asset;
    session.tried.add(asset);
    session.startedAt = Date.now();
    session.captured = false;
   }
   if (!session.target || !request.pairs.includes(session.target)
       || Date.now() >= Math.max(session.retrySelectionAt || 0, session.radarUntil || 0,
        scanDeadline(session.startedAt, request.duration, session.captured))) {
    const permission=await this.report(request, 'selecting');
    if(permission?.hold)return;
    if (!current()) return;
    if ((this.radar||request.pairs.length > 1) && Date.now() >= session.nextDiscovery) {
     await this.discover(session, request);
     if (!current()||this.outcome||this.radar&&!await this.recoverRadarPicker(session)) return;
    }
    const remaining = this.candidates(session, request, asset);
    if(this.radar&&!remaining.length&&!payoutAllowed){
     session.retrySelectionAt=Date.now()+5000;
     return this.report(request,'radar_payout_wait');
    }
    const target = remaining.length ? await this.select(session, request, remaining) : asset;
    if (!current()) return;
    if (!target) {
     if (session.target === asset && request.pairs.includes(asset)) session.retrySelectionAt = this.radar?0:Date.now()+5000;
     else session.target = null;
     // Clear only the auxiliary picker after a rejected row.
     if(!this.radar)await this.run(session, catalogActionDOM, ['close']).catch(() => {});
     return;
    }
    session.target = target;
    session.radarUntil=null;
    session.startedAt = Date.now();
    session.captured = false;
    if (target !== asset) return;
   }
   if (asset !== session.target) {
    session.target = null;
    return this.report(request, 'selecting');
   }
   if(this.radar&&!payoutAllowed)return this.report(request,'radar_payout_wait');
  }
  const identity = JSON.stringify([session.generation, asset, context.step_seconds, context.account_mode, context.page_origin]);
  const binding = {...context, context_id: identity};
  book.observe(binding);
  const receiver = session.receiver.status();
  const market = book.snapshot(binding, receiver.attached && receiver.approved_sockets > 0);
  if(this.radar){
   const age=typeof market.last_tick==='number'?Date.now()/1000-market.last_tick:Infinity;
   const healthy=receiver.attached&&receiver.approved_sockets>0&&age>=0&&age<10;
   if(healthy)session.feedSeen=true;
   if(session.feedRecovery.check({connected:healthy,accountMode:context.account_mode,
     allowed:session.feedSeen&&!this.outcome&&allowedCatalogURL(contents.getURL()),
     loading:contents.isLoading(),loginVisible:false,tradePanelOpen:false})){
    this.bridge.reportHealth?.('radar','retrying');
    this.audit('feed_recovery',{state:'bounded_chart_reload',source:'radar'});
    session.loaded=false;
    contents.reload();
    return;
   }
   this.bridge.reportHealth?.('radar',hold?'following':healthy?(market.state==='ready'?'healthy':'warming'):
    session.feedRecovery.last==='recovery_limit'?'limit':session.feedSeen?'stale':'waiting');
  }
  if(hold&&outcome&&current())await this.followResult(session,request,outcome,context).catch(()=>{});
  if(!current())return;
  const result = await this.report(request, 'observed', {
   context, payout: { quote: payout.quote?.asset === asset ? payout.quote : null, adapter_sha256: this.digest },
   market: {...market, adapter_sha256: this.digest}
  });
  if (result.accepted && market.state === 'ready' && current()){
   session.captured=true;
   if(this.radar)this.radarReopenAttempts=0;
   if(this.radar&&payoutAllowed&&!hold){
    (session.radarPayouts??=new Map()).set(asset,{eligible:true,at:Date.now()});
    (session.scannedPairs??=new Set()).add(asset);
    this.publishCoverage(session,request);
   }
   if(this.radar&&!hold&&session.radarUntil==null&&[60,300].includes(context.step_seconds))
    session.radarUntil=radarSignalDeadline(Date.now(),context.step_seconds,request.duration);
   if(this.radar)await this.captureRadarStudy(session,context,market);
  }
  return result;
 }
}

module.exports = { OpportunityMonitor, scanDeadline,radarSignalDeadline,foregroundOutcomePlan };
