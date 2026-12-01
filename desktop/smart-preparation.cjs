'use strict';
const {allowedCatalogURL}=require('./catalog-scan.cjs');
const {parseBadgeMoney}=require('./account-observation.cjs');
const sameCurrency=(a,b)=>a===b||[['$','USD'],['€','EUR'],['£','GBP']].some(v=>v.includes(a)&&v.includes(b));
async function prepareFields(adapter,job,{clock=Date.now}={}){
 const p=job?.plan,c={...adapter.context()};if(!p||!allowedCatalogURL(c.url)||!['demo','real'].includes(p.account_mode)||!['UP','DOWN'].includes(p.vote)||![60,300].includes(p.duration_seconds)||!/^\d+(?:\.\d{1,2})?$/.test(p.amount)||Number(p.amount)<1||Number(p.amount)>1000||p.broker_execution_enabled!==false)throw Error('touch_plan_changed');
 const same=()=>{const n=adapter.context();if(n.url!==c.url||n.generation!==c.generation||n.width!==c.width||n.height!==c.height)throw Error('touch_plan_changed');if(Date.parse(p.entry_at)-clock()<5000)throw Error('touch_signal_expired');};
 function valid(o){same();const name=o.context?.asset+(o.context?.otc?' (OTC)':'');if(o.account?.state!=='observed'||o.account.account_mode!==p.account_mode||!sameCurrency(o.account.currency,p.currency)||Number(o.account.balance)!==Number(p.observed_balance)||name!==p.asset||o.context.account_mode!==p.account_mode||o.quote?.asset!==p.asset||o.quote.duration_seconds!==p.duration_seconds||o.quote.payout_bps!==p.payout_bps||o.quote.payout_bps<7001||o.field?.state!=='amount_field_observed')throw Error('touch_plan_changed');const amount=parseBadgeMoney(o.field.value);if(!amount||!sameCurrency(amount.currency,p.currency))throw Error('touch_fields_unverified');}
 async function verifyJob(){const s=await adapter.status();same();if(!s.config?.preparation_enabled||s.config.execution_mode!=='confirmation'||s.job?.id!==job.id||s.job.state!=='running'||s.plan?.id!==p.id)throw Error('touch_plan_changed');}
 await verifyJob();const o=await adapter.inspect();valid(o);
 const b=o.field.bounds;if(!b||['x','y','width','height'].some(k=>!Number.isFinite(b[k]))||b.width<=0||b.height<=0||b.x<0||b.y<0||b.x+b.width>c.width||b.y+b.height>c.height)throw Error('touch_fields_unverified');
 same();await adapter.fillAmount({x:Math.round(b.x+b.width/2),y:Math.round(b.y+b.height/2)},p.amount);
 await verifyJob();const after=await adapter.inspect();valid(after);if(Number(parseBadgeMoney(after.field.value).balance)!==Number(p.amount))throw Error('touch_fields_unverified');
 if(await adapter.highlight(p.vote)===false)throw Error('touch_fields_unverified');
 await verifyJob();
 return {state:'prepared',reason:'touch_fields_prepared',order_clicked:false};
}
module.exports={prepareFields,sameCurrency};
