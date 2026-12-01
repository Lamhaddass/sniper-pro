'use strict';
// Bounded reload of an already observed chart; never login, switch accounts or send orders.
class FeedRecovery{
 constructor(){this.downSince=null;this.attempts=[];this.last='connected'}
 check({connected,accountMode,allowed,loading,loginVisible,tradePanelOpen},now=Date.now()){
  if(connected){this.downSince=null;this.last='connected';return false}
  if(tradePanelOpen){this.downSince=null;this.last='manual_attention';return false}
  if(this.downSince===null)this.downSince=now;
  if(!['demo','real'].includes(accountMode)||!allowed||loading||loginVisible){this.last='manual_attention';return false}
  this.attempts=this.attempts.filter(t=>now-t<1800000);
  if(now-this.downSince<45000||this.attempts.length>=2||this.attempts.length&&now-this.attempts.at(-1)<300000){this.last=this.attempts.length>=2?'recovery_limit':'waiting';return false}
  this.attempts.push(now);this.last='reloading_chart';this.downSince=now;return true;
 }
}
class ChartStartupRecovery{
 constructor(){this.url=null;this.since=null;this.used=false;this.ready=false}
 check({url,identified,allowed,loading,protectedPage,pickerOpen},now=Date.now()){
  if(identified){this.ready=true;return false}
  if(this.ready||this.used||!allowed||loading||protectedPage!==false||pickerOpen!==false){
   this.since=null;return false;
  }
  if(this.url!==url||this.since===null){this.url=url;this.since=now;return false}
  if(now-this.since<30000)return false;
  this.used=true;
  return true;
 }
}
function recoveryAccount(accountMode,lastVerified,url,loginVisible,now=Date.now()){
 if(loginVisible!==false)return 'unknown';
 if(['demo','real'].includes(accountMode))return accountMode;
 if(lastVerified&&lastVerified.url===url&&['demo','real'].includes(lastVerified.accountMode)){
  const age=now-lastVerified.at;
  if(age>=0&&age<=15*60*1000)return lastVerified.accountMode;
 }
 return 'unknown';
}
module.exports={FeedRecovery,ChartStartupRecovery,recoveryAccount};
