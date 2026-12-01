'use strict';

// Stringified into the broker view. Read rendered values from the open Trades sidebar.
function tradeObservationDOM(){
 const normalize=text=>String(text||'').replace(/\s+/g,' ').trim();
 const heading=/^(?:Trades|Operations|Operaciones|Opérations|Operações|Geschäfte|Operazioni|الصفقات|العمليات)$/iu;
 const pair=/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/;
 const duration=/^\d{2,3}:[0-5]\d:[0-5]\d$/;
 const money=/^(?:[+-]?(?:\d{1,3}(?:[ ,.]\d{3})+|\d{1,9})(?:[.,]\d{1,2})?\s?(?:[$€£]|USD|EUR|GBP)|[$€£]\s?[+-]?\d{1,9}(?:[.,]\d{1,2})?)$/;
 const uuid=/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/i;
 const closedAt=/\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?\b/;
 const empty=state=>({state,rows:[]});

 function visible(el,scope){
  if(!el||el.closest('[hidden],[aria-hidden=true]'))return false;
  const r=el.getBoundingClientRect();
  if(r.width<=0||r.height<=0)return false;
  let left=Math.max(r.left,0),right=Math.min(r.right,innerWidth),top=Math.max(r.top,0),bottom=Math.min(r.bottom,innerHeight);
  for(let n=el;n;n=n.parentElement){
   const style=getComputedStyle(n);
   if(style.display==='none'||style.visibility!=='visible'||Number(style.opacity)===0)return false;
   if(n!==el){
    const clip=n.getBoundingClientRect();
    if(style.overflowX!=='visible'||n===scope){left=Math.max(left,clip.left);right=Math.min(right,clip.right);}
    if(style.overflowY!=='visible'||n===scope){top=Math.max(top,clip.top);bottom=Math.min(bottom,clip.bottom);}
   }
   if(n===scope)break;
  }
  if(right<=left||bottom<=top)return false;
  const hit=document.elementFromPoint((left+right)/2,(top+bottom)/2);
  return Boolean(hit&&(el.contains(hit)||(scope.contains(hit)&&hit.contains(el))));
 }

 function visibleLeaves(scope){
  return [...scope.querySelectorAll('*')].slice(0,2200)
   .filter(el=>el.tagName!=='SCRIPT'&&el.tagName!=='STYLE')
   .map(el=>({el,text:normalize([...el.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join(' '))}))
   .filter(item=>item.text.length>0&&item.text.length<=140&&visible(item.el,scope));
 }

 const sidebars=[...document.querySelectorAll('aside,[role=complementary]')].slice(0,12);
 const panels=sidebars.filter(sidebar=>visible(sidebar,sidebar)&&visibleLeaves(sidebar).some(item=>heading.test(item.text)));
 if(panels.length!==1)return empty(panels.length?'unverified':'panel_closed');
 const panel=panels[0],leaves=visibleLeaves(panel);
 const rowElements=new Set(),rows=[];
 for(const field of leaves.filter(item=>pair.test(item.text))){
  let summary=null,values=null;
  for(let node=field.el.parentElement,depth=0;node&&node!==panel&&depth<8;node=node.parentElement,depth++){
   const matching=leaves.filter(item=>node.contains(item.el));
   if(matching.filter(item=>pair.test(item.text)).length!==1)break;
   const times=matching.filter(item=>duration.test(item.text)),amounts=matching.filter(item=>money.test(item.text));
   if(times.length===1&&amounts.length===2){
    summary=node;values={asset:field.text,duration:times[0].text,stake:amounts[0].text,shown_amount:amounts[1].text};break;
   }
  }
  if(!summary||rowElements.has(summary))continue;
  rowElements.add(summary);
  let id=null,closeTime=null;
  for(let node=summary,depth=0;node&&node!==panel&&depth<5;node=node.parentElement,depth++){
   const matching=leaves.filter(item=>node.contains(item.el));
   // Two durations may belong to one expanded row, but a second summary stops association.
   if(matching.filter(item=>money.test(item.text)).length>2)break;
   const ids=new Set(),closes=new Set();
   for(const detail of node.querySelectorAll('li,[role=listitem]')){
    if(!visible(detail,panel))continue;
    const value=normalize(detail.innerText);
    if(/^ID\s*:/i.test(value)){const result=value.match(uuid);if(result)ids.add(result[0].toLowerCase());}
    if(/^(?:Close\s*Time|Hora de cierre|Heure de clôture|Hora de fecho|Horário de fechamento|Schließzeit|Orario di chiusura|وقت الإغلاق)\s*:/iu.test(value)){
     const result=value.match(closedAt);if(result)closes.add(result[0]);
    }
   }
   if(ids.size===1&&closes.size===1){id=[...ids][0];closeTime=[...closes][0];break;}
  }
  rows.push({...values,trade_id:id,closed_at:closeTime});
  if(rows.length===15)break;
 }
 return rows.length?{state:'observed',rows}:empty('no_visible_rows');
}

module.exports={tradeObservationDOM};
