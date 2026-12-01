const {test}=require('node:test');const assert=require('node:assert/strict');
const {allowedBrokerURL,localOrigin,parseCommand,chartTradeURL}=require('../policy.cjs');
test('Chart Trade preserves the approved current account route',()=>{
 assert.equal(chartTradeURL('https://quotex.com/en/trade'),'https://quotex.com/en/trade');
 assert.equal(chartTradeURL('https://quotex.com/en/demo-trade'),'https://quotex.com/en/demo-trade');
 assert.equal(chartTradeURL('https://quotex.com/'),'https://quotex.com/en/trade');
 assert.equal(chartTradeURL('https://quotex.com'),'https://quotex.com/en/trade');
 assert.equal(chartTradeURL(''),'https://quotex.com/en/trade');
 assert.equal(chartTradeURL('https://evil.test/'),'https://quotex.com/en/trade');
});
const {allowedPocketURL,isPocketGoogleLoginURL,isGoogleAccountURL}=require('../policy.cjs');
test('Google sign-in opens only an official external browser route',()=>{
 assert.equal(isPocketGoogleLoginURL('https://pocketoption.com/en/login?social=Google'),true);
 assert.equal(isGoogleAccountURL('https://accounts.google.com/o/oauth2/v2/auth?state=secret'),true);
 for(const url of ['http://pocketoption.com/en/login?social=Google','https://pocketoption.com.evil.test/en/login?social=Google','https://pocketoption.com/en/login?social=Google&token=secret','https://pocketoption.com/en/login?social=Facebook','https://accounts.google.com.evil.test/']){
  assert.equal(isPocketGoogleLoginURL(url),false);
  if(url.includes('accounts.google.com.evil.test'))assert.equal(isGoogleAccountURL(url),false);
 }
});
test('Pocket Option destinations are isolated from the Quotex adapter',()=>{
 assert.equal(allowedPocketURL('https://pocketoption.com/en/'),true);
 assert.equal(allowedBrokerURL('https://pocketoption.com/en/'),false);
 for(const url of ['http://pocketoption.com/','https://pocketoption.com.evil.test/','https://user:pass@pocketoption.com/','https://pocketoption.com:8443/'])
  assert.equal(allowedPocketURL(url),false);
});
test('only exact official HTTPS destinations are allowed',()=>{
 for(const url of ['https://quotex.com/','https://qxbroker.com/en/','https://www.quotex.com/en/sign-in/'])assert.equal(allowedBrokerURL(url),true);
 for(const url of ['http://quotex.com/','https://quotex.com.evil.test/','https://evil.test/?quotex.com','javascript:alert(1)','file:///C:/x','https://user:pass@quotex.com/','https://quotex.com:8443/'])assert.equal(allowedBrokerURL(url),false);
});
test('local bot origin cannot be replaced with an external or secret URL',()=>{
 assert.equal(localOrigin('http://127.0.0.1:8765'),'http://127.0.0.1:8765');
 for(const url of ['https://evil.test','http://localhost:8765','http://127.0.0.1:8765/x','http://user:pass@127.0.0.1:8765','http://127.0.0.1:8765/?secret=x'])assert.throws(()=>localOrigin(url));
});
test('indicator grammar accepts only explicit bounded UI commands',()=>{
 assert.deepEqual(parseCommand('فتح المؤشرات'),{action:'open_indicators'});
 assert.deepEqual(parseCommand('add RSI'),{action:'add_indicator',indicator:'RSI'});
 assert.deepEqual(parseCommand('زيد ema'),{action:'add_indicator',indicator:'EMA'});
 assert.deepEqual(parseCommand('الفترة 14'),{action:'set_period',value:14});
 assert.deepEqual(parseCommand('طبق المؤشر'),{action:'apply_indicator'});
 assert.deepEqual(parseCommand('إعدادات RSI'),{action:'edit_indicator',indicator:'RSI'});
 for(const text of ['buy','UP','شراء','deposit','withdraw','login user pass','period 0','period 201','زيد UNKNOWN','add RSI; buy','eval(1)','',null])assert.throws(()=>parseCommand(text));
});
