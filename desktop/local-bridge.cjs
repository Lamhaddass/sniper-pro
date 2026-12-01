'use strict';
const {localOrigin}=require('./policy.cjs');
function localBridge(value){
 const origin=localOrigin(value);let token=null;
 async function authorize(){const response=await fetch(origin,{signal:AbortSignal.timeout(2500)});if(!response.ok)throw Error('local_bot_unavailable');const html=await response.text();token=html.match(/name="local-token" content="([a-f0-9]{64})"/)?.[1];if(!token)throw Error('local_bot_unavailable')}
 async function post(route,context){
  if(!token)await authorize();
  const send=()=>fetch(origin+route,{method:'POST',headers:{Origin:origin,'Content-Type':'application/json','X-Local-Token':token},body:JSON.stringify(context),signal:AbortSignal.timeout(route.startsWith('/api/visual-mock/')?30000:8000)});
  let response=await send();if(response.status===403){token=null;await authorize();response=await send()}
  if(route==='/api/workspace/radar/plan'&&response.status===400){
   const body=await response.json().catch(()=>null);
   if(body?.error==='radar_unavailable')throw Error('radar_registration_lost');
  }
  if(!response.ok)throw Error('context_bridge_unavailable');return response.json();
 }
 const _autoStrategyAnalyze=(payload={candles: [], period_seconds: 60, asset: ''})=>post('/api/auto/strategy/analyze',payload);
 const health=new Map();
 function reportHealth(target,state){
  const last=health.get(target),now=Date.now();
  if(last?.state===state&&now-last.at<7000)return;
  const receipt={state,at:now};
  receipt.task=(last?.task||Promise.resolve()).then(()=>post('/api/workspace/health',{target,state}))
   .catch(()=>{if(health.get(target)===receipt)health.delete(target);});
  health.set(target,receipt);
 }
return {reportHealth,radar:(action,value)=>post('/api/workspace/radar/'+action,value),outcomeObservation:value=>post('/api/workspace/outcome-followup',value),opportunityObservation:value=>post('/api/workspace/opportunities/observation',value),durationStatus:()=>post('/api/workspace/duration-sync/status',{}),durationClaim:()=>post('/api/workspace/duration-sync/claim',{}),durationFinish:value=>post('/api/workspace/duration-sync/finish',value),pairSwitchStatus:()=>post('/api/workspace/pair-switch/status',{}),pairSwitchClaim:()=>post('/api/workspace/pair-switch/claim',{}),pairSwitchFinish:value=>post('/api/workspace/pair-switch/finish',value),accountObservation:value=>post('/api/workspace/account',value),tradeObservation:value=>post('/api/workspace/trades',value),touchMemory:value=>post('/api/smart-touch/observe',value),touchStatus:()=>post('/api/smart-touch/status',{}),touchClaim:()=>post('/api/smart-touch/claim',{}),touchFinish:value=>post('/api/smart-touch/finish',value),catalogRequest:()=>post('/api/workspace/catalog/request',{}),catalogClaim:()=>post('/api/workspace/catalog/claim',{}),catalogFinish:value=>post('/api/workspace/catalog/finish',value),mock:(action,payload={})=>{if(!['status','start','seek','place','settle','stop'].includes(action))throw Error('visual_invalid_action');return post('/api/visual-mock/'+action,payload)},payout:context=>post('/api/workspace/payout',context),preferences:async()=>{const r=await fetch(origin+'/api/ui/preferences',{signal:AbortSignal.timeout(2500)});if(!r.ok)throw Error('preferences_unavailable');return r.json()},update:context=>post('/api/workspace/context',context),market:context=>post('/api/workspace/candles',context),watch:context=>post('/api/workspace/watch',context),pairs:context=>post('/api/workspace/pairs',context),autoStrategyAnalyze:_autoStrategyAnalyze};
}
module.exports={localBridge};
