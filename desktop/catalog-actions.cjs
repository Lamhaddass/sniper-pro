'use strict';
// Only the visible asset picker: no asset selection, account controls or orders.
function catalogActionDOM(action,scroll=null,restoreOwner=false){
 const hosts=['quotex.com','www.quotex.com','qxbroker.com','www.qxbroker.com'],url=new URL(location.href);if(location.protocol!=='https:'||!hosts.includes(location.hostname)||url.username||url.password||url.search||url.hash||url.port&&url.port!=='443'||!/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(location.pathname)||!['open','currencies','top','next','close','auto_open','auto_close','auto_recover','auto_active','auto_release'].includes(action))return false;
 const ownershipKey='__sniperChartPairPicker',manualKey='__sniperChartPickerUserInput';
 const claim=openedAt=>{
  const inputEvents=['pointerdown','click','keydown','wheel'];
  const release=()=>{for(const event of inputEvents)document.removeEventListener(event,onInput,true);delete globalThis[ownershipKey];};
  const onInput=event=>{if(event.isTrusted){globalThis[manualKey]=true;release();}};
  const value={url:url.href,openedAt,seenAt:null,lastClose:0,release};
  globalThis[ownershipKey]=value;
  for(const event of inputEvents)document.addEventListener(event,onInput,true);
  return value;
 };
 let lease=globalThis[ownershipKey];
 if(action==='auto_recover'&&!lease&&restoreOwner===true&&!globalThis[manualKey]){
  lease=claim(Date.now()-15000);
 }
 if(action==='auto_release'){lease?.release();return true;}
 if(['auto_close','auto_recover','auto_active'].includes(action)&&!lease)return action==='auto_recover'?'clear':false;
 if(lease&&lease.url!==url.href){lease.release();return action==='auto_recover'?'clear':false;}
 const parent=e=>e?.parentElement||e?.getRootNode?.().host||null;
 const inside=(e,p)=>{for(let n=e,i=0;n&&i++<40;n=parent(n))if(n===p)return true;return false;};
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth+1||r.bottom>innerHeight+1||s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0)return false;const root=e.getRootNode(),surface=root.elementFromPoint?root:document,hit=surface.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!hit&&inside(hit,e);};
 const visiblePanel=e=>{const r=e.getBoundingClientRect(),bottom=Math.min(r.bottom,innerHeight);if(r.left<0||r.top<0||r.right>innerWidth+1||bottom-r.top<80)return false;const s=getComputedStyle(e);if(s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0||e.hidden)return false;const hit=document.elementFromPoint(r.left+r.width/2,r.top+(bottom-r.top)/2);return !!hit&&inside(hit,e);};
 const roots=[document];let count=0;for(let i=0;i<roots.length&&i<40;i++)for(const e of roots[i].querySelectorAll('*')){if(++count>25000)return false;if(e.shadowRoot&&visible(e))roots.push(e.shadowRoot);}
 const all=selector=>roots.flatMap(root=>[...root.querySelectorAll(selector)]),label=e=>(e.innerText||e.textContent||e.getAttribute('aria-label')||'').trim().replace(/\s+/g,' ');
 if(all('input[type=password],input[autocomplete=one-time-code]').some(visible)){
  if(action==='auto_recover'){lease.release();return 'clear';}
  return false;
 }
 const dialogs=all('[role=dialog],dialog').filter(e=>visiblePanel(e)&&/select trade pair|trade pair|currency|currenc|أزواج|زوج|paire|divisa|par de/i.test(label(e).slice(0,500)));
 const dialog=dialogs.length===1?dialogs[0]:null;
 if(dialogs.length>1){
  if(action==='auto_recover'&&Date.now()-lease.openedAt>=15000){lease.release();return 'clear';}
  return false;
 }
 const searches=all('input').filter(e=>visible(e)&&/search|buscar|recherch|pesquis|suchen|cerca|بحث|поиск/i.test([e.type==='search'?'search':'',e.placeholder,e.getAttribute('aria-label')].join(' ')));
 const isPairPanel=e=>visiblePanel(e)&&/select trade pair|trade pair|currenc|أزواج|زوج|paire|divisa|par de/i.test(label(e).slice(0,260));
 const panels=new Set();
 if(dialog)panels.add(dialog);
 else for(const search of searches){
  for(let p=parent(search),i=0;p&&i++<12;p=parent(p)){
   if(['BODY','HTML'].includes(p.tagName))break;
   if(p.getBoundingClientRect().width>=200&&isPairPanel(p)){panels.add(p);break;}
  }
 }
 const picker=panels.size===1?[...panels][0]:null;
 if(action==='auto_active')return !!picker;
 if(action==='open'||action==='auto_open'){
  if(action==='auto_open'&&(panels.size||searches.length))return false;
  if(dialog)return true;let headers=all('#header-mobile-asset-btn').filter(visible);
  const assetLabel=e=>/[A-Z]{3}\s*\/\s*[A-Z]{3}/.test(label(e))||/^[\p{L}\p{N} ._()/-]{2,50}\s+\d{1,3}(?:[.,]\d{1,2})?\s*%$/u.test(label(e));
  if(!headers.length){headers=all('header button, header [role=button]').filter(e=>visible(e)&&assetLabel(e));}
  if(headers.length!==1||!assetLabel(headers[0]))return false;
  if(action==='auto_open'){
   lease?.release();
   globalThis[manualKey]=false;
   claim(Date.now());
  }
  const btn=headers[0];btn.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));btn.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,cancelable:true}));btn.click();return true;
 }
 if(['close','auto_close','auto_recover'].includes(action)){
  const recovering=action==='auto_recover',now=Date.now();
  if(!picker){
   if(recovering&&!searches.length&&!panels.size&&lease.lastClose&&now-lease.lastClose>=800){
    lease.lastClose=0;lease.seenAt=null;return 'recovered';
   }
   // Let rotation proceed without an open picker. Retain ownership so a
   // delayed render can still be identified after the switch deadline.
   if(recovering&&now-lease.openedAt>=15000)return 'idle';
   return recovering?'pending':false;
  }
  if(lease)lease.seenAt??=now;
  if(recovering&&now-lease.seenAt>=10000)return 'reload';
  if(recovering&&now-lease.lastClose<800)return 'pending';
  const isClose=e=>/^(?:close|fermer|cerrar|fechar|schließen|chiudi|إغلاق|اغلاق|закрыть|×|✕)$/i.test((e.getAttribute('aria-label')||e.getAttribute('title')||label(e)).trim());
  let scoped=all('button,[role=button]').filter(e=>inside(e,picker)&&visible(e)&&isClose(e));
  if(!scoped.length){
   const top=picker.getBoundingClientRect().top;
   scoped=all('[class*="close"],[data-testid*="close"],[data-action="close"],[aria-label]').filter(e=>
    inside(e,picker)&&e!==picker&&visible(e)&&e.getBoundingClientRect().top-top<=72&&
    (isClose(e)||/(?:^|[\s_-])close(?:[\s_-]|$)/i.test([e.getAttribute('class'),e.getAttribute('data-testid'),e.getAttribute('data-action')].join(' '))));
   scoped=scoped.filter(e=>!scoped.some(other=>other!==e&&inside(e,other)));
  }
  if(scoped.length!==1)return recovering?'pending':false;
  if(lease)lease.lastClose=now;
  const button=scoped[0];
  if(typeof button.click==='function')button.click();
  else button.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,composed:true}));
  return recovering?'closing':true;
 }
 if(!picker)return false;
 if(action==='currencies'){
  const buttons=all('button,[role=tab]').filter(e=>inside(e,picker)&&visible(e)&&/^(?:CURRENCIES|FOREX|DIVISAS|DEVISES|MOEDAS|WÄHRUNGEN|VALUTE|العملات|ВАЛЮТЫ)$/i.test(label(e)));if(buttons.length!==1)return false;buttons[0].click();return true;
 }
 if(!scroll||['x','y','width','height'].some(k=>!Number.isFinite(scroll[k])))return false;
 const x=scroll.x+scroll.width/2,y=scroll.y+scroll.height/2;if(x<0||y<0||x>=innerWidth||y>=innerHeight)return false;
 let target=document.elementFromPoint(x,y);for(let i=0;target&&i++<30;target=parent(target)){if(!inside(target,picker))return false;const style=getComputedStyle(target);if(target.clientHeight>=50&&target.scrollHeight>target.clientHeight+1&&/auto|scroll/.test(style.overflowY)){target.scrollTop=action==='top'?0:Math.min(target.scrollHeight-target.clientHeight,target.scrollTop+Math.max(60,target.clientHeight*.75));return true;}}
 return false;
}
module.exports={catalogActionDOM};
