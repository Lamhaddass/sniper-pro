'use strict';
// Deterministic pixel controller for our owned local canvas only. Never a broker adapter.
const {recognize}=require('./visual-recognition.cjs');
const cents=v=>{if(!/^(?:0|[1-9]\d{0,3})(?:\.\d{1,2})?$/.test(String(v)))throw Error('visual_invalid_amount');return Math.round(Number(v)*100)};
const money=v=>{if(!/^-?(?:0|[1-9]\d{0,10})(?:\.\d{1,2})?$/.test(String(v)))throw Error('visual_invalid_money');const [a,b='']=String(v).replace('-','').split('.');return (BigInt(a)*100n+BigInt(b.padEnd(2,'0')))*(String(v).startsWith('-')?-1n:1n)};
function allowedMockURL(value,origin){try{const u=new URL(origin);return /^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(origin)&&Number(u.port)>=1&&Number(u.port)<=65535&&u.origin===origin&&value===origin+'/visual-mock'}catch{return false}}
function planValid(p){return p&&/^[a-f0-9]{24}$/.test(p.id)&&/^[a-f0-9]{24}$/.test(p.session_id)&&Number.isInteger(p.revision)&&p.revision>=0&&/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/.test(p.asset)&&['UP','DOWN'].includes(p.vote)&&p.account_mode==='PAPER'&&[60,300].includes(p.duration_seconds)&&Number.isInteger(p.payout_bps)&&p.payout_bps>=8000&&p.payout_bps<=10000&&cents(p.stake)>=100&&cents(p.stake)<=100000}
class VisualController {
 constructor(adapter,{origin,clock=Date.now,audit=()=>{},onEvent=()=>{}}={}){this.a=adapter;this.origin=origin;this.clock=clock;this.audit=audit;this.onEvent=onEvent;this.epoch=0;this.busy=false;this.attempts=new Set()}
 stop(){this.epoch++}
 record(state,p,detail={}){
  const event={state,at:new Date(this.clock()).toISOString(),basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',
   plan_id:p.id,signal_id:p.signal_id??null,account_mode:'PAPER',asset:p.asset,direction:p.vote,
   duration_seconds:p.duration_seconds,amount:String(p.stake),...detail};
  this.audit({kind:'LIFECYCLE',...event});
  this.onEvent(event);
 }
 context(){const c=this.a.context();if(!c||!allowedMockURL(c.url,this.origin)||!Number.isInteger(c.viewId)||!c.generation||c.width<640||c.height<400)throw Error('visual_owned_surface_required');return c}
 same(c){const n=this.context();if(['url','viewId','generation','width','height'].some(k=>n[k]!==c[k]))throw Error('visual_surface_changed')}
 async frame(c,epoch){if(epoch!==this.epoch)throw Error('visual_cancelled');this.same(c);const f=await this.a.capture();this.same(c);if(epoch!==this.epoch)throw Error('visual_cancelled');if(!Number.isFinite(f.capturedAt)||this.clock()-f.capturedAt<0||this.clock()-f.capturedAt>2000)throw Error('visual_stale_capture');if(f.width<=0||f.height<=0||Math.abs(f.width/c.width-f.height/c.height)>.02)throw Error('visual_capture_geometry');const v=recognize(f);if(!v.ok)throw Error(v.reason||'visual_not_recognized');if(this.clock()-f.capturedAt>2000)throw Error('visual_stale_capture');this.audit({kind:'OBSERVED',capture_sha256:f.sha256||null,values:v.values});return {vision:v,raster:f}}
 validate(v,p,fields=true){const x=v.values;if(x.account!=='PAPER'||x.error!=='NONE'||x.phase!=='READY'||x.plan_id!==p.id||x.asset!==p.asset||x.direction!==p.vote||x.payout_bps!==p.payout_bps||x.payout_bps<8000)throw Error('visual_preflight_mismatch');if(fields&&(cents(x.amount)!==cents(p.stake)||x.duration_seconds!==p.duration_seconds))throw Error('visual_fields_mismatch')}
 point(frame,name,c){const b=frame.vision.boxes[name];if(!b||b.width<=0||b.height<=0||b.x<0||b.y<0||b.x+b.width>frame.raster.width||b.y+b.height>frame.raster.height)throw Error('visual_control_bounds');return {x:Math.round((b.x+b.width/2)*c.width/frame.raster.width),y:Math.round((b.y+b.height/2)*c.height/frame.raster.height)}}
 async inspect(){const c=this.context();return (await this.frame(c,this.epoch)).vision}
 async execute(p){
  if(this.busy)throw Error('visual_controller_busy');if(!planValid(p))throw Error('visual_invalid_plan');if(this.attempts.has(p.id))throw Error('visual_click_already_attempted');this.busy=true;const epoch=this.epoch;
  let attempted=false,rejected=false;
  try{const c=this.context();let f=await this.frame(c,epoch);this.validate(f.vision,p,false);
   this.record('SIGNAL_APPROVED',p);
   this.record('PREPARING',p);
   const amountPoint=this.point(f,'amount',c);this.audit({kind:'FIELD_POINT',field:'amount',point:amountPoint,view:{width:c.width,height:c.height},raster:{width:f.raster.width,height:f.raster.height},transform:f.vision.transform});await this.a.fillAt(amountPoint,String(p.stake));f=await this.frame(c,epoch);this.validate(f.vision,p,false);if(cents(f.vision.values.amount)!==cents(p.stake))throw Error('visual_amount_not_applied');
   const durationPoint=this.point(f,'duration',c);this.audit({kind:'FIELD_POINT',field:'duration',point:durationPoint});await this.a.fillAt(durationPoint,String(p.duration_seconds/60));f=await this.frame(c,epoch);this.validate(f.vision,p);
   const current=await this.a.status();if(epoch!==this.epoch)throw Error('visual_cancelled');this.same(c);if(!current.enabled||current.basis!=='LOCAL_SYNTHETIC_VISUAL_MOCK'||current.account_mode!=='PAPER'||current.synthetic!==true||current.broker_execution_enabled!==false||current.error||current.revision!==p.revision||current.session_id!==p.session_id||!current.plan||['id','session_id','asset','vote','payout_bps','duration_seconds','account_mode'].some(k=>current.plan[k]!==p[k])||cents(current.plan.stake)!==cents(p.stake)||current.active?.phase==='OPEN')throw Error('visual_plan_changed');
   if(current.risk?.block_reason)throw Error(current.risk.block_reason);
   f=await this.frame(c,epoch);this.validate(f.vision,p);const point=this.point(f,p.vote==='UP'?'up':'down',c);if(epoch!==this.epoch)throw Error('visual_cancelled');this.same(c);
   this.record('READY',p);
   this.attempts.add(p.id);
   this.record('EXECUTION_REQUESTED',p);
   this.audit({kind:'CLICK_ATTEMPT',plan_id:p.id,direction:p.vote,point});
   attempted=true;
   await this.a.click(point);
   this.record('PENDING_CONFIRMATION',p);
   for(let i=0;i<20;i++){if(i)await this.a.pause(100);f=await this.frame(c,epoch);const x=f.vision.values;
    if(x.phase==='OPEN'&&x.trade_id===p.id&&x.plan_id===p.id&&x.error==='NONE'){
     const s=await this.a.status();if(epoch!==this.epoch)throw Error('visual_cancelled');this.same(c);const a=s.active,b=s.ledger?.active;
     if(x.account!=='PAPER'||x.asset!==p.asset||x.direction!==p.vote||x.payout_bps!==p.payout_bps||x.duration_seconds!==p.duration_seconds||cents(x.amount)!==cents(p.stake)||s.basis!=='LOCAL_SYNTHETIC_VISUAL_MOCK'||s.account_mode!=='PAPER'||s.session_id!==p.session_id||a?.id!==p.id||a?.phase!=='OPEN'||a.session_id!==p.session_id||a.asset!==p.asset||a.vote!==p.vote||cents(a.stake)!==cents(p.stake)||a.payout_bps!==p.payout_bps||b?.trade_id!==p.id||cents(b.amount)!==cents(p.stake)||b.payout_bps!==p.payout_bps||b.context?.session_id!==p.session_id||b.context?.vote!==p.vote)throw Error('visual_open_not_confirmed');
     this.audit({kind:'OPEN_CONFIRMED',plan_id:p.id});
     this.record('ORDER_CONFIRMED',p,{trade_id:a.id});
     return {state:'visual_open_verified',basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',trade_id:p.id,vision:f.vision,ledger:s.ledger};
    }
    if(x.error!=='NONE'){
     const s=await this.a.status(),receipt=s.last_rejection;
     if(epoch!==this.epoch)throw Error('visual_cancelled');
     this.same(c);
     if(x.error==='REJECTED'&&receipt?.session_id===p.session_id&&receipt.plan_id===p.id&&receipt.revision===p.revision&&
        s.basis==='LOCAL_SYNTHETIC_VISUAL_MOCK'&&s.session_id===p.session_id&&s.plan?.id===p.id&&
        s.ledger?.active===null&&Array.isArray(s.trades)&&!s.trades.some(row=>row.id===p.id)){
      rejected=true;
      this.record('ORDER_REJECTED',p,{reason:receipt.reason});
     }
     throw Error('visual_mock_rejected');
    }
   }throw Error('visual_click_outcome_unknown');
  }catch(error){
   const reason=String(error.message).slice(0,120);
   // A lost response, cancellation or screenshot error can follow an accepted order.
   if(!rejected)this.record(attempted?'UNKNOWN':'BLOCKED',p,{reason});
   throw error;
  }finally{this.busy=false}
 }
 async verifyResult(trade){const c=this.context(),epoch=this.epoch,f=await this.frame(c,epoch),x=f.vision.values;if(!trade||x.phase!=='CLOSED'||x.account!=='PAPER'||x.trade_id!==trade.id||x.plan_id!==trade.id||x.result!==trade.state||!['WIN','LOSS','DRAW'].includes(x.result)||x.error!=='NONE'||x.asset!==trade.asset||x.direction!==trade.vote||x.payout_bps!==trade.payout_bps||cents(x.amount)!==cents(trade.stake)||(Date.parse(trade.expiry_at)-Date.parse(trade.entry_at))/1000!==x.duration_seconds)throw Error('visual_result_not_confirmed');
  const s=await this.a.status();if(epoch!==this.epoch)throw Error('visual_cancelled');this.same(c);const row=s.trades?.at(-1);
  if(s.basis!=='LOCAL_SYNTHETIC_VISUAL_MOCK'||s.account_mode!=='PAPER'||s.session_id!==trade.session_id||s.active||s.ledger?.active||s.ledger?.account_type!=='LOCAL_PAPER'||!row||['id','session_id','asset','vote','stake','payout_bps','entry_price','exit_price','state','net','capital_before','capital_after'].some(k=>String(row[k])!==String(trade[k]))||money(s.ledger.balance)!==money(row.capital_after))throw Error('visual_result_ledger_mismatch');
  const op=Number(row.entry_price),cl=Number(row.exit_price),expected=op===cl?'DRAW':(cl>op)===(row.vote==='UP')?'WIN':'LOSS';if(!Number.isFinite(op)||!Number.isFinite(cl)||op<=0||cl<=0||row.phase!=='CLOSED'||row.source_kind!=='LOCAL_SYNTHETIC'||!Number.isInteger(row.payout_bps)||row.payout_bps<8000||row.payout_bps>10000||expected!==row.state)throw Error('visual_result_price_mismatch');
  const amount=money(row.stake),net=row.state==='WIN'?(amount*BigInt(row.payout_bps)+5000n)/10000n:row.state==='LOSS'?-amount:0n;if(money(row.net)!==net||money(row.capital_before)+net!==money(row.capital_after))throw Error('visual_result_arithmetic');
  this.audit({kind:'RESULT_CONFIRMED',trade_id:trade.id,result:trade.state});
  this.record('TRADE_CLOSED',{...trade,duration_seconds:x.duration_seconds},{trade_id:row.id,result:row.state});
  return {state:'visual_result_verified',basis:'LOCAL_SYNTHETIC_VISUAL_MOCK',trade_id:trade.id,result:trade.state,vision:f.vision}}
}
module.exports={VisualController,allowedMockURL,planValid,cents};
