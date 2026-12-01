'use strict';
// Passive receiver: no broker requests, WebSocket sends, cookies or auth access.
const EVENTS=new Set(['history/list/v2','history/load','quotes/stream','updateStream']);
const INTERVALS=new Set([5,10,15,30,60,120,180,300,600,900,1800,3600,14400,86400]);
function symbol(value){return typeof value==='string'&&/^[A-Z]{6}(?:_otc)?$/i.test(value)?value.slice(0,6).toUpperCase()+(value.toLowerCase().endsWith('_otc')?'_otc':''):null}
function seconds(value){const n=Number(value);if(!Number.isFinite(n))return null;const t=n>1e12?n/1000:n;return t>=1500000000&&t<2200000000?t:null}
function price(value){if(typeof value!=='number'&&typeof value!=='string')return null;const n=Number(value);return Number.isFinite(n)&&n>0?n:null}
function candle(row,event){
 let t,o,c,h,l;
 if(Array.isArray(row)&&[5,6,7].includes(row.length)&&event==='history/list/v2')[t,o,c,h,l]=row;
 else if(row&&typeof row==='object'&&!Array.isArray(row)){t=row.time??row.timestamp;o=row.open;c=row.close;h=row.high;l=row.low}
 else return null;
 t=seconds(t);o=price(o);c=price(c);h=price(h);l=price(l);
 return t!==null&&Number.isInteger(t)&&[o,c,h,l].every(x=>x!==null)&&h>=Math.max(o,c)&&l<=Math.min(o,c)&&h>=l?{time:t,open:o,high:h,low:l,close:c}:null;
}
function project(payload,event){
 if(!EVENTS.has(event))return null;
 if(event==='quotes/stream'||event==='updateStream'){
  if(!Array.isArray(payload)||payload.length>5000)return null;
  const ticks=payload.filter(row=>Array.isArray(row)&&row.length>=3&&row.length<=4).map(row=>({symbol:symbol(row[0]),time:seconds(row[1]),price:price(row[2])})).filter(t=>t.symbol&&t.time!==null&&t.price!==null);
  return ticks.length?{kind:'ticks',event,ticks}:null;
 }
 if(!payload||typeof payload!=='object'||Array.isArray(payload))return null;
 if(['ssid','token','session','authorization','balance','uid','deals','orders','ticket'].some(key=>Object.hasOwn(payload,key)))return null;
 const name=symbol(payload.asset),period=Number(payload.period);
 if(!name||!INTERVALS.has(period))return null;
 const raw=Array.isArray(payload.candles)?payload.candles:Array.isArray(payload.data)?payload.data:null;
 if(!raw||raw.length>5000)return null;
 const bars=raw.map(row=>candle(row,event));if(!bars.length||bars.some(row=>row===null))return null;
 if(bars.some(row=>row.time%period!==0))return null;
 bars.sort((a,b)=>a.time-b.time);if(bars.some((row,i)=>i&&row.time===bars[i-1].time))return null;
 const ticks=Array.isArray(payload.history)?payload.history.filter(row=>Array.isArray(row)&&row.length===3).map(row=>({symbol:name,time:seconds(row[0]),price:price(row[1])})).filter(t=>t.time!==null&&t.price!==null):[];
 return {kind:'history',event,symbol:name,period,bars,ticks,schema:Array.isArray(raw[0])?'v2_time_open_close_high_low':'named_ohlc'};
}
class PacketReader{
 constructor(onData){this.pending=new Map();this.onData=onData;this.stats={frames:0,market_headers:0,accepted_history:0,accepted_ticks:0,ignored:0,invalid:0,schemas:{}}}
 receive(id,opcode,data){
  this.stats.frames++;if(typeof data!=='string'||data.length>2800000){this.stats.invalid++;return}
  try{
   if(opcode===1){
    const header=data.match(/^45(\d+)-\[/);
    if(header){const packet=JSON.parse(data.slice(data.indexOf('[')));this.pending.delete(id);if(Number(header[1])===1&&Array.isArray(packet)&&EVENTS.has(packet[0])){this.pending.set(id,packet[0]);this.stats.market_headers++}else this.stats.ignored++;return}
    if(data.startsWith('42[')){const packet=JSON.parse(data.slice(2));this.pending.delete(id);if(Array.isArray(packet))this.deliver(packet[0],packet[1]);return}
    this.stats.ignored++;return;
   }
   if(opcode!==2){this.stats.ignored++;return}
   const event=this.pending.get(id);this.pending.delete(id);if(!event){this.stats.ignored++;return}
   let bytes=Buffer.from(data,'base64');if(bytes[0]===4)bytes=bytes.subarray(1);
   this.deliver(event,JSON.parse(bytes.toString('utf8')));
  }catch{this.stats.invalid++}
 }
 deliver(event,payload){
  if(EVENTS.has(event)&&event.startsWith('history/')&&payload&&typeof payload==='object'&&!Array.isArray(payload)){
   const shape={event,asset_recognized:!!symbol(payload.asset),period:INTERVALS.has(Number(payload.period))?Number(payload.period):null};
   for(const name of ['candles','data','history'])if(Array.isArray(payload[name])){const first=payload[name][0];shape[name]={rows:payload[name].length,row_type:Array.isArray(first)?'array':typeof first,row_length:Array.isArray(first)?first.length:null,known_fields:first&&!Array.isArray(first)&&typeof first==='object'?['time','timestamp','open','high','low','close'].filter(key=>Object.hasOwn(first,key)):[]}}
   this.stats.last_history_shape=shape;
  }
  const value=project(payload,event);if(!value){this.stats.ignored++;return}if(value.kind==='history'){this.stats.accepted_history++;this.stats.schemas[value.schema]=(this.stats.schemas[value.schema]||0)+1}else this.stats.accepted_ticks+=value.ticks.length;this.onData(value)
 }
 close(id){this.pending.delete(id)}
}
function attachReceivedQuotes(contents,onData,isPageAllowed,onDisconnect=()=>{}){
 const sockets=new Set(),reader=new PacketReader(value=>onData({...value,received_at:Date.now()}));
 const status={attached:false,approved_sockets:0,closed_sockets:0,error:null};
 const approved=value=>{try{const u=new URL(value);return u.protocol==='wss:'&&!u.username&&!u.password&&['quotex.com','qxbroker.com'].some(host=>u.hostname===host||u.hostname.endsWith('.'+host))}catch{return false}};
 const message=(_event,method,params)=>{
  if(method==='Network.webSocketClosed'&&sockets.has(params.requestId)){sockets.delete(params.requestId);reader.close(params.requestId);status.approved_sockets=sockets.size;status.closed_sockets++;if(!sockets.size)onDisconnect();return}
  if(!isPageAllowed())return;
  if(method==='Network.webSocketCreated'){if(approved(params.url)){sockets.add(params.requestId);status.approved_sockets=sockets.size}}
  else if(method==='Network.webSocketFrameReceived'&&sockets.has(params.requestId))reader.receive(params.requestId,params.response.opcode,params.response.payloadData);
 };
 try{contents.debugger.attach('1.3');contents.debugger.on('message',message);contents.debugger.sendCommand('Network.enable').then(()=>{status.attached=true}).catch(()=>{status.error='passive_receiver_unavailable'})}catch{status.error='passive_receiver_unavailable'}
 contents.debugger.on('detach',()=>{status.attached=false;sockets.clear();status.approved_sockets=0;onDisconnect()});
 return {status:()=>({...status,...reader.stats}),close(){contents.debugger.removeListener('message',message);if(contents.debugger.isAttached())contents.debugger.detach()}};
}
module.exports={PacketReader,project,symbol,seconds,attachReceivedQuotes};
