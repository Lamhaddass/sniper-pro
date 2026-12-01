'use strict';
const {isPocketGoogleLoginURL,isGoogleAccountURL}=require('./policy.cjs');
const {navigationDetails}=require('./navigation.cjs');
function installPocketGoogleLogin(contents,openInBrowser){
 contents.setWindowOpenHandler(({url})=>{
  if(isPocketGoogleLoginURL(url)||isGoogleAccountURL(url))openInBrowser();
  return {action:'deny'};
 });
 contents.on('will-navigate',(event,url,isSameDocument,isMainFrame)=>{
  const details=navigationDetails(event,url,isSameDocument,isMainFrame);
  if(details.isMainFrame!==false&&isPocketGoogleLoginURL(details.url)){
   event.preventDefault();openInBrowser();
  }
 });
}
module.exports={installPocketGoogleLogin};
