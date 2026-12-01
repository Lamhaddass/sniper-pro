'use strict';
const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
let catalog={},prefs={language:'ar',theme:'dark'},token=document.querySelector('meta[name="local-token"]').content,lastMarket=null,lastTelegram=null,focusedPair=null,watch=new Set(),dirty=false,settingsSeen=null,profilesSeen=null,presentationSeen=null,busy=false,marketPolling=false,telegramPolling=false,csvBusy=false,stopped=false,chartHit=null,lastJob=null;
let lastTradeObservation=null,tradeObservationPolling=false,analysisEngine='manual',signalDeliveryMode='shadow',liveDeliveryApproved=false,analysisEnginePolling=false;
const t=key=>catalog[prefs.language]?.[key]||key;
const healthTargets={chart:['healthChart','chart'],radar:['opportunities','radar'],
 switch:['healthSwitch','switch'],bot:['healthBot','bot'],channel:['healthChannel','channel']};
const healthStates={idle:'healthIdle',waiting:'healthWaiting',warming:'healthWarming',healthy:'healthHealthy',stale:'healthStale',
 retrying:'healthRetrying',limit:'healthLimit',login:'healthLogin',blocked:'healthBlocked',
 unavailable:'healthUnavailable',manual:'healthManual',payout:'healthPayout',following:'healthFollowing',
 paused:'healthPaused',unconfigured:'healthUnconfigured',switching:'healthSwitching',selected:'healthSelected',
 timeout:'healthTimeout',failed:'healthFailed',recovered:'healthRecovered',rate_limited:'healthRateLimited',
 unconfirmed:'healthUnconfirmed',expired:'healthExpired'};
let health=null,healthLoading=false,healthRendered='';
function renderHealth(){
 const stamp=JSON.stringify([prefs.language,health]);
 if(stamp===healthRendered)return;
 healthRendered=stamp;
 $('health-connection').textContent=t(health?.error?'offline':health?'local':'healthWaiting');
 const rows=Object.entries(healthTargets).map(([target,[label,icon]])=>{
  const state=health?.states?.[target]||'idle';
  const name=node('span',null,t(label));name.dataset.icon=icon;
  const tag=node('span','badge health-state',t(healthStates[state]||'healthIdle'));tag.dataset.state=state;
  const row=node('div','health-component');row.append(name,tag);return row;
 });
 $('health-components').replaceChildren(...rows);
 const clock=new Intl.DateTimeFormat(prefs.language,{
  timeZone:'Africa/Casablanca',hour:'2-digit',minute:'2-digit',day:'2-digit',month:'2-digit',
  numberingSystem:'latn',hour12:false});
 const events=(health?.events||[]).flatMap(event=>{
  const target=healthTargets[event.target],label=healthStates[event.state],at=new Date(event.at);
  if(!target||!label||!Number.isFinite(at.getTime()))return [];
  const action={feed:'healthFeed',pair:null,delivery:'healthDelivery',edit:'healthEdit'}[event.operation];
  const entry=node('li');const state=node('span',null,[t(target[0]),action&&t(action),t(label)].filter(Boolean).join(' · '));
  state.dataset.icon=target[1];
  const date=node('time','muted',clock.format(at));date.dateTime=event.at;entry.append(state,date);return [entry];
 });
 $('health-events').replaceChildren(...events);$('health-empty').hidden=events.length>0;
}
async function refreshHealth(){
 if(healthLoading||$('page-control').hidden)return;
 healthLoading=true;
 try{health=await api('/api/workspace/health',{});}
 catch{health={...health,error:true};}
 finally{healthLoading=false;renderHealth();}
}
let learningReport=null,learningLoading=false,learningRendered='';
const learningStages=[['direct','DIRECT'],['gale_1','GALE 1'],['final','learningFinal']];
const learningStates=['WIN','LOSS','DRAW','UNKNOWN','PENDING'];
const learningEvidence={stronger:'learningStronger',weaker:'learningWeaker',
 inconclusive:'learningInconclusive',insufficient:'learningInsufficient'};
function learningStats(results){
 const cards=node('div','stats');
 for(const [stage,label] of learningStages){
  const counts=results[stage],card=node('div','stat');
  card.append(node('strong',null,t(label)));
  for(const state of learningStates){
   const count=counts[state.toLowerCase()];
   const rate=counts[state.toLowerCase()+'_rate'];
   card.append(node('small',null,t(state)+' · '+count+(rate==null?'':' · '+number(rate*100,1)+'%')));
  }
  cards.append(card);
 }
 return cards;
}
function renderTimingStudy(report){
 const timing=report?.entry_timing_study;
 const wait=timing?.wait?.direct;
 const day=report&&String(new Date(report.start).getTime()/1000);
 const followups=learningReport?.entry_timing_followups;
 const counts=followups?.[day]||{};
 const byState=key=>number(counts[key]||0,0);
 const hasEntries=Boolean(timing?.sample||counts.held_before_send);
 $('learning-timing-summary').textContent=hasEntries?[
  t('learningTimingSample')+' '+number(timing?.sample||0,0),
  t('learningTimingAvoided')+' '+number(wait?.loss||0,0),
  t('learningTimingMissed')+' '+number(wait?.win||0,0),
  t('learningTimingHeld')+' '+byState('held_before_send'),
 ].join(' · '):t('learningTimingWaiting');
 $('learning-timing-retests').textContent=!hasEntries?'':followups===null?t('offline'):[
  t('PENDING')+' '+byState('waiting'),
  t('learningTimingReconfirmed')+' '+byState('reconfirmed'),
  t('learningTimingDropped')+' '+number((counts.rejected||0)+(counts.expired||0),0),
  t('learningTimingUnobserved')+' '+byState('unobserved_retest'),
  t('learningTimingHypothetical')+' '+t('WIN')+' '+byState('hypothetical_win')+
   ' / '+t('LOSS')+' '+byState('hypothetical_loss')+
   ' / '+t('DRAW')+' '+byState('hypothetical_draw')+
   ' / '+t('UNKNOWN')+' '+byState('hypothetical_unknown')+
   ' / '+t('PENDING')+' '+byState('hypothetical_pending'),
  counts.held_before_send?t('learningTimingHeldDirect')+' '+t('WIN')+' '+byState('held_original_win')+
   ' / '+t('LOSS')+' '+byState('held_original_loss')+' / '+t('DRAW')+' '+byState('held_original_draw')+
   ' / '+t('UNKNOWN')+' '+byState('held_original_unknown')+' / '+t('PENDING')+' '+byState('held_original_pending'):null,
 ].filter(Boolean).join(' · ');
 $('learning-timing-results').replaceChildren(...(timing?.sample?['keep','wait'].map(action=>{
  const group=node('details','outcome');
  group.append(node('summary',null,t(action==='keep'?'learningTimingKeep':'learningTimingWait')),learningStats(timing[action]));
  return group;
 }):[]));
}
function renderStabilityStudy(report){
 const study=report?.entry_stability_study,counts=study?.counts;
 const sample=counts?Object.values(counts).reduce((sum,count)=>sum+count,0):0;
 $('learning-stability-summary').textContent=sample?[
  t('learningTimingSample')+' '+number(sample,0),
  t('learningStabilityWait')+' '+number(counts.wait,0),
  t('learningStabilityInsufficient')+' '+number(counts.insufficient,0),
  t('learningStabilityRechecked')+' '+number(study.entry_rechecks||0,0),
 ].join(' · '):t('learningStabilityWaiting');
 $('learning-stability-results').replaceChildren(...(counts?.wait?[learningStats(study.wait)]:[]));
}
function renderDirectQuality(report){
 const trial=report?.direct_quality_study,counts=trial?.counts;
 const rate=result=>result.decided?
  number(result.win,0)+' / '+number(result.decided,0)+' · '+number(result.win_rate*100,1)+'%':'—';
 $('learning-direct-quality-summary').textContent=counts&&Object.values(counts).some(Boolean)?[
  t('learningDirectQualityBaseline')+' '+rate(trial.baseline),
  t('learningDirectQualityKeep')+' '+rate(trial.keep),
  t('learningTimingAvoided')+' '+number(trial.wait.loss,0),
  t('learningTimingMissed')+' '+number(trial.wait.win,0),
  t('learningStabilityInsufficient')+' '+number(counts.insufficient,0),
  t(learningEvidence[trial.evidence]),
 ].join(' · '):t('learningStabilityWaiting');
}
function renderManualCandleStudy(report){
 const panel=$('learning-manual-candles'), list=$('learning-manual-candle-results');
 if(!panel||!list)return;
 const study=report?.manual_candle_study||[];
 panel.hidden=!study.length;
 list.replaceChildren(...study.map(row=>node('li',null,[
  t('manual_candle_'+row.setup),row.otc?'OTC':'FX',row.account_mode.toUpperCase(),'DIRECT',
  ...learningStates.map(state=>t(state)+' '+number(row.direct[state.toLowerCase()],0)),
 ].join(' · '))));
}
function renderLearning(){
 const selector=$('learning-period'),selected=selector.value||'current';
 const stamp=JSON.stringify([prefs.language,selected,learningReport]);
 if(stamp===learningRendered)return;
 learningRendered=stamp;
 const clock=new Intl.DateTimeFormat(prefs.language,{timeZone:'Africa/Casablanca',dateStyle:'short',timeStyle:'short',numberingSystem:'latn'});
 const history=learningReport?.history||[];
 const entries=[['current',t('learningToday')],...history.map(report=>[report.start,clock.format(new Date(report.start))])];
 selector.replaceChildren(...entries.map(([value,label])=>{const option=node('option',null,label);option.value=value;return option;}));
 selector.value=entries.some(([value])=>value===selected)?selected:'current';
 const report=selector.value==='current'?learningReport?.current:history.find(row=>row.start===selector.value);
 renderTimingStudy(report);
 renderStabilityStudy(report);
 renderDirectQuality(report);
 renderManualCandleStudy(report);
 $('learning-state').textContent=[
  learningReport?.error?t('offline'):null,
  report?.partial_history?t('learningPartial'):null,
  report? clock.format(new Date(report.start))+' → '+clock.format(new Date(report.end)):t('healthWaiting'),
 ].filter(Boolean).join(' · ');
 $('learning-results').replaceChildren(...(report?Array.from(learningStats(report.results).children):[]));
 $('learning-strategies').replaceChildren(...(report?.strategies||[]).map(row=>{
  const strategy=row.strategy;
  const title=[t({manual:'manualStrategyLabel','ai-auto':'aiAutoStrategyLabel'}[strategy.engine]||'UNKNOWN'),
   strategy.version,strategy.entry_guard_version,strategy.plan,strategy.analysis_mode&&t(strategy.analysis_mode==='research'?'researchMode':'indicatorMode'),
   strategy.indicators.join('/'),strategy.duration_seconds/60+'M',row.account_mode.toUpperCase()].filter(Boolean).join(' · ');
  const group=node('details','outcome'),heading=node('summary',null,title+' · '+row.sample+' · '+t(learningEvidence[row.evidence]));
  heading.title=strategy.policy_id;
  group.append(heading,learningStats(row.results));return group;
 }));
}
async function refreshLearning(){
 if(learningLoading||$('page-control').hidden)return;
 learningLoading=true;
 try{learningReport=await api('/api/workspace/strategy-learning');}
 catch{learningReport={...learningReport,error:true};}
 finally{learningLoading=false;renderLearning();}
}
$('learning-period').onchange=renderLearning;
const number=(v,d=5)=>v===null||v===undefined?'—':Number(v).toLocaleString('en-US',{maximumFractionDigits:d});
const hhmm=v=>v?new Date(v).toISOString().slice(11,16):'—';
function toast(key){toast.key=key;$('toast').textContent=t(key);$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,6500);}
const errorKey=code=>code==='live_delivery_approval_required'?'liveApprovalRequired':code?.startsWith('signal_')?signalMessageKey(code):code==='outcome_batch_running'?'batchRunning':/telegram_(invalid_token|unauthorized)/.test(code)?'badKey':/telegram_pair_(not_found|expired|ambiguous)/.test(code)?'pairMissing':code==='telegram_pair_required'?'pairRequired':code==='telegram_rate_limited'?'rateLimit':/alert_(invalid|indicators_required)/.test(code)?'invalidPolicy':/csv|completed|asset_required|source_required|configuration|future_candle|Invalid CSV/.test(code)?'csvInvalid':'error';
async function api(url,body,refreshed=false){
 const options=body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json','X-Local-Token':token},body:JSON.stringify(body),cache:'no-store'};
 if(url==='/api/market/overview'||url==='/api/workspace/health'||url==='/api/workspace/strategy-learning')options.signal=AbortSignal.timeout(2500);
 else if(['/api/telegram/status','/api/auto-trade/telegram/status','/api/workspace/trades/status','/api/workspace/touch-memory/status'].includes(url))options.signal=AbortSignal.timeout(8000);
 const response=await fetch(url,options);
 if(response.status===403&&!refreshed){const html=await(await fetch('/',{cache:'no-store'})).text(),next=/name="local-token" content="([a-f0-9]{64})"/.exec(html)?.[1];if(next){token=next;return api(url,body,true);}}
 const result=await response.json();if(!response.ok)throw Error(result.detail||result.error||'error');return result;
}
function translate(){signalOptions();if(toast.key)$('toast').textContent=t(toast.key);document.documentElement.lang=prefs.language;document.documentElement.dir=prefs.language==='ar'?'rtl':'ltr';document.documentElement.dataset.theme=prefs.theme;$('language').value=prefs.language;$('theme').value=prefs.theme;document.querySelectorAll('[data-i18n]').forEach(n=>n.textContent=t(n.dataset.i18n));document.querySelectorAll('[data-i18n-aria]').forEach(n=>n.setAttribute('aria-label',t(n.dataset.i18nAria)));$('connection').textContent=t(stopped?'offline':'local');if(lastMarket)renderMarket(lastMarket);if(lastTelegram)renderTelegram(lastTelegram,true);if(lastJob)renderJob(lastJob);renderTradeObservation(lastTradeObservation);renderExample();renderAnalysisEngine();}
async function preferences(){const previous={...prefs};prefs={language:$('language').value,theme:$('theme').value};translate();try{await api('/api/ui/preferences',prefs);}catch(e){prefs=previous;translate();toast(errorKey(e.message));}}
$('language').onchange=preferences;$('theme').onchange=preferences;

function renderAnalysisEngine(){
	if($('analysis-engine-selector'))$('analysis-engine-selector').value=analysisEngine;
	if($('signal-delivery-mode-selector')){
		$('signal-delivery-mode-selector').value=signalDeliveryMode;
	}
	const isAI=analysisEngine==='ai-auto';
	if($('ai-auto-config'))$('ai-auto-config').hidden=!isAI;
	const engineText=t(isAI?'aiAutoStrategyLabel':'manualStrategyLabel');
	const modeKey=signalDeliveryMode==='demo'?'deliveryStatusDemo':signalDeliveryMode==='live'?'deliveryStatusLive':'deliveryStatusShadow';
	if($('analysis-engine-status'))$('analysis-engine-status').textContent=engineText+' · '+t(modeKey);
	if($('bot1-session-delivery-notice')){
		const running=Boolean(lastTelegram?.enabled&&(!lastTelegram?.delivery?.session||lastTelegram.delivery.session.state==='RUNNING'));
		if(signalDeliveryMode==='shadow'){
			$('bot1-session-delivery-notice').textContent=t('shadowNoTelegramNotice');
		}else if(!running){
			$('bot1-session-delivery-notice').textContent=t('bot1PausedManualResume');
		}else{
			$('bot1-session-delivery-notice').textContent=t('bot1RunningDeliveryActive');
		}
	}
}
async function saveAnalysisDelivery(patch){
	const prevEngine=analysisEngine,prevMode=signalDeliveryMode;
	if(patch.engine)analysisEngine=patch.engine;
	if(patch.delivery_mode)signalDeliveryMode=patch.delivery_mode;
	renderAnalysisEngine();
	try{
		const res=await api('/api/workspace/analysis-engine',patch);
		analysisEngine=res.engine||analysisEngine;
		signalDeliveryMode=res.delivery_mode||signalDeliveryMode;
		liveDeliveryApproved=Boolean(res.live_approved);
		renderAnalysisEngine();
	}catch(e){
		analysisEngine=prevEngine;signalDeliveryMode=prevMode;
		renderAnalysisEngine();toast(errorKey(e.message));
	}
}
if($('analysis-engine-selector'))$('analysis-engine-selector').onchange=()=>saveAnalysisDelivery({engine:$('analysis-engine-selector').value});
if($('signal-delivery-mode-selector'))$('signal-delivery-mode-selector').onchange=()=>{
	const mode=$('signal-delivery-mode-selector').value;
	// Choosing live alerts is the explicit owner action required by the backend.
	// This affects Telegram alerts only; broker order execution remains disabled.
	saveAnalysisDelivery(mode==='live'?{delivery_mode:'live',live_approved:true}:{delivery_mode:mode});
};
async function refreshAnalysisEngine(){
	if(stopped||analysisEnginePolling||$('page-control').hidden)return;
	analysisEnginePolling=true;
	try{
		const status=await api('/api/auto/strategy/status',{});
		if(analysisEngine==='ai-auto'&&status.final_analysis?.ai_trading){
			const final=status.final_analysis;
			const frames=final.ai_trading;
			$('ai-auto-comparison').hidden=true;
			$('ai-auto-state').textContent=[final.asset,...Object.entries(frames).map(([seconds,frame])=>
				'M'+Number(seconds)/60+' · '+(frame.state==='ready'?t(frame.direction==='NEUTRAL'?'ABSTAIN':frame.direction)+' · '+frame.score+'/100':t(frame.state==='warming_up'?'warmup':'marketUnavailable')))
			].join(' | ');
			return;
		}
		if(analysisEngine==='ai-auto'&&status.final_analysis){
			const final=status.final_analysis,a=final.decision,m=final.baseline_decision,src=final.strategy_source||{};
			if(m){
				$('manual-regime').textContent=final.market_regime||'—';
				$('manual-decision').textContent=t(m.vote||'ABSTAIN');
				$('manual-reasons').textContent=(m.reasons||[]).join(', ')||'—';
				$('manual-last-signal').textContent=final.timestamp?hhmm(final.timestamp):'—';
			}
			if(a){
				$('ai-regime').textContent=src.regime||'—';
				$('ai-regime-confidence').textContent=Math.round((src.regime_confidence||0)*100)+'%';
				$('ai-strategy').textContent=t(src.strategy||'NO_TRADE');
				$('ai-strategy-confidence').textContent=Math.round((src.strategy_confidence||0)*100)+'%';
				$('ai-decision').textContent=t(a.vote||'ABSTAIN');
				$('ai-reasons').textContent=(a.reasons||[]).map(reason).join(' · ')||'—';
			}
			$('ai-auto-state').textContent=t(status.enabled?'signalRunning':'signalPaused');
		}
	}catch{}
	finally{analysisEnginePolling=false;}
}
setInterval(refreshAnalysisEngine,2000);
setInterval(refreshHealth,2500);
setInterval(refreshLearning,15000);

function page(name){window.scrollTo({top:0,behavior:'instant'});document.querySelectorAll('.page').forEach(p=>p.hidden=p.id!=='page-'+name);document.querySelectorAll('[data-page]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.page===name)));if(name==='live'){if(lastMarket)requestAnimationFrame(()=>renderMarket(lastMarket));void refreshMarket();}if(name==='trades'){renderTradeObservation(null);refreshTradeObservation();}if(name==='control'){renderHealth();renderLearning();void refreshHealth();void refreshLearning();void refreshAnalysisEngine();}}
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>page(b.dataset.page));
function payoutReason(key){return t(key==='payout_below_minimum'?'payoutBelow':key==='payout_duration_mismatch'?'payoutDuration':'payoutUnknown');}
function reason(key){if(key==='ai_trading_choppy_market')return t(key);if(key?.startsWith('signal_'))return t(signalMessageKey(key));if(key?.startsWith('payout_'))return payoutReason(key);const map={research_evidence_aligned:'aligned',alert_selected_indicators_aligned:'aligned',alert_indicators_disagree:'disagree',alert_indicator_neutral_or_missing:'disagree',research_indicators_not_aligned:'disagree',research_recent_candle_not_confirmed:'recentGuard',research_candle_momentum_not_confirmed:'momentumGuard',research_trend_conflict:'trendGuard',ai_auto_recent_candle_conflict:'recentGuard',ai_auto_directional_conflict:'momentumGuard',ai_auto_counter_momentum:'momentumGuard',ai_auto_breakout_unconfirmed:'breakoutGuard',ai_auto_near_barrier_unconfirmed:'barrierGuard',ai_auto_range_reversal_unconfirmed:'reversalGuard',ai_auto_risk_veto:'riskGuard',ai_auto_ensemble_not_aligned:'ensembleGuard',ai_auto_agents_conflict:'agentConflictGuard',ai_auto_agents_no_support:'agentSupportGuard',ai_auto_no_direction:'disagree',alert_risk_blocked:'riskGuard',research_warmup:'warmup',alert_source_revised:'revised',alert_waiting_source:'waiting',alert_waiting_next_bar:'waiting',alert_waiting_complete_bar:'warmup',alert_confirmation_required:'confirmRequired',alert_too_late:'expired',alert_api_accepted:'api_accepted',alert_already_processed:'api_accepted'};return t(map[key]||'review');}
function renderExample(){$('alert-example').textContent=t('entry')+' 20:22 → '+t('expiry')+' '+($('alert-duration').value==='300'?'20:27':'20:23');}
function draft(){dirty=true;$('alert-draft').textContent=t('draft');renderExample();if(lastTelegram)renderSignal(lastTelegram);}
$('alert-config-form').oninput=draft;
let durationSyncBusy=false,durationSyncPending=false,durationSyncId=null;
async function requestDurationSync(){if(!$('duration-sync-enabled').checked||durationSyncBusy||durationSyncPending)return;durationSyncBusy=true;$('alert-duration').disabled=true;try{const j=await api('/api/workspace/duration-sync/request',{seconds:Number($('alert-duration').value)});if(!$('duration-sync-enabled').checked){await api('/api/workspace/duration-sync/cancel',{});return;}durationSyncId=j.id;durationSyncPending=true;$('duration-sync-state').textContent=t('durationSyncPending');}catch{$('duration-sync-state').textContent=t('durationSyncFailed');$('alert-duration').disabled=false;}finally{durationSyncBusy=false;}}
$('duration-sync-enabled').onchange=()=>{if($('duration-sync-enabled').checked)requestDurationSync();else{durationSyncPending=false;durationSyncId=null;$('alert-duration').disabled=false;$('duration-sync-state').textContent=t('durationSyncOff');api('/api/workspace/duration-sync/cancel',{}).catch(()=>{});}};
$('alert-duration').onchange=()=>{if(durationSyncPending){$('duration-sync-state').textContent=t('durationSyncBusy');return;}requestDurationSync();};
async function refreshDurationSync(){if(!$('duration-sync-enabled').checked||!durationSyncId)return;try{const s=await api('/api/workspace/duration-sync/status',{});if(s.id!==durationSyncId)return;if(s.state==='complete'){durationSyncPending=false;durationSyncId=null;$('alert-duration').disabled=false;$('duration-sync-state').textContent=t('durationSyncComplete');}else if(s.state==='failed'){durationSyncPending=false;durationSyncId=null;$('alert-duration').disabled=false;$('duration-sync-state').textContent=t(s.reason==='expiry_locked'?'durationSyncLocked':'durationSyncFailed');}}catch{$('duration-sync-state').textContent=t('durationSyncFailed');}}
setInterval(refreshDurationSync,2000);

$('watch-all').onchange=()=>{watch=new Set($('watch-all').checked?['*']:[]);draft();renderPairOptions();};
$('pair-search').oninput=renderPairOptions;
$('pair-kind').onchange=renderPairOptions;
$('pair-refresh').onclick=async()=>{try{$('pair-refresh').disabled=true;$('pair-catalog-state').textContent=t('catalogLoading');await api('/api/workspace/catalog/request',{});const opened=await api('/api/workspace/open',{});if(opened.available===false)throw Error('desktop_runtime_missing');await refresh();}catch{$('pair-catalog-state').textContent=t('catalogUnavailable');$('pair-refresh').disabled=false;}};
let pairRenderStamp=null;
function renderPairOptions(){const inventory=lastMarket?.inventory||{},names=inventory.pairs||[],query=$('pair-search').value.trim().toUpperCase(),kind=$('pair-kind').value,liveNames=new Set((lastMarket?.pairs||[]).filter(p=>p.price_observed||p.connected).map(p=>p.asset)),d=inventory.discovery,job=inventory.refresh||{};
 $('pair-catalog-summary').textContent=names.length+' '+t('catalogCount')+' · '+liveNames.size+' '+t('pairLive');$('pair-catalog-state').textContent=t(['queued','running'].includes(job.state)?'catalogLoading':job.state==='failed'?'catalogUnavailable':d?.stale?'catalogCached':d?.complete?'catalogComplete':names.length?'catalogPartial':'catalogUnavailable');$('pair-refresh').disabled=['queued','running'].includes(job.state);
 const shown=names.filter(n=>n.includes(query)&&(kind==='all'||(kind==='otc')===n.endsWith(' (OTC)'))),stamp=JSON.stringify([shown,[...watch],[...liveNames],prefs.language]);if(stamp===pairRenderStamp)return;pairRenderStamp=stamp;$('pair-options').replaceChildren();if(!shown.length)$('pair-options').append(node('p','muted',t('catalogNoMatch')));
 for(const name of shown){const label=node('label','check pair-option'),input=node('input');input.type='checkbox';input.dataset.pair=name;input.checked=watch.has('*')||watch.has(name);input.onchange=()=>{if(watch.has('*'))watch=new Set(names);watch.delete('*');$('watch-all').checked=false;if(input.checked)watch.add(name);else watch.delete(name);draft();pairRenderStamp=null;renderPairOptions();};const details=node('span');details.append(node('bdi',null,name),node('small',liveNames.has(name)?'pair-live':'muted',t(liveNames.has(name)?'pairLive':'pairWaiting')));label.append(input,details);$('pair-options').append(label);}}
function readPolicy(){return {duration_seconds:Number($('alert-duration').value),indicators:['EMA','RSI','MACD'].filter(k=>$('alert-'+k.toLowerCase()).checked),price_action_filter:$('alert-price-action').checked,regime_filter:$('alert-regime').checked,watchlist:[...watch],analysis_mode:$('alert-mode').value,ml_enabled:$('alert-ml').checked,entry_policy:'next_minute'};}
let deliverySeen=null;
function signalMessageKey(code){return ({signal_limit_reached:'signalDoneLimit',signal_time_reached:'signalDoneTime',signal_restart_required:'signalRestart',signal_uncertain:'signalUncertainState',signal_delivery_unknown:'signalUncertainState',signal_new_session_required:'signalNewRequired',signal_invalid_settings:'signalInvalid',signal_storage_invalid:'signalStorage',signal_storage_write_failed:'signalStorage',signal_stop_before_configure:'signalStopFirst',signal_session_not_running:'signalPaused',signal_paused:'signalPaused',signal_running:'signalRunning',signal_use_session_controls:'signalSavedHelp'})[code]||'signalError';}
function signalOptions(){const count=$('alert-count').value,runtime=$('alert-runtime').value;$('alert-count').replaceChildren();for(const n of [1,5,10,20,30,40,50,60,70,80,90,100,0]){const o=node('option',null,n?String(n):t('unlimited'));o.value=String(n);$('alert-count').append(o);}if(count&&!$('alert-count').querySelector('option[value="'+count+'"]')){const o=node('option',null,count);o.value=count;$('alert-count').append(o);}$('alert-count').value=count||'0';$('alert-runtime').replaceChildren();for(const n of [1800,...Array.from({length:24},(_,i)=>(i+1)*3600),172800,259200,432000,604800,0]){const o=node('option',null,n===0?t('unlimited'):n===1800?'30 '+t('minute'):n>86400?(n/86400)+' '+t('day'):(n/3600)+' '+t('hour'));o.value=String(n);$('alert-runtime').append(o);}$('alert-runtime').value=runtime||'0';}
function readDelivery(){return {max_signals:Number($('alert-count').value),runtime_seconds:Number($('alert-runtime').value)};}
function sameSetting(a,b){const stable=x=>Array.isArray(x)?x.map(stable):x&&typeof x==='object'?Object.fromEntries(Object.keys(x).sort().map(k=>[k,stable(x[k])])):x;return JSON.stringify(stable(a))===JSON.stringify(stable(b));}
function mayResumeSignal(s,policy,delivery){const d=s?.delivery;return !!(d?.session?.can_resume&&d.bound_to_current_destination&&sameSetting(d.session.policy,policy)&&sameSetting(d.session.config,delivery));}
async function startSignalSession(policy,delivery,forceNew=false){
 if(forceNew&&lastTelegram?.enabled&&!await action('settings',{enabled:false,include_abstentions:false}))return null;
 return action('confirm-session',{policy,delivery,new_session:forceNew||!mayResumeSignal(lastTelegram,policy,delivery)});
}
async function confirmSignal(forceNew=false){
 const s=await startSignalSession(readPolicy(),readDelivery(),forceNew);
 if(s){dirty=false;settingsSeen=null;deliverySeen=null;renderTelegram(s);}
}
function sessionDate(stamp){if(stamp==null)return '—';return new Intl.DateTimeFormat('en-GB',{timeZone:lastTelegram?.presentation?.timezone||'Africa/Casablanca',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(stamp*1000));}
function renderSignal(s){if(!$('alert-count').options.length)signalOptions();const d=s.delivery||{ready:true,config:{max_signals:0,runtime_seconds:0},session:null},stamp=JSON.stringify(d.config);if(!dirty&&stamp!==deliverySeen){if(!$('alert-count').querySelector('option[value="'+d.config.max_signals+'"]')){const o=node('option',null,String(d.config.max_signals));o.value=String(d.config.max_signals);$('alert-count').append(o);}$('alert-count').value=String(d.config.max_signals);$('alert-runtime').value=String(d.config.runtime_seconds);deliverySeen=stamp;}
 const session=d.session,phase=({RUNNING:'signalRunning',PAUSED:'signalPaused',RESTART_REQUIRED:'signalRestart',UNCERTAIN:'signalUncertainState',LIMIT_REACHED:'signalDoneLimit',TIME_REACHED:'signalDoneTime'})[session?.state]||'signalIdle',canResume=mayResumeSignal(s,readPolicy(),readDelivery());$('signal-switch-state').textContent=s.enabled?'ON':'OFF';$('signal-switch-state').classList.toggle('running',s.enabled);$('signal-session-state').textContent=t(d.error?'signalStorage':!session&&s.enabled?'signalLegacy':phase);$('alert-confirm').textContent=t(canResume?'signalResume':'signalOn');$('alert-confirm').disabled=busy||!s.paired||s.enabled||!d.ready;$('alert-new').disabled=busy||!s.paired||!d.ready;$('alert-pause').disabled=busy||!s.enabled;
 $('signal-session-summary').replaceChildren();if(!session){$('signal-session-summary').append(node('p','muted',t('signalNone')));return;}const counts=session.counts;for(const [label,value] of [['signalAccepted',counts.accepted],['signalUncertain',counts.unknown],['signalPending',counts.pending],['signalRemaining',session.remaining_count===null?t('unlimited'):session.remaining_count]]){const row=node('div','signal-stat');row.append(node('small',null,t(label)));const n=node('b',null,String(value));n.dir='ltr';row.append(n);$('signal-session-summary').append(row);}const clock=node('p','signal-clock');clock.append(node('span',null,t('signalStarted')+' '));const started=node('bdi',null,sessionDate(session.started_at));clock.append(started,node('span',null,' · '+t('signalEnds')+' '),node('bdi',null,session.deadline===null?t('unlimited'):sessionDate(session.deadline)),node('span',null,' · '+t('sessionRemaining')+': '+(session.remaining_seconds===null?t('unlimited'):Math.ceil(session.remaining_seconds/60)+' '+t('minute'))));$('signal-session-summary').append(clock);
}
$('alert-count').onchange=draft;$('alert-runtime').onchange=draft;$('alert-new').onclick=()=>confirmSignal(true);

async function action(route,body){if(busy||stopped)return;busy=true;document.querySelectorAll('#page-control button,#batch-arm').forEach(b=>b.disabled=true);try{const s=await api('/api/telegram/'+route,body);renderTelegram(s);toast('saved');return s;}catch(e){toast(errorKey(e.message));return null;}finally{busy=false;document.querySelectorAll('#page-control button,#batch-arm').forEach(b=>b.disabled=false);if(lastTelegram)renderTelegram(lastTelegram);}}
$('alert-config-form').onsubmit=e=>{e.preventDefault();confirmSignal();};
$('alert-pause').onclick=()=>action('settings',{enabled:false,include_abstentions:false});
function telegramMessage(s){if(!s.configured)return t('pairRequired');if(s.pair_command)return t('pairHelp');if(!s.paired)return t('pairRequired');if(s.state==='telegram_delivery_unknown')return t('unknownDelivery');if(s.state==='telegram_rate_limited')return t('rateLimit');return '@'+s.username+' · '+t('connected');}
function signalDiagnostic(s){
 if(!s.paired)return t('pairRequired');
 if(!s.enabled)return t('paused');
 const pair=lastMarket?.active_pair;
 const d=s.diagnostic?.state==='alert_waiting_source'&&s.pair_diagnostics?.[pair]||
         s.diagnostic||{};
 const cycle=({alert_waiting_direct:'signalWaitDirect',alert_waiting_gale:'signalWaitGale',
               alert_outcome_unresolved:'signalUnresolved',
               alert_outcome_unavailable:'proInvalid'})[d.state];
 if(cycle)return [t(cycle),d.asset,d.until&&sessionDate(Date.parse(d.until)/1000)].filter(Boolean).join(' · ');
 const active=lastMarket?.pairs?.find(x=>x.asset===pair);
 if(d.state==='alert_waiting_source'&&active?.payout?.reason==='payout_below_minimum')return t('payoutBelow');
 const source=({browser_history_observation:'marketHistoryOnly',browser_tick_observation:'marketTickChartOnly',
  browser_feed_stale:'proStale',chart_context_stale:'proStale',
  chart_unavailable:'marketUnavailable',browser_feed_invalid:'proInvalid'})[d.source_state];
 if(d.state==='alert_waiting_source'&&source)return t(source);
 const detail=d.reasons?.map(key=>key==='radar_entry_wait_retest'?t(key):reason(key)).join(' · ');
 if(d.state==='alert_abstained')return t('ABSTAIN')+(detail?' · '+detail:'');
 return detail||reason(d.state);
}
function renderTelegram(s,force=false){lastTelegram=s;$('telegram-state').textContent=telegramMessage(s);$('telegram-pairing').hidden=!s.pair_command;$('telegram-pair-command').textContent=s.pair_command||'';
 const dispatch=s.last_dispatch;
 const summary=s.enabled?t('active'):t('paused');
 const delivery=dispatch?.state==='telegram_api_accepted'?t('proApiAccepted'):dispatch?t('proDispatchError'):'';
 const currentReason=s.enabled?signalDiagnostic(s):'';
 $('pro-signal-status').textContent=t('smartSignals')+' · '+summary+(currentReason?' · '+currentReason:'')+(delivery?' · '+delivery+' · '+hhmm(dispatch.at)+' UTC'+(dispatch.kind==='test'?' · '+t('test'):''):'');
 const profiles=s.saved_profiles?.profiles||[],stamp=JSON.stringify(profiles);if(stamp!==profilesSeen||force){const selected=$('telegram-profile-select').value;$('telegram-profile-select').replaceChildren();for(const p of profiles){const o=node('option',null,p.label+' · @'+p.username);o.value=p.id;$('telegram-profile-select').append(o);}if(!profiles.length){const o=node('option',null,t('emptyKeys'));o.value='';$('telegram-profile-select').append(o);}$('telegram-profile-select').value=profiles.some(p=>p.id===selected)?selected:s.profile_id||profiles[0]?.id||'';profilesSeen=stamp;}
 $('telegram-profile-use').disabled=busy||!profiles.length;$('telegram-profile-delete').disabled=busy||!profiles.length;$('telegram-profile-add').disabled=busy;$('telegram-connect').disabled=busy;$('telegram-pair').disabled=busy;$('telegram-test').disabled=busy||!s.paired;
 const cancellationToggle=$('entry-cancellation-enabled');
 if(cancellationToggle){
  cancellationToggle.checked=s.entry_cancellation_enabled===true;
  cancellationToggle.disabled=!s.paired;
  cancellationToggle.onchange=async()=>{
   cancellationToggle.disabled=true;
   try{await api('/api/telegram/entry-cancellation',{enabled:cancellationToggle.checked});}
   catch{toast(t('offline'));}
   finally{await refreshTelegram();}
  };
 }
 const programToggle=$('session-program-enabled'),programState=$('session-program-state');
 if(programToggle&&programState){
  const program=s.session_program||{};
  programToggle.checked=Boolean(program.enabled);
  programToggle.disabled=!s.paired;
  programState.textContent=program.enabled?
   [program.mode_seconds/60+'M',hhmm(program.starts_at)+'–'+hhmm(program.ends_at)].join(' · '):'';
  programToggle.onchange=async()=>{
   programToggle.disabled=true;
   try{await api('/api/telegram/session-program',{enabled:programToggle.checked});}
   catch{programState.textContent=t('offline');}
   finally{await refreshTelegram();}
  };
 }
 const cfg=s.alert_active||s.alert_config,cfgStamp=JSON.stringify(cfg);if(!dirty&&(settingsSeen!==cfgStamp||force)){watch=new Set(cfg.watchlist||['*']);$('watch-all').checked=watch.has('*');$('alert-duration').value=String(cfg.duration_seconds);for(const name of ['EMA','RSI','MACD'])$('alert-'+name.toLowerCase()).checked=cfg.indicators.includes(name);$('alert-price-action').checked=cfg.price_action_filter;$('alert-regime').checked=cfg.regime_filter;$('alert-mode').value=cfg.analysis_mode||'research';$('alert-ml').checked=cfg.ml_enabled||false;settingsSeen=cfgStamp;renderPairOptions();renderExample();}
 $('alert-active').textContent=s.alert_active?t('active')+' · '+s.alert_active.duration_seconds/60+'M · '+s.alert_active.indicators.join(' / ')+' · '+(s.alert_active.watchlist||[]).join(', '):t('confirmRequired');$('batch-policy').textContent=t('active')+' · '+cfg.duration_seconds/60+'M · '+cfg.indicators.join(' / ')+' · '+(cfg.watchlist||[]).join(', ');$('alert-draft').textContent=dirty?t('draft'):t('closedOnly');$('alert-confirm').disabled=busy||!s.paired;$('alert-pause').disabled=busy||!s.enabled;
 const d=s.diagnostic||{},diagnostic=signalDiagnostic(s);
 $('alert-diagnostic').textContent=diagnostic;
 $('batch-diagnostic').textContent=diagnostic;
 $('alert-votes').replaceChildren();for(const [name,vote] of Object.entries(d.selected_indicator_votes||{}))$('alert-votes').append(node('span','badge',name+' · '+t(vote)));
 const c=s.counters||{};$('alert-counters').textContent=(c.checked_bars||0)+' · '+t('bars')+' / '+(c.abstained||0)+' · '+t('ABSTAIN')+' / '+(c.accepted||0)+' · Telegram API';
 if(presentationSeen!==JSON.stringify(s.presentation)){const p=s.presentation;$('telegram-photos').checked=p.photos_enabled;$('telegram-timezone').value=p.timezone;$('telegram-broker').value=p.broker_url;presentationSeen=JSON.stringify(p);}
 renderSignal(s);renderOutcomes(s.outcomes);renderTelegramChannel(s);
}
function renderTelegramChannel(s){
 const channel=s?.channel||{},configured=channel.configured===true;
 if(configured&&channel.username)$('telegram-channel').value='https://t.me/'+channel.username;
 $('telegram-channel-enabled').checked=channel.enabled===true;
 $('telegram-channel-enabled').disabled=busy||!configured;
 $('telegram-channel-test').disabled=busy||!configured;
 $('telegram-channel-verify').disabled=busy||!s?.paired;
 $('telegram-channel-state').textContent=t(configured?'channelConfigured':'channelUnconfigured')+(configured&&channel.username?' · @'+channel.username:'');
}
$('telegram-profile-add').onclick=()=>{$('telegram-new-key').open=true;$('telegram-profile-label').focus();};
$('telegram-channel-form').onsubmit=async e=>{e.preventDefault();await action('channel/verify',{channel:$('telegram-channel').value.trim()});};
$('telegram-channel-enabled').onchange=async e=>{const enabled=e.target.checked;const s=await action('channel/settings',{enabled});if(!s)e.target.checked=!enabled;};
$('telegram-channel-test').onclick=()=>action('channel/test',{});
$('telegram-profile-use').onclick=()=>action('select-profile',{id:$('telegram-profile-select').value});
$('telegram-profile-delete').onclick=()=>action('delete-profile',{id:$('telegram-profile-select').value});
$('telegram-connect-form').onsubmit=async e=>{e.preventDefault();const value=$('telegram-token').value.trim();$('telegram-token').value='';const s=await action('connect',{token:value,label:$('telegram-profile-label').value.trim()||null});if(s)$('telegram-new-key').open=false;};
$('telegram-pair').onclick=()=>action('pair',{});$('telegram-test').onclick=()=>action('test',{});
$('presentation-form').onsubmit=e=>{e.preventDefault();action('presentation',{photos_enabled:$('telegram-photos').checked,timezone:$('telegram-timezone').value,broker_url:$('telegram-broker').value});};
function startFromActivity(forceNew=false){
 const s=lastTelegram;
 if(s)void startSignalSession(s.alert_config,s.delivery?.config||{max_signals:0,runtime_seconds:0},forceNew);
}
$('batch-form').onsubmit=e=>{e.preventDefault();startFromActivity();};
$('batch-pause').onclick=()=>action('settings',{enabled:false,include_abstentions:false});
$('batch-reset').onclick=()=>startFromActivity(true);
$('batch-settings').onclick=()=>page('control');
$('all-outcomes').onchange=()=>renderOutcomes(lastTelegram?.outcomes);
function renderOutcomes(book){const batch=book?.batch,session=lastTelegram?.delivery?.session;const used=session?.counts.used||0,limit=session?.config.max_signals||0;$('batch-state').textContent=session?t(({RUNNING:'signalRunning',PAUSED:'signalPaused',RESTART_REQUIRED:'signalRestart',UNCERTAIN:'signalUncertainState',LIMIT_REACHED:'signalDoneLimit',TIME_REACHED:'signalDoneTime'})[session.state]||'signalIdle'):t(batch?'signalLegacy':'signalIdle');$('batch-count').textContent=session?used+' / '+(limit||t('unlimited')):String(batch?.ids?.length||0)+' / '+(batch?.limit||'—');$('batch-progress').replaceChildren();if(session&&limit){const progress=node('progress');progress.max=limit;progress.value=used;progress.setAttribute('aria-label',t('signalCount'));$('batch-progress').append(progress);}else if(!session)for(let i=0;i<(batch?.limit||0);i++)$('batch-progress').append(node('span',i<(batch?.ids?.length||0)?'done':''));$('batch-arm').disabled=busy||!lastTelegram?.paired||lastTelegram?.enabled||lastTelegram?.delivery?.ready===false;$('batch-arm').textContent=t(mayResumeSignal(lastTelegram,lastTelegram?.alert_config,lastTelegram?.delivery?.config)?'signalResume':'signalOn');
 $('batch-pause').disabled=busy||!lastTelegram?.enabled;
 $('batch-reset').disabled=busy||!lastTelegram?.paired||lastTelegram?.delivery?.ready===false;
 const s=book?.stats||{};$('batch-stats').replaceChildren();for(const [key,value] of [['DIRECT',(s.direct_wins||0)+' / '+(s.direct_losses||0)],['GALE 1',(s.gale1_wins||0)+' / '+(s.gale1_losses||0)],['LOSS',s.stage_losses||0],['DRAW',s.stage_draws||0],['UNKNOWN',s.unknown||0],['PENDING',s.pending||0],['net',s.net_units||'0']]){const card=node('div','stat');card.append(node('small',null,t(key)+(['DIRECT','GALE 1'].includes(key)?' · WIN / LOSS':'')),node('strong',null,String(value)));$('batch-stats').append(card);}
 $('outcome-list').replaceChildren();const rows=(book?.rows||[]).filter(r=>$('all-outcomes').checked||(session?r.delivery_session_id===session.id:!batch||r.batch_id===batch.id)).slice().reverse();if(!rows.length)$('outcome-list').append(node('p','muted',t('waiting')));
 for(const r of rows){const article=node('article','outcome'),head=node('div','outcome-heading');head.append(node('b',null,r.asset+' · '+(r.vote==='UP'?'CALL':'PUT')+' · '+hhmm(r.entry_at)),node('span','badge',t(Object.values(r.entry_cancellation||{}).includes('api_accepted')?'entry_cancelled':r.waiting_for_candles?'outcomeWaitingForCandles':r.state)));article.append(head);const stages=node('div','outcome-stages');for(const s of r.stages){const card=node('div','stage '+s.state);card.append(node('small',null,(s.stage===0?t('DIRECT'):'GALE '+s.stage+' ×'+s.multiplier)+' · '+hhmm(s.entry_at)+'→'+hhmm(s.expiry_at)),node('b',null,({WIN:'✅ ',LOSS:'❌ ',DRAW:'➖ ',UNKNOWN:'❔ ',PENDING:'◷ ',SKIPPED:'— '}[s.state]||'')+t(s.state)));if(s.entry_price)card.append(node('small',null,s.entry_price+' → '+s.exit_price));stages.append(card);}article.append(stages,node('small',null,t('net')+': '+r.net_units+'u · @'+r.payout_assumption),node('small',null,t('annotation')+': '+t(catalog[prefs.language]?.[r.annotation_state]?r.annotation_state:r.annotation_state==='pending'?'PENDING':'review')));$('outcome-list').append(article);}
}
$('export-outcomes').onclick=()=>{const data={exported_at:new Date().toISOString(),...lastTelegram?.outcomes};const blob=new Blob([JSON.stringify(data,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=node('a');a.href=url;a.download='sniper-pro-simulated-outcomes.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);};
let lastBrokerPair=null,rotationSaving=false;
function renderSignalRotation(value){
 if(rotationSaving)return;
 const field=$('signal-rotation-enabled');
 field.disabled=!value;
 field.checked=value?.enabled===true;
 const remaining=Number(value?.remaining_seconds)||0,streak=Number(value?.abstain_streak)||0;
 $('signal-rotation-status').textContent=value?.state==='switching'?t('pairSyncPending'):
  value?.state==='waiting_for_two_abstains'?t('ABSTAIN')+' '+streak+'/2':
  value?.state==='waiting_signal_entry'?t('entry')+(remaining?' · '+remaining+'s':''):
  value?.state==='waiting_signal_outcome'?t('healthFollowing')+(remaining?' · '+remaining+'s':''):
  value?.state==='waiting_chart'?t('healthWaiting'):
  value?.state==='waiting_touch'?t('waiting'):
  value?.state==='waiting'&&remaining?t('waiting')+' · '+remaining+'s':'';
}
$('signal-rotation-enabled').onchange=async event=>{
 const field=event.target;
 rotationSaving=true;field.disabled=true;
 try{
  const value=await api('/api/workspace/signal-rotation',{enabled:field.checked});
  rotationSaving=false;
  renderSignalRotation(value);
 }catch{
  rotationSaving=false;
  renderSignalRotation(lastMarket?.rotation);
  toast('error');
 }
};
function renderMarket(value){lastMarket=value;renderOpportunities(value.market_opportunities);renderSignalRotation(value.rotation);const all=value.pairs||[],available=[...new Set([...(value.inventory?.pairs||[]),...all.map(p=>p.asset)])],wanted=watch.has('*')?all:all.filter(p=>watch.has(p.asset)),connected=wanted.filter(p=>p.connected);
 if(value.active_pair&&!pairSyncBusy&&!pairSyncPending&&(value.active_pair!==lastBrokerPair||$('pair-sync-enabled').checked)){
  lastBrokerPair=value.active_pair;focusedPair=value.active_pair;
 }
 if(!focusedPair||!available.includes(focusedPair))focusedPair=connected[0]?.asset||wanted[0]?.asset||all[0]?.asset||null;
 const options=JSON.stringify(available);if($('focus-pair').dataset.options!==options){$('focus-pair').replaceChildren();for(const name of available){const o=node('option',null,name);o.value=name;$('focus-pair').append(o);}$('focus-pair').dataset.options=options;}$('focus-pair').value=focusedPair||'';
 const pair=all.find(p=>p.asset===focusedPair),s=pair?.connected?pair.snapshot:null,live=pair?.price_observed?pair.live:null,i=s?.intelligence;
 const payoutNotice=payoutReason(pair?.payout?.reason);
 $('live-payout-guard').textContent=pair?.payout?(pair.payout.quote?.asset===pair.asset?t('payoutValue')+' '+number(pair.payout.quote.payout_bps/100,2)+'% · ':'')+(pair.payout.allowed?t('payoutRule'):payoutNotice):t('payoutUnknown');$('live-pair-title').textContent=pair?.asset||focusedPair||t('waiting');
 const archived=pair?.data_status==='history_observed';
 const sourceKey=({broker_observed:'marketObserved',tick_observed:'marketTickObserved',history_observed:'marketHistoryObserved',simulated:'marketSimulated'})[pair?.data_status]||'marketUnavailable';
 $('live-source-badge').textContent=t(sourceKey);
 $('live-source-badge').classList.toggle('warn',pair?.data_status!=='broker_observed');
 $('live-account-mode').textContent=({demo:'DEMO',real:'REAL'})[value.account?.mode||pair?.account_mode]||t('UNKNOWN');
 const cash=value.account?.cash,source=pair?.price_provenance;
 $('pro-balance').textContent=cash?cash.balance+' '+cash.currency:'—';
 $('pro-last-tick').textContent=Number.isFinite(source?.last_tick)?new Date(source.last_tick*1000).toISOString().slice(11,19)+' UTC':'—';
 $('pro-price-source').textContent=source?.origin?new URL(source.origin).host+' · '+t(source.independently_verified?'proIndependent':'proChartOnly'):'—';
 const feedKey=({browser_feed_invalid:'proInvalid',browser_feed_stale:'proStale',chart_context_stale:'proStale',chart_changed:'proReconnect',browser_feed_waiting:'proReconnect'})[pair?.source_state];
 $('pro-feed-status').textContent=(value.error?t('offline'):archived?t('marketHistoryOnly'):pair?.data_status==='tick_observed'?t(pair.observed_chart.length?'marketTickChartOnly':'marketTickWaiting'):feedKey?t(feedKey):pair?.data_status==='broker_observed'?'':t(sourceKey))+(pair?.source_error?' · '+pair.source_error:'');
 $('live-price').textContent=pair?.price_observed?number(pair.last_price??live?.close??pair.observed_chart?.at(-1)?.close,6):'—';$('live-bar-note').textContent=t(archived?'marketHistoryObserved':live?'forming':'closedOnly');
 const rows=pair?.price_observed||archived?(pair.observed_chart?.length?pair.observed_chart:(s?.chart||[])):[];
 const lastClose=archived&&rows.length?Date.parse(rows.at(-1).time)+pair.chart_period*1000:s?Date.parse(s.available_at):null;
 $('live-source-time').textContent=lastClose===null?'':new Date(lastClose).toISOString().replace('T',' ').replace('.000Z',' UTC');
 $('chart-source').textContent=(rows?.length||0)+' · '+t('bars')+(s?' · EMA 9/21':'');
 const trading=renderAITrading(s,value.server_time);
 drawChart(rows||[],live,s,archived||trading?pair.chart_period:0,trading);
 const timing=s?.decision?.evidence?.entry_timing;
 const candleStudy=s?.decision?.evidence?.manual_candle_context;
 const candleLabel=$('manual-candle-context');
 if(candleLabel){
   candleLabel.hidden=!candleStudy;
   candleLabel.textContent=candleStudy?[t('manual_candle_context'),t('manual_candle_'+candleStudy.setup),
     ...(candleStudy.plan==='observe'?[]:[t(candleStudy.direction)])].join(' · '):'';
 }
 const vote=s?.decision?.vote||'ABSTAIN';$('research-decision').textContent=s?t(vote):t('waiting');$('research-decision').className=vote==='UP'?'up':vote==='DOWN'?'down':'wait';$('research-why').textContent=s?[...(s.decision.reasons||[]).map(reason=>reason==='alert_timeframe_confirmation'?formatMinuteConfirmation(s.decision.evidence?.timeframe_confirmation):reason), ...(timing?.state==='fresh_impulse'?[t('radarReasonEarlyImpulse')+' · '+t(timing.direction)]:[])].join(' · '):t('waiting');const five=s?.decision?.evidence?.five_minute_context;const interval=s?.decision?.evidence?.analysis_period_seconds||s?.assumptions?.step_seconds||pair?.chart_period||Number($('alert-duration').value);const context=interval===60&&five?.state==='observed'?['5M · '+t('optionalChartContext'),t(five.vote),t('support')+' '+number(five.support),t('resistance')+' '+number(five.resistance)].join(' · '):'';$('five-minute-context').textContent=[t('chartAnalysisFrame')+' M'+interval/60,context].filter(Boolean).join(' · ');const timely=s?.planned_entry_at&&Date.parse(s.planned_entry_at)-Date.parse(value.server_time)>=10000&&vote!=='ABSTAIN';$('research-entry').textContent=timely?pair.presentation?.entry_reference||hhmm(s.planned_entry_at):vote==='ABSTAIN'?'—':t('expired');$('research-expiry').textContent=t('expiry')+' '+(timely?pair.presentation?.expiry_reference||'—':'—');
 $('research-factors').replaceChildren();const technical=s?.agents?.find(a=>a.agent==='technical')?.evidence;if(i){for(const [label,value,kind] of [['candlePattern',t(i.pattern.vote),i.pattern.vote],['researchMode',t(i.trend.vote)+' / '+t(i.momentum.vote),i.trend.vote],['support',number(i.pattern.support,5),''],['resistance',number(i.pattern.resistance,5),''],['RSI / ATR',(number(technical?.rsi,1)+' / '+number(technical?.atr,6)),'']]){const card=node('article','factor');card.append(node('small',null,t(label)),node('b',kind==='UP'?'up':kind==='DOWN'?'down':'',value));if(label==='RSI / ATR')card.querySelector('b').dir='ltr';$('research-factors').append(card);}}
 $('research-evidence').textContent=s||source?JSON.stringify({price_provenance:source,...(s?{algorithm:i?.version,asset:s.asset,data:s.data.kind,closed_bar:s.available_at,planned_entry:s.planned_entry_at,decision:s.decision,agents:s.agents,source_sha256:s.data.sha256}:{})},null,2):'';
 $('watch-count').textContent=connected.length+' / '+(value.inventory?.pairs?.length||0);$('watch-cards').replaceChildren();for(const pair of wanted){const b=node('button','watch-pair'+(pair.asset===focusedPair?' selected':'')),details=node('span');details.append(node('bdi',null,pair.asset),node('small',null,pair.connected?(pair.chart_period+'s · '+t('connected')):t('waiting')));b.append(details,node('span','badge',pair.connected?t(pair.snapshot?.decision?.vote||'ABSTAIN'):t('waiting')));b.onclick=()=>choosePair(pair.asset);$('watch-cards').append(b);}renderPairOptions();renderDashboard();
}
let pairSyncBusy=false,pairSyncPending=false,pairSyncReading=false;
const opportunityHistory=new Map();
const OPPORTUNITY_UNOPENED_MS=180000;
const opportunityTab=document.querySelector('[data-page="opportunities"]');
const opportunityCount=$('opportunity-count');
const opportunityAnnouncement=$('opportunity-announcement');
let previousMonitorEnabled=false;
let opportunityScope=null;
const monitorStateKeys={
 starting:'opportunityStarting',selecting:'opportunitySelecting',waiting_primary:'opportunityWaitingPrimary',
 no_pairs:'opportunityNoPairs',site_access_blocked:'opportunityDenied',login_required:'opportunityLogin',
 account_mismatch:'opportunityAccount',load_failed:'opportunityFailed',unavailable:'opportunityFailed',
 following_outcome:'opportunityFollowingOutcome',radar_manual:'marketRadarManual',radar_payout_wait:'marketRadarPayoutWait'
};
let opportunityMonitorBusy=false;
const radarFrameLabels={
 aligned:'radarFrameAligned',opposed:'radarFrameOpposed',neutral:'radarFrameNeutral',
 near_level:'radarFrameNearLevel',unconfirmed_break:'radarFrameBreakPending',
 rejected_level:'radarFrameRejectedLevel',late_extension:'radarFrameLateExtension',waiting:'radarFrameWaiting'
};
function formatMinuteConfirmation(value){
 const period=value?.frame==='300'?'M5':'M1';
 return period+' · '+t(radarFrameLabels[value?.cause]||'radarFrameWaiting');
}
function showRadarFrames(target,frames,decision=false){
 const five=frames?.['300'];
 target.hidden=!five;
 if(!five){target.textContent='';return;}
 const parts=[60,120,180,300].map(period=>{
  const current=frames[String(period)];
  const label=current?.state==='observed'?(decision&&period===300?
   t(radarFrameLabels[current.relation]||'radarFrameNeutral'):t(current.direction==='NEUTRAL'?'ABSTAIN':current.direction)):t('warmup');
  return 'M'+period/60+' '+label;
 });
 if(five.state==='observed')parts.push('M5 '+t('support')+' '+number(five.support)+' · '+t('resistance')+' '+number(five.resistance));
 target.textContent=parts.join(' · ');
}
function renderOpportunityMonitor(monitor){
 const toggle=$('opportunity-monitor'),status=$('opportunity-monitor-status');
 if(!opportunityMonitorBusy)toggle.checked=monitor?.enabled===true;
 status.hidden=!monitor?.enabled;
 const message=monitor?.state==='observed'?[monitor.asset,t('opportunityClosedBars')+' '+monitor.bars,
  monitor.tick?t('opportunityUpdated')+' '+opportunityTime(monitor.tick):t('opportunityNoLivePrice')].join(' · '):
  t(monitorStateKeys[monitor?.state]||'opportunityStarting');
 if(status.textContent!==message)status.textContent=message;
 showRadarFrames($('radar-timeframes-status'),monitor?.timeframes);
}
$('opportunity-monitor').onchange=async event=>{
 const toggle=event.currentTarget,enabled=toggle.checked;
 opportunityMonitorBusy=true;toggle.disabled=true;
 try{
  const result=await api('/api/workspace/opportunities/settings',{enabled});
  if(lastMarket?.market_opportunities){
   const scan=lastMarket.market_opportunities;
   scan.monitor={enabled:result.enabled,state:'starting'};
   if(!result.enabled){scan.recent=[];scan.recent_scope=null;}
  }
 }catch(e){toast(errorKey(e.message));}
 finally{opportunityMonitorBusy=false;toggle.disabled=false;renderOpportunities(lastMarket?.market_opportunities);}
};
let liveOpportunityIds=new Set(),selectedOpportunity=null;
const opportunityActionLive=(item,now)=>item.state==='qualified'&&(item.action_expires_at??item.expires_at)*1000>now;
const opportunityState=item=>t(item.telegram_sent?'opportunitySent':item.expires_at*1000<=Date.now()?'expired':
 liveOpportunityIds.has(item.id)?(opportunityActionLive(item,Date.now())?'opportunityQualified':'opportunityReview'):'marketUnavailable');
const opportunityTime=timestamp=>hhmm(new Date(timestamp*1000).toISOString());
const radarMovingAverageLabels={
 aligned:'radarMAAligned',pullback:'radarMAPullback',extended:'radarMAExtended',
 compressed:'radarMACompressed',transition:'radarMATransition'
};
function renderOpportunityAlert(unread,newArrival){
 const description=unread?t('opportunityUnread')+' '+unread:'';
 opportunityCount.hidden=!unread;
 opportunityCount.textContent=unread||'';
 opportunityTab.setAttribute('aria-label',description?t('opportunities')+' · '+description:t('opportunities'));
 opportunityTab.classList.toggle('has-unread',unread>0);
 if(newArrival||!unread)opportunityTab.classList.remove('opportunity-arrived');
 if(newArrival){
  void opportunityTab.offsetWidth;
  opportunityTab.classList.add('opportunity-arrived');
 }
 if(opportunityAnnouncement.textContent!==description)opportunityAnnouncement.textContent=description;
}
function renderOpportunities(scan){
 const scope=scan?.recent_scope?JSON.stringify(scan.recent_scope):opportunityScope;
 if(scope!==opportunityScope||(previousMonitorEnabled&&!scan?.monitor?.enabled))opportunityHistory.clear();
 opportunityScope=scope;
 previousMonitorEnabled=scan?.monitor?.enabled===true;
 renderOpportunityMonitor(scan?.monitor);
 const now=Date.now();
 const radar=scan?.radar_shortlist===true;
 const recent=scan?.recent||[];
 const radarIds=radar?new Set(recent.filter(item=>now-(item.detected_at??item.observed_at)*1000<OPPORTUNITY_UNOPENED_MS)
  .map(item=>item.id)):null;
 if(radar)for(const id of opportunityHistory.keys())if(!radarIds.has(id))opportunityHistory.delete(id);
 const incoming=(scan?.opportunities||[]).filter(item=>item.expires_at*1000>now&&(!radar||radarIds.has(item.id)));
 const incomingIds=new Set(incoming.map(item=>item.id));
 let newArrival=false;
 for(const item of [...recent,...incoming]){
  if(radar&&!radarIds.has(item.id))continue;
  const previous=opportunityHistory.get(item.id);
  const detectedAt=previous?.detectedAt??(item.detected_at??item.observed_at)*1000;
  if(!previous?.opened&&now-detectedAt>=OPPORTUNITY_UNOPENED_MS)continue;
  const ready=item.expires_at*1000>now&&(item.telegram_sent||incomingIds.has(item.id)&&opportunityActionLive(item,now));
  const freshArrival=ready&&!previous?.notified;
  newArrival||=freshArrival;
  opportunityHistory.set(item.id,{...item,detectedAt,opened:previous?.opened??false,
   notified:previous?.notified||freshArrival,unread:Boolean(ready&&(previous?.unread||freshArrival))});
 }
 for(const [id,item] of opportunityHistory){
  if((radar||!item.opened)&&now-item.detectedAt>=OPPORTUNITY_UNOPENED_MS)opportunityHistory.delete(id);
 }
 while(opportunityHistory.size>30)opportunityHistory.delete(opportunityHistory.keys().next().value);
 liveOpportunityIds=new Set(incoming.filter(item=>opportunityHistory.has(item.id)).map(item=>item.id));
 const unread=[...opportunityHistory.values()].filter(item=>item.unread).length;
 renderOpportunityAlert(unread,newArrival);
 const coverage=scan?.coverage;
 $('opportunity-coverage').textContent=radar?
  (coverage?[
   t('radarCoverageEligible')+' '+number(coverage.eligible,0),
   t('radarCoverageScanned')+' '+number(coverage.scanned,0),
   t('radarCoverageFailed')+' '+number(coverage.failed,0),
   !coverage.catalog_complete&&t('radarCoveragePartial'),
   scan.scanned&&!liveOpportunityIds.size&&t('opportunityEmpty'),
  ].filter(Boolean).join(' · '):t('radarCoverageWaiting')):
  scan?.scanned?t('opportunityScanned')+' '+scan.scanned+' / '+scan.available+
   (liveOpportunityIds.size?'':' · '+t('opportunityEmpty')):t('opportunityNoFeed');
 const list=$('opportunity-list'),entries=radar?
  recent.map(row=>opportunityHistory.get(row.id)).filter(Boolean):
  [...opportunityHistory.values()].sort((a,b)=>b.expires_at-a.expires_at);
 const stamp=JSON.stringify([prefs.language,selectedOpportunity,...entries.map(item=>[item.id,item.unread,item.radar_reason,opportunityState(item)])]);
 if(list.dataset.stamp!==stamp){
  list.dataset.stamp=stamp;
  list.replaceChildren(...entries.map(item=>{
   const button=node('button','watch-pair'+(item.id===selectedOpportunity?' selected':''));
   button.classList.toggle('opportunity-unread',item.unread);
   button.type='button';
   const info=node('span');
   info.append(node('bdi',null,item.asset),node('small',null,'M'+item.period_seconds/60+' · '+t(item.direction)));
   if(item.radar_reason)info.append(node('small',null,t(item.radar_reason)));
   button.append(info,node('span','badge',opportunityState(item)));
   button.onclick=()=>{
    selectedOpportunity=item.id;
    const opened=opportunityHistory.get(item.id);
    if(!opened)return;
    opened.opened=true;
    opened.unread=false;
    renderOpportunities(lastMarket?.market_opportunities);
    $('opportunity-asset').focus();
   };
   return button;
  }));
 }
 const item=opportunityHistory.get(selectedOpportunity);
 $('opportunity-details').hidden=!item;
 if(!item)return;
 $('opportunity-asset').textContent=item.asset;
 $('opportunity-state').textContent=opportunityState(item);
$('opportunity-summary').textContent='M'+item.period_seconds/60+' · '+t(item.direction)+(item.score==null?'':' · '+item.score+'/100');
 $('opportunity-reason').hidden=!item.radar_reason;
 $('opportunity-reason').textContent=item.radar_reason?t(item.radar_reason):'';
 const ma=radarMovingAverageLabels[item.radar_ma_state];
 $('opportunity-ma').hidden=!ma||item.radar_reason==='radarReasonEMAPullback';
 $('opportunity-ma').textContent=ma?'EMA 9/21/50 · '+t(ma):'';
 showRadarFrames($('opportunity-timeframes'),item.radar_timeframes,true);
 $('opportunity-timing').textContent=t('opportunityUpdated')+' '+opportunityTime(item.observed_at)+' · '+t('expiry')+' '+opportunityTime(item.expires_at);
 $('opportunity-payout').textContent=item.payout_bps==null?payoutReason(item.payout_reason):t('payoutValue')+' '+number(item.payout_bps/100,2)+'%';
}
$('opportunity-open').onclick=()=>{
 const item=opportunityHistory.get(selectedOpportunity);
 if(!item)return;
 void choosePair(item.asset,true);
 page('live');
};
$('pair-sync-enabled').defaultChecked=true;
$('pair-sync-state').dataset.i18n='pairSyncReady';
async function choosePair(name,openInChart=false){
 if(pairSyncBusy||pairSyncPending||dashboardBusy||!name||!lastMarket)return;
 const sync=openInChart||$('pair-sync-enabled').checked;
 pairSyncBusy=sync;focusedPair=name;
 renderMarket(lastMarket);
 if(!sync)return;
 try{
  if(name===lastMarket.active_pair)return;
  await api('/api/workspace/pair-switch/request',{asset:name});
  if(!openInChart&&!$('pair-sync-enabled').checked){await api('/api/workspace/pair-switch/cancel',{});return;}
  pairSyncPending=true;
  $('pair-sync-state').textContent=t('pairSyncPending');
  updateDashboardPair(['pairSyncPending',name]);
 }catch(error){
  const status=error.message==='pair_switch_unknown'?'touchDashboardPairUnavailable':'pairSyncFailed';
  $('pair-sync-state').textContent=t(status);
  updateDashboardPair([status,name],lastMarket.active_pair);
 }finally{pairSyncBusy=false;renderMarket(lastMarket);}
}
$('pair-sync-enabled').onchange=()=>{
 const enabled=$('pair-sync-enabled').checked;
 $('pair-sync-state').textContent=t(enabled?'pairSyncReady':'pairSyncOff');
 if(!enabled&&pairSyncPending){pairSyncPending=false;api('/api/workspace/pair-switch/cancel',{}).catch(()=>{});}
 if(lastMarket)renderMarket(lastMarket);
};
$('focus-pair').onchange=()=>choosePair($('focus-pair').value);
async function refreshPairSync(){
 if(!pairSyncPending||pairSyncReading)return;
 pairSyncReading=true;
 try{
  const v=await api('/api/workspace/pair-switch/status',{});
  if(!pairSyncPending||!['complete','failed','idle'].includes(v.state))return;
  pairSyncPending=false;
  const status=v.state==='complete'?'pairSyncComplete':v.reason==='not_found'?'touchDashboardPairUnavailable':'pairSyncFailed';
  $('pair-sync-state').textContent=t(status)+(v.asset?' · '+v.asset:'');
  if(lastMarket)renderMarket(lastMarket);
  updateDashboardPair([status,v.asset||''],v.state==='complete'?v.asset:lastMarket?.active_pair);
  void refreshMarket();
 }catch{$('pair-sync-state').textContent=t('pairSyncFailed');}
 finally{pairSyncReading=false;}
}
setInterval(refreshPairSync,500);
for(const name of ['chart-bars','chart-levels'])$(name).onchange=()=>lastMarket&&renderMarket(lastMarket);window.addEventListener('resize',()=>{if(lastMarket)renderMarket(lastMarket);});
function renderAITrading(snapshot,serverTime){
 const controls=$('ai-trading-chart-controls');
 controls.hidden=analysisEngine!=='ai-auto';
 if(controls.hidden)return null;
 const period=$('ai-trading-timeframe').value;
 const context=snapshot?.ai_trading?.[period];
 const ready=context?.state==='ready' && Date.parse(serverTime)<context.expires_at*1000;
 const summary=$('ai-trading-summary'),details=$('ai-trading-evidence');
 const showDetails=$('ai-trading-details').checked;
 details.hidden=!ready||!showDetails;
 if(!ready){
  summary.textContent=context?.state==='warming_up'?t('warmup')+' · '+context.bars+'/'+context.required:t('marketUnavailable');
  details.textContent='';
  return null;
 }
 const direction=context.direction==='NEUTRAL'?t('ABSTAIN'):t(context.direction);
 summary.textContent=[context.asset,direction,context.score+'/100',context.agents.regime.state.replaceAll('_',' '),
  hhmm(new Date(context.source_close*1000).toISOString()),Math.ceil(context.remaining_seconds)+'s'].join(' · ');
 details.textContent=showDetails?JSON.stringify({agents:context.agents,indicators:context.indicators,
  source:context.source_basis,tick_age_seconds:context.tick_age_seconds,compute_ms:context.compute_ms},null,2):'';
 return context;
}
for(const control of $('ai-trading-chart-controls').querySelectorAll('input,select')){
 control.addEventListener('change',()=>{if(lastMarket)renderMarket(lastMarket);});
}
function drawChart(input,live,s,period=0,trading=null){const canvas=$('live-candles'),rect=canvas.getBoundingClientRect();if(!rect.width)return;const ratio=window.devicePixelRatio||1,w=rect.width,h=rect.height;canvas.width=w*ratio;canvas.height=h*ratio;const ctx=canvas.getContext('2d');ctx.scale(ratio,ratio);const css=getComputedStyle(document.documentElement),color=k=>css.getPropertyValue(k).trim();ctx.clearRect(0,0,w,h);ctx.fillStyle=color('--muted');ctx.font='12px Segoe UI';ctx.textAlign='center';chartHit=null;$('chart-tooltip').hidden=true;if(!input.length&&!live){ctx.fillText(t('waiting'),w/2,h/2);return;}
 let fast=null,slow=null;const emaMap=new Map((s?.chart||[]).map(c=>[c.time,c]));let rows=input.map(c=>{const cl=Number(c.close);if(s){fast=fast===null?cl:fast+(cl-fast)*2/10;slow=slow===null?cl:slow+(cl-slow)*2/22;}const known=emaMap.get(c.time);return {...c,open:Number(c.open),high:Number(c.high),low:Number(c.low),close:cl,ema_fast:known?.ema_fast??fast,ema_slow:known?.ema_slow??slow};}).slice(-Number($('chart-bars').value));const closed=rows.slice();if(live)rows.push({...live,time:new Date(live.time*1000).toISOString(),forming:true});
 const offsets=period?rows.map(r=>(Date.parse(r.time)-Date.parse(rows[0].time))/(period*1000)):rows.map((_,i)=>i);
 const pathVisible=trading&&$('ai-trading-path').checked;
 const rangeVisible=trading&&$('ai-trading-range').checked;
 const points=pathVisible||rangeVisible?trading.points:[];
 const forecastLow=points.map(p=>rangeVisible?p.low:p.close),forecastHigh=points.map(p=>rangeVisible?p.high:p.close);
 if(points.length){forecastLow.push(trading.reference_price);forecastHigh.push(trading.reference_price);}
 const bands=trading&&$('ai-trading-bands').checked?trading.indicators.bands:[];
 const aiLevels=trading&&$('ai-trading-levels').checked?trading.agents.structure:null;
 const chartStart=Date.parse(rows[0].time)/1000;
 const forecastEnd=points.length?(points.at(-1).time-chartStart)/period:0;
 const low=Math.min(...rows.map(c=>c.low),...forecastLow,...bands),high=Math.max(...rows.map(c=>c.high),...forecastHigh,...bands),pad=(high-low)*.12||high*.0001,min=low-pad,max=high+pad,left=10,right=69,top=20,bottom=38,step=(w-left-right)/Math.max(offsets.at(-1)+1,forecastEnd+.5),y=v=>top+(max-v)/(max-min)*(h-top-bottom);
 const position=i=>left+(offsets[i]+.5)*step;
 ctx.save();ctx.globalAlpha=.09;ctx.fillStyle=color('--gold');ctx.font='700 '+Math.max(32,Math.min(86,w*.12))+'px Segoe UI';ctx.textAlign='center';ctx.fillText('SNIPER PRO',(w-right)/2,h*.51);ctx.restore();
 ctx.font='10px Segoe UI';ctx.textAlign='left';for(let i=0;i<5;i++){const price=max-(max-min)*i/4,yy=y(price);ctx.strokeStyle=color('--grid');ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();ctx.fillStyle=color('--muted');ctx.fillText(number(price,5),w-right+7,yy+3);}
 if(aiLevels||(!trading&&s&&$('chart-levels').checked)){const last=input.slice(-21,-1),levels=[[aiLevels?.support??s?.intelligence?.pattern?.support??Math.min(...last.map(c=>Number(c.low))),'support',color('--up')],[aiLevels?.resistance??s?.intelligence?.pattern?.resistance??Math.max(...last.map(c=>Number(c.high))),'resistance',color('--down')]];for(const [value,label,c] of levels){ctx.save();ctx.setLineDash([5,4]);ctx.strokeStyle=c;ctx.globalAlpha=.7;ctx.beginPath();ctx.moveTo(left,y(value));ctx.lineTo(w-right,y(value));ctx.stroke();ctx.restore();ctx.fillStyle=c;ctx.textAlign='left';ctx.fillText(t(label)+' '+number(value,5),left+5,y(value)-6);}}
 const bodyWidth=Math.max(1,Math.min(16,step*.6));
 rows.forEach((c,i)=>{const x=position(i),flat=c.close===c.open;ctx.strokeStyle=ctx.fillStyle=color(flat?'--gold':c.close>c.open?'--up':'--down');ctx.globalAlpha=c.forming?.65:1;ctx.setLineDash(c.forming?[3,2]:[]);ctx.beginPath();ctx.moveTo(x,y(c.high));ctx.lineTo(x,y(c.low));ctx.stroke();ctx.fillRect(x-bodyWidth/2,Math.min(y(c.open),y(c.close))-(flat?1:0),bodyWidth,Math.max(flat?3:1,Math.abs(y(c.open)-y(c.close))));});ctx.globalAlpha=1;ctx.setLineDash([]);
 for(const [key,c] of (s&&!trading?[['ema_fast',color('--gold')],['ema_slow',prefs.theme==='dark'?'#9ea8bd':'#687794']]:[])){ctx.beginPath();ctx.strokeStyle=c;ctx.lineWidth=1.3;closed.forEach((r,i)=>{const x=left+(i+.5)*step;i?ctx.lineTo(x,y(r[key])):ctx.moveTo(x,y(r[key]));});ctx.stroke();}
 if(trading){
  const tint=color(trading.direction==='UP'?'--up':trading.direction==='DOWN'?'--down':'--muted');
  const timeX=time=>left+(time-chartStart)/period*step;
  const origin=timeX(trading.source_close);
  const x=i=>timeX(points[i].time);
  ctx.save();ctx.strokeStyle=tint;ctx.fillStyle=tint;
  if(rangeVisible){
   ctx.globalAlpha=.16;ctx.beginPath();ctx.moveTo(origin,y(trading.reference_price));
   points.forEach((p,i)=>ctx.lineTo(x(i),y(p.high)));
   for(let i=points.length-1;i>=0;i--)ctx.lineTo(x(i),y(points[i].low));
   ctx.closePath();ctx.fill();ctx.globalAlpha=1;
  }
  if(pathVisible){
   ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(origin,y(trading.reference_price));
   points.forEach((p,i)=>ctx.lineTo(x(i),y(p.close)));ctx.stroke();
  }
  if($('ai-trading-markers').checked)ctx.fillText(trading.direction+' '+trading.score,origin,y(trading.reference_price)-9);
  const line=(series,tint,dash)=>{
   ctx.strokeStyle=tint;ctx.setLineDash(dash);ctx.beginPath();
   series.filter(([time])=>time>=chartStart).forEach(([time,value],i)=>{
    const x=timeX(time);i?ctx.lineTo(x,y(value)):ctx.moveTo(x,y(value));
   });
   ctx.stroke();
  };
  if($('ai-trading-ema').checked){
   for(const [key,tint] of [['ema9',color('--up')],['ema21',color('--gold')],['ema50','#779bdf']]){
    line(trading.indicators.ema_series?.[key]||[],tint,[]);
   }
  }
  if(bands.length){
   for(let i=1;i<=3;i++)line((trading.indicators.band_series||[]).map(row=>[row[0],row[i]]),color('--gold'),[2,4]);
  }
  ctx.restore();
 }
 ctx.fillStyle=color('--muted');ctx.font='10px Segoe UI';const labels=new Set(Array.from({length:5},(_,k)=>Math.floor((rows.length-1)*k/4)));for(const i of labels){ctx.textAlign=rows.length===1?'center':i===0?'left':i===rows.length-1?'right':'center';ctx.fillText(hhmm(rows[i].time),position(i),h-13);}chartHit={rows,position,step};
}
$('live-candles').onpointermove=e=>{if(!chartHit)return;const x=e.clientX-e.currentTarget.getBoundingClientRect().left;const i=chartHit.rows.findIndex((_,i)=>Math.abs(x-chartHit.position(i))<=chartHit.step/2);$('chart-tooltip').hidden=i<0;if(i<0)return;const c=chartHit.rows[i];$('chart-tooltip').textContent=hhmm(c.time)+' UTC · O '+number(c.open,5)+' H '+number(c.high,5)+' L '+number(c.low,5)+' C '+number(c.close,5);};$('live-candles').onpointerleave=()=>$('chart-tooltip').hidden=true;
if($('csv-demo')){$('csv-demo').onchange=()=>{$('csv-upload').hidden=$('csv-demo').checked;$('interval').disabled=$('csv-demo').checked;};}
if($('analysis-form'))$('analysis-form').onsubmit=async e=>{e.preventDefault();if(csvBusy)return;csvBusy=true;$('run').disabled=true;$('error').hidden=true;$('job-message').textContent=t('working');const payload={demo:$('csv-demo').checked,ml:$('ml').checked,backtest:$('backtest').checked,config:{payout:$('payout').value,fee:$('fee').value,adverse_bps:$('adverse').value,expiry_bars:Number($('expiry').value),step_seconds:Number($('interval').value)}};try{if(!payload.demo){const file=$('csv-file').files[0];if(!file||file.size>2000000)throw Error('csv_required');Object.assign(payload,{csv:await file.text(),kind:'user-csv-unverified',source:$('source').value,asset:$('asset').value,completed_bars_confirmed:$('completed').checked});if($('bind-chart').checked){const v=await api('/api/workspace/analysis');if(!v.chart?.fresh)throw Error('error');payload.workspace_binding={context_id:v.chart.context_id};}}else payload.config.step_seconds=60;const job=await api('/api/analyze',payload);await pollJob(job.id);}catch(e){$('error').textContent=t(errorKey(e.message));$('error').hidden=false;csvBusy=false;$('run').disabled=false;$('job-message').textContent='';}};
async function pollJob(id){try{const job=await api('/api/jobs/'+id);if(['queued','running'].includes(job.status)){setTimeout(()=>pollJob(id),700);return;}csvBusy=false;$('run').disabled=false;$('job-message').textContent=t(job.status==='complete'?'complete':'error');if(job.status==='complete')renderJob(job);else toast(errorKey(job.error?.detail||job.error?.code));await history();}catch(e){csvBusy=false;$('run').disabled=false;toast(errorKey(e.message));}}
function renderJob(job){lastJob=job;if(!$('results'))return;$('results').hidden=false;const s=job.result.snapshot;$('result-asset').textContent=s.asset;$('csv-decision').textContent=t(s.decision.vote)+' · '+s.bars+' · '+t('bars');$('snapshot-link').href='/runs/'+job.id+'/snapshot.json';const b=job.result.backtest;$('report-link').hidden=b.status!=='complete';$('report-link').href='/runs/'+job.id+'/backtest/report.html';$('comparison').replaceChildren();if(b.status==='complete')for(const version of ['v02','v03']){const r=b.final_holdout[version],card=node('article','stat');card.append(node('small',null,version.toUpperCase()),node('strong',null,r.net_units+'u'),node('p',null,r.wins+' '+t('WIN')+' / '+r.losses+' '+t('LOSS')+' / '+r.ties+' '+t('DRAW')));$('comparison').append(card);}$('raw-evidence').textContent=JSON.stringify(s,null,2);}
async function history(){if(!$('history-list'))return;const s=await api('/api/status');$('history-list').replaceChildren();for(const job of s.jobs){const b=node('button');b.append(node('bdi',null,job.asset),node('small',null,(job.kind==='synthetic'?t('synthetic'):'CSV')+' · '+job.created_at.slice(0,16).replace('T',' ')));b.onclick=async()=>{try{const value=await api('/api/jobs/'+job.id);if(value.status==='complete')renderJob(value);else toast('working');}catch(e){toast(errorKey(e.message));}};$('history-list').append(b);}}
if($('open-workspace'))$('open-workspace').onclick=async()=>{try{await api('/api/workspace/open',{});}catch(e){toast(errorKey(e.message));}};if($('stop'))$('stop').onclick=async()=>{try{await api('/api/shutdown',{});stopped=true;$('connection').textContent=t('offline');$('stop').disabled=true;}catch(e){toast(errorKey(e.message));}};
function renderTradeObservation(value){
 lastTradeObservation=value;
 const key=({observed:'tradeWatchObserved',panel_closed:'tradeWatchClosed',no_visible_rows:'tradeWatchEmpty',
             unverified:'tradeWatchUnverified',waiting_for_account:'touchWaitingAccount',offline:'offline'})[value?.state]||'waiting';
 const account=value?.account_mode;
 $('trade-watch-state').textContent=['demo','real'].includes(account)?account.toUpperCase()+' · '+t(key):t(key);
 const list=$('trade-watch-rows');
 list.replaceChildren(...(value?.rows||[]).map(row=>{
  const entry=node('article','outcome');
  const heading=node('div','outcome-heading');
  heading.append(node('bdi',null,row.asset),node('span','badge',t(row.status==='closed'?'tradeWatchVerifiedClose':'tradeWatchVisibleRow')));
  entry.append(heading);
  const fields=[['duration',row.duration],['touchAmount',row.stake],['tradeWatchShownAmount',row.shown_amount]];
  if(row.trade_id)fields.push(['tradeWatchID',row.trade_id],['tradeWatchCloseTime',row.closed_at]);
  for(const [label,value] of fields){
   const line=node('p');line.append(node('span','muted',t(label)+' · '),node('bdi',null,value));entry.append(line);
  }
  return entry;
 }));
}
async function refreshTradeObservation(){
 if(stopped||tradeObservationPolling||$('page-trades').hidden)return;
 tradeObservationPolling=true;
 try{renderTradeObservation(await api('/api/workspace/trades/status',{}));}
 catch{renderTradeObservation({state:'offline'});}
 finally{tradeObservationPolling=false;}
}
setInterval(refreshTradeObservation,2000);
function renderConnection(){$('connection').textContent=t(stopped||lastMarket?.error&&!lastTelegram?'offline':'local');}
async function refreshMarket(){
 if(marketPolling||stopped)return;
 marketPolling=true;
 try{renderMarket(await api('/api/market/overview',{}));}
 catch{renderMarket({pairs:[],inventory:{pairs:lastMarket?.inventory?.pairs||[]},error:true});}
 finally{marketPolling=false;renderConnection();}
}
async function refreshTelegram(){
 if(telegramPolling||stopped)return;
 telegramPolling=true;
 try{renderTelegram(await api('/api/telegram/status',{}));renderAnalysisEngine();}
 catch{lastTelegram=null;$('telegram-state').textContent=t('offline');$('pro-signal-status').textContent=t('offline');$('alert-diagnostic').textContent=t('offline');$('batch-diagnostic').textContent=t('offline');}
 finally{telegramPolling=false;renderConnection();}
}
const refresh=()=>Promise.all([refreshMarket(),refreshTelegram()]);
(async()=>{
	 try{
	  catalog=await(await fetch('/assets/locales.json',{cache:'no-store'})).json();
	  prefs=await api('/api/ui/preferences');
	  try{const ap=await api('/api/workspace/analysis-engine');analysisEngine=ap.engine||'manual';signalDeliveryMode=ap.delivery_mode||'shadow';liveDeliveryApproved=Boolean(ap.live_approved);}catch{analysisEngine='manual';signalDeliveryMode='shadow';liveDeliveryApproved=false;}
	  translate();renderAnalysisEngine();if($('interval'))$('interval').disabled=true;
	  setInterval(()=>{if(!$('page-live').hidden)void refreshMarket();},500);
	  setInterval(()=>{if($('page-live').hidden)void refreshMarket();void refreshTelegram();},2000);
	  await refresh();await history();
	  setInterval(()=>!stopped&&history().catch(()=>{}),15000);
	 }catch{$('connection').textContent='SNIPER PRO · OFFLINE';}
	})();
