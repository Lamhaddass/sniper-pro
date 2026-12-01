'use strict';
// Traverse the ordinary, visible currency picker. This module has no quote,
// account, asset-selection, authentication or trade action capability.
const {allowedBrokerURL}=require('./policy.cjs');
const NAME=/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/;
function allowedCatalogURL(value){
 try{const u=new URL(value);return allowedBrokerURL(value)&&!u.search&&!u.hash&&/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(u.pathname)}catch{return false}
}

async function scanCatalog(adapter,{maxSteps=80,maxMs=20000,respectOpenPicker=false,openAttempts=25}={}){
 if(!adapter||!['context','inspect','act','pause'].every(k=>typeof adapter[k]==='function')||!Number.isInteger(maxSteps)||maxSteps<1||maxSteps>200||!Number.isFinite(maxMs)||maxMs<1||maxMs>60000||!Number.isInteger(openAttempts)||openAttempts<1||openAttempts>100)throw Error('invalid_catalog_scan_adapter');
 const clock=typeof adapter.clock==='function'?()=>adapter.clock():Date.now;
 const cancelled=()=>typeof adapter.cancelled==='function'&&adapter.cancelled();
 const started=clock(),seen=new Set();let base=null,steps=0,complete=false,reason='menu_unavailable',detail=null,lastOpen=false,openedByScan=false,manualSearch=false;
 const stop=(why,info)=>{const e=new Error(why);e.scanReason=why;e.scanDetail=info;throw e};
 function sameSource(){
  try{const c=adapter.context();return !cancelled()&&c&&base&&c.url===base.url&&c.generation===base.generation&&allowedCatalogURL(c.url)}catch{return false}
 }
 function guard(){
  if(!sameSource())stop('interrupted','surface_changed_or_cancelled');
  const now=clock();if(!Number.isFinite(now)||now<started||now-started>=maxMs)stop('timeout','scan_deadline');
 }
 async function perform(fn){
  guard();let timer;const remaining=Math.max(1,maxMs-(clock()-started));
  try{
   const value=await Promise.race([Promise.resolve().then(fn),new Promise((_,reject)=>{timer=setTimeout(()=>{const e=new Error('timeout');e.scanReason='timeout';e.scanDetail='adapter_deadline';reject(e)},remaining)})]);guard();return value;
  }finally{clearTimeout(timer)}
 }
 async function wait(ms){await perform(()=>adapter.pause(ms))}
 async function act(action,scroll){return await perform(()=>adapter.act(action,scroll))===true}
 function check(frame){
  if(!frame||typeof frame.open!=='boolean'||!Array.isArray(frame.pairs)||frame.pairs.length>500)stop('menu_unavailable','invalid_picker_observation');
  lastOpen=frame.open;
  if(!frame.open)stop('menu_unavailable',String(frame.reason||'picker_not_visible').slice(0,80));
  if(frame.search_value!=null&&String(frame.search_value).trim()){manualSearch=true;stop('interrupted','search_active')}
  if(frame.scroll!=null){
   const s=frame.scroll;
   if(!['x','y','width','height','scroll_top','scroll_height','client_height'].every(k=>Number.isFinite(s[k]))||s.x<0||s.y<0||s.width<=0||s.height<=0||s.scroll_top<0||s.client_height<=0||s.scroll_height<s.client_height-2||typeof s.at_end!=='boolean'||s.at_end!==(s.scroll_top+s.client_height>=s.scroll_height-2))stop('menu_unavailable','invalid_scroll_observation');
  }
  return frame;
 }
 async function inspect(requireOpen=true){const f=await perform(()=>adapter.inspect());if(requireOpen)return check(f);if(!f||typeof f.open!=='boolean')stop('menu_unavailable','invalid_picker_observation');lastOpen=f.open;return f}
 function collect(frame){
  for(const name of frame.pairs)if(typeof name==='string'&&NAME.test(name)){if(seen.size===500&&!seen.has(name))stop('scroll_limit','catalogue_name_limit');seen.add(name)}
 }
 function endStable(a,b){
  const labels=f=>[...new Set(f.pairs.filter(n=>typeof n==='string'&&NAME.test(n)))].sort().join('|');
  if(labels(a)!==labels(b))return false;
  if(!a.scroll||!b.scroll)return a.scroll==null&&b.scroll==null&&a.pairs.length>0&&b.pairs.length>0;
  return a.scroll.at_end&&b.scroll.at_end&&['scroll_top','scroll_height','client_height'].every(k=>Math.abs(a.scroll[k]-b.scroll[k])<1);
 }
 try{
  const initial=adapter.context();if(!initial||!allowedCatalogURL(initial.url)||!Number.isInteger(initial.generation)||initial.generation<0)stop('interrupted','approved_chart_required');base={url:initial.url,generation:initial.generation};guard();
  let frame=await inspect(false);
  if(frame.open&&respectOpenPicker){manualSearch=true;stop('interrupted','picker_already_open');}
  if(!frame.open){
   if(frame.reason==='login_visible')stop('menu_unavailable','login_visible');
   await perform(async()=>{
    openedByScan=await adapter.act('open')===true;
    if(!openedByScan)stop('menu_unavailable','picker_open_rejected');
   });
   for(let i=0;i<openAttempts;i++){await wait(120);frame=await inspect(false);if(frame.open)break;if(frame.reason==='login_visible')stop('menu_unavailable','login_visible')}
  }
  check(frame);
  if(!await act('currencies'))stop('menu_unavailable','currency_tab_unavailable');
  await wait(120);frame=await inspect();
  if(frame.scroll){
   if(!await act('top',frame.scroll))stop('interrupted','scroll_top_rejected');
   await wait(120);frame=await inspect();
   if(frame.scroll&&frame.scroll.scroll_top>2){collect(frame);stop('interrupted','scroll_top_not_reached')}
  }
  let stalled=0;
  for(steps=1;steps<=maxSteps;steps++){
   guard();collect(frame);
   if(!frame.scroll||frame.scroll.at_end){
    await wait(120);const after=await inspect();collect(after);
    if(endStable(frame,after)){complete=true;reason='end_reached';break}
    frame=after;continue;
   }
   const priorCount=seen.size,priorTop=frame.scroll.scroll_top;
   if(!await act('next',frame.scroll))stop('interrupted','scroll_next_rejected');
   await wait(120);const after=await inspect();collect(after);
   if(after.scroll&&after.scroll.scroll_top<=priorTop+.5&&seen.size===priorCount)stalled++;else stalled=0;
   if(stalled>=3)stop('no_new_rows','scroll_stalled');
   frame=after;
  }
  if(!complete){steps=Math.min(steps,maxSteps);reason='scroll_limit';detail='scan_step_limit'}
  if(!seen.size){complete=false;reason='menu_unavailable';detail='no_currency_labels'}
 }catch(e){complete=false;reason=e.scanReason||'menu_unavailable';detail=e.scanDetail||'picker_adapter_error'}
 finally{
  // Never send cleanup input into a changed document or after cancellation.
  if(!manualSearch&&(lastOpen||openedByScan)&&sameSource()){
   let timer;
   try{
    const applied=await Promise.race([Promise.resolve().then(()=>adapter.act('close')),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('cleanup_timeout')),1000)})]);
    if(applied!==true){complete=false;reason='interrupted';detail='picker_close_rejected'}
    else if(!sameSource()){complete=false;reason='interrupted';detail='surface_changed_during_close'}
   }catch{complete=false;reason='interrupted';detail='picker_close_failed'}finally{clearTimeout(timer)}
  }
 }
 return {pairs:[...seen].sort(),complete,reason,steps:Math.min(steps,maxSteps),...(detail?{detail}: {})};
}

module.exports={scanCatalog,allowedCatalogURL};
