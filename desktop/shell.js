'use strict';
const $=id=>document.getElementById(id);let labels={review:'راجع التفاصيل وتحقق من النتيجة على الشارت',waiting:'بانتظار البيانات',loading:'جاري التحميل',checkChart:'الصفحة مفتوحة؛ تحقق من الشارت وحساب Demo',blocked:'تعذر الوصول؛ لا تجاوز للحماية',manualLogin:'سجل الدخول بنفسك واختر Demo',captureNote:'حفظ محلي فقط؛ تحليل الصور الآلي غير مفعل',notFound:'العنصر غير معروف أو غير ظاهر؛ لم يتغير شيء',manualDemo:'أؤكد يدوياً أن الحساب تجريبي؛ الإقرار ليس تحققاً آلياً',noOrders:'مراقبة ومحاكاة فقط · لا تنفيذ صفقات'},current=null,lastAction=null;
const t=key=>labels[key]||key;
const states={not_opened:'waiting',loading:'loading',page_loaded_unverified:'checkChart',google_browser_login:'googleBrowserLogin',load_failed:'blocked',site_access_blocked:'blocked',login_required:'manualLogin',captured_locally:'captureNote',capture_unavailable:'review',control_not_found:'notFound',ambiguous_control:'notFound',demo_confirmation_required:'manualDemo',observation_unavailable:'review',visible_ui_observed:'review',indicator_control_clicked:'review',period_field_updated:'review',indicator_apply_clicked:'review',broker_not_open:'waiting',unsupported_command:'commandHelp'};
function show(value){lastAction=value;const key=({visual_lab_open:'visualNotice',visual_image_verified:'visualImageVerified',visual_cycle_verified:'visualVerified',visual_lab_stopped:'autoStopped'})[value.state]||states[value.state]||'review';$('result').textContent=t(key);$('evidence').textContent=JSON.stringify(value,null,2);if(value.state.startsWith('visual_'))$('status').textContent=t(key);}
async function call(button,action){button.disabled=true;try{show(await action());}catch(e){show({state:'observation_unavailable',error:String(e.message).slice(0,160)});if(button.id.startsWith('visual-'))$('status').textContent=t('visualFailed');}finally{button.disabled=false;}}
$('visual-open').onclick=()=>call($('visual-open'),async()=>{const value=await window.workspace.visualOpen();document.body.classList.remove('tools-open');return value});$('visual-back').onclick=()=>call($('visual-back'),()=>window.workspace.visualBack());$('visual-inspect').onclick=()=>call($('visual-inspect'),()=>window.workspace.visualInspect());$('visual-run').onclick=()=>call($('visual-run'),async()=>{const value=await window.workspace.visualRun();$('status').textContent=t('visualVerified');return value});$('visual-stop').onclick=()=>call($('visual-stop'),()=>window.workspace.visualStop());
$('open').onclick=()=>call($('open'),()=>window.workspace.open());$('open-demo').onclick=()=>call($('open-demo'),()=>window.workspace.openDemo());$('observe').onclick=()=>call($('observe'),()=>window.workspace.observe());
$('capture').onclick=()=>call($('capture'),async()=>{const value=await window.workspace.capture();if(value.image){const img=document.createElement('img');img.src=value.image;img.className='captured';img.alt=t('capture');$('evidence').after(img);delete value.image;}return value;});
$('command-form').onsubmit=e=>{e.preventDefault();call(e.currentTarget.querySelector('button'),()=>window.workspace.command($('command').value,$('demo').checked));};
const visualLifecycleLabels={SIGNAL_APPROVED:'prepApproved',PREPARING:'working',READY:'touchPrepared',
 EXECUTION_REQUESTED:'visualRequested',PENDING_CONFIRMATION:'visualPending',ORDER_CONFIRMED:'visualOrderConfirmed',
 ORDER_REJECTED:'visualRejected',UNKNOWN:'UNKNOWN',BLOCKED:'prepBlocked',TRADE_CLOSED:'visualVerified'};
function renderState(state){current=state;document.body.classList.toggle('mock-on',state.visual_mode===true);if(state.labels&&state.preferences){labels=state.labels;document.documentElement.lang=state.preferences.language;document.documentElement.dir=state.preferences.language==='ar'?'rtl':'ltr';document.documentElement.dataset.theme=state.preferences.theme;document.querySelectorAll('[data-i18n]').forEach(n=>n.textContent=t(n.dataset.i18n));if(lastAction)show(lastAction);}
 const event=state.visual_mode&&state.visual_lifecycle?.at(-1);
 $('status').textContent=state.visual_mode?t('visualNotice')+(event?' · '+t(visualLifecycleLabels[event.state]):''):t(states[state.status]||'review');
 if(!state.visual_mode&&['load_failed','site_access_blocked'].includes(state.status)&&state.error)$('status').textContent+=' · '+state.error;
 $('navigation-warning').hidden=!state.navigationWarning;$('navigation-warning').textContent=state.navigationWarning?t('blocked'):'';if(state.error)$('result').textContent=t('review');}
window.workspace.onState(renderState);window.workspace.status().then(renderState);$('tools-toggle').onclick=async()=>{const open=!document.body.classList.contains('tools-open');await window.workspace.toolsOpen(open);document.body.classList.toggle('tools-open',open);};

$('pocket-open').onclick=()=>call($('pocket-open'),()=>window.workspace.openPocket());
$('open-radar').onclick=async()=>{
 const button=$('open-radar');
 button.disabled=true;
 try{await window.workspace.openRadar();}
 catch{$('status').textContent=t('opportunityFailed');}
 finally{button.disabled=false;}
};

// SmartTouch startup: use the exact same trusted action as a manual click on
// Chart Trade. It opens observation only; no account switch and no order click.
requestAnimationFrame(()=>$('open-demo').click());
