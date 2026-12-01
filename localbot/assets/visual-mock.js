'use strict';
const $=id=>document.getElementById(id),V=window.SniperVisual;let state=null,busy=false,draft={amount:'1',minutes:'1'},lastPlan=null,language='ar',labels={},error='NONE';
const key=document.querySelector('meta[name=local-token]').content;
$('lab-notice').after($('lab-surface'));
async function request(action,body={}){const response=await fetch('/api/visual-mock/'+action,{method:'POST',headers:{Origin:location.origin,'Content-Type':'application/json','X-Local-Token':key},body:JSON.stringify(body)});const value=await response.json();if(!response.ok)throw Error(value.error||'visual_request_failed');return value}
function text(name){return labels[name]||name}
function sizeSurface(){const surface=$('lab-surface'),top=surface.getBoundingClientRect().top+scrollY;surface.style.width=Math.min(960,surface.parentElement.clientWidth,Math.max(0,innerHeight-top-14)*1.5)+'px'}
function translate(){document.documentElement.lang=language;document.documentElement.dir=language==='ar'?'rtl':'ltr';document.querySelectorAll('[data-text]').forEach(n=>n.textContent=text(n.dataset.text));$('lab-description').textContent=text('visualDescription');$('lab-notice').textContent=text('visualNotice');$('lab-help').textContent=text('visualHelp');sizeSurface()}
addEventListener('resize',sizeSurface);addEventListener('keydown',e=>{if(e.key==='Escape'){document.activeElement?.blur();scrollTo(0,0)}});
function position(id,box){const node=$(id);for(const name of ['x','y','width','height'])node.style[{x:'left',y:'top',width:'width',height:'height'}[name]]=(box[name]/(name==='x'||name==='width'?V.WIDTH:V.HEIGHT)*100)+'%'}
for(const [id,name] of [['lab-amount','amount'],['lab-minutes','duration'],['lab-up','up'],['lab-down','down']])position(id,V.BOXES[name]);
function render(value){state=value;const plan=value.plan;if(plan&&plan.id!==lastPlan){draft={amount:String(plan.stake),minutes:String(plan.duration_seconds/60)};lastPlan=plan.id;$('lab-amount').value=draft.amount;$('lab-minutes').value=draft.minutes}
 const closed=value.trades?.at(-1),row=value.active||closed,id=plan?.id||row?.id||'';
 V.draw($('lab-canvas').getContext('2d'),{asset:plan?.asset||row?.asset||'EUR/USD',account:'PAPER',payout_bps:plan?.payout_bps??row?.payout_bps??8000,amount:Number(value.phase==='CLOSED'?closed.stake:draft.amount).toFixed(2),duration_seconds:value.phase==='CLOSED'?(Date.parse(closed.expiry_at)-Date.parse(closed.entry_at))/1000:Number(draft.minutes)*60,phase:value.phase,direction:plan?.vote||row?.vote||null,result:value.result||'NONE',error:value.error?'STORAGE':error,plan_id:id||null,trade_id:(row?.phase==='OPEN'?row.id:closed?.id)||null,chart:value.chart});
 for(const id of ['lab-amount','lab-minutes','lab-up','lab-down'])$(id).disabled=busy||!plan||!value.enabled;
 $('lab-start').disabled=busy||value.enabled||!!value.active;$('lab-seek').disabled=busy||!value.enabled||!!value.active;$('lab-settle').disabled=busy||value.active?.phase!=='OPEN';$('lab-stop').disabled=!value.enabled&&!value.active;
 $('lab-evidence').textContent=JSON.stringify({basis:value.basis,virtual_time:value.virtual_time_iso,revision:value.revision,policy:value.policy,plan,active:value.active,risk:value.risk,ledger:value.ledger,result:value.result,trades:value.trades,reason:value.reason},null,2)
}
async function action(name,payload={}){if(busy&&name!=='stop')return;busy=true;error='NONE';$('lab-feedback').textContent=text('working');try{render(await request(name,payload));$('lab-feedback').textContent=text('saved')}catch(e){error='REJECTED';$('lab-feedback').textContent=text('visualRejected')+' · '+e.message;try{render(await request('status'))}catch{}}finally{busy=false;if(state)render(state)}}
$('lab-start-form').onsubmit=e=>{
 e.preventDefault();
 if(!state)return;
 const config={...state.config,mode:'paper_local',capital:$('lab-capital').value,stake:$('lab-stake').value,
  duration_seconds:Number($('lab-duration').value),loss_stop_percent:$('lab-stop-percent').value,runtime_seconds:0,
  max_entries:Number($('lab-trade-limit').value),pair_mode:'auto',pair:'',gale_levels:0};
 const risk={daily_gross_loss:$('lab-daily-loss').value,consecutive_losses:$('lab-loss-streak').valueAsNumber,
  signal_age_seconds:$('lab-max-age').valueAsNumber};
 action('start',{config,risk});
};
$('lab-seek').onclick=()=>action('seek');$('lab-settle').onclick=()=>action('settle');$('lab-stop').onclick=()=>action('stop');
for(const [id,name] of [['lab-amount','amount'],['lab-minutes','minutes']]){$(id).oninput=()=>{draft[name]=$(id).value};$(id).onblur=()=>{if(state)render(state)};$(id).onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur()}}}
function place(direction){if(!state?.plan)return;const p=state.plan;action('place',{session_id:p.session_id,plan_id:p.id,revision:state.revision,amount:draft.amount,duration_seconds:Number(draft.minutes)*60,payout_bps:p.payout_bps,direction})}
$('lab-up').onclick=()=>place('UP');$('lab-down').onclick=()=>place('DOWN');
let catalog={};fetch('/assets/locales.json').then(r=>r.json()).then(async value=>{catalog=value;const pref=await fetch('/api/ui/preferences').then(r=>r.json()).catch(()=>({language:'ar'}));language=catalog[pref.language]?pref.language:'ar';labels=catalog[language];$('lab-language').value=language;translate()});
$('lab-language').onchange=()=>{language=$('lab-language').value;labels=catalog[language]||{};translate()};
request('status').then(render).catch(()=>{$('lab-feedback').textContent='LOCAL MOCK UNAVAILABLE'});setInterval(async()=>{if(busy)return;try{const value=await request('status');render(value)}catch{}},700);
