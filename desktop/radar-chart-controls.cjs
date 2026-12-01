'use strict';
// Only the chart canvas is a pointer target. Readbacks cannot contain page text.
function radarChartSurfaceDOM(){
 const url=new URL(location.href);
 if(url.protocol!=='https:'||url.username||url.password||url.port||url.search||url.hash||
    !['quotex.com','www.quotex.com','qxbroker.com','www.qxbroker.com'].includes(url.hostname)||
    !/^\/(?:[a-z]{2}(?:-[A-Z]{2})?\/)?(?:demo-trade|trade)\/?$/.test(url.pathname))return null;
 if([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code],dialog,[role=dialog]')]
    .some(e=>e.getBoundingClientRect().width>0&&getComputedStyle(e).visibility==='visible'))return null;
 const graph=document.querySelector('#graph');
 if(!graph)return null;
 const r=graph.getBoundingClientRect();
 const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right);
 const top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
 const x=Math.ceil(left+(right-left)*.17),y=Math.ceil(top+(bottom-top)*.16);
 const width=Math.floor((right-left)*.66),height=Math.floor((bottom-top)*.68);
 if(width<160||height<120)return null;
 const owned=(px,py)=>{
  const hit=document.elementFromPoint(px,py);
  return !!hit&&graph.contains(hit)&&hit.tagName==='CANVAS'&&
   !hit.closest('button,[role=button],[type=submit],a,input');
 };
 for(const dx of [.04,.25,.5,.75,.96])for(const dy of [.04,.5,.96]){
  if(!owned(x+width*dx,y+height*dy))return null;
 }
 return {x,y,width,height};
}

function moveRadarChart(contents,action,box){
 const middle=Math.floor(box.x+box.width*.5), y=Math.floor(box.y+box.height*.5);
 if(action==='zoom-in'||action==='zoom-out'){
  contents.sendInputEvent({type:'mouseWheel',x:middle,y,deltaX:0,deltaY:action==='zoom-in'?120:-120,canScroll:true});
  return true;
 }
 if(action!=='pan-left'&&action!=='pan-right')return false;
 const dx=(action==='pan-left'?-1:1)*box.width*.22;
 contents.sendInputEvent({type:'mouseDown',x:middle,y,button:'left',clickCount:1});
 try{
  for(let i=1;i<=5;i++)contents.sendInputEvent({type:'mouseMove',x:Math.round(middle+dx*i/5),y,modifiers:['leftButtonDown']});
 }finally{
  contents.sendInputEvent({type:'mouseUp',x:Math.round(middle+dx),y,button:'left',clickCount:1});
 }
 return true;
}
async function panHistoryChart(contents,box,isCurrent,canRelease=isCurrent){
 const debuggerTarget=contents.debugger;
 if(!debuggerTarget?.isAttached()||!isCurrent())return false;
 const start=Math.round(box.x+box.width*.15),end=Math.round(box.x+box.width*.85);
 const y=Math.round(box.y+box.height*.5);
 let x=start;
 const dispatch=(type,button,buttons)=>debuggerTarget.sendCommand('Input.dispatchMouseEvent',
  {type,x,y,button,buttons,clickCount:type==='mouseMoved'?0:1});
 await dispatch('mousePressed','left',1);
 try{
  for(let step=1;step<=3;step++){
   if(!isCurrent())return false;
   x=Math.round(start+(end-start)*step/3);
   await dispatch('mouseMoved','none',1);
  }
  return isCurrent();
 }finally{
  if(canRelease())await dispatch('mouseReleased','left',0);
 }
}

module.exports={radarChartSurfaceDOM,moveRadarChart,panHistoryChart};
