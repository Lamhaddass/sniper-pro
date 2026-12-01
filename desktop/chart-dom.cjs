'use strict';
/* This function executes in an isolated renderer world. It returns only selected
   visible indicator UI metadata: never cookies, tokens, input values from login,
   balances, full DOM HTML, quote sockets, or private application state. */
function chartDOM(request){
 const visible=e=>{
  const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(r.width<=0||r.height<=0||s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0)return false;
  let left=Math.max(0,r.left),right=Math.min(innerWidth,r.right),top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
  for(let p=e.parentElement;p;p=p.parentElement){const style=getComputedStyle(p),box=p.getBoundingClientRect();if(/hidden|clip|scroll|auto/.test(style.overflowX)){left=Math.max(left,box.left);right=Math.min(right,box.right)}if(/hidden|clip|scroll|auto/.test(style.overflowY)){top=Math.max(top,box.top);bottom=Math.min(bottom,box.bottom)}}
  if(right-left<2||bottom-top<2)return false;
  const hit=document.elementFromPoint((left+right)/2,(top+bottom)/2);return !!hit&&(e===hit||e.contains(hit));
 };
 const auth=[...document.querySelectorAll('input[type="password"],input[autocomplete="one-time-code"]')].some(visible);
 const blocked=/access denied|403 forbidden|verify you are human|checking your browser|unusual traffic|captcha|just a moment/i.test((document.body?.innerText||'').slice(0,5000));
 if(auth||blocked)return {state:auth?'login_required':'site_access_blocked',controls:[],can_read_candles:false};
 const label=e=>(e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText||e.textContent||'').trim().replace(/\s+/g,' ').slice(0,120);
 const menuPattern=/^(?:indicators?|المؤشرات|مؤشرات|indicateurs?|indicadores|индикаторы)$/i;
 const patterns={EMA:/^(?:EMA|Exponential Moving Average)$/i,RSI:/^(?:RSI|Relative Strength Index)$/i,MACD:/^MACD$/i,ATR:/^(?:ATR|Average True Range)$/i};
 const nodes=[...document.querySelectorAll('button,[role="button"],[role="option"],li,a,[data-indicator]')].filter(e=>visible(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true');
 // These two public SVG symbols were observed and matched to the actual Demo
 // chart toolbar. Do not guess from coordinates, hashes or other icon names.
 const graph=document.querySelector('#graph'),chartMain=graph?.closest('main');
 const iconParents=symbol=>chartMain?[...new Set([...chartMain.querySelectorAll('svg')].filter(svg=>{
  if(!visible(svg)||graph.contains(svg)||!svg.classList.contains(symbol))return false;
  const use=svg.querySelector('use'),href=use?.getAttribute('href')||use?.getAttribute('xlink:href')||'';
  return href.endsWith('#'+symbol)&&['DIV','BUTTON'].includes(svg.parentElement?.tagName)&&visible(svg.parentElement)&&!svg.parentElement.disabled;
 }).map(svg=>svg.parentElement))]:[];
 const toolbarToggles=iconParents('icon-ellipsis');
 const iconMenus=iconParents('icon-chart-ruler');
 const menu=[...new Set([...nodes.filter(e=>menuPattern.test(label(e))),...iconMenus])];
 const choices={};for(const [name,rx] of Object.entries(patterns))choices[name]=nodes.filter(e=>rx.test(label(e)));
 const editChoices={EMA:[],RSI:[],MACD:[],ATR:[]};
 if(graph)for(const button of [...graph.querySelectorAll('button')].filter(visible)){
  const use=button.querySelector('svg.icon-pencil use'),href=use?.getAttribute('href')||use?.getAttribute('xlink:href')||'';
  if(!href.endsWith('#icon-pencil'))continue;
  let row=button.parentElement;
  for(let depth=0;row&&row!==graph&&depth<6;depth++,row=row.parentElement){
   const names=[...new Set([...row.querySelectorAll('span,div')].filter(visible).map(label).flatMap(text=>Object.entries(patterns).filter(([,rx])=>rx.test(text)).map(([name])=>name)))];
   if(names.length){
    const pencils=[...row.querySelectorAll('button')].filter(e=>visible(e)&&e.querySelector('svg.icon-pencil use'));
    if(names.length===1&&pencils.length===1)editChoices[names[0]].push(button);
    break;
   }
  }
 }
 // Only explicitly labelled period fields inside a visible, identified indicator dialog.
 const dialogs=[...document.querySelectorAll('[role="dialog"],dialog,.indicator-settings,aside')].filter(visible).filter(e=>/\b(?:RSI|MACD|ATR|EMA|Exponential Moving Average|Relative Strength Index|Average True Range)\b/i.test((e.innerText||'').slice(0,800)));
 const periods=[...new Set(dialogs.flatMap(d=>[...d.querySelectorAll('input')].filter(e=>{
   if(!visible(e)||e.disabled)return false;
   if(!['number','text'].includes(e.type)||!/^\d{1,3}$/.test(e.value)||Number(e.value)<2||Number(e.value)>200)return false;
   const text=e.getAttribute('aria-label')||[...e.labels||[]].map(l=>l.innerText).join(' ');
   return /^(?:period|الفترة|période|período|periodo|период)$/i.test(text.replace(/[−+\-]/g,' ').trim());
 })))];
 const settings=dialogs.filter(d=>periods.some(p=>d.contains(p)));
 const applyButtons=[...new Set(settings.flatMap(d=>[...d.querySelectorAll('button,[role="button"]')].filter(e=>visible(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true'&&/^(?:OK|Apply|تطبيق|Appliquer|Aplicar)$/i.test(label(e)))))];
 const controls=[];if(menu.length===1)controls.push({kind:'indicator_menu',label:label(menu[0])||'Indicators · verified chart icon',match:iconMenus.includes(menu[0])?'icon-chart-ruler':'exact_label'});
 if(toolbarToggles.length===1)controls.push({kind:'chart_tools_toggle',label:'Chart tools · verified icon-ellipsis'});
 for(const [name,items] of Object.entries(choices))if(items.length===1)controls.push({kind:'indicator_choice',indicator:name,label:label(items[0])});
 for(const [name,items] of Object.entries(editChoices))if(items.length===1)controls.push({kind:'indicator_edit',indicator:name,label:'Edit '+name});
 if(periods.length===1)controls.push({kind:'period_setting',label:'Period',value:periods[0].value});
 if(periods.length===1&&applyButtons.length===1)controls.push({kind:'indicator_apply',label:label(applyButtons[0])});
 if(!request||request.action==='observe'){
  const applied=[...new Set(graph?[...graph.querySelectorAll('span,div')].filter(visible).map(label).filter(text=>Object.values(patterns).some(rx=>rx.test(text))):[])];
  return {state:'visible_ui_observed',controls,recognized_control_count:controls.length,can_read_candles:false,chart_container_visible:!!graph&&visible(graph),chart_surface_visible:[...document.querySelectorAll('canvas,#graph img')].some(visible),applied_indicator_labels:applied,indicator_label_verification_scope:'visible labels only; not computed values or candle data',numeric_ohlc:'not_available_from_this_adapter'};
 }
 let matches=[];
 if(request.action==='open_indicators'){
  if(menu.length===0&&!request.menuOnly){
   if(toolbarToggles.length!==1)return {state:toolbarToggles.length?'ambiguous_control':'control_not_found',controls,can_read_candles:false};
   toolbarToggles[0].click();return {state:'chart_tools_expanded',verification_scope:'known chart toolbar toggle clicked; indicator menu still requires a fresh observation',can_read_candles:false};
  }
  matches=menu;
 }
 else if(request.action==='add_indicator'&&patterns[request.indicator])matches=choices[request.indicator];
 else if(request.action==='edit_indicator'&&patterns[request.indicator])matches=editChoices[request.indicator];
 else if(request.action==='apply_indicator'){
  if(periods.length!==1||applyButtons.length!==1)return {state:periods.length>1||applyButtons.length>1?'ambiguous_control':'control_not_found',controls,can_read_candles:false};
  applyButtons[0].click();return {state:'indicator_apply_clicked',label:label(applyButtons[0]),verification_scope:'explicit apply control inside a recognized indicator settings panel; verify resulting chart separately',can_read_candles:false};
 }
 else if(request.action==='set_period'&&Number.isInteger(request.value)&&request.value>=2&&request.value<=200){
   if(periods.length!==1)return {state:periods.length?'ambiguous_control':'control_not_found',controls,can_read_candles:false};
   const input=periods[0];const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
   setter.call(input,String(request.value));input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
   return {state:'period_field_updated',field_value:input.value,verified:input.value===String(request.value),verification_scope:'visible_settings_field_only; chart application requires separate visual verification',can_read_candles:false};
 }else return {state:'unsupported_command',controls:[],can_read_candles:false};
 if(matches.length!==1)return {state:matches.length?'ambiguous_control':'control_not_found',controls,can_read_candles:false};
 matches[0].click();
 return {state:'indicator_control_clicked',label:label(matches[0])||(request.action==='edit_indicator'?'Edit '+request.indicator:'Indicators · verified chart icon'),verification_scope:'click dispatched; inspect the resulting visible UI before claiming the indicator was applied',can_read_candles:false};
}
module.exports={chartDOM};
