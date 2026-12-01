'use strict';
const {allowedCatalogURL}=require('./catalog-scan.cjs');
function createPairSwitcher(){
 let pendingPicker=null;
 return async function switchPair(adapter,job){
 const initial={...adapter.context()};if(!allowedCatalogURL(initial.url)||!job||!/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/.test(job.asset))return {state:'failed',reason:'unavailable'};
 const samePage=()=>{const c=adapter.context();return c.url===initial.url&&c.generation===initial.generation;};
 const stable=()=>samePage()&&!adapter.cancelled();
 const trace=(stage,details={})=>adapter.trace?.(stage,details);
 let openedBySwitcher=false,before,ownedSearch='',target=job.asset,closeUnreportedPicker=false;
 const active=async()=>{
  if(!stable())return false;
  const s=await adapter.status();
  if(!stable()||s?.id!==job.id||s.state!=='running')return false;
  if(job.radar_expires_at!=null&&Date.now()>=job.radar_expires_at*1000)return false;
  return true;
 };
 const result=reason=>({state:['selected','already_selected'].includes(reason)?'complete':'failed',reason});
 try{
 if(!await active())return result('interrupted');before=await adapter.inspect();trace('initial',{open:before.open,has_selected:!!before.selectedAsset,reason:before.reason});if(!await active())return result('interrupted');const reuse=!!(job.rotation_from && before.open && pendingPicker && pendingPicker.url===initial.url && pendingPicker.generation===initial.generation && pendingPicker.origin===job.rotation_from && before.search_value===pendingPicker.search && (!before.selectedAsset||before.selectedAsset===job.rotation_from));
 if(!reuse){
  pendingPicker=null;
  if(before.selectedAsset===job.asset)return result('already_selected');
  if(before.open||before.reason==='login_visible'||job.rotation_from&&before.selectedAsset!==job.rotation_from)return result('interrupted');
  if(!before.selectedAsset&&!job.allow_unrecognized_current||!await adapter.open())return result('unavailable');
 }
 openedBySwitcher=true;
 if(reuse)ownedSearch=pendingPicker.search;
 let menu;
 for(let n=0;n<(adapter.openAttempts??12);n++){await adapter.pause(250);if(!await active())return result('interrupted');menu=await adapter.inspect();if(menu.open)break;}
 trace('opened',{open:!!menu?.open,reason:menu?.reason,search_present:menu?.search_value!==null,search_nonempty:!!menu?.search_value});
 if(!menu?.open){closeUnreportedPicker=true;return result('unavailable');}
 if(menu.search_value&&(!reuse||menu.search_value!==pendingPicker.search))return result('interrupted');
 const chosen=adapter.chooseTarget?.(menu);
 if(chosen===null)return result('unavailable');
 target=chosen || job.asset;
 if(!/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/.test(target))return result('unavailable');
 const confirmSelection=async()=>{
  for(let n=0;n<32;n++){
   await adapter.pause(250);
   if(!stable())return result('interrupted');
   menu=await adapter.inspect();
   if(!menu.open&&menu.selectedAsset===target){openedBySwitcher=false;return result('selected');}
  }
  return result('unavailable');
 };
 if(!reuse&&adapter.selectVisible&&menu.payoutCandidates?.includes(target)){
  if(!await active())return result('interrupted');
  const direct=await adapter.selectVisible(target);
  trace('select_visible',{state:direct.state,reason:direct.reason});
  if(direct.state==='clicked')return await confirmSelection();
  if(!['not_found','unavailable'].includes(direct.state))return result(direct.state);
 }
 let action=await adapter.act('search',target,reuse?pendingPicker.search:undefined);trace('search',{state:action.state,reason:action.reason,count:action.count});if(action.state!=='searching')return result(['ambiguous','interrupted'].includes(action.state)?action.state:'unavailable');
 ownedSearch=target.replace(' (OTC)','');
 if(job.rotation_from)pendingPicker={...initial,origin:job.rotation_from,search:target.replace(' (OTC)','')};
 await adapter.pause(500);if(!await active())return result('interrupted');menu=await adapter.inspect();trace('filtered',{open:menu.open,selected_changed:!!menu.selectedAsset&&menu.selectedAsset!==before.selectedAsset,search_matches:menu.search_value===target.replace(' (OTC)','')});if(!menu.open||(menu.selectedAsset!==null&&menu.selectedAsset!==before.selectedAsset)||menu.search_value!==target.replace(' (OTC)',''))return result('interrupted');
 if(!await active())return result('interrupted');
 // Quotex refreshes the filtered result asynchronously. A single early read
 // can report not_found while the matching row is about to be rendered.
 // Poll the same verified picker briefly, without clicking any other surface.
 for(let n=0;n<8;n++){
  action=await adapter.act('select',target);
  trace('select',{state:action.state,reason:action.reason,attempt:n+1});
  if(action.state!=='not_found')break;
  await adapter.pause(250);
  if(!await active())return result('interrupted');
 }
 if(action.state!=='clicked'){
  if(['not_found','unavailable'].includes(action.state))return result(action.state);
  return result(['ambiguous','interrupted'].includes(action.state)?action.state:'unavailable');
 }
 return await confirmSelection();
 }finally{
  let keepPending=false;
  if(openedBySwitcher&&samePage()){
   try{
    const picker=await adapter.inspect();
    const samePair=!picker.selectedAsset||picker.selectedAsset===before?.selectedAsset||picker.selectedAsset===target;
    if(samePage()&&samePair&&picker.reason!=='login_visible'&&(picker.open||closeUnreportedPicker)&&
      (picker.search_value||'')===ownedSearch){
     const closed=await adapter.close?.();
     keepPending=picker.open&&closed===false&&!!pendingPicker;
    }
   }catch{}
  }
  if(!keepPending)pendingPicker=null;
 }
 };
}
module.exports={switchPair:createPairSwitcher(),createPairSwitcher};
