'use strict';

// The broker renderer returns fixed vocabulary only, never labels supplied by a user.
function touchMemoryDOM(){
 const normalize=v=>String(v||'').replace(/\s+/g,' ').trim().toLowerCase();
 const visible=el=>{
  if(el.closest('[hidden],[aria-hidden=true]'))return false;
  const r=el.getBoundingClientRect();
  const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2;
  const y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
  if(!r.width||!r.height||r.right<=0||r.bottom<=0||r.left>=innerWidth||r.top>=innerHeight)return false;
  for(let ancestor=el;ancestor;ancestor=ancestor.parentElement){
   const style=getComputedStyle(ancestor);
   if(style.visibility!=='visible'||style.display==='none'||Number(style.opacity)===0)return false;
  }
  const hit=document.elementFromPoint(x,y);
  return !!hit&&el.contains(hit);
 };
 if([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code]')].some(visible))return null;
 const selector='button,[role=button],[role=tab],input:not([type=hidden]),select,a[href]';
 const candidates=new Map();
 for(const el of [...document.querySelectorAll(selector)].slice(0,750))candidates.set(el,null);
 const icons={'icon-ellipsis':'chart_tools','icon-chart-ruler':'indicators'};
 for(const use of [...document.querySelectorAll('svg use')].slice(0,500)){
  const icon=(use.getAttribute('href')||use.getAttribute('xlink:href')||'').split('#').at(-1);
  if(!Object.hasOwn(icons,icon))continue;
  const el=use.closest(selector)||use.closest('svg')?.parentElement;
  if(el)candidates.set(el,icons[icon]);
 }
 const pair=document.getElementById('header-mobile-asset-btn');
 if(pair)candidates.set(pair,'asset_picker');
 const fixed={'trade-button-up':'buy','trade-button-down':'sell'};
 for(const [id,kind] of Object.entries(fixed)){
  const el=document.getElementById(id);
  if(el)candidates.set(el,kind);
 }
 const names=[
  ['trades',/^(trades|operations|operaciones|opérations|operações|geschäfte|operazioni|الصفقات|العمليات)( \d{1,3})?$/u],
  ['indicators',/^(indicators|indicator tools|indicadores|indicateurs|indikatoren|indicatori|المؤشرات|أدوات المؤشرات)$/u],
  ['deposit',/^(deposit|depósito|dépôt|einzahlung|deposito|إيداع)$/u],
  ['withdraw',/^(withdraw|withdrawal|retirada|retrait|levantamento|auszahlung|prelievo|سحب)$/u],
  ['buy',/^(buy|comprar|acheter|kaufen|compra|شراء)$/u],
  ['sell',/^(sell|vender|vendre|verkaufen|vendita|بيع)$/u],
  ['timeframe',/^(?:5s|10s|15s|30s|1m|2m|3m|5m|10m|15m|30m|1h|4h|1d)$/],
  ['indicator_option',/^(ema|rsi|macd|atr)$/],
 ];
 const controls=new Set();
 let visibleCount=0,unknownCount=0;
 for(const [el,known] of candidates){
  if(!visible(el))continue;
  visibleCount++;
  const heading=normalize(el.getAttribute('aria-label')||el.getAttribute('title')||el.innerText);
  const named=names.find(([,pattern])=>pattern.test(heading))?.[0];
  const kind=known||named;
  if(kind)controls.add(kind);else unknownCount++;
 }
 const picker=[...document.querySelectorAll('h1,h2,h3,[role=heading]')].slice(0,60).some(el=>
  visible(el)&&/^(select trade pair|seleccionar par|اختيار الزوج)$/u.test(normalize(el.innerText)));
 return {controls:[...controls].sort(),visible_count:visibleCount,unknown_count:unknownCount,view:picker?'asset_picker':controls.has('indicators')?'chart_tools':'chart'};
}

module.exports={touchMemoryDOM};
