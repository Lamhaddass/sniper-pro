'use strict';
// Read visible DOM (including open web-component roots); export enums, never amounts or credentials.
function chartContextDOM(radar=false){
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!(r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0&&r.bottom>0&&r.right>0&&r.top<innerHeight&&r.left<innerWidth))return false;const root=e.getRootNode();const surface=root.elementFromPoint?root:document;const hit=surface.elementFromPoint(Math.max(0,Math.min(innerWidth-1,r.left+r.width/2)),Math.max(0,Math.min(innerHeight-1,r.top+r.height/2)));return !!hit&&(e.contains(hit)||hit.contains(e))};
 const empty={state:'unavailable',asset:null,otc:null,step_seconds:null,account_mode:'unknown',page_origin:null};
 if([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code]')].some(visible))return empty;
 const headers=[...document.querySelectorAll('header')].filter(visible);
 if(!headers.length||!document.querySelector('#graph'))return empty;
 const label=e=>(e.innerText||e.textContent||'').trim().replace(/\s+/g,' ');
 const selected=document.querySelector('#header-mobile-asset-btn');
 const graph=document.querySelector('#graph'),main=graph.closest('main');
 const pattern=/^([A-Z]{2,12}\/[A-Z]{2,12})(\s*\(OTC\))?(?:\s*\d+(?:\.\d+)?\s*%)?$/;
 let candidates=selected&&visible(selected)?[selected]:null;
 if(radar&&!candidates&&main){
  const buy=main.querySelector('#trade-button-up'),sell=main.querySelector('#trade-button-down');
  if(buy&&sell){
   for(let p=buy.parentElement;p&&p!==main;p=p.parentElement){
    if(p.contains(graph)||p.getBoundingClientRect().width>480)break;
    if(!p.contains(sell))continue;
    const labels=[...p.querySelectorAll('span,div,[title]')].filter(e=>visible(e)&&pattern.test(label(e)));
    if(labels.length){candidates=labels;break;}
   }
  }
 }
 candidates??=[...headers.flatMap(e=>[...e.querySelectorAll('span,div')]),...document.querySelectorAll('main [title]')].filter(visible);
 const assets=new Map();
 for(const e of candidates){const match=label(e).match(pattern);if(match)assets.set(match[1]+(match[2]?' OTC':''),{asset:match[1],otc:!!match[2]})}
 const asset=assets.size===1?[...assets.values()][0]:{asset:null,otc:null};
 const roots=[document.body];
 // Quotex's displayed account badge lives in qx-usermenu-trigger's open shadow
 // DOM. This is rendered UI only; never inspect custom-element private state.
 for(let i=0;i<roots.length&&roots.length<30;i++)for(const e of roots[i].querySelectorAll('*'))if(e.tagName.startsWith('QX-')&&e.shadowRoot&&visible(e))roots.push(e.shadowRoot);
 const labels=[];
 for(const root of roots){const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);while(walker.nextNode()){const n=walker.currentNode;if(n.parentElement&&visible(n.parentElement))labels.push(n.textContent.trim().replace(/\s+/g,' '))}}
 for(const root of roots)for(const e of root.querySelectorAll('header *,qx-usermenu-trigger *,span,b,strong'))if(visible(e))for(const pseudo of ['::before','::after']){const text=getComputedStyle(e,pseudo).content.replace(/^["']|["']$/g,'').trim();if(/^(?:DEMO|REAL|LIVE|DEMO ACCOUNT|REAL ACCOUNT|CUENTA DEMO|CUENTA REAL)$/i.test(text))labels.push(text)}
 const demo=labels.some(v=>/^(?:DEMO|DEMO ACCOUNT|CUENTA DEMO|حساب تجريبي)(?:$|\s*[$€£])/i.test(v));
 const real=labels.some(v=>/^(?:REAL|LIVE|REAL ACCOUNT|CUENTA REAL|EN DIRECTO|EN VIVO|حساب حقيقي)(?:$|\s*[$€£])/i.test(v));
 const mode=demo&&!real?'demo':real&&!demo?'real':'unknown';
 const intervals=new Set();
 for(const svg of main?.querySelectorAll('svg.icon-chart-ruler')||[]){let row=svg.parentElement?.parentElement;for(let depth=0;row&&row!==main&&depth<4;depth++,row=row.parentElement){const found=[...row.children].map(e=>(e.textContent||'').trim()).filter(text=>/^\d{1,2}[smhd]$/.test(text));if(found.length){for(const text of found)intervals.add(text);break}}}
 const seconds=text=>{const m=text.match(/^(\d+)([smhd])$/);return Number(m[1])*({s:1,m:60,h:3600,d:86400}[m[2]])};
 return {state:'observed',...asset,step_seconds:intervals.size===1?seconds([...intervals][0]):null,account_mode:mode,page_origin:location.origin};
}
module.exports={chartContextDOM};
