'use strict';
// Bounded, passive OHLC book. Never interpolate missing bars or keep an incomplete opening bucket.
class QuoteBook{
 constructor({keepBrokerPages=false}={}){
  this.books=new Map();
  this.displayHistory=new Map();
  this.brokerPages=keepBrokerPages?[]:null;
  this.observation=null;
 }
 clear({keepHistory=false}={}){
  if(keepHistory){
   for(const [key,book] of this.books)if(book.schema==='tick_ohlc')this.books.delete(key);
  }else{
   this.books.clear();this.displayHistory.clear();
   if(this.brokerPages)this.brokerPages.length=0;
  }
  this.observation=null;
 }
 observe(context){
  const id=context?.state==='observed'&&['demo','real'].includes(context.account_mode)?context.context_id:null;
  if(id!==this.observation){
   for(const [key,book] of this.books)if(book.schema==='tick_ohlc')this.books.delete(key);
   this.observation=id;
  }
  if(!id||!/^[A-Z]{3}\/[A-Z]{3}$/.test(context.asset)||!Number.isInteger(context.step_seconds))return;
  const symbol=context.asset.replace('/','')+(context.otc?'_otc':''),period=context.step_seconds;
  const key=symbol+':'+period;
  if(this.books.has(key))return;
  this.books.set(key,{symbol,period,bars:new Map(),event:'observed_ticks',schema:'tick_ohlc',lastTick:null,partial:null,tainted:true});
  if(this.books.size>32)this.books.delete(this.books.keys().next().value);
 }
 accept(value,now=Date.now()/1000){
  if(value.kind==='history'){
   const key=value.symbol+':'+value.period,period=value.period;
   const brokerBars=value.bars.filter(b=>b.time+period<=now).slice(-500).map(b=>({...b}));
   if(this.brokerPages){
    const bars=value.bars.filter(b=>b.time+period<=now).slice(-1440).map(b=>({...b}));
    if(bars.length){
     this.brokerPages=this.brokerPages.filter(page=>page.symbol!==value.symbol||page.period!==period||
      page.bars[0].time!==bars[0].time||page.bars.at(-1).time!==bars.at(-1).time);
     this.brokerPages.push({symbol:value.symbol,period,event:value.event,schema:value.schema,bars});
     if(this.brokerPages.length>12)this.brokerPages.shift();
    }
   }
   const historyOnly=brokerBars.length>0&&now-(brokerBars.at(-1).time+period)>period*2;
   const book={symbol:value.symbol,period,brokerBars,historyOnly,bars:new Map(brokerBars.map(b=>[b.time,{...b}])),seed:value.bars.find(b=>b.time<=now&&now<b.time+period),event:value.event,schema:value.schema,lastTick:null,partial:null,tainted:false};
   const ticks=[...(value.ticks||[])].sort((a,b)=>a.time-b.time);
   const first=ticks.length?Math.floor(ticks[0].time/period)*period:null;
   for(const t of ticks)this.tick(book,t,now,true,first);
   this.books.delete(key);this.books.set(key,book);while(this.books.size>32)this.books.delete(this.books.keys().next().value);
  }else for(const tick of value.ticks)for(const book of this.books.values())if(book.symbol===tick.symbol)this.tick(book,tick,now,false,null);
 }
 tick(book,t,now,historical,first){
  if(t.time>now+3||t.time<now-86400*4||book.lastTick!==null&&t.time<=book.lastTick)return;
  const bucket=Math.floor(t.time/book.period)*book.period;
  // Historical ticks do not replace a supplied complete OHLC candle.
  if(book.partial?.time!==bucket){
   const strict=book.schema==='tick_ohlc'||book.historyOnly;
   const complete=!strict||(bucket===book.partial?.time+book.period&&t.time-book.lastTick<=5);
   if(complete&&book.partial&&!book.tainted&&(!historical||!book.bars.has(book.partial.time)))book.bars.set(book.partial.time,book.partial);
   const hint=book.bars.get(bucket)||(book.seed?.time===bucket?book.seed:null);
   book.partial=hint?{...hint}:{time:bucket,open:t.price,high:t.price,low:t.price,close:t.price};
   book.partial.high=Math.max(book.partial.high,t.price);book.partial.low=Math.min(book.partial.low,t.price);book.partial.close=t.price;
   book.tainted=!hint&&(historical&&!strict?bucket===first:book.lastTick===null||t.time-book.lastTick>5||bucket-Math.floor(book.lastTick/book.period)*book.period!==book.period);
  }else{
   if((!historical||book.historyOnly)&&book.lastTick!==null&&t.time-book.lastTick>5)book.tainted=true;
   book.partial.high=Math.max(book.partial.high,t.price);book.partial.low=Math.min(book.partial.low,t.price);book.partial.close=t.price;
  }
  book.lastTick=t.time;
  if(book.bars.size>1100){const keys=[...book.bars.keys()].sort((a,b)=>a-b);for(const key of keys.slice(0,-1000))book.bars.delete(key)}
 }
 snapshot(context,connected,now=Date.now()/1000){
  const name=context?.asset?.replace('/','')+(context?.otc?'_otc':'');
  const key=name+':'+context?.step_seconds,book=this.books.get(key);
  const base={state:'waiting',context_id:context?.context_id||null,bars:[],symbol:book?.symbol||null,period:book?.period||null,last_tick:book?.lastTick||null,event:book?.event||null,schema:book?.schema||null};
  const scoped=context?.state==='observed'&&context.context_id===this.observation&&
   ['demo','real'].includes(context.account_mode)&&context.page_origin;
  const historyKey=scoped?context.page_origin+':'+context.account_mode+':'+key:null;
  if(historyKey&&connected&&book?.brokerBars?.length){
   this.displayHistory.set(historyKey,{event:book.event,schema:book.schema,bars:book.brokerBars});
   if(this.displayHistory.size>32)this.displayHistory.delete(this.displayHistory.keys().next().value);
  }
  const history=historyKey&&this.displayHistory.get(historyKey);
  const fresh=connected&&book&&book.lastTick!==null&&now-book.lastTick<10&&now-book.lastTick>=-3;
  const historyView=(source,liveBars=[])=>{
   const merged=new Map(source.bars.map(bar=>[bar.time,bar]));
   for(const bar of liveBars)if(!merged.has(bar.time))merged.set(bar.time,bar);
   const bars=[...merged.values()].filter(bar=>bar.time+context.step_seconds<=now).sort((a,b)=>a.time-b.time).slice(-500);
   if(!bars.length)return base;
   return {...base,state:'history_only',symbol:name,period:context.step_seconds,event:source.event,schema:source.schema,
           bars,last_tick:fresh?book.lastTick:null,last_price:fresh?book.partial.close:null};
  };
  if(history&&!fresh)return historyView(history);
  if(!connected||!book)return base;
  const brokerHistory=book.historyOnly?{bars:book.brokerBars,event:book.event,schema:book.schema}:null;
  if(brokerHistory&&!fresh)return historyView(brokerHistory);
  if(!fresh)return base;
  const sorted=[...book.bars.values()].filter(b=>b.time+book.period<=now).sort((a,b)=>a.time-b.time);
  let start=sorted.length-1;while(start>0&&sorted[start].time-sorted[start-1].time===book.period)start--;
  const bars=sorted.slice(Math.max(start,sorted.length-500));
  if(brokerHistory){
   const anchor=brokerHistory.bars.at(-1)?.time;
   const joined=bars.some(bar=>bar.time===anchor);
   const timely=bars.length&&now-(bars.at(-1).time+book.period)<=book.period*2;
   if(!joined||!timely)return historyView(brokerHistory,bars);
  }
  if(history&&book.schema==='tick_ohlc'&&history.bars.length){
   const restored=historyView(history,bars);
   const timely=restored.bars.length&&now-(restored.bars.at(-1).time+book.period)<=book.period*2;
   // A chart reload can replace the local continuity book while preserving
   // broker-supplied closed OHLC. Fresh matching ticks prove that the same
   // visible market is still active, so those closed bars are analyzable.
   if(fresh&&timely&&book.partial){
    const ready={...restored,state:'ready',last_tick:book.lastTick,last_price:book.partial.close};
    if(book.partial.time<=now&&now<book.partial.time+book.period)ready.forming={...book.partial};
    return ready;
   }
   return restored;
  }
  if(book.schema==='tick_ohlc'){
   const current=book.partial;
   const preview={...base,state:'observing',bars:bars.length&&now-(bars.at(-1).time+book.period)<=book.period*2?bars:[],last_price:current.close};
   if(current.time<=now&&now<current.time+book.period)preview.forming={...current};
   return preview;
  }
  if(!bars.length||now-(bars.at(-1).time+book.period)>book.period*2)return base;
  const current=book.partial;
  const ready={...base,state:'ready',bars,last_price:current.close};
  if(current.time<=now&&now<current.time+book.period)ready.forming={...current};
  return ready;
 }
 snapshots(context,connected,now=Date.now()/1000){
  return [...this.books.values()].filter(book=>book.schema!=='tick_ohlc').map(book=>{const v=this.snapshot({...context,asset:book.symbol.slice(0,3)+'/'+book.symbol.slice(3,6),otc:book.symbol.endsWith('_otc'),step_seconds:book.period},connected,now);
   const live=connected&&book.partial&&book.lastTick!==null&&now-book.lastTick<10&&book.partial.time<=now&&now<book.partial.time+book.period?{...book.partial,last_tick:book.lastTick,complete_open_observed:!book.tainted}:null;
   return {...v,live};}).filter(view=>view.state!=='history_only');
 }
 closedBrokerHistory(context,start,end,searchArchive=false){
  if(context?.state!=='observed'||!['demo','real'].includes(context.account_mode)||
     !Number.isInteger(context.step_seconds)||!context.asset)return null;
  const symbol=context.asset.replace('/','')+(context.otc?'_otc':'');
  const book=this.books.get(symbol+':'+context.step_seconds);
  if(searchArchive&&this.brokerPages){
   for(const page of [...this.brokerPages].reverse()){
    if(page.symbol!==symbol||page.period!==context.step_seconds||
       page.bars[0].time>start||page.bars.at(-1).time+page.period<end)continue;
    const bars=page.bars.filter(bar=>bar.time>=start&&bar.time+page.period<=end);
    if(bars.length===(end-start)/page.period&&bars.every((bar,i)=>bar.time===start+i*page.period))
     return {...page,bars};
   }
  }
  if(!book?.brokerBars?.length)return null;
  const bars=book.brokerBars.filter(bar=>bar.time>=start&&bar.time+book.period<=end);
  return {symbol,period:book.period,event:book.event,schema:book.schema,bars};
 }
}
module.exports={QuoteBook};
