'use strict';
let touchLatest=null,touchDirty=false,touchBusy=false,touchSeen=null,touchFeedbackKey=null;
let dashboardBusy=false,dashboardOptions=null,preparationFeedbackKey=null;
let mirroredPair=null,mirroredFields={};
const dashboardEdits=new Set();
const autoChartFields=new Set(['dashboard-duration','dashboard-timer','touch-amount','touch-percent','touch-amount-mode']);
let chartApplyTimer=null;
const dashboardStatus={pair:['pairSyncReady',''],duration:['durationSyncOff','']};
function touchKey(reason){return ({touch_chart_mismatch:'touchDashboardMismatch',touch_waiting_account:'touchWaitingAccount',touch_account_mismatch:'touchAccountMismatch',touch_waiting_signal:'touchWaitingSignal',touch_pair_not_selected:'touchPairNotSelected',touch_signal_expired:'touchExpired',touch_amount_bounds:'touchBounds',touch_insufficient_balance:'touchInsufficient',touch_plan_ready:'touchReady',touch_automatic_unavailable:'touchAutoLocked',touch_preparation_disabled:'touchDisabled',touch_fields_prepared:'touchPrepared',touch_fields_unverified:'touchUnverified',touch_plan_changed:'touchChanged',touch_already_prepared:'touchPrepared',touch_storage_invalid:'touchError',touch_storage_write_failed:'touchError',touch_busy:'working'})[reason]||'touchError';}
function readTouch(){
 const chartAsset=$('dashboard-pair').value||null;
 return {account_mode:$('touch-account-mode').value,execution_mode:$('touch-mode').value,preparation_enabled:$('touch-mode').value==='confirmation'&&$('touch-enabled').checked,amount_mode:$('touch-amount-mode').value,amount:$('touch-amount').value,percent:$('touch-percent').value,min_amount:$('touch-min').value,max_amount:$('touch-max').value,chart_asset:chartAsset,chart_duration_seconds:chartAsset?Number($('dashboard-duration').value):null,chart_timer_seconds:chartAsset?Number($('dashboard-timer').value):null};
}

function renderDashboard(){
 const pair=$('dashboard-pair'),saved=touchLatest?.config?.chart_asset;
 const active=lastMarket?.active_pair;
 const syncing=pairSyncBusy||pairSyncPending;
 const names=[...new Set([...(lastMarket?.inventory?.pairs||[]),active,saved,pair.value].filter(Boolean))];
 const stamp=JSON.stringify([names,prefs.language]);
 if(stamp!==dashboardOptions){
  const current=pair.value;
  pair.replaceChildren(new Option(t('touchDashboardChoose'),''));
  for(const name of names)pair.add(new Option(name,name));
  pair.value=current;
  dashboardOptions=stamp;
 }
 if(!touchDirty&&!dashboardBusy&&!syncing&&touchLatest?.config&&!mirroredPair){
  pair.value=saved||'';
  $('dashboard-duration').value=String(touchLatest.config.chart_duration_seconds||60);
  $('dashboard-timer').value=String(touchLatest.config.chart_timer_seconds||touchLatest.config.chart_duration_seconds||60);
 }
 if(active&&active!==mirroredPair&&!syncing&&!dashboardBusy){
  mirroredPair=active;
  pair.value=active;
  dashboardStatus.pair=['pairSyncComplete',active];
 }
 const account=touchLatest?.account;
 const fresh=account&&account.context_id===lastMarket?.account?.context_id&&touchLatest.controller?.asset===active;
 const controls=fresh?account.controls:null;
 const fields={candles:fresh?touchLatest.controller.chart_seconds:null,timer:controls?.timer,amount:controls?.amount};
 if(fresh&&!dashboardBusy&&!syncing){
  for(const [key,id] of [['candles','dashboard-duration'],['timer','dashboard-timer'],['amount','touch-amount']]){
   if(fields[key]===mirroredFields[key]||dashboardEdits.has(id)||document.activeElement===$(id))continue;
   if(key==='amount'){
    if(Number(fields.amount)>=1&&Number(fields.amount)<=1000&&$('touch-amount-mode').value==='fixed')$(id).value=fields.amount;
   }else if([60,300].includes(fields[key]))$(id).value=String(fields[key]);
   mirroredFields[key]=fields[key];
  }
 }
 const duration=value=>value?(value%60===0?value/60+'M':value+'s'):'—';
 $('dashboard-observed').textContent=fresh?[account.account_mode.toUpperCase(),active,
  t('chartFrameLabel')+' '+duration(fields.candles),'Timer '+duration(fields.timer),
  t('touchAmount')+' '+(fields.amount==null?'—':fields.amount+' '+account.currency)].join(' · '):'';
 for(const id of ['dashboard-pair','dashboard-duration','dashboard-timer','touch-amount-mode','touch-amount','touch-percent'])$(id).disabled=dashboardBusy||touchBusy||syncing;
 $('touch-fields').disabled=dashboardBusy||touchBusy;
 $('dashboard-apply').disabled=dashboardBusy||touchBusy||syncing||!touchLatest?.config||!pair.value;
 for(const [key,[label,suffix]] of Object.entries(dashboardStatus)){
  let details=suffix;
  if(typeof suffix==='object'){
   const {candles,timer,amount,currency}=suffix;
   details=[candles&&t('chartFrameLabel')+' '+duration(candles),
    timer&&'Timer '+duration(timer),amount&&t('touchAmount')+' '+amount+' '+currency].filter(Boolean).join(' · ');
  }
  $('dashboard-'+key+'-result').textContent=t(label)+(details?' · '+details:'');
 }
}

function updateDashboardPair(status,verified){
 dashboardStatus.pair=status;
 if(verified){
  mirroredPair=verified;
  $('dashboard-pair').value=verified;
 }
 renderDashboard();
}

async function runChartStep(path,payload){
 let request;
 for(let i=0;i<10;i++){
  try{request=await api(path+'/request',payload);break;}
  catch(error){
   if(!payload.apply_chart_settings||!['touch_waiting_account','touch_chart_mismatch'].includes(error.message)||i===9)throw error;
   await new Promise(resolve=>setTimeout(resolve,500));
  }
 }
 const deadline=Date.now()+30000;
 while(Date.now()<deadline){
  const job=await api(path+'/status',{});
  if(job.id!==request.id)throw Error('changed');
  if(job.state==='complete'||job.state==='failed')return job;
  await new Promise(resolve=>setTimeout(resolve,500));
 }
 throw Error('timeout');
}

async function applyDashboardChart(event,automatic=false){
 event?.preventDefault();
 clearTimeout(chartApplyTimer);
 if(dashboardBusy||touchBusy||pairSyncBusy||pairSyncPending||!$('dashboard-pair').value)return;
 const draft=readTouch();
 if(!$('dashboard-chart-form').reportValidity())return;
 let config=draft;
 if(automatic){
  const saved=touchLatest?.config;
  const account=touchLatest?.account;
  if(!saved||!account?.controls||account.context_id!==lastMarket?.account?.context_id||draft.chart_asset!==lastMarket?.active_pair){
   dashboardStatus.duration=[account?'touchDashboardMismatch':'touchWaitingAccount',''];
   renderDashboard();
   return;
  }
  const {chart_asset,chart_duration_seconds,chart_timer_seconds,amount_mode,amount,percent}=draft;
  config={...saved,chart_asset,chart_duration_seconds,chart_timer_seconds,amount_mode,amount,percent};
 }else if(!$('touch-form').reportValidity())return;
 dashboardBusy=true;
 dashboardStatus.pair=['pairSyncPending',''];
 dashboardStatus.duration=['touchDashboardWaiting',''];
 renderDashboard();
 let stage='pair';
 let readback='';
 try{
  if(!await touchAction('configure',config))throw Error('settings');
  if(!automatic){
   const pair=await runChartStep('/api/workspace/pair-switch',{asset:config.chart_asset});
   if(pair.state!=='complete')throw Error(pair.reason);
  }
  dashboardStatus.pair=['pairSyncComplete',config.chart_asset];
  stage='duration';
  dashboardStatus.duration=['durationSyncPending',''];
  renderDashboard();
  const duration=await runChartStep('/api/workspace/duration-sync',{apply_chart_settings:true});
  if(duration.fields){
   readback={candles:duration.fields.candles,timer:duration.fields.timer,
             amount:duration.fields.investment_matched?duration.settings.amount:null,currency:duration.settings.currency};
  }
  if(duration.state!=='complete')throw Error(duration.reason);
  dashboardEdits.clear();
  dashboardStatus.duration=['chartFieldsComplete',readback];
 }catch(error){
  const key=error.message==='expiry_locked'?'durationSyncLocked':error.message==='amount_unverified'?'touchUnverified':
            error.message.startsWith('touch_')?touchKey(error.message):'durationSyncFailed';
  if(stage==='pair'){
   const missing=['not_found','pair_switch_unknown'].includes(error.message);
   dashboardStatus.pair=[missing?'touchDashboardPairUnavailable':'pairSyncFailed',config.chart_asset];
   dashboardStatus.duration=['touchDashboardPairRequired',''];
  }else{
   dashboardStatus.duration=[key,readback];
  }
 }finally{
  dashboardBusy=false;
  if(touchLatest)renderTouch(touchLatest);
 }
}

$('dashboard-chart-form').onsubmit=applyDashboardChart;
$('dashboard-chart-form').oninput=event=>{touchDirty=true;dashboardEdits.add(event.target.id);};
$('dashboard-chart-form').onchange=event=>{
 touchDirty=true;
 dashboardEdits.add(event.target.id);
 dashboardStatus.pair=['pairSyncReady',''];
 dashboardStatus.duration=['durationSyncOff',''];
 if(touchLatest)renderTouch(touchLatest);
 if(event.target.id==='dashboard-pair')void choosePair(event.target.value);
 if(autoChartFields.has(event.target.id)){
  clearTimeout(chartApplyTimer);
  if(touchLatest?.account?.controls)chartApplyTimer=setTimeout(()=>void applyDashboardChart(null,true),300);
  else{
   dashboardStatus.duration=['touchWaitingAccount',''];
   renderDashboard();
  }
 }
};
const preparationLabels={ARMED:'prepArmed',DISARMED:'prepDisarmed',SIGNAL_APPROVED:'prepApproved',PREPARING:'working',READY:'touchPrepared',BLOCKED:'prepBlocked',UNKNOWN:'UNKNOWN'};
function renderPreparation(value){
 const control=value.controller,job=value.job?.plan?.context_id===value.account?.context_id?value.job:null;
 const locked=touchBusy||dashboardBusy||!control||control.state==='ARMED';
 $('prep-arm').disabled=locked||touchDirty||!control?.can_arm||['queued','running'].includes(job?.state);
 $('prep-limit').disabled=locked;
 $('prep-freshness').disabled=locked;
 const reason=({payout_below_minimum:'payoutBelow',payout_duration_mismatch:'payoutDuration',
                payout_stale:'payoutUnknown',payout_unavailable:'payoutUnknown'})[value.reason]||touchKey(value.reason);
 const state=({queued:'prepPending',running:'working',prepared:'touchPrepared',blocked:'prepBlocked',unknown:'UNKNOWN'})[job?.state];
 const parts=[t(preparationLabels[control?.state]||'UNKNOWN'), state&&t(state),value.account?.account_mode.toUpperCase(),control?.asset];
 if(control?.age_seconds!=null)parts.push(t('prepFreshness')+' '+control.age_seconds);
 if(control?.limits)parts.push(control.limits.count+'/'+control.limits.max_preparations,t(control.limit_reached?'prepLimitReached':reason));
 $('prep-control-state').textContent=parts.filter(Boolean).join(' · ');
 $('prep-control-feedback').textContent=preparationFeedbackKey?t(preparationFeedbackKey):'';
 $('prep-activity').replaceChildren(...(control?.activity||[]).slice().reverse().map(event=>
  node('li',null,[sessionDate(Date.parse(event.at)/1000),t(preparationLabels[event.state]),event.account_mode?.toUpperCase(),event.asset].filter(Boolean).join(' · '))));
}
function renderTouch(value,force=false){touchLatest=value;if(touchFeedbackKey)$('touch-feedback').textContent=t(touchFeedbackKey);const cfg=value.config,stamp=JSON.stringify(cfg);if(!cfg)return;if(!touchDirty&&(force||touchSeen!==stamp)){$('touch-account-mode').value=cfg.account_mode||'demo';$('touch-mode').value=cfg.execution_mode;$('touch-enabled').checked=cfg.preparation_enabled;$('touch-amount-mode').value=cfg.amount_mode;for(const [id,key] of [['touch-amount','amount'],['touch-percent','percent'],['touch-min','min_amount'],['touch-max','max_amount']])$(id).value=cfg[key];touchSeen=stamp;}
 const auto=$('touch-mode').value==='automatic';$('touch-enabled').disabled=auto||touchBusy||dashboardBusy;if(auto)$('touch-enabled').checked=false;$('touch-auto-note').hidden=!auto;$('touch-save').disabled=touchBusy||dashboardBusy;$('touch-stop').disabled=touchBusy||dashboardBusy;
 $('touch-state').textContent=t(touchKey(value.job&&value.job.plan?.id===value.plan?.id&&['prepared','blocked','unknown'].includes(value.job.state)?value.job.reason:value.reason));$('touch-account').replaceChildren();const a=value.account;
 for(const [label,text] of [['touchObservedMode',a?(a.account_mode==='real'?'REAL':'DEMO'):t('UNKNOWN')],['touchObservedBalance',a?a.balance+' '+a.currency:'—'],['touchPreviewAmount',value.amount_preview?value.amount_preview.amount+' '+value.amount_preview.currency:'—']]){const card=node('div','stat');card.append(node('small',null,t(label)));const n=node('strong',null,text);n.dir='ltr';card.append(n);$('touch-account').append(card);}
 $('touch-plan').replaceChildren();const plan=value.plan;if(plan){for(const [label,text] of [['pairs',plan.asset],['decision',plan.vote==='UP'?'CALL / BUY':'PUT / SELL'],['touchAmount',plan.amount+' '+plan.currency],['duration',plan.duration_seconds/60+'M'],['entry',sessionDate(Date.parse(plan.entry_at)/1000)],['expiry',sessionDate(Date.parse(plan.expiry_at)/1000)]]){const row=node('p');row.append(node('b',null,t(label)+': '),node('bdi',null,text));$('touch-plan').append(row);}}else $('touch-plan').append(node('p','muted',t(touchKey(value.reason))));
 $('touch-prepare').disabled=touchBusy||dashboardBusy||touchDirty||value.controller?.state==='ARMED'||!value.can_prepare||!!(value.job&&['queued','running'].includes(value.job.state))||!!(value.job?.state==='prepared'&&value.job.plan?.id===plan?.id);$('touch-evidence').textContent=JSON.stringify({capabilities:value.capabilities,reason:value.reason,account:value.account,plan:value.plan,job:value.job,config:value.config},null,2);
 renderPreparation(value);
 renderDashboard();
}
async function touchAction(action,body={}){
 if(touchBusy)return false;
 touchBusy=true;
 try{
  const value=await api('/api/smart-touch/'+action,body);
  touchDirty=false;touchSeen=null;touchFeedbackKey='saved';renderTouch(value);return true;
 }catch(e){
  touchFeedbackKey=touchKey(e.message);$('touch-feedback').textContent=t(touchFeedbackKey);return false;
 }finally{
  touchBusy=false;
  if(touchLatest)renderTouch(touchLatest);
 }
}
$('touch-form').oninput=()=>{touchDirty=true;if(touchLatest)renderTouch(touchLatest);};$('touch-form').onsubmit=e=>{e.preventDefault();if(!dashboardBusy)touchAction('configure',readTouch());};
async function preparationAction(action,body){
 const success=await touchAction(action,body);
 preparationFeedbackKey=success?(action==='arm'?'prepArmed':'prepDisarmed'):touchFeedbackKey||'touchError';
 if(touchLatest)renderPreparation(touchLatest);
}
$('prep-control-form').onsubmit=e=>{
 e.preventDefault();
 if(!$('prep-arm').disabled)preparationAction('arm',{account_mode:touchLatest.config.account_mode,max_preparations:$('prep-limit').valueAsNumber,freshness_seconds:$('prep-freshness').valueAsNumber});
};
$('touch-stop').onclick=()=>!dashboardBusy&&preparationAction('stop');
$('touch-prepare').onclick=()=>!dashboardBusy&&touchLatest?.plan&&touchAction('prepare',{plan_id:touchLatest.plan.id});
async function refreshTouch(){if(stopped||touchBusy)return;try{renderTouch(await api('/api/smart-touch/status',{}));}catch{$('touch-state').textContent=t('touchError');renderPreparation({reason:'touch_waiting_account'});}}
const touchLanguageObserver=new MutationObserver(()=>touchLatest&&renderTouch(touchLatest,true));touchLanguageObserver.observe(document.documentElement,{attributes:true,attributeFilter:['lang']});refreshTouch();setInterval(refreshTouch,2000);

let bot2Status=null,bot2Busy=false,bot2Polling=false,bot2Feedback=null,bot2Revision=0;
function bot2Error(code){
 return ({telegram_separate_bot_required:'separateBot',auto_trade_notification_storage_failed:'bot2StorageError',
          telegram_delivery_unknown:'unknownDelivery',telegram_invalid_response:'unknownDelivery',
          telegram_forbidden:'pairRequired'})[code]||errorKey(code);
}
function renderBot2(){
 const value=bot2Status||{};
 const name=value.configured&&value.username?'@'+value.username+' · ':'';
 const failed=['telegram_unauthorized','telegram_forbidden','telegram_rate_limited','telegram_delivery_unknown'].includes(value.state);
 const connection=!bot2Status?'offline':failed?bot2Error(value.state):value.paired?'connected':'pairRequired';
 const mode=!value.enabled?'bot2Off':!value.workflow_enabled?'bot2WorkflowOff':value.notifications_active?'bot2On':'bot2Off';
 $('bot2-state').textContent=name+t(connection)+' · '+t(mode);
 $('bot2-pairing').hidden=!value.configured||value.paired;
 $('bot2-command').textContent=value.pair_command||'';
 $('bot2-pair').disabled=bot2Busy||!value.pair_command;
 $('bot2-renew').disabled=bot2Busy||!value.configured||value.paired;
 $('bot2-verify').disabled=bot2Busy;
 $('bot2-test').disabled=bot2Busy||!value.paired;
 $('bot2-test-duration').disabled=bot2Busy||!value.paired;
 $('bot2-enable').disabled=bot2Busy||!value.paired||value.enabled;
 $('bot2-disable').disabled=bot2Busy||!value.enabled;
 const recent=value.last_delivery;
 const deliveryKey=state=>({telegram_api_accepted:'proApiAccepted',
                           telegram_api_accepted_text_fallback:'bot2TextFallback'})[state]||bot2Error(state);
 $('bot2-delivery').textContent=recent?t(deliveryKey(recent.state)):'';
 $('bot2-feedback').textContent=bot2Feedback?t(bot2Feedback):'';
}
async function bot2Action(action,body={}){
 if(bot2Busy)return;
 bot2Busy=true;bot2Revision++;bot2Feedback=null;renderBot2();
 try{
  bot2Status=await api('/api/auto-trade/telegram/'+action,body);
  bot2Feedback=action==='test'?(bot2Status.last_delivery?.state==='telegram_api_accepted_text_fallback'?'bot2TextFallback':'proApiAccepted'):'saved';
 }catch(e){bot2Feedback=bot2Error(e.message);}
 finally{bot2Busy=false;renderBot2();}
}
async function refreshBot2(){
 if(stopped||bot2Polling||bot2Busy||$('page-touch').hidden)return;
 bot2Polling=true;const revision=bot2Revision;
 try{const status=await api('/api/auto-trade/telegram/status',{});if(revision===bot2Revision)bot2Status=status;}
 catch{if(revision===bot2Revision)bot2Status=null;}
 finally{bot2Polling=false;renderBot2();}
}
$('bot2-form').onsubmit=e=>{e.preventDefault();const input=$('bot2-token'),token=input.value.trim();input.value='';bot2Action('verify',{token});};
$('bot2-pair').onclick=()=>bot2Action('pair');
$('bot2-renew').onclick=()=>bot2Action('renew-pair');
$('bot2-test').onclick=()=>bot2Action('test',{period_seconds:Number($('bot2-test-duration').value)});
$('bot2-enable').onclick=()=>bot2Action('settings',{enabled:true});
$('bot2-disable').onclick=()=>bot2Action('settings',{enabled:false});
new MutationObserver(renderBot2).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
new MutationObserver(refreshBot2).observe($('page-touch'),{attributes:true,attributeFilter:['hidden']});
renderBot2();setInterval(refreshBot2,2000);

let memoryValue=null,memoryBusy=false,memoryPolling=false,memoryRevision=0;
const memoryViews={chart:'live',trades:'tradeWatch',chart_tools:'tools',asset_picker:'pairs'};
const memoryControls={asset_picker:'pairs',chart_tools:'tools',indicators:'indicators',trades:'tradeWatch',
                      timeframe:'memoryTimeframe',indicator_option:'memoryIndicator'};
const restrictedControls={buy:'Buy',sell:'Sell',deposit:'Deposit',withdraw:'Withdraw'};
function renderTouchMemory(){
 const toggle=$('touch-memory-enabled'),list=$('touch-memory-views'),value=memoryValue||{};
 toggle.checked=value.enabled===true;
 toggle.disabled=memoryBusy||!memoryValue||!!value.error;
 $('touch-memory-state').textContent=t(value.error||!memoryValue?'memoryError':value.enabled?'memoryWatching':'memoryPaused');
 list.replaceChildren();
 if(!value.views?.length){list.append(node('p','muted',t('memoryEmpty')));return;}
 for(const view of value.views){
  const card=node('article','outcome');
  const title=node('div','outcome-heading');
  title.append(node('b',null,t(memoryViews[view.view])),node('small','muted',view.origin));
  card.append(title,node('p','muted',view.visible_count+' '+t('memoryVisible')+' · '+view.unknown_count+' '+t('memoryUnknown')));
  const known=view.controls.filter(id=>Object.hasOwn(memoryControls,id)).map(id=>t(memoryControls[id]));
  if(known.length)card.append(node('p',null,known.join(' · ')));
  const restricted=view.controls.filter(id=>Object.hasOwn(restrictedControls,id)).map(id=>restrictedControls[id]);
  if(restricted.length)card.append(node('p','muted',t('memorySensitive')+' · '+restricted.join(' · ')));
  list.append(card);
 }
}
async function refreshTouchMemory(){
 if(stopped||memoryPolling||memoryBusy||$('page-touch').hidden)return;
 memoryPolling=true;const revision=memoryRevision;
 try{const result=await api('/api/workspace/touch-memory/status',{});if(revision===memoryRevision)memoryValue=result;}
 catch{if(revision===memoryRevision)memoryValue=null;}
 finally{memoryPolling=false;renderTouchMemory();}
}
$('touch-memory-enabled').onchange=async e=>{
 const enabled=e.target.checked;
 memoryBusy=true;memoryRevision++;renderTouchMemory();
 try{memoryValue=await api('/api/workspace/touch-memory/settings',{enabled});}
 catch{memoryValue=null;}
 finally{memoryBusy=false;renderTouchMemory();}
};
new MutationObserver(renderTouchMemory).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
new MutationObserver(refreshTouchMemory).observe($('page-touch'),{attributes:true,attributeFilter:['hidden']});
renderTouchMemory();setInterval(refreshTouchMemory,2000);

let aiAutoStatus=null,aiAutoBusy=false,aiAutoPolling=false,aiAutoRevision=0;
let aiAutoFeedback=null;

function renderAIAuto(){
}
async function aiAutoAction(action,body={}){
}
async function refreshAIAuto(){
}
new MutationObserver(renderAIAuto).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
renderAIAuto();setInterval(refreshAIAuto,2000);
