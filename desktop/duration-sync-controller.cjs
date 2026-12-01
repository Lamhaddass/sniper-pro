'use strict';
const {allowedCatalogURL}=require('./catalog-scan.cjs');
const {parseBadgeMoney}=require('./account-observation.cjs');
const {sameCurrency}=require('./smart-preparation.cjs');
// No Buy/Sell, no account change and no pending-order toggle.
async function syncDuration(adapter,job){
 const initial={...adapter.context()},settings=job?.settings;
 let investment=()=>null;
 const result=(reason,observed=null)=>{
  const response={state:reason==='matched'?'complete':'failed',reason};
  if(settings){
   const seconds=value=>Number.isInteger(value)&&value>0&&value<=359999?value:null;
   response.fields={candles:seconds(observed?.candles),timer:seconds(observed?.expiry),
                    investment_matched:!!observed&&Number(investment(observed)?.balance)===Number(settings.amount)};
  }
  return response;
 };
 if(!job||![60,300].includes(job.seconds)||!allowedCatalogURL(initial.url))return result('unavailable');
 const chartSeconds=settings?.chart_seconds??job.seconds;
 if(![60,300].includes(chartSeconds)||settings&&(settings.seconds!==job.seconds||typeof settings.amount!=='string'||
    !/^\d+(?:\.\d{1,2})?$/.test(settings.amount)||Number(settings.amount)<1||Number(settings.amount)>1000))return result('unavailable');
 const same=()=>{const c=adapter.context();return c.url===initial.url&&c.generation===initial.generation&&!adapter.cancelled();};
 const active=async()=>{if(!same())return false;const s=await adapter.status();return same()&&s?.id===job.id&&s.state==='running';};
 const canSetExpiry=observed=>observed.expiry_editable||observed.expiry_picker;
 if(!await active())return result('interrupted');let state=await adapter.inspect();
 adapter.trace?.({asset_recognized:!!state?.asset,account:state?.account,candles:state?.candles,expiry:state?.expiry,expiry_editable:state?.expiry_editable,expiry_picker:state?.expiry_picker});
 if(!state||!state.asset||!['demo','real'].includes(state.account)||!Number.isInteger(state.expiry)||state.expiry<=0||!Number.isInteger(state.candles)||state.candles<=0)return result('unavailable');
 const identity={asset:state.asset,account:state.account};
 const stillSame=next=>same()&&next?.asset===identity.asset&&next?.account===identity.account;
 investment=next=>{
  if(next?.cash?.state!=='observed'||next.cash.account_mode!==settings.account_mode||
     Number(next.cash.balance)!==Number(settings.balance)||!sameCurrency(next.cash.currency,settings.currency)||
     Number(settings.amount)>Number(next.cash.balance)||next.investment?.state!=='amount_field_observed')return null;
  const observed=parseBadgeMoney(next.investment.value);
  return observed&&sameCurrency(observed.currency,settings.currency)?observed:null;
 };
 if(settings&&(identity.asset!==settings.asset||identity.account!==settings.account_mode))return result('interrupted');
 if(!settings&&state.expiry!==job.seconds&&!canSetExpiry(state))return result('expiry_locked');
 if(settings&&!investment(state))return result('amount_unverified',state);
 if(state.candles!==chartSeconds){
  if(!await active()||!await adapter.openCandles())return result('unavailable');
  if(!await active()||!await adapter.selectCandles(chartSeconds))return result('unavailable');
  for(let i=0;i<12;i++){await adapter.pause(250);if(!await active())return result('interrupted');const s=await adapter.inspect();if(!stillSame(s))return result('interrupted');if(s.candles===chartSeconds){state=s;break;}}
  if(state.candles!==chartSeconds)return result('unavailable');
 }
 let timerIssue=null;
 if(state.expiry!==job.seconds){
  if(!canSetExpiry(state))timerIssue='expiry_locked';
  else if(!await active())return result('interrupted');
  else if(!await adapter.setExpiry(job.seconds,async()=>{
   if(!await active())return false;
   const current=await adapter.inspect();
   return stillSame(current)&&current.candles===chartSeconds&&(!settings||!!investment(current));
  }))timerIssue='unavailable';
  if(!settings&&timerIssue)return result(timerIssue);
 }
 for(let i=0;i<12;i++){
  await adapter.pause(250);
  if(!await active())return result('interrupted');
  state=await adapter.inspect();
  if(!stillSame(state))return result('interrupted');
  if(state.candles!==chartSeconds)continue;
  if(state.expiry!==job.seconds&&(!settings||(!timerIssue&&i<11)))continue;
  if(!settings)return await active()?result('matched'):result('interrupted');
  const field=investment(state);
  if(!field)return result('amount_unverified',state);
  if(Number(field.balance)!==Number(settings.amount)){
   if(!await active())return result('interrupted');
   const before=await adapter.inspect();
   if(!stillSame(before)||before.candles!==chartSeconds)return result('interrupted');
   if(!investment(before))return result('amount_unverified',before);
   if(!await adapter.fillAmount(settings.amount))return result('amount_unverified');
   await adapter.pause(150);
  }
  if(!await active())return result('interrupted');
  const after=await adapter.inspect();
  if(!stillSame(after)||after.candles!==chartSeconds)return result('interrupted');
  if(Number(investment(after)?.balance)!==Number(settings.amount))return result('amount_unverified',after);
  if(after.expiry===job.seconds)return result('matched',after);
  return result(canSetExpiry(after)?'unavailable':'expiry_locked',after);
 }
 return result('unavailable');
}
module.exports={syncDuration};
