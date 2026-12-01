'use strict';
// Assistive input only. This function cannot select an asset, account or Buy/Sell.
function brokerPreparationDOM(action='inspect',direction=null){
 if(!['inspect','highlight','fill_amount'].includes(action))return {state:'unsupported_action'};
 const url=new URL(location.href);if(url.protocol!=='https:'||!['quotex.com','qxbroker.com'].includes(url.hostname)||url.port||url.search||url.hash||!/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(url.pathname))return {state:'unsupported_page'};
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!r.width||!r.height||r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight||s.display==='none'||s.visibility==='hidden'||Number(s.opacity)===0)return false;const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!hit&&(e===hit||e.contains(hit));};
 if([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code],[role=dialog]')].some(visible))return {state:'sensitive_or_modal_visible'};
 const metadata=e=>{let p=e.parentElement;for(let i=0;p&&i<4;i++,p=p.parentElement){const text=(p.innerText||'').trim();if(text.length<250&&/investment|investissement|inversi[oó]n|investimento|الاستثمار|المبلغ/i.test(text)){const markers=[...new Set((e.value+' '+text).match(/USD|EUR|GBP|\$|€|£/g)||[])];if(markers.length===1)return markers[0];}}return null;};
 const candidates=[...document.querySelectorAll('input')].filter(e=>!e.disabled&&!e.readOnly&&visible(e)&&/^(?:(?:\$|€|£|USD|EUR|GBP)\s*)?[\d .,]+(?:\s*(?:\$|€|£|USD|EUR|GBP))?$/.test(e.value)&&metadata(e));
 if(candidates.length!==1)return {state:'amount_field_ambiguous'};
 const field=candidates[0],r=field.getBoundingClientRect();
 const actionable=id=>{
  const matches=document.querySelectorAll('#'+id);
  if(matches.length!==1)return null;
  const button=matches[0];
  return visible(button)&&!button.disabled&&button.getAttribute('aria-disabled')!=='true'?button:null;
 };
 const buttons={UP:actionable('trade-button-up'),DOWN:actionable('trade-button-down')};
 if(!buttons.UP||!buttons.DOWN)return {state:'trade_controls_unverified'};
 const currency=metadata(field);
 if(action==='highlight'){if(!['UP','DOWN'].includes(direction))return {state:'unsupported_action'};for(const [side,e] of Object.entries(buttons)){e.style.outline=side===direction?'3px solid #e3bc64':'';if(side===direction)setTimeout(()=>{if(e.style.outline==='rgb(227, 188, 100) solid 3px')e.style.outline='';},1500);}}
 if(action==='fill_amount'){
  if(typeof direction!=='string'||!/^\d+(?:\.\d{1,2})?$/.test(direction)||Number(direction)<1||Number(direction)>1000)return {state:'amount_invalid'};
  const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;if(!setter)return {state:'amount_field_ambiguous'};
  setter.call(field,direction);field.dispatchEvent(new Event('input',{bubbles:true}));field.dispatchEvent(new Event('change',{bubbles:true}));field.blur();
 }
 const value=/USD|EUR|GBP|\$|€|£/.test(field.value)?field.value:currency+' '+field.value;
 return {state:'amount_field_observed',value,bounds:{x:r.x,y:r.y,width:r.width,height:r.height},order_clicked:false};
}
module.exports={brokerPreparationDOM};
