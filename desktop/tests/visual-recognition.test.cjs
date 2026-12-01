'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const V=require('../visual-recognition.cjs');
const state={asset:'EUR/USD (OTC)',account:'PAPER',payout_bps:8050,amount:'123.45',duration_seconds:300,phase:'OPEN',direction:'DOWN',result:'NONE',error:'NONE',plan_id:'abcdef1234567890abcdef12',trade_id:'1234567890abcdef12345678'};
const recognize=(value={},options={})=>V.recognize(V.renderRaster({...state,...value},options));
function cover(r,{x,y,width,height},color=[11,14,18,255]){for(let yy=y;yy<y+height;yy++)for(let xx=x;xx<x+width;xx++)for(let c=0;c<4;c++)r.data[(yy*r.width+xx)*4+c]=color[c];return r;}
test('pixel capture decodes actual values, full identities, controls and candle components',()=>{
 const r=recognize();assert.equal(r.ok,true,r.reason);assert.deepEqual(r.values,{asset:'EUR/USD (OTC)',account:'PAPER',amount:'123.45',phase:'OPEN',direction:'DOWN',result:'NONE',error:'NONE',plan_id:state.plan_id,trade_id:state.trade_id,payout_bps:8050,duration_seconds:300,local_mock:true});assert.equal(r.chart.candle_count,32);assert.equal(r.chart.numeric_ohlc_extracted,false);assert(r.chart.candles.some(c=>c.direction==='UP'));assert(r.chart.candles.some(c=>c.direction==='DOWN'));assert.deepEqual(r.eligibility,{local_paper:true,payout_at_least_80:true,error_free:true});assert(Math.abs(r.boxes.up.x-V.BOXES.up.x)<1);
});
test('BGRA native capture and RGBA browser capture decode identically',()=>{
 const r=V.renderRaster(state);for(let i=0;i<r.data.length;i+=4)[r.data[i],r.data[i+2]]=[r.data[i+2],r.data[i]];r.format='bgra';assert.deepEqual(V.recognize(r).values,recognize().values);
});
for(const scale of [.65,.7,.8,1,1.25,2])test('fractional offset and screenshot scale'+scale+' preserve exact values and transformed action boxes',()=>{
 const r=recognize({}, {scale,offsetX:11.3,offsetY:7.4});assert.equal(r.ok,true,r.reason);assert.equal(r.values.plan_id,state.plan_id);assert.equal(r.values.amount,'123.45');assert.equal(r.values.payout_bps,8050);for(const name of ['amount','duration','up','down']){const b=r.boxes[name],expected=V.BOXES[name];assert(Math.abs(b.x-(11.3+expected.x*scale))<1.1);assert(Math.abs(b.y-(7.4+expected.y*scale))<1.1);assert(Math.abs(b.width-expected.width*scale)<1);}
});
test('recognized REAL account is explicit and fails the local-paper eligibility rule',()=>{
 const r=recognize({account:'REAL'});assert.equal(r.ok,true,r.reason);assert.equal(r.values.account,'REAL');assert.equal(r.eligibility.local_paper,false);
});
test('79.99 payout is readable but ineligible;80.00 is eligible',()=>{
 for(const [payout_bps,eligible] of [[7999,false],[8000,true],[10000,true]]){const r=recognize({payout_bps});assert.equal(r.ok,true,r.reason);assert.equal(r.values.payout_bps,payout_bps);assert.equal(r.eligibility.payout_at_least_80,eligible);}
});
test('CLOSED result and explicit local error are visible facts, never hidden transport metadata',()=>{
 const r=recognize({phase:'CLOSED',direction:'UP',result:'LOSS',error:'NO_PRICE'});assert.equal(r.ok,true,r.reason);assert.equal(r.values.result,'LOSS');assert.equal(r.values.error,'NO_PRICE');assert.equal(r.eligibility.error_free,false);
});
test('state-like properties attached to a capture cannot override pixel evidence',()=>{
 const r=V.renderRaster({...state,payout_bps:7999});r.values={payout_bps:9500,account:'PAPER'};r.state={payout_bps:9500};assert.equal(V.recognize(r).values.payout_bps,7999);
});
test('missing corner fiducial blocks recognition',()=>{
 const r=cover(V.renderRaster(state),{x:8,y:8,width:12,height:12});assert.deepEqual(V.recognize(r),{ok:false,reason:'fiducials_missing'});
});
test('blank or transparent screenshots cannot be mistaken for the owned mock',()=>{
 const r=V.renderRaster(state);r.data.fill(0);assert.equal(V.recognize(r).ok,false);for(let i=3;i<r.data.length;i+=4)r.data[i]=255;assert.equal(V.recognize(r).ok,false);
});
test('two matching mock surfaces in one screenshot are ambiguous',()=>{
 const a=V.renderRaster(state),width=2000,height=700,data=new Uint8ClampedArray(width*height*4);for(let y=0;y<a.height;y++)for(let x=0;x<a.width;x++)for(let c=0;c<4;c++){data[(y*width+x)*4+c]=a.data[(y*a.width+x)*4+c];data[(y*width+x+1000)*4+c]=a.data[(y*a.width+x)*4+c];}assert.deepEqual(V.recognize({width,height,data}),{ok:false,reason:'ambiguous_layout'});
});
test('occluded amount, payout, button or identity causes abstention',()=>{
 for(const box of [{x:700,y:190,width:20,height:21},{x:668,y:102,width:20,height:21},{x:784,y:359,width:18,height:21},{x:84,y:606,width:12,height:14}]){const r=V.recognize(cover(V.renderRaster(state),box));assert.equal(r.ok,false,JSON.stringify(box));}
});
test('chart occlusion blocks orders even when every field can still be read',()=>{
 const r=V.recognize(cover(V.renderRaster(state),{x:36,y:188,width:608,height:280}));assert.equal(r.ok,false);assert.equal(r.reason,'chart_unrecognized');
});
test('empty market chart is not accepted as a chart',()=>{
 const r=recognize({chart:[]});assert.equal(r.ok,false);assert.equal(r.reason,'chart_unrecognized');
});
test('partial crop and unsupported screenshot scale fail closed',()=>{
 assert.equal(recognize({}, {width:900,height:640}).ok,false);assert.equal(recognize({}, {scale:.6}).ok,false);
});
test('nonuniform stretching rejects transformed geometry',()=>{
 const a=V.renderRaster(state),width=a.width,height=Math.ceil(a.height*1.2),data=new Uint8ClampedArray(width*height*4);for(let y=0;y<height;y++){const src=Math.floor(y/1.2)*width*4;data.set(a.data.subarray(src,src+width*4),y*width*4);}const r=V.recognize({width,height,data});assert.equal(r.ok,false);assert.equal(r.reason,'layout_distorted');
});
test('unsupported values and malformed identities are not silently repaired',()=>{
 for(const change of [{asset:'WRONG'},{amount:'0.99'},{amount:'1000.01'},{amount:'12X.00'},{payout_bps:10001},{duration_seconds:75},{phase:'UNKNOWN'},{result:'GUARANTEED'},{plan_id:'BAD'},{trade_id:'123456789012'}])assert.equal(recognize(change).ok,false,JSON.stringify(change));
});
test('NONE identities, string OHLC values and8M expiry can be read',()=>{
 const chart=Array.from({length:20},(_,i)=>({open:String(i+10),high:String(i+12),low:String(i+9),close:String(i+11)}));const r=recognize({chart,plan_id:null,trade_id:null,duration_seconds:480,amount:'1.00'});assert.equal(r.ok,true,r.reason);assert.equal(r.values.plan_id,null);assert.equal(r.values.trade_id,null);assert.equal(r.values.duration_seconds,480);assert.equal(r.chart.candle_count,20);
});
test('oversized, truncated, unsupported-format or non-raster inputs fail closed',()=>{
 for(const r of [null,{}, {width:960,height:640,data:[]},{width:999999,height:999999,data:[]},{...V.renderRaster(state),format:'rgb'}])assert.deepEqual(V.recognize(r),{ok:false,reason:'invalid_raster'});
});
test('same dependency-free source can initialize in an isolated browser global',()=>{
 const context={Uint8ClampedArray,Uint8Array};vm.runInNewContext(fs.readFileSync(require.resolve('../visual-recognition.cjs'),'utf8'),context);assert.equal(context.SniperVisual.VERSION,V.VERSION);assert.equal(context.SniperVisual.recognize(context.SniperVisual.renderRaster(state)).values.plan_id,state.plan_id);
});
