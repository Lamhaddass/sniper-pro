'use strict';
// Only visible public labels. Never balances, account fields, sockets or private app state.
function payoutDOM(diagnostic=false,durationOnly=false){
 const finish=(quote,reason)=>diagnostic?{quote,reason}:quote;
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!r.width||!r.height||r.bottom<0||r.right<0||r.top>innerHeight||r.left>innerWidth||s.visibility==='hidden'||s.display==='none'||Number(s.opacity)===0)return false;const root=e.getRootNode(),surface=root.elementFromPoint?root:document;const hit=surface.elementFromPoint(Math.max(0,Math.min(innerWidth-1,r.left+r.width/2)),Math.max(0,Math.min(innerHeight-1,r.top+r.height/2)));return !!hit&&(e===hit||e.contains(hit)||hit.contains(e))};
 const inputVisible=e=>{if(visible(e))return true;const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(r.width<2||r.height<2||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth||s.display==='none'||s.visibility!=='visible'||Number(s.opacity)!==1||/rgba\([^)]*,\s*0\s*\)/.test(s.color))return false;const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);if(!hit||hit===e||hit.contains(e)||e.contains(hit))return false;const overlay=getComputedStyle(hit);return !(hit.innerText||'').trim()&&!hit.querySelector('img,svg,canvas,input')&&overlay.backgroundImage==='none'&&/rgba\([^)]*,\s*0\s*\)/.test(overlay.backgroundColor)&&overlay.filter==='none'&&['none','normal'].includes(overlay.backdropFilter)&&['none','normal','""'].includes(getComputedStyle(hit,'::before').content)&&['none','normal','""'].includes(getComputedStyle(hit,'::after').content);};
 const roots=[document];for(let i=0;i<roots.length&&roots.length<30;i++)for(const e of roots[i].querySelectorAll('*'))if(e.tagName.includes('-')&&visible(e)&&e.shadowRoot)roots.push(e.shadowRoot);
 const all=selector=>roots.flatMap(root=>[...root.querySelectorAll(selector)]);
 if(all('input[type=password],input[autocomplete=one-time-code]').some(visible))return finish(null,'sensitive_form_visible');
 const selected=document.querySelector('#header-mobile-asset-btn');if(!selected||!visible(selected))return finish(null,'selected_label_unavailable');
 const label=(selected.innerText||'').trim().replace(/\s+/g,' '),m=label.match(/^([A-Z]{3})\s*\/\s*([A-Z]{3})(\s*\(OTC\))?\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%$/);if(!durationOnly&&!m)return finish(null,'selected_label_unrecognized');
 const bps=m?Math.round(Number(m[4].replace(',','.'))*100):null;if(!durationOnly&&(!Number.isInteger(bps)||bps<0||bps>10000))return finish(null,'payout_invalid');
 const durations=new Set(),timerLabel=/(?:^|\s)(?:Timer|Duration|Hora|Durée|Duração|المدة|الوقت|Время)(?=$|\s|:|\d)/i;
 const relativeLabel=/(?:^|\s)(?:Timer|Duration|Durée|Duração|المدة)(?=$|\s|:)/i;
 for(const e of all('*').filter(visible)){
  const r=e.getBoundingClientRect(),text=(e.innerText||'').replace(/\s+/g,' ').trim();if(r.width>420||r.height>300||text.length>220||!timerLabel.test(text))continue;
  const inputs=[...e.querySelectorAll('input')].filter(inputVisible),values=inputs.map(input=>input.value).filter(v=>/^\d{2}:\d{2}:\d{2}$/.test(v));
  if(relativeLabel.test(text)&&inputs.length===1&&/^\d{2}:\d{2}$/.test(inputs[0].value))values.push(inputs[0].value+':00');
  if(inputs.length===3&&inputs.every(input=>/^\d{1,2}$/.test(input.value))&&(text.match(/:/g)||[]).length===2)values.push(inputs.sort((a,b)=>a.getBoundingClientRect().x-b.getBoundingClientRect().x).map(input=>input.value.padStart(2,'0')).join(':'));
  const times=[...new Set([...(text.match(/\b\d{2}:\d{2}:\d{2}\b/g)||[]),...values])];if(times.length!==1)continue;
  const [h,min,s]=times[0].split(':').map(Number),duration=h*3600+min*60+s;if(min<60&&s<60&&(durationOnly?duration>0:[60,300].includes(duration)))durations.add(duration);
 }
 if(durationOnly)return durations.size===1?[...durations][0]:null;
 if(durations.size!==1)return finish(null,durations.size?'duration_ambiguous':'duration_unavailable');
 return finish({asset:m[1]+'/'+m[2]+(m[3]?' (OTC)':''),duration_seconds:[...durations][0],payout_bps:bps,basis:'visible_selected_asset_and_duration'},'observed');
}
module.exports={payoutDOM};
