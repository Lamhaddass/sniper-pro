'use strict';
// Restricted to rendered timeframe and timer fields, never trading buttons.
function durationDOM(action,seconds){
 const u=new URL(location.href),hosts=['quotex.com','www.quotex.com','qxbroker.com','www.qxbroker.com'];
 const periodLabels={5:'5s',10:'10s',15:'15s',30:'30s',60:'1m',120:'2m',180:'3m',300:'5m',600:'10m',900:'15m',1800:'30m',3600:'1h',14400:'4h',86400:'1d'};
 const chartAction=['menu','open','select'].includes(action);
 if(u.protocol!=='https:'||!hosts.includes(u.hostname)||u.username||u.password||u.search||u.hash||!/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(u.pathname)||!['inspect','menu','open','select','expiry','expiry-target','expiry-open','expiry-select'].includes(action)||
    !Number.isInteger(seconds)||(chartAction?!periodLabels[seconds]:![60,300].includes(seconds)))return {state:'unavailable'};
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight||s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0)return false;const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!hit&&(e===hit||e.contains(hit));};
 if([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code],[role=dialog]')].some(visible))return {state:'unavailable'};
 const graph=document.querySelector('#graph'),main=graph?.closest('main');if(!graph||!main)return {state:'unavailable'};
 const timerLabel=/(?:^|\s)(?:Timer|Duration|Durée|Duração|المدة)(?:$|\s|:)/i;
 const timerAncestor=e=>{for(let p=e.parentElement,i=0;p&&i<6;p=p.parentElement,i++){const r=p.getBoundingClientRect(),text=(p.innerText||'').trim().replace(/\s+/g,' ');if(r.width<=420&&r.height<=250&&visible(p)&&timerLabel.test(text)&&!/Investment|Inversión|المبلغ/i.test(text))return p;}return null;};
 const orderControl='#trade-button-up,#trade-button-down,[type=submit],a';
 const visiblyRendered=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight&&s.visibility==='visible'&&s.display!=='none'&&Number(s.opacity)>0;};
 const timers=[...main.querySelectorAll('input')].filter(e=>/^\d{2}:\d{2}(?::\d{2})?$/.test(e.value)&&visiblyRendered(e)&&timerAncestor(e));
 const timer=timers.length===1?timers[0]:null;
 const [hours,minutes,secs=0]=(timer?.value||'').split(':').map(Number);
 const frame=timer&&timerAncestor(timer);
 const timerRect=frame?.getBoundingClientRect();
 let target=null;
 if(timerRect){
  // The visible right-hand part of the Timer opens its picker, including when the input is disabled.
  const x=Math.round(timerRect.left+timerRect.width*.76),y=Math.round(timerRect.top+timerRect.height/2);
  const hit=document.elementFromPoint(x,y);
  if(hit&&frame.contains(hit)&&!hit.closest(orderControl))target={x,y};
 }
 const expiry=timer&&(visible(timer)||target)&&minutes<60&&secs<60?hours*3600+minutes*60+secs:null;
 const editable=!!timer&&!timer.disabled&&!timer.readOnly&&visible(timer);
 const picker=!editable&&expiry>0&&!!target;
 if(action==='inspect'){
  const headers=[...document.querySelectorAll('#header-mobile-asset-btn')].filter(visible);
  const label=headers.length===1?(headers[0].innerText||'').trim().replace(/\s+/g,' '):'';
  // The display name can be a currency pair or an instrument such as Axie Infinity.
  const asset=label.match(/^(.{1,80}?)\s*\d{1,3}(?:[.,]\d{1,2})?\s*%$/)?.[1]?.trim()||null;
  return {state:'observed',asset,expiry,expiry_editable:editable,...(picker&&{expiry_picker:true})};
 }
 if(action==='expiry'){
  if(!editable)return {state:'expiry_locked'};
  const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;if(!setter)return {state:'unavailable'};
  const duration=seconds===60?'00:01':'00:05';
  setter.call(timer,timer.value.length===5?duration:duration+':00');timer.dispatchEvent(new Event('input',{bubbles:true}));timer.dispatchEvent(new Event('change',{bubbles:true}));timer.blur();return {state:'written'};
 }
 if(action==='expiry-target'||action==='expiry-open'||action==='expiry-select'){
  if(!picker)return {state:'unavailable'};
  const expected=seconds===60?'01:00':'05:00';
  const presets=['01:00','02:00','05:00','10:00'];
  const records=[];
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  let count=0;
  while(walker.nextNode()){
   if(++count>15000)return {state:'unavailable'};
   const node=walker.currentNode,el=node.parentElement,text=node.textContent.trim().toUpperCase();
   if(el&&(text==='TIMER'||text==='TIME'||presets.includes(text))&&visible(el))records.push({el,text});
  }
  const menus=new Set();
  for(const row of records.filter(x=>x.text===expected)){
   for(let p=row.el.parentElement,i=0;p&&p!==document.body&&i++<7;p=p.parentElement){
    const r=p.getBoundingClientRect();
    if(r.width>440||r.height>620)break;
    if(p.contains(frame)||graph.contains(p)||!visible(p))continue;
    if(r.right<timerRect.left-320||r.left>timerRect.right+80||r.bottom<timerRect.top-220||r.top>timerRect.bottom+220)continue;
    const labels=records.filter(x=>p.contains(x.el));
    if(['TIMER','TIME',...presets].every(text=>labels.filter(x=>x.text===text).length===1)){
     menus.add(p);
     break;
    }
   }
  }
  if(menus.size>1)return {state:'unavailable'};
  const menu=[...menus][0];
  if(action==='expiry-target')return menu?{state:'picker_open'}:{state:'timer_target',...target};
  if(action==='expiry-open'){
   if(menu)return {state:'picker_open'};
   const hit=document.elementFromPoint(target.x,target.y);
   if(!hit||!frame.contains(hit)||hit.closest(orderControl))return {state:'unavailable'};
   hit.click();
   return {state:'opened'};
  }
  if(!menu)return {state:'unavailable'};
  const entry=text=>records.find(x=>x.text===text&&menu.contains(x.el)).el;
  const selected=el=>{
   for(let p=el;p&&p!==menu;p=p.parentElement){
    if(p.matches('[aria-selected="true"],[aria-pressed="true"],[data-state="active"],.active,.selected'))return true;
   }
   return false;
  };
  if(selected(entry('TIME')))return {state:'unavailable'};
  const option=entry(expected);
  if(option.closest(orderControl))return {state:'unavailable'};
  option.click();
  return {state:'clicked'};
 }
 const records=[];const walker=document.createTreeWalker(main,NodeFilter.SHOW_TEXT);let count=0;while(walker.nextNode()){
  if(++count>15000)return {state:'unavailable'};const n=walker.currentNode,e=n.parentElement,text=n.textContent.trim();if(e&&/^(?:5s|10s|15s|30s|1m|2m|3m|5m|10m|15m|30m|1h|4h|1d)$/.test(text)&&visible(e))records.push({el:e,text});
 }
 const containers=new Set();for(const row of records)for(let p=row.el.parentElement,i=0;p&&p!==main&&i++<7;p=p.parentElement){const r=p.getBoundingClientRect();if(r.width>600||r.height>600)break;const labels=new Set(records.filter(x=>p.contains(x.el)).map(x=>x.text));if(labels.has('1m')&&labels.has('5m')&&labels.size>=4){containers.add(p);break;}}
 const candidates=[...containers].filter(x=>![...containers].some(y=>x!==y&&x.contains(y)));if(candidates.length>1)return {state:'unavailable'};const menu=candidates[0];
 if(action==='menu')return {state:menu?'open':'closed'};
 if(action==='select'){if(!menu)return {state:'unavailable'};const targets=records.filter(x=>menu.contains(x.el)&&x.text===periodLabels[seconds]);if(targets.length!==1)return {state:'unavailable'};targets[0].el.click();return {state:'clicked'};}
 if(menu)return {state:'open'};
 const rulers=[...main.querySelectorAll('svg.icon-chart-ruler')].filter(visible);
 const rulerLabel=new Set();
 for(const svg of rulers)for(let row=svg.parentElement,i=0;row&&i<3;i++,row=row.parentElement){
  if(row.getBoundingClientRect().width>240)break;
  const matches=records.filter(record=>row.contains(record.el)&&!record.el.closest(orderControl));
  if(matches.length===1){rulerLabel.add(matches[0].el);break;}
 }
 if(rulerLabel.size===1){[...rulerLabel][0].click();return {state:'opened'};}
 if(rulerLabel.size>1)return {state:'unavailable'};
 const buttons=records.filter(x=>!graph.contains(x.el));if(buttons.length===1){buttons[0].el.click();return {state:'opened'};}
 const toggles=[...main.querySelectorAll('svg.icon-ellipsis')].filter(e=>visible(e)&&!graph.contains(e)).map(e=>e.parentElement).filter(e=>e&&visible(e));
 if(toggles.length!==1)return {state:'unavailable'};toggles[0].click();return {state:'opened'};
}
module.exports={durationDOM};
