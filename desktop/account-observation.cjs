'use strict';
// Read only text visibly rendered inside the selected account badge.
function parseBadgeMoney(text){
 if(typeof text!=='string')return null;const s=text.trim().replace(/\u00a0/g,' '),m=s.match(/^(\$|€|£|USD|EUR|GBP)\s*([\d .,]+)$|^([\d .,]+)\s*(\$|€|£|USD|EUR|GBP)$/);if(!m)return null;const currency=m[1]||m[4];let number=(m[2]||m[3]).trim();
 const decimal=number.match(/([.,])(\d{2})$/);if(decimal){const whole=number.slice(0,-3),group=decimal[1]==='.'?',':'.';if(!/^\d+$/.test(whole)&&!new RegExp('^\\d{1,3}(?:['+group+' ]\\d{3})+$').test(whole))return null;number=whole.replace(/[ ,.]/g,'')+'.'+decimal[2];}else if(!/^\d+$/.test(number))return null;
 const value=Number(number);if(!Number.isFinite(value)||value<0||value>1e9)return null;return {balance:value.toFixed(2),currency};
}
async function readAccountObservation(contents,bounds,diagnose=()=>{}){
 const empty={state:'unavailable',account_mode:'unknown',balance:null,currency:null,basis:'visible_account_badge'};
 const fail=(reason,counts={})=>{diagnose({reason,...counts});return empty;};
 if(!bounds||!contents.debugger.isAttached())return fail('badge_or_debugger_unavailable');const call=(method,params)=>contents.debugger.sendCommand(method,params);
 try{
  await call('DOM.enable',{});await call('CSS.enable',{});const doc=await call('DOM.getDocument',{depth:0});const found=await call('DOM.querySelectorAll',{nodeId:doc.root.nodeId,selector:'qx-usermenu-trigger'});if(found.nodeIds.length!==1)return empty;
  const {node}=await call('DOM.describeNode',{nodeId:found.nodeIds[0],depth:16,pierce:true});if(node.nodeName!=='QX-USERMENU-TRIGGER')return fail('badge_identity_changed');const texts=[];let count=0;
  function visit(n,path){if(++count>500)return;const next=n.nodeType===1&&n.backendNodeId?[...path,n.backendNodeId]:path;if(n.nodeType===3&&n.nodeValue?.trim()&&path.length)texts.push({text:n.nodeValue.trim().replace(/\s+/g,' '),path});for(const c of [...n.children||[],...n.shadowRoots||[]])visit(c,next)}visit(node,[]);if(count>500||texts.length>80)return empty;
  const styles=new Map();async function shown(id){if(styles.has(id))return styles.get(id);const pushed=await call('DOM.pushNodesByBackendIdsToFrontend',{backendNodeIds:[id]});const result=await call('CSS.getComputedStyleForNode',{nodeId:pushed.nodeIds[0]});const css=Object.fromEntries(result.computedStyle.map(p=>[p.name,p.value]));const yes=css.display!=='none'&&!['hidden','collapse'].includes(css.visibility)&&Number(css.opacity)!==0;styles.set(id,yes);return yes;}
  const visible=[];for(const row of texts){try{let yes=true;for(const id of row.path)if(!await shown(id)){yes=false;break;}if(!yes)continue;const {model}=await call('DOM.getBoxModel',{backendNodeId:row.path.at(-1)});const xs=model.border.filter((_,i)=>i%2===0),ys=model.border.filter((_,i)=>i%2===1);if(Math.min(...xs)>=bounds.x-1&&Math.max(...xs)<=bounds.x+bounds.width+1&&Math.min(...ys)>=bounds.y-1&&Math.max(...ys)<=bounds.y+bounds.height+1&&Math.max(...xs)>Math.min(...xs)&&Math.max(...ys)>Math.min(...ys))visible.push(row.text);}catch{}}
  const modes=new Set();for(const text of visible){if(/^(?:DEMO|DEMO ACCOUNT|CUENTA DEMO|حساب تجريبي)$/i.test(text))modes.add('demo');if(/^(?:REAL|LIVE|REAL ACCOUNT|CUENTA REAL|حساب حقيقي)$/i.test(text))modes.add('real');}if(modes.size!==1)return fail('mode_unavailable_or_ambiguous',{nodes:count,text_nodes:texts.length,visible_text_nodes:visible.length,mode_count:modes.size});
  let amounts=visible.map(parseBadgeMoney).filter(Boolean);if(!amounts.length){const combined=visible.filter(t=>!/^(?:DEMO|REAL|LIVE|DEMO ACCOUNT|REAL ACCOUNT|CUENTA DEMO|CUENTA REAL|حساب تجريبي|حساب حقيقي)$/i.test(t)).join(' ');const parsed=parseBadgeMoney(combined);if(parsed)amounts=[parsed];}
  const unique=new Map(amounts.map(v=>[v.currency+v.balance,v]));if(unique.size!==1)return fail('amount_unavailable_or_ambiguous',{amount_count:unique.size});diagnose({reason:'observed',nodes:count,visible_text_nodes:visible.length});return {state:'observed',account_mode:[...modes][0],...unique.values().next().value,basis:'visible_account_badge'};
 }catch{return fail('cdp_observation_unavailable')}
}
module.exports={parseBadgeMoney,readAccountObservation};
