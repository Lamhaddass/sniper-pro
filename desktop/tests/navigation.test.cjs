'use strict';
const {test}=require('node:test');const assert=require('node:assert/strict');const {EventEmitter}=require('node:events');
const {pageOrigin,navigationDetails,enforceView}=require('../navigation.cjs');const {allowedBrokerURL}=require('../policy.cjs');
test('navigation diagnostics never contain paths, queries, fragments or credentials',()=>{
 assert.equal(pageOrigin('https://user:password@quotex.com/en/trade?token=SECRET#private'),'https://quotex.com');
 for(const value of ['file:///C:/private','javascript:secret','not a URL'])assert.equal(pageOrigin(value),null);
});
test('structured Electron navigation events take precedence over deprecated arguments',()=>{
 assert.deepEqual(navigationDetails({url:'https://quotex.com/',isMainFrame:false,isSameDocument:true},'https://wrong.test',false,true),{url:'https://quotex.com/',isMainFrame:false,isSameDocument:true});
 assert.deepEqual(navigationDetails({},'https://qxbroker.com/',false,true),{url:'https://qxbroker.com/',isMainFrame:true,isSameDocument:false});
});
test('blocked navigation is prevented with a separate redacted warning; allowlist stays exact',()=>{
 const contents=new EventEmitter(),warnings=[];let prevented=0;
 contents.setWindowOpenHandler=handler=>{assert.deepEqual(handler(),{action:'deny'})};contents.getURL=()=> 'https://quotex.com/en/demo?session=SECRET';
 enforceView(contents,allowedBrokerURL,'broker',warning=>warnings.push(warning));
 contents.emit('will-redirect',{url:'https://outside.test/private?token=SECRET',isMainFrame:false,preventDefault(){prevented++}});
 assert.equal(prevented,1);assert.equal(warnings[0].frame,'subframe');assert.equal(warnings[0].current_page_allowed,true);assert.equal(warnings[0].target_origin,'https://outside.test');assert(!JSON.stringify(warnings).includes('SECRET'));
 contents.emit('will-navigate',{preventDefault(){prevented++}},'https://quotex.com/en/demo');assert.equal(prevented,1);
 contents.emit('will-navigate',{preventDefault(){prevented++}},'https://quotex.com.evil.test/');assert.equal(prevented,2);assert.equal(warnings[1].frame,'main');
});
