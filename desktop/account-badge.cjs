'use strict';
// Read only the rendered account-mode badge in its native web component.
// CDP can describe rendered shadow DOM without inspecting framework/private state.
function accountBadgeDOM(){
 const nodes=[...document.querySelectorAll('qx-usermenu-trigger')].filter(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))});
 if(nodes.length!==1)return null;const r=nodes[0].getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};
}
async function readAccountBadge(contents,bounds){
 if(!bounds||!contents.debugger.isAttached())return 'unknown';
 const call=(method,params)=>contents.debugger.sendCommand(method,params);
 try{
  await call('DOM.enable',{});await call('CSS.enable',{});
  const doc=await call('DOM.getDocument',{depth:0});const found=await call('DOM.querySelectorAll',{nodeId:doc.root.nodeId,selector:'qx-usermenu-trigger'});
  if(found.nodeIds.length!==1)return 'unknown';
  const {node}=await call('DOM.describeNode',{nodeId:found.nodeIds[0],depth:8,pierce:true});
  if(node.nodeName!=='QX-USERMENU-TRIGGER')return 'unknown';
  const candidates=[];let count=0;
  function visit(n,parent){if(++count>500)return;const text=n.nodeType===3?n.nodeValue.trim().replace(/\s+/g,' '):'';const mode=/^(?:DEMO|DEMO ACCOUNT|CUENTA DEMO|حساب تجريبي)$/i.test(text)?'demo':/^(?:REAL|LIVE|REAL ACCOUNT|CUENTA REAL|حساب حقيقي)$/i.test(text)?'real':null;if(mode&&parent)candidates.push({mode,id:parent.backendNodeId});for(const c of [...n.children||[],...n.shadowRoots||[]])visit(c,n)}
  visit(node,null);if(count>500||candidates.length>8)return 'unknown';const modes=new Set();
  for(const c of candidates){try{const pushed=await call('DOM.pushNodesByBackendIdsToFrontend',{backendNodeIds:[c.id]});const {computedStyle}=await call('CSS.getComputedStyleForNode',{nodeId:pushed.nodeIds[0]});const styles=Object.fromEntries(computedStyle.map(p=>[p.name,p.value]));if(styles.display==='none'||styles.visibility==='hidden'||styles.visibility==='collapse'||Number(styles.opacity)===0)continue;const {model}=await call('DOM.getBoxModel',{backendNodeId:c.id});const q=model.border;const xs=q.filter((_,i)=>i%2===0),ys=q.filter((_,i)=>i%2===1);if(Math.max(...xs)>Math.min(...xs)&&Math.max(...ys)>Math.min(...ys)&&Math.min(...xs)>=bounds.x-1&&Math.max(...xs)<=bounds.x+bounds.width+1&&Math.min(...ys)>=bounds.y-1&&Math.max(...ys)<=bounds.y+bounds.height+1)modes.add(c.mode)}catch{}}
  return modes.size===1?[...modes][0]:'unknown';
 }catch{return 'unknown'}
}
module.exports={accountBadgeDOM,readAccountBadge};
