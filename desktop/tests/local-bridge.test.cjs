'use strict';
const {test}=require('node:test');const assert=require('node:assert/strict');const {localBridge}=require('../local-bridge.cjs');
test('context bridge rejects external origins before making requests',()=>{
 assert.throws(()=>localBridge('https://quotex.com'));assert.throws(()=>localBridge('http://127.0.0.1:8765/private'));
});
test('bridge refreshes a rotated local token and sends only chart metadata to loopback',async()=>{
 const original=global.fetch,calls=[];let authorizations=0,posts=0;const tokens=['a'.repeat(64),'b'.repeat(64)];
 global.fetch=async(url,options={})=>{calls.push({url,options});
  if(!options.method){const token=tokens[authorizations++];return new Response(`<meta name="local-token" content="${token}">`)}
  posts++;return posts===1?new Response('{}',{status:403}):new Response('{"context":{"asset":"CAD/JPY"}}');
 };
 try{
  const value={asset:'CAD/JPY',step_seconds:300};const result=await localBridge('http://127.0.0.1:8765').update(value);
  assert.equal(result.context.asset,'CAD/JPY');assert.equal(authorizations,2);assert.equal(posts,2);
  assert(calls.every(c=>c.url.startsWith('http://127.0.0.1:8765')));
  const last=calls.at(-1);assert.equal(last.options.headers['X-Local-Token'],tokens[1]);assert.deepEqual(JSON.parse(last.options.body),value);
 }finally{global.fetch=original}
});
test('Radar registration loss is classified only for the exact local plan response',async()=>{
 const original=global.fetch;
 let error='radar_unavailable';
 global.fetch=async(_url,options={})=>!options.method
  ?new Response(`<meta name="local-token" content="${'a'.repeat(64)}">`)
  :new Response(JSON.stringify({error}),{status:400});
 try{
  const bridge=localBridge('http://127.0.0.1:8765');
  await assert.rejects(bridge.radar('plan',{}),/radar_registration_lost/);
  await assert.rejects(bridge.update({}),/context_bridge_unavailable/);
  error='invalid_radar_observation';
  await assert.rejects(bridge.radar('plan',{}),/context_bridge_unavailable/);
 }finally{global.fetch=original}
});
