'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');const {PacketReader,project}=require('../browser-quotes.cjs');
const body={asset:'EURUSD_otc',period:60,candles:[[1780000020,1.1,1.2,1.3,1.0],[1780000080,1.2,1.1,1.25,1.05]]};
test('received candle tuples use the explicit v2 order and preserve OTC',()=>{
 const data=project(body,'history/list/v2');assert.equal(data.symbol,'EURUSD_otc');assert.equal(data.bars[0].close,1.2);assert.equal(data.bars[0].high,1.3);
 assert.equal(project(body,'history/load'),null);
});
test('auth/account events and ambiguous candle shapes are discarded',()=>{
 for(const event of ['s_authorization','successupdateBalance','s_orders/open'])assert.equal(project({...body,token:'SECRET'},event),null);
 assert.equal(project({...body,balance:100},'history/list/v2'),null);
 assert.equal(project({...body,candles:[[1780000020,1,2]]},'history/list/v2'),null);
 assert.equal(project({...body,candles:[[1780000020,1.1,1.2,1.0,1.3]]},'history/list/v2'),null);
});
test('binary attachments must follow a matching market event; raw frames are not retained',()=>{
 const values=[],reader=new PacketReader(value=>values.push(value));const bytes=Buffer.from(JSON.stringify(body)).toString('base64');
 reader.receive('socket',2,bytes);assert.equal(values.length,0);
 reader.receive('socket',1,'451-["history/list/v2",{"_placeholder":true,"num":0}]');reader.receive('socket',2,bytes);assert.equal(values.length,1);
 reader.receive('socket',1,'451-["s_authorization",{"_placeholder":true,"num":0}]');reader.receive('socket',2,Buffer.from('{"ssid":"SECRET"}').toString('base64'));assert.equal(values.length,1);assert(!JSON.stringify(reader.stats).includes('SECRET'));
});
test('tick projection accepts only typed asset/time/positive-price tuples',()=>{
 const value=project([['EURUSD_otc',1780000020.1,1.2,1],['account',1780000020,100]],'quotes/stream');assert.equal(value.ticks.length,1);
 assert.equal(project([['EURUSD',1780000020,-2]],'quotes/stream'),null);
});
