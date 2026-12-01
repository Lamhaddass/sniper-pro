'use strict';
// Visible labels only. The optional details view describes a rendered picker;
// neither mode changes a selection, reads framework state, or opens a feed.
function pairCatalogDOM(details=false,payoutDuration=null,minimumPayoutBps=8000){
 const empty=reason=>details?{open:false,pairs:[],selectedAsset:null,scroll:null,categoryLabels:[],search_value:null,reason}:[];
 const parent=e=>e?.parentElement||e?.getRootNode?.().host||null;
 const inside=(e,p)=>{for(let n=e,i=0;n&&i++<40;n=parent(n))if(n===p)return true;return false;};
 function visible(e,rect){
  if(!e)return false;const r=rect||e.getBoundingClientRect();if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth+.5||r.bottom>innerHeight+.5)return false;
  for(let n=e,i=0;n&&i++<40;n=parent(n)){const s=getComputedStyle(n);if(s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse'||Number(s.opacity)===0||n.hidden||n.getAttribute('aria-hidden')==='true')return false;}
  const root=e.getRootNode(),surface=typeof root.elementFromPoint==='function'?root:document,hit=surface.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!hit&&inside(hit,e);
 }
 const visiblePanel=e=>{const r=e.getBoundingClientRect(),bottom=Math.min(r.bottom,innerHeight);
  return bottom-r.top>=80&&visible(e,{left:r.left,top:r.top,right:r.right,bottom,width:r.width,height:bottom-r.top});};
 const roots=[document];let inspected=0;
 for(let i=0;i<roots.length&&i<40;i++)for(const e of roots[i].querySelectorAll('*')){if(++inspected>25000)return empty('catalog_dom_limit');if(e.shadowRoot&&visible(e))roots.push(e.shadowRoot);}
 for(const root of roots)if([...root.querySelectorAll('input[type="password"],input[autocomplete="one-time-code"]')].some(e=>visible(e)))return empty('login_visible');
 const texts=[];let count=0;
 for(const root of roots){const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);while(walker.nextNode()){
  if(++count>25000)return empty('catalog_text_limit');const n=walker.currentNode,e=n.parentElement;if(!e||['SCRIPT','STYLE','NOSCRIPT','TEXTAREA'].includes(e.tagName))continue;
  const raw=n.textContent.replace(/\s+/g,' ').trim();if(!raw||raw.length>140)continue;
  const range=document.createRange();range.selectNodeContents(n);const r=range.getBoundingClientRect();if(!visible(e,r))continue;texts.push({el:e,text:raw});
 }}
 const parse=text=>{const m=text.replace(/[\u{1F1E6}-\u{1F1FF}]/gu,'').trim().match(/^([A-Z]{3})\s*\/\s*([A-Z]{3})(?:\s*\(?OTC\)?)?(?:\s*\d+(?:[.,]\d+)?\s*%)?$/);return m?{name:m[1]+'/'+m[2],otc:/OTC/.test(text)}:null;};
 const records=[];
 for(const item of texts){const parsed=parse(item.text);if(parsed)records.push({...item,...parsed});}
 // Some rendered rows split EUR/USD and OTC into separate spans. Associate the
 // marker only inside a compact row with exactly one visible pair identity.
 for(const row of records){if(row.otc)continue;for(let p=parent(row.el),i=0;p&&i++<5;p=parent(p)){
  const r=p.getBoundingClientRect();if(r.height>110||r.width>innerWidth+.5)break;
  const names=new Set(records.filter(other=>inside(other.el,p)).map(other=>other.name));if(names.size!==1)break;
  if(texts.some(other=>inside(other.el,p)&&/^(?:\(\s*)?OTC(?:\s*\))?$/.test(other.text))){row.otc=true;break;}
 }}
 const names=rows=>[...new Set(rows.map(row=>row.name+(row.otc?' (OTC)':'')))].slice(0,500);
 const pairs=names(records);if(!details)return pairs;
 let selectedAsset=null;for(const root of roots){const selected=root.querySelector('#header-mobile-asset-btn');if(selected&&visible(selected)){const rows=records.filter(row=>inside(row.el,selected));if(names(rows).length===1)selectedAsset=names(rows)[0];}}
 const searches=[];for(const root of roots)for(const e of root.querySelectorAll('input')){if(!visible(e)||e.type==='password')continue;const label=[e.type==='search'?'search':'',e.getAttribute('placeholder'),e.getAttribute('aria-label')].filter(Boolean).join(' ');if(/search|buscar|recherch|pesquis|suchen|cerca|بحث|поиск/i.test(label))searches.push(e);}
 const semantic=[];for(const root of roots)for(const e of root.querySelectorAll('[role="dialog"],[role="listbox"],[role="menu"]'))if(visible(e))semantic.push(e);
 const candidates=new Set(semantic);
 for(const search of searches)for(let p=parent(search),i=0;p&&i++<12;p=parent(p)){if(['BODY','HTML'].includes(p.tagName))break;const r=p.getBoundingClientRect();if(r.width>=200&&r.height>=100&&r.width*r.height<innerWidth*innerHeight*1.5&&(records.filter(row=>inside(row.el,p)).length>=2||search.value.trim()&&/select trade pair|trade pair|أزواج|divisa|paire/i.test((p.innerText||'').slice(0,200))))candidates.add(p);}
 const ranked=[...candidates].filter(p=>{const r=p.getBoundingClientRect();return visiblePanel(p)&&r.width>=180&&r.height>=80&&(records.some(row=>inside(row.el,p))||searches.some(s=>inside(s,p)));}).map(el=>({el,area:el.getBoundingClientRect().width*el.getBoundingClientRect().height})).sort((a,b)=>a.area-b.area);
 const panel=ranked[0]?.el||null;
 if(!panel)return {open:false,pairs,selectedAsset,scroll:null,categoryLabels:[],search_value:null,reason:'picker_not_visible'};
 if(ranked.some(other=>!inside(other.el,panel)&&!inside(panel,other.el)))return {open:false,pairs,selectedAsset,scroll:null,categoryLabels:[],search_value:null,reason:'picker_ambiguous'};
 const panelRecords=records.filter(row=>inside(row.el,panel));
 const scrolls=[];for(const root of roots)for(const el of root.querySelectorAll('*')){if(!inside(el,panel)||!visible(el)||el.clientHeight<50||el.scrollHeight<=el.clientHeight+1)continue;const style=getComputedStyle(el);if(!/auto|scroll/.test(style.overflowY))continue;const n=panelRecords.filter(row=>inside(row.el,el)).length;if(n)scrolls.push({el,n});}
 scrolls.sort((a,b)=>b.n-a.n||a.el.clientHeight-b.el.clientHeight);const target=scrolls[0]?.el;let scroll=null;
 if(target){const r=target.getBoundingClientRect();scroll={x:r.x,y:r.y,width:r.width,height:r.height,scroll_top:target.scrollTop,scroll_height:target.scrollHeight,client_height:target.clientHeight,at_end:target.scrollTop+target.clientHeight>=target.scrollHeight-2};}
 const categoryLabels=[];for(const root of roots)for(const el of root.querySelectorAll('button,[role="tab"]')){if(!inside(el,panel)||!visible(el))continue;const label=texts.filter(row=>inside(row.el,el)).map(row=>row.text).join(' ').trim();if(label&&label.length<65&&/currenc|forex|divis|devis|moeda|w.hrung|valut|عملات|валют|crypto|stock|commod/i.test(label)){const r=el.getBoundingClientRect();categoryLabels.push({label,selected:el.getAttribute('aria-selected')==='true'||el.getAttribute('aria-pressed')==='true',x:r.x,y:r.y,width:r.width,height:r.height});}}
 const search=searches.find(s=>inside(s,panel));
 const result={open:true,pairs:names(panelRecords),selectedAsset,scroll,categoryLabels:categoryLabels.slice(0,20),search_value:search?String(search.value).slice(0,120):null,reason:'visible_picker_labels_only'};
 if([60,300].includes(payoutDuration)){
  const payouts=new Map();
  for(const row of panelRecords){
   for(let p=row.el;p&&inside(p,panel);p=parent(p)){
    if(p.getBoundingClientRect().height>110||panelRecords.filter(other=>inside(other.el,p)).length>1)break;
    const payoutText=texts.filter(cell=>inside(cell.el,p)).map(cell=>cell.text).join(' ');
    const rates=[...payoutText.matchAll(/(?<![+−\-\d.,])((?:100|\d{1,2})(?:[.,]\d{1,2})?)\s*%/g)];
    if(rates.length!==2)continue;
    const bps=Math.round(parseFloat(rates[payoutDuration===60?0:1][1].replace(',','.'))*100);
    const name=row.name+(row.otc?' (OTC)':'');
    payouts.set(name,Math.min(payouts.get(name)??bps,bps));
    break;
   }
  }
  result.payoutCandidates=[...payouts].filter(([,bps])=>bps>=minimumPayoutBps).sort((a,b)=>b[1]-a[1]).map(([name])=>name);
  result.payoutBelowMinimum=[...payouts].filter(([,bps])=>bps<minimumPayoutBps).map(([name])=>name);
 }
 return result;
}
// Alias stays self-contained when serialized with `.toString()`. Invoke with true.
const pairMenuDOM=pairCatalogDOM;
module.exports={pairCatalogDOM,pairMenuDOM};
