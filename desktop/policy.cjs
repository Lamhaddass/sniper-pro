'use strict';
const APPROVED_HOSTS=new Set(['quotex.com','www.quotex.com','qxbroker.com','www.qxbroker.com']);
function allowedBrokerURL(value){try{const u=new URL(value);return u.protocol==='https:'&&APPROVED_HOSTS.has(u.hostname)&&!u.username&&!u.password&&(!u.port||u.port==='443')}catch{return false}}
function localOrigin(value){try{const u=new URL(value);if(u.protocol!=='http:'||u.hostname!=='127.0.0.1'||!u.port||u.username||u.password||u.pathname!=='/'||u.search||u.hash)throw Error();return u.origin}catch{throw new Error('invalid_local_origin')}}
function parseCommand(text){
 if(typeof text!=='string'||text.length>120)throw new Error('unsupported_command');
 const s=text.trim().replace(/\s+/g,' ');
 if(/^(?:فتح المؤشرات|حل المؤشرات|افتح المؤشرات|open indicators)$/i.test(s))return {action:'open_indicators'};
 if(/^(?:طبق المؤشر|طبّق المؤشر|apply indicator)$/i.test(s))return {action:'apply_indicator'};
 let m=s.match(/^(?:زيد|أضف|اضف|add) (EMA|RSI|MACD|ATR)$/i);
 if(m)return {action:'add_indicator',indicator:m[1].toUpperCase()};
 m=s.match(/^(?:إعدادات|اعدادات|edit) (EMA|RSI|MACD|ATR)$/i);
 if(m)return {action:'edit_indicator',indicator:m[1].toUpperCase()};
 m=s.match(/^(?:الفترة|period) ([0-9]{1,3})$/i);
 if(m&&Number(m[1])>=2&&Number(m[1])<=200)return {action:'set_period',value:Number(m[1])};
 throw new Error('unsupported_command');
}
module.exports={allowedBrokerURL,localOrigin,parseCommand};
function allowedPocketURL(value){
 try{
  const url=new URL(value);
  return url.protocol==='https:'&&['pocketoption.com','www.pocketoption.com'].includes(url.hostname)&&
   !url.username&&!url.password&&(!url.port||url.port==='443');
 }catch{return false;}
}
module.exports.allowedPocketURL=allowedPocketURL;
function isPocketGoogleLoginURL(value){
 try{
  const url=new URL(value);
  return allowedPocketURL(value)&&/^\/[a-z]{2}\/login\/?$/.test(url.pathname)&&
   url.searchParams.size===1&&url.searchParams.get('social')==='Google'&&!url.hash;
 }catch{return false;}
}
function isGoogleAccountURL(value){
 try{const url=new URL(value);return url.protocol==='https:'&&url.hostname==='accounts.google.com'&&
  !url.username&&!url.password&&(!url.port||url.port==='443');}catch{return false;}
}
module.exports.isPocketGoogleLoginURL=isPocketGoogleLoginURL;
module.exports.isGoogleAccountURL=isGoogleAccountURL;
function isChartURL(value){try{const u=new URL(value);return allowedBrokerURL(value)&&(u.pathname.endsWith('/trade')||u.pathname.endsWith('/demo-trade'))}catch{return false}}
function chartTradeURL(current){try{const u=new URL(current);if(isChartURL(current))return current;const host=APPROVED_HOSTS.has(u.hostname)?u.origin:'https://quotex.com';return host+'/en/trade'}catch{return 'https://quotex.com/en/trade'}}
module.exports.chartTradeURL=chartTradeURL;
