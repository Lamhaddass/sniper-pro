'use strict';
// Restricted to visible currency-picker controls. No trade buttons or orders.
function pairSwitchDOM(action,asset,duration,previousSearch,minimumPayoutBps=8000){
 const u=new URL(location.href),hosts=['quotex.com','www.quotex.com','qxbroker.com','www.qxbroker.com'];
 if(u.protocol!=='https:'||!hosts.includes(u.hostname)||u.username||u.password||u.search||u.hash||!/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(u.pathname)||!['search','select','select_visible','observe_pair'].includes(action)||!/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/.test(asset))return {state:'unavailable',reason:'page_or_asset'};
 const parent=e=>e?.parentElement||e?.getRootNode?.().host||null;
 const inside=(e,p)=>{for(let n=e,i=0;n&&i++<40;n=parent(n))if(n===p)return true;return false;};
 const visible=(e,rect)=>{const r=rect||e.getBoundingClientRect(),s=getComputedStyle(e);if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight||s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0)return false;const root=e.getRootNode(),surface=typeof root.elementFromPoint==='function'?root:document,hit=surface.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!hit&&inside(hit,e);};
 const roots=[document];let count=0;for(let i=0;i<roots.length&&i<40;i++)for(const e of roots[i].querySelectorAll('*')){if(++count>25000)return {state:'unavailable',reason:'dom_limit'};if(e.shadowRoot&&visible(e))roots.push(e.shadowRoot);}
 const all=selector=>roots.flatMap(root=>[...root.querySelectorAll(selector)]);
 if(all('input[type=password],input[autocomplete=one-time-code]').some(visible))return {state:'unavailable',reason:'sensitive_field_visible'};
 const records=[];let textCount=0;for(const root of roots){const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);while(walker.nextNode()){
  if(++textCount>25000)return {state:'unavailable',reason:'text_limit'};const node=walker.currentNode,e=node.parentElement,text=node.textContent.replace(/\s+/g,' ').trim();if(!e||!text||text.length>140)continue;
  const range=document.createRange();range.selectNodeContents(node);if(!visible(e,range.getBoundingClientRect()))continue;
  const m=text.replace(/[\u{1F1E6}-\u{1F1FF}]/gu,'').trim().match(/^([A-Z]{3})\s*\/\s*([A-Z]{3})(?:\s*\(?OTC\)?)?(?:\s*\d+(?:[.,]\d+)?\s*%)?$/);if(m)records.push({el:e,name:m[1]+'/'+m[2],otc:/OTC/.test(text)});
 }}
 for(const row of records){if(row.otc)continue;for(let p=parent(row.el),i=0;p&&i++<5;p=parent(p)){const r=p.getBoundingClientRect();if(r.height>110||r.width>innerWidth+.5)break;const names=new Set(records.filter(other=>inside(other.el,p)).map(other=>other.name));if(names.size!==1)break;if(/\bOTC\b/.test(p.innerText||'')){row.otc=true;break;}}}
 const dialogs=all('[role=dialog],dialog').filter(e=>visible(e)&&/select trade pair|trade pair|currency|currenc|أزواج|زوج|paire|divisa|par de/i.test((e.innerText||e.textContent||'').slice(0,500)));
 if(dialogs.length>1)return {state:'ambiguous'};
 const searches=all('input').filter(e=>visible(e)&&!e.disabled&&!e.readOnly&&/search|buscar|recherch|pesquis|suchen|cerca|بحث|поиск/i.test([e.type==='search'?'search':'',e.placeholder,e.getAttribute('aria-label')].join(' ')));
 if(searches.length!==1)return {state:'ambiguous'};const field=searches[0];let panel=dialogs[0]||null;
 if(!panel){for(let p=parent(field),i=0;p&&i++<12;p=parent(p)){if(['BODY','HTML'].includes(p.tagName))break;const r=p.getBoundingClientRect();if(r.width>=200&&r.height>=100&&r.width*r.height<innerWidth*innerHeight*.9&&records.some(e=>inside(e.el,p))){panel=p;break;}}}
 // Some pickers render search and rows in sibling roots. The caller has already
 // verified the visible picker; require a unique search and visible pair labels.
 if(panel&&!inside(field,panel))return {state:'unavailable',reason:'picker_not_found'};
 if(!panel&&!records.length)return {state:'unavailable',reason:'no_visible_pairs'};
 if(action==='search'){
  if(field.value.trim() && field.value.trim()!==previousSearch)return {state:'interrupted'};
  const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;if(!setter)return {state:'unavailable'};setter.call(field,asset.replace(' (OTC)',''));field.dispatchEvent(new Event('input',{bubbles:true}));return {state:'searching'};
 }
 const direct=action==='select_visible';
 if(field.value.trim()!==(direct?'':asset.replace(' (OTC)','')))return {state:'interrupted'};
 if(direct&&!panel)return {state:'unavailable',reason:'picker_not_found'};
 // Virtualized Quotex rows can live in a portal sibling of the dialog. The
 // unique visible search field proves the picker context; the row itself is
 // still required to match the exact pair, OTC marker and duration payout.
 let rows=records.filter(r=>(!direct||inside(r.el,panel))&&r.name===asset.slice(0,7)&&r.otc===asset.endsWith(' (OTC)'));
 // Some desktop picker builds render the pair name as several nested spans, so
 // no individual text node contains the full identity. Fall back to the
 // smallest compact visible row that contains exactly the requested pair.
 if(!rows.length){
  const wanted=asset.slice(0,7),wantedOtc=asset.endsWith(' (OTC)'),compact=[];
  for(const el of all('button,[role=option],[role=button],li,[data-asset],div')){
   if(!visible(el)||direct&&!inside(el,panel))continue;const rect=el.getBoundingClientRect(),text=(el.innerText||'').replace(/\s+/g,' ').trim();
   if(rect.height<20||rect.height>140||text.length>320)continue;
   const identities=[...text.replace(/[\u{1F1E6}-\u{1F1FF}]/gu,'').matchAll(/\b([A-Z]{3})\s*\/\s*([A-Z]{3})\b/g)].map(m=>m[1]+'/'+m[2]);
   if(new Set(identities).size!==1||identities[0]!==wanted||/\bOTC\b/.test(text)!==wantedOtc)continue;
   const rates=[...text.matchAll(/(?<![-\d.,])(?:100|\d{1,2})(?:[.,]\d{1,2})?\s*%/g)];
   if(rates.length>=2)compact.push({el,name:wanted,otc:wantedOtc,area:rect.width*rect.height});
  }
  compact.sort((a,b)=>a.area-b.area);if(compact.length)rows=[compact[0]];
 }
 if(rows.length!==1)return {state:rows.length?'ambiguous':'not_found'};
 // The picker lists 1-minute and 5-minute payouts in separate columns.

 let quotes=null;
 for(let p=rows[0].el;p && !['BODY','HTML'].includes(p.tagName);p=parent(p)){
  if(p.getBoundingClientRect().height>110||direct&&!inside(p,panel))break;
  if(records.filter(row=>inside(row.el,p)).length>1)break;
  const cells=[...p.querySelectorAll('*')].filter(el=>!el.children.length&&visible(el));
  let rates=cells.map(el=>(el.innerText || '').trim()).filter(t=>/^(?:100|\d{1,2})(?:[.,]\d{1,2})?\s*%$/.test(t));
  if(rates.length<2)rates=[...(p.innerText||'').matchAll(/(?<![+−\-\d.,])((?:100|\d{1,2})(?:[.,]\d{1,2})?)\s*%/g)].map(m=>m[1]+'%');
  if(rates.length===2){quotes=rates.map(t=>Number(t.replace('%','').replace(',','.')));break;}
 }
 if(action!=='observe_pair'&&(!quotes||![60,300].includes(duration)||
    !Number.isInteger(minimumPayoutBps)||minimumPayoutBps<7001||minimumPayoutBps>10000||
    Math.round(quotes[duration===60?0:1]*100)<minimumPayoutBps))return {state:'unavailable',reason:'payout_unverified_or_low'};
 const target=rows[0].el;
 target.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
 target.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,cancelable:true}));
 target.click();return {state:'clicked'};
}
module.exports={pairSwitchDOM};
