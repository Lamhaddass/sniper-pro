'use strict';
// Never include paths, queries, fragments or credentials in navigation diagnostics.
function pageOrigin(value){try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)?u.origin:null}catch{return null}}
function navigationDetails(event,url,isSameDocument,isMainFrame){
 return {url:typeof event.url==='string'?event.url:url,
  isSameDocument:typeof event.isSameDocument==='boolean'?event.isSameDocument:isSameDocument,
  isMainFrame:typeof event.isMainFrame==='boolean'?event.isMainFrame:isMainFrame};
}
function enforceView(contents,allow,view,onBlocked){
 contents.setWindowOpenHandler(()=>({action:'deny'}));
 for(const name of ['will-navigate','will-redirect'])contents.on(name,(event,url,isSameDocument,isMainFrame)=>{
  const details=navigationDetails(event,url,isSameDocument,isMainFrame);
  if(!allow(details.url)){
   event.preventDefault();
   onBlocked({state:'navigation_not_allowlisted',view,event:name,
    frame:details.isMainFrame===false?'subframe':details.isMainFrame===true||name==='will-navigate'?'main':'unknown',
    target_origin:pageOrigin(details.url),current_origin:pageOrigin(contents.getURL()),current_page_allowed:allow(contents.getURL())});
  }
 });
}
module.exports={pageOrigin,navigationDetails,enforceView};
