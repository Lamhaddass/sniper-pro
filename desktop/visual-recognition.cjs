/* Pixel-only recognition of the OWNED LOCAL MOCK. This is not a Quotex/OCR adapter.
 * The bitmap typeface is rendered into the actual canvas. Recognition reads RGBA
 * samples, geometry and candle components; it never reads DOM or supplied state.
 */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.SniperVisual=api;})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const VERSION='LOCAL-MOCK-V1',WIDTH=960,HEIGHT=640;
const C={bg:'#0b0e12',panel:'#13191f',border:'#637180',gold:'#e3bc64',text:'#f3eee1',muted:'#a89c83',grid:'#26313a',up:'#29ba8b',down:'#ee687a',anchor:'#5c86b2'};
const BOXES=Object.freeze(Object.fromEntries(Object.entries({chart:[24,150,632,330],asset:[24,70,392,62],account:[436,70,200,62],payout:[656,70,280,62],amount:[688,158,248,66],duration:[688,246,248,66],up:[688,340,248,60],down:[688,416,248,60],result:[24,500,632,84],error:[688,500,248,84],identity:[24,600,912,32],plan_id:[84,606,300,20],trade_id:[510,606,300,20]}).map(([k,[x,y,width,height]])=>[k,Object.freeze({x,y,width,height})])));
// Independent shapes for a small uppercase5x7 typeface. All important displayed
// values use this font, rather than invisible testing metadata or DOM attributes.
const FONT={
' ':['00000','00000','00000','00000','00000','00000','00000'],
'0':['01110','10001','10011','10101','11001','10001','01110'],
'1':['00100','01100','00100','00100','00100','00100','01110'],
'2':['01110','10001','00001','00010','00100','01000','11111'],
'3':['11110','00001','00001','01110','00001','00001','11110'],
'4':['00010','00110','01010','10010','11111','00010','00010'],
'5':['11111','10000','10000','11110','00001','00001','11110'],
'6':['01110','10000','10000','11110','10001','10001','01110'],
'7':['11111','00001','00010','00100','01000','01000','01000'],
'8':['01110','10001','10001','01110','10001','10001','01110'],
'9':['01110','10001','10001','01111','00001','00001','01110'],
'A':['01110','10001','10001','11111','10001','10001','10001'],
'B':['11110','10001','10001','11110','10001','10001','11110'],
'C':['01111','10000','10000','10000','10000','10000','01111'],
'D':['11110','10001','10001','10001','10001','10001','11110'],
'E':['11111','10000','10000','11110','10000','10000','11111'],
'F':['11111','10000','10000','11110','10000','10000','10000'],
'G':['01111','10000','10000','10111','10001','10001','01111'],
'H':['10001','10001','10001','11111','10001','10001','10001'],
'I':['01110','00100','00100','00100','00100','00100','01110'],
'J':['00111','00010','00010','00010','00010','10010','01100'],
'K':['10001','10010','10100','11000','10100','10010','10001'],
'L':['10000','10000','10000','10000','10000','10000','11111'],
'M':['10001','11011','10101','10101','10001','10001','10001'],
'N':['10001','11001','10101','10011','10001','10001','10001'],
'O':['01110','10001','10001','10001','10001','10001','01110'],
'P':['11110','10001','10001','11110','10000','10000','10000'],
'Q':['01110','10001','10001','10001','10101','10010','01101'],
'R':['11110','10001','10001','11110','10100','10010','10001'],
'S':['01111','10000','10000','01110','00001','00001','11110'],
'T':['11111','00100','00100','00100','00100','00100','00100'],
'U':['10001','10001','10001','10001','10001','10001','01110'],
'V':['10001','10001','10001','10001','10001','01010','00100'],
'W':['10001','10001','10001','10101','10101','10101','01010'],
'X':['10001','10001','01010','00100','01010','10001','10001'],
'Y':['10001','10001','01010','00100','00100','00100','00100'],
'Z':['11111','00001','00010','00100','01000','10000','11111'],
'.':['00000','00000','00000','00000','00000','00110','00110'],
'/':['00001','00001','00010','00100','01000','10000','10000'],
'%':['11001','11010','00010','00100','01000','01011','10011'],
'(':['00010','00100','01000','01000','01000','00100','00010'],
')':['01000','00100','00010','00010','00010','00100','01000'],
'_':['00000','00000','00000','00000','00000','00000','11111'],
'-':['00000','00000','00000','11111','00000','00000','00000'],
'?':['01110','10001','00001','00010','00100','00000','00100']};
const glyphs=new Map(Object.entries(FONT).map(([k,v])=>[v.join(''),k]));
const TEXTS={asset:[36,102,3,20],account:[448,102,3,10],payout:[668,102,3,12],amount:[700,190,3,12],duration:[700,278,3,12],up:[784,359,3,2],down:[766,435,3,4],phase:[36,514,2,10],direction:[330,514,2,5],result:[36,548,3,8],error:[700,542,2,18],plan_id:[84,606,2,24],trade_id:[510,606,2,24],local:[36,36,2,10]};
const rgb=s=>[parseInt(s.slice(1,3),16),parseInt(s.slice(3,5),16),parseInt(s.slice(5,7),16)];
const colors=Object.fromEntries(Object.entries(C).map(([k,v])=>[k,rgb(v)]));
const ANCHORS=[{x:8,y:8,code:'gold'},{x:940,y:8,code:'text'},{x:8,y:620,code:'up'},{x:940,y:620,code:'down'}];
function rect(ctx,x,y,w,h,color){ctx.fillStyle=color;ctx.fillRect(x,y,w,h);}
function frame(ctx,b,color=C.border,fill=C.panel){rect(ctx,b.x,b.y,b.width,b.height,color);rect(ctx,b.x+2,b.y+2,b.width-4,b.height-4,fill);}
function text(ctx,value,x,y,size=2,color=C.text,max=60){ctx.fillStyle=color;let raw=String(value??'').toUpperCase();if(raw.length>max)raw='INVALID';for(let i=0;i<raw.length;i++){const g=FONT[raw[i]]||FONT['?'];for(let r=0;r<7;r++)for(let c=0;c<5;c++)if(g[r][c]==='1')ctx.fillRect(x+(i*6+c)*size,y+r*size,size,size);}}
function field(ctx,name,label,value){const b=BOXES[name];frame(ctx,b);text(ctx,label,b.x+12,b.y+8,1,C.muted);const [x,y,size,max]=TEXTS[name];text(ctx,value,x,y,size,C.text,max);}
function draw(ctx,state={}){
 if(!ctx||typeof ctx.fillRect!=='function')throw Error('canvas_context_required');ctx.imageSmoothingEnabled=false;
 rect(ctx,0,0,WIDTH,HEIGHT,C.bg);text(ctx,'LOCAL MOCK',36,36,2,C.text);text(ctx,'SNIPER PRO',660,24,3,C.gold);text(ctx,'PAPER ONLY',756,50,1,C.muted);
 const payout=Number.isInteger(state.payout_bps)&&state.payout_bps>=0&&state.payout_bps<=10000?(state.payout_bps/100).toFixed(2)+'%':'UNKNOWN';
 const duration=Number.isInteger(state.duration_seconds)&&state.duration_seconds>0&&state.duration_seconds<=3600&&state.duration_seconds%60===0?state.duration_seconds/60+'M':'UNKNOWN';
 field(ctx,'asset','ASSET',state.asset??'EUR/USD');field(ctx,'account','ACCOUNT',state.account??'PAPER');field(ctx,'payout','PAYOUT',payout);field(ctx,'amount','AMOUNT USD',state.amount??'1.00');field(ctx,'duration','EXPIRY',duration);
 for(const n of ['up','down']){const b=BOXES[n];frame(ctx,b,C[n],C[n]);const [x,y,s,max]=TEXTS[n];text(ctx,n.toUpperCase(),x,y,s,C.text,max);}
 frame(ctx,BOXES.chart);text(ctx,'SYNTHETIC LOCAL CHART',36,162,1,C.muted);
 for(let y=202;y<465;y+=52)rect(ctx,36,y,608,1,C.grid);for(let x=76;x<640;x+=76)rect(ctx,x,190,1,276,C.grid);
 let bars=Array.isArray(state.chart)?state.chart.slice(-32):Array.from({length:32},(_,i)=>{const o=100+Math.sin(i/3)*5,c=100+Math.sin((i+1)/3)*5;return {open:o,close:c,high:Math.max(o,c)+1,low:Math.min(o,c)-1};});
 bars=bars.map(b=>({o:Number(b.open??b.o),h:Number(b.high??b.h),l:Number(b.low??b.l),c:Number(b.close??b.c)})).filter(b=>Object.values(b).every(Number.isFinite)&&b.h>=Math.max(b.o,b.c)&&b.l<=Math.min(b.o,b.c));
 if(bars.length){const lo=Math.min(...bars.map(b=>b.l)),hi=Math.max(...bars.map(b=>b.h));const py=v=>Math.round(459-(v-lo)/(hi-lo||1)*255),step=600/bars.length;
  bars.forEach((b,i)=>{const x=Math.round(40+step*(i+.5)),top=py(Math.max(b.o,b.c)),bottom=py(Math.min(b.o,b.c)),color=b.c>=b.o?C.up:C.down;rect(ctx,x-1,py(b.h),2,Math.max(2,py(b.l)-py(b.h)),color);rect(ctx,x-4,top,8,Math.max(2,bottom-top),color);});
 }
 frame(ctx,BOXES.result);text(ctx,'PHASE',36,502,1,C.muted);text(ctx,'DIRECTION',330,502,1,C.muted);text(ctx,'RESULT',180,552,1,C.muted);
 for(const [n,value] of [['phase',state.phase??'READY'],['direction',state.direction??'NONE'],['result',state.result??'NONE']]){const [x,y,s,max]=TEXTS[n];text(ctx,value,x,y,s,C.text,max);}
 frame(ctx,BOXES.error);text(ctx,'ERROR',700,512,1,C.muted);text(ctx,state.error??'NONE',700,542,2,C.text,18);
 frame(ctx,BOXES.identity);text(ctx,'PLAN',32,609,1,C.muted);text(ctx,'TRADE',444,609,1,C.muted);
 for(const n of ['plan_id','trade_id']){const [x,y,s,max]=TEXTS[n];text(ctx,state[n]??'NONE',x,y,s,C.text,max);}
 for(const a of ANCHORS){rect(ctx,a.x,a.y,12,12,C.anchor);rect(ctx,a.x+4,a.y+4,4,4,C[a.code]);}
 return {version:VERSION,width:WIDTH,height:HEIGHT};
}
function rasterReader(r){
 if(!r||!Number.isInteger(r.width)||!Number.isInteger(r.height)||r.width<100||r.height<100||r.width*r.height>16000000||!r.data||r.data.length!==r.width*r.height*4||!['rgba','bgra',undefined].includes(r.format))throw Error('invalid_raster');
 const {width,height,data}=r,bgra=r.format==='bgra';return {width,height,pixel(x,y){x=Math.floor(x);y=Math.floor(y);if(x<0||y<0||x>=width||y>=height)return null;const p=(y*width+x)*4;if(data[p+3]<250)return null;return bgra?[data[p+2],data[p+1],data[p]]:[data[p],data[p+1],data[p+2]];}};
}
const near=(a,b,t=18)=>a&&Math.abs(a[0]-b[0])<=t&&Math.abs(a[1]-b[1])<=t&&Math.abs(a[2]-b[2])<=t;
function components(reader,matcher,bounds,max=160){
 const x0=Math.max(0,Math.floor(bounds.x)),y0=Math.max(0,Math.floor(bounds.y)),x1=Math.min(reader.width,Math.ceil(bounds.x+bounds.width)),y1=Math.min(reader.height,Math.ceil(bounds.y+bounds.height)),w=x1-x0,h=y1-y0,seen=new Uint8Array(w*h),out=[];
 for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++){const index=(y-y0)*w+x-x0;if(seen[index])continue;seen[index]=1;if(!matcher(reader.pixel(x,y)))continue;const stack=[index];let minX=x,maxX=x,minY=y,maxY=y,count=0;
  while(stack.length){const q=stack.pop(),qx=q%w+x0,qy=Math.floor(q/w)+y0;count++;minX=Math.min(minX,qx);maxX=Math.max(maxX,qx);minY=Math.min(minY,qy);maxY=Math.max(maxY,qy);
   for(const [nx,ny] of [[qx-1,qy],[qx+1,qy],[qx,qy-1],[qx,qy+1]]){if(nx<x0||nx>=x1||ny<y0||ny>=y1)continue;const ni=(ny-y0)*w+nx-x0;if(seen[ni])continue;seen[ni]=1;if(matcher(reader.pixel(nx,ny)))stack.push(ni);}
  }
  out.push({x:minX,y:minY,width:maxX-minX+1,height:maxY-minY+1,count,cx:(minX+maxX+1)/2,cy:(minY+maxY+1)/2});if(out.length>max)throw Error('ambiguous_pixels');
 }
 return out;
}
function recognize(raster){
 try{
  const reader=rasterReader(raster),found=components(reader,p=>near(p,colors.anchor,10),{x:0,y:0,width:reader.width,height:reader.height},80).filter(b=>b.width>=7&&b.width<=50&&b.height>=7&&b.height<=50&&b.width/b.height>=.6&&b.width/b.height<=1.67);
  const anchors={};for(const b of found){const p=reader.pixel(b.cx,b.cy),codes=ANCHORS.filter(a=>near(p,colors[a.code],15));if(codes.length!==1)continue;const code=codes[0].code;if(anchors[code])return {ok:false,reason:'ambiguous_layout'};anchors[code]=b;}
  if(Object.keys(anchors).length!==4)return {ok:false,reason:'fiducials_missing'};
  const tl=anchors.gold,tr=anchors.text,bl=anchors.up,br=anchors.down,sx=(tr.cx-tl.cx)/932,sy=(bl.cy-tl.cy)/612;
  if(sx<.645||sy<.645||sx>4||sy>4||Math.abs(sx-sy)>Math.max(sx,sy)*.012||Math.abs(br.cx-tr.cx)>1.5||Math.abs(br.cy-bl.cy)>1.5)return {ok:false,reason:'layout_distorted'};
  const roughX=tl.cx-14*sx,roughY=tl.cy-14*sy,chartPixels=components(reader,p=>near(p,colors.up,15)||near(p,colors.down,15),{x:roughX+36*sx,y:roughY+188*sy,width:608*sx,height:280*sy},50).filter(b=>b.width>=Math.max(3,5*sx)&&b.height>=2*sy);
  if(chartPixels.length<8||chartPixels.length>32)return {ok:false,reason:'chart_unrecognized'};
  // Fiducial bounding pixels give intervals, not exact subpixel origins. Fit
  // those intervals to the visible LOCAL MOCK/UP/DOWN glyphs before OCR. This
  // matters when a CSS scaled bitmap pixel occupies1.3 physical pixels.
  function axis(horizontal){const axisName=horizontal?'x':'y',extent=horizontal?'width':'height';let low=.645,high=4;
   for(let i=0;i<ANCHORS.length;i++)for(let j=i+1;j<ANCHORS.length;j++){const a=ANCHORS[i],b=ANCHORS[j],delta=b[axisName]-a[axisName];if(delta<=0)continue;const aa=anchors[a.code],bb=anchors[b.code],left=bb[axisName]-aa[axisName],right=bb[axisName]+bb[extent]-aa[axisName]-aa[extent];low=Math.max(low,(left-1)/delta,(right-1)/delta);high=Math.min(high,(left+1)/delta,(right+1)/delta);}
   if(high<low)return [];const result=[];for(let i=0;i<=16;i++){const s=low+(high-low)*i/16;let lo=-Infinity,hi=Infinity;for(const a of ANCHORS){const b=anchors[a.code],logical=a[axisName],first=b[axisName],last=first+b[extent]-1;lo=Math.max(lo,first-1-logical*s,last-(logical+12)*s);hi=Math.min(hi,first-logical*s,last+1-(logical+12)*s);}if(hi<lo)continue;for(const f of [.2,.5,.8])result.push({s,o:lo+(hi-lo)*f});}return result;
  }
  function known(name,value,point){const [x,y,size]=TEXTS[name];for(let i=0;i<value.length;i++){const glyph=FONT[value[i]];for(let r=0;r<7;r++)for(let c=0;c<5;c++)if(near(point(x+(i*6+c+.5)*size,y+(r+.5)*size),colors.text,24)!==(glyph[r][c]==='1'))return false;}return true;}
  function decode(sx,sy,ox,oy){const point=(x,y)=>reader.pixel(Math.round(ox+x*sx),Math.round(oy+y*sy)),transform=b=>({x:ox+b.x*sx,y:oy+b.y*sy,width:b.width*sx,height:b.height*sy});
  if(!known('local','LOCAL MOCK',point)||!known('up','UP',point)||!known('down','DOWN',point))return {ok:false,reason:'text_unrecognized'};
  if(ox<-.75||oy<-.75||ox+WIDTH*sx>reader.width+.75||oy+HEIGHT*sy>reader.height+.75)return {ok:false,reason:'layout_out_of_bounds'};
  function read(name){const [x,y,size,n]=TEXTS[name];let value='';for(let i=0;i<n;i++){let bits='';for(let rr=0;rr<7;rr++)for(let cc=0;cc<5;cc++){const p=point(x+(i*6+cc+.5)*size,y+(rr+.5)*size);if(!p)throw Error('text_out_of_bounds');if(near(p,colors.text,24))bits+='1';else if(near(p,colors.panel,24)||near(p,colors.bg,24)||near(p,colors.up,24)||near(p,colors.down,24))bits+='0';else throw Error('text_occluded');}const ch=glyphs.get(bits);if(ch===undefined||ch==='?')throw Error('text_unrecognized');value+=ch;}return value.trimEnd();}
  if(read('local')!=='LOCAL MOCK')return {ok:false,reason:'local_identity_missing'};
  const values={asset:read('asset'),account:read('account'),amount:read('amount'),phase:read('phase'),direction:read('direction'),result:read('result'),error:read('error'),plan_id:read('plan_id'),trade_id:read('trade_id')},payout=read('payout'),duration=read('duration');
  if(!/^[A-Z]{3}\/[A-Z]{3}(?: \(OTC\))?$/.test(values.asset)||!['PAPER','REAL','UNKNOWN'].includes(values.account)||!/^(?:[1-9]\d{0,2}|1000)\.\d{2}$/.test(values.amount)||Number(values.amount)>1000||Number(values.amount)<1)return {ok:false,reason:'field_value_invalid'};
  if(!/^(?:\d{1,2}|100)\.\d{2}%$/.test(payout)||Number(payout.slice(0,-1))>100||!/^(?:[1-9]|[1-5]\d|60)M$/.test(duration))return {ok:false,reason:'payout_or_duration_invalid'};
  if(!['READY','OPEN','CLOSED','OFF'].includes(values.phase)||!['UP','DOWN','NONE'].includes(values.direction)||!['NONE','WIN','LOSS','DRAW','UNKNOWN'].includes(values.result)||!/^[A-Z0-9_]{1,18}$/.test(values.error)||![values.plan_id,values.trade_id].every(id=>id==='NONE'||/^[A-F0-9]{24}$/.test(id)))return {ok:false,reason:'state_value_invalid'};
  values.payout_bps=Math.round(Number(payout.slice(0,-1))*100);values.duration_seconds=Number(duration.slice(0,-1))*60;values.direction=values.direction==='NONE'?null:values.direction;for(const id of ['plan_id','trade_id'])values[id]=values[id]==='NONE'?null:values[id].toLowerCase();values.local_mock=true;
  for(const name of ['amount','duration','asset','account','payout','result','error','identity','chart']){const b=BOXES[name];if(![.2,.5,.8].every(f=>near(point(b.x+b.width*f,b.y+1),colors.border,25)))return {ok:false,reason:'control_occluded'};}
  if(read('up')!=='UP'||read('down')!=='DOWN')return {ok:false,reason:'order_control_unrecognized'};
  for(const name of ['up','down']){const b=BOXES[name];if(![.2,.5,.8].every(f=>near(point(b.x+b.width*f,b.y+3),colors[name],25)))return {ok:false,reason:'order_control_occluded'};}
  const candles=chartPixels;
  const chart={recognized:true,numeric_ohlc_extracted:false,candle_count:candles.length,box:transform(BOXES.chart),candles:candles.sort((a,b)=>a.x-b.x).map(b=>({x:b.x,y:b.y,width:b.width,height:b.height,direction:near(reader.pixel(b.cx,b.cy),colors.up,20)?'UP':'DOWN'}))};
  return {ok:true,reason:'local_mock_pixels_recognized',version:VERSION,values,boxes:Object.fromEntries(Object.entries(BOXES).map(([k,b])=>[k,transform(b)])),transform:{scale_x:sx,scale_y:sy,offset_x:ox,offset_y:oy},chart,eligibility:{local_paper:values.account==='PAPER',payout_at_least_80:values.payout_bps>=8000,error_free:values.error==='NONE'}};
  }
  let failure={ok:false,reason:'text_unrecognized'};for(const xx of axis(true))for(const yy of axis(false)){try{const result=decode(xx.s,yy.s,xx.o,yy.o);if(result.ok||['field_value_invalid','payout_or_duration_invalid','state_value_invalid'].includes(result.reason))return result;failure=result;}catch(e){failure={ok:false,reason:['text_occluded','text_unrecognized','text_out_of_bounds'].includes(e.message)?e.message:'recognition_failed'};}}return failure;
 }catch(e){return {ok:false,reason:['invalid_raster','ambiguous_pixels','text_occluded','text_unrecognized','text_out_of_bounds'].includes(e.message)?e.message:'recognition_failed'};}
}
function renderRaster(state={},options={}){
 const scale=options.scale??1,offsetX=options.offsetX??0,offsetY=options.offsetY??0;if(!Number.isFinite(scale)||scale<=0||scale>4||offsetX<0||offsetY<0)throw Error('invalid_render_options');
 const base=new Uint8ClampedArray(WIDTH*HEIGHT*4);let color=rgb(C.bg);const ctx={set fillStyle(v){color=rgb(v);},fillRect(x,y,w,h){for(let yy=Math.max(0,Math.floor(y));yy<Math.min(HEIGHT,Math.ceil(y+h));yy++)for(let xx=Math.max(0,Math.floor(x));xx<Math.min(WIDTH,Math.ceil(x+w));xx++){const i=(yy*WIDTH+xx)*4;base[i]=color[0];base[i+1]=color[1];base[i+2]=color[2];base[i+3]=255;}}};draw(ctx,state);
 const width=options.width??Math.ceil(WIDTH*scale+offsetX+8),height=options.height??Math.ceil(HEIGHT*scale+offsetY+8),data=new Uint8ClampedArray(width*height*4),bg=rgb(C.bg);
 for(let y=0;y<height;y++)for(let x=0;x<width;x++){const xx=Math.floor((x-offsetX)/scale),yy=Math.floor((y-offsetY)/scale),i=(y*width+x)*4;if(xx>=0&&xx<WIDTH&&yy>=0&&yy<HEIGHT){const q=(yy*WIDTH+xx)*4;data[i]=base[q];data[i+1]=base[q+1];data[i+2]=base[q+2];}else{data[i]=bg[0];data[i+1]=bg[1];data[i+2]=bg[2];}data[i+3]=255;}
 return {width,height,data,format:'rgba'};
}
return Object.freeze({VERSION,WIDTH,HEIGHT,BOXES,draw,recognize,renderRaster});
});
