/* Runs the actual desktop main/preload/IPC code against an explicitly LOCAL
   intercepted fixture. It never contacts Quotex and never uses a user profile. */
'use strict';
const {app,BrowserWindow,webContents,session}=require('electron');const fs=require('fs');const path=require('path');const assert=require('assert');
const out=path.resolve(process.env.SNIPER_TEST_OUTPUT||path.join(__dirname,'../../runtime/native-tests'));
fs.mkdirSync(out,{recursive:true});
process.argv.push('--chart-context=off'); // Never publish fixture metadata into a user's server.
require('../main.cjs');
const timer=setTimeout(()=>{fs.writeFileSync(path.join(out,'native-test-error.txt'),'Native integration timeout');app.exit(1)},30000);
app.whenReady().then(async()=>{
 try{
 const win=BrowserWindow.getAllWindows()[0];assert(win);
 await new Promise(resolve=>win.webContents.isLoading()?win.webContents.once('did-finish-load',resolve):resolve());
 const visibilityDeadline=Date.now()+8000;while(!win.isVisible()){if(Date.now()>visibilityDeadline)throw Error('native window did not become visible');await new Promise(resolve=>setTimeout(resolve,100))}
 const broker=webContents.getAllWebContents().find(c=>c.session===session.fromPartition('persist:quotex-manual'));
 assert(broker);
 await broker.session.protocol.handle('https',()=>new Response(fs.readFileSync(path.join(__dirname,'fixture.html'),'utf8'),{status:200,headers:{'content-type':'text/html'}}));
 const call=(method,args=[])=>win.webContents.executeJavaScript(`window.workspace.${method}(...${JSON.stringify(args)})`);
 await call('open');
 const deadline=Date.now()+10000;
 while((await call('status')).status==='loading'){if(Date.now()>deadline)throw Error('fixture load timeout');await new Promise(r=>setTimeout(r,100))}
 let result=await call('observe');assert.equal(result.state,'visible_ui_observed');assert.equal(result.can_read_candles,false);
 const {pairCatalogDOM}=require('../pair-catalog.cjs');
 await broker.executeJavaScript(`document.body.insertAdjacentHTML('beforeend','<div id="pair-catalog-fixture" style="position:fixed;top:100px;left:400px;z-index:10000;background:black"><div>USD/JPY (OTC)</div><span hidden>GBP/USD</span></div>')`);
 assert((await broker.executeJavaScript(`(${pairCatalogDOM.toString()})()`)).includes('USD/JPY (OTC)'));
 assert(!(await broker.executeJavaScript(`(${pairCatalogDOM.toString()})()`)).includes('GBP/USD'));
 await broker.executeJavaScript(`document.getElementById('pair-catalog-fixture').innerHTML+='<input type="password">'`);
 assert.deepEqual(await broker.executeJavaScript(`(${pairCatalogDOM.toString()})()`),[]);
 await broker.executeJavaScript(`document.getElementById('pair-catalog-fixture').remove()`);
 const brokerView=win.contentView.children.find(v=>v.webContents===broker);assert(brokerView);const originalHeight=brokerView.getBounds().height;await call('toolsOpen',[true]);assert.equal(brokerView.getBounds().height,originalHeight-178);await call('toolsOpen',[false]);assert.equal(brokerView.getBounds().height,originalHeight);
 const {chartContextDOM}=require('../chart-context.cjs');
 const contextRead=()=>broker.executeJavaScriptInIsolatedWorld(1002,[{code:`(${chartContextDOM.toString()})()`}]);
 assert.equal((await contextRead()).state,'unavailable');
 await broker.executeJavaScript(`{
  const header=document.createElement('header');header.id='context-fixture';header.innerHTML='<div id="header-mobile-asset-btn">CAD/JPY (OTC)90%</div><span id="fixture-mode">DEMO</span><span>SECRET_ACCOUNT_AMOUNT</span>';document.body.prepend(header);
  const tools=document.createElement('div');tools.id='context-toolbar';tools.style.display='none';tools.innerHTML='<div>5m</div><div><svg class="icon-chart-ruler"><use href="#icon-chart-ruler"/></svg></div>';document.querySelector('main').append(tools);
 } true;`);
 let currentContext=await contextRead();assert.equal(currentContext.asset,'CAD/JPY');assert.equal(currentContext.otc,true);assert.equal(currentContext.step_seconds,300);assert.equal(currentContext.account_mode,'demo');assert(!JSON.stringify(currentContext).includes('SECRET'));
 await broker.executeJavaScript(`document.getElementById('header-mobile-asset-btn').textContent='USD/JPY 88%';document.querySelector('#context-toolbar>div').textContent='1m';true`);
 currentContext=await contextRead();assert.equal(currentContext.asset,'USD/JPY');assert.equal(currentContext.otc,false);assert.equal(currentContext.step_seconds,60);
 await broker.executeJavaScript(`document.getElementById('fixture-mode').insertAdjacentHTML('afterend','<span>REAL</span>')`);
 assert.equal((await contextRead()).account_mode,'unknown');
 await broker.executeJavaScript(`document.querySelector('#fixture-mode+span').remove();document.getElementById('fixture-mode').textContent='DEMO$9876.54';true`);
 currentContext=await contextRead();assert.equal(currentContext.account_mode,'demo');assert(!JSON.stringify(currentContext).includes('9876'));
 await broker.executeJavaScript(`document.getElementById('fixture-mode').textContent='';document.getElementById('fixture-mode').style='display:inline-block;width:50px;height:20px';document.head.insertAdjacentHTML('beforeend','<style>#fixture-mode::before{content:"DEMO"}</style>');true`);
 assert.equal((await contextRead()).account_mode,'demo');
 await broker.executeJavaScript(`document.getElementById('fixture-mode').remove();const badge=document.createElement('qx-usermenu-trigger');badge.id='shadow-account-fixture';badge.style='display:inline-block;width:150px;height:40px';badge.attachShadow({mode:'open'}).innerHTML='<span>DEMO</span><span>PRIVATE_AMOUNT</span>';document.getElementById('context-fixture').append(badge);true`);
 currentContext=await contextRead();assert.equal(currentContext.account_mode,'demo');assert(!JSON.stringify(currentContext).includes('PRIVATE'));
 await broker.executeJavaScript(`document.getElementById('shadow-account-fixture').shadowRoot.querySelector('span').textContent='REAL';true`);
 assert.equal((await contextRead()).account_mode,'real');
 await broker.executeJavaScript(`document.getElementById('shadow-account-fixture').remove();const closedBadge=document.createElement('qx-usermenu-trigger');closedBadge.id='closed-account-fixture';closedBadge.style='display:inline-block;width:150px;height:40px';window.closedFixture=closedBadge.attachShadow({mode:'closed'});window.closedFixture.innerHTML='<span>DEMO</span><span>PRIVATE_AMOUNT</span>';document.getElementById('context-fixture').append(closedBadge);true`);
 const {accountBadgeDOM,readAccountBadge}=require('../account-badge.cjs');broker.debugger.attach('1.3');
 const badgeBounds=await broker.executeJavaScriptInIsolatedWorld(1002,[{code:`(${accountBadgeDOM.toString()})()`}]);
 assert.equal(await readAccountBadge(broker,badgeBounds),'demo');
 await broker.executeJavaScript(`window.closedFixture.querySelector('span').textContent='REAL';true`);
 assert.equal(await readAccountBadge(broker,badgeBounds),'real');
 await broker.executeJavaScript(`window.closedFixture.querySelector('span').style.display='none';true`);
 assert.equal(await readAccountBadge(broker,badgeBounds),'unknown');
 for(const style of ['visibility:hidden','opacity:0']){await broker.executeJavaScript(`window.closedFixture.querySelector('span').style=${JSON.stringify(style)};true`);assert.equal(await readAccountBadge(broker,badgeBounds),'unknown')}
 broker.debugger.detach();
 await broker.executeJavaScript(`document.getElementById('context-fixture').remove();document.getElementById('context-toolbar').remove()`);
 // A blocked outgoing link must not masquerade as a failed observation of the current page.
 await broker.executeJavaScript(`{const link=document.createElement('a');link.href='https://outside.invalid/private?session=DO_NOT_LOG';document.body.append(link);link.click();link.remove();}`);
 await new Promise(resolve=>setTimeout(resolve,100));
 let navigationState=await call('status');assert.equal(navigationState.navigationWarning.state,'navigation_not_allowlisted');assert.equal(navigationState.error,null);
 assert.equal(navigationState.navigationWarning.current_page_allowed,true);assert.equal(navigationState.navigationWarning.target_origin,'https://outside.invalid');
 assert(!JSON.stringify(navigationState).includes('DO_NOT_LOG'));assert.equal(broker.getURL(),'https://quotex.com/');
 // Subframe activity cannot leave the broker's top-level page stuck on 'loading'.
 broker.emit('did-start-navigation',{url:'https://quotex.com/frame',isSameDocument:false,isMainFrame:false});
 assert.equal((await call('status')).status,'page_loaded_unverified');
 broker.emit('did-start-navigation',{url:'https://quotex.com/',isSameDocument:false,isMainFrame:true});
 assert.equal((await call('status')).status,'loading');
 broker.emit('did-navigate',{},'https://quotex.com/',200,'OK');
 assert.equal((await call('status')).status,'page_loaded_unverified');
 await win.webContents.executeJavaScript(`document.getElementById('observe').click()`);
 const observeDeadline=Date.now()+8000;
 while(await win.webContents.executeJavaScript(`document.getElementById('observe').disabled`)){if(Date.now()>observeDeadline)throw Error('observation UI timeout');await new Promise(resolve=>setTimeout(resolve,50))}
 assert.equal(await win.webContents.executeJavaScript(`document.getElementById('result').textContent.includes('تعذّر الوصول')`),false);
 assert.equal(await win.webContents.executeJavaScript(`document.getElementById('navigation-warning').hidden`),false);
 assert.equal((await call('observe')).state,'visible_ui_observed');
 assert.equal((await call('command',['فتح المؤشرات',false])).state,'demo_confirmation_required');
 assert.equal((await call('command',['فتح المؤشرات',true])).state,'indicator_control_clicked');
 // A scrolled-out duplicate must not be clicked or cause false ambiguity.
 await broker.executeJavaScript(`{const clipped=document.createElement('div');clipped.id='clipped';clipped.style='position:absolute;left:0;top:0;height:20px;width:100px;overflow:hidden';clipped.innerHTML='<div style="height:100px"></div><button onclick="window.tradeClicks++">RSI</button>';document.body.append(clipped);}`);
 assert.equal((await call('command',['زيد RSI',true])).state,'indicator_control_clicked');
 result=await call('command',['الفترة 25',true]);assert.equal(result.state,'period_field_updated');assert.equal(result.result.verified,true);
 assert.equal((await call('command',['طبق المؤشر',true])).state,'indicator_apply_clicked');
 assert.equal(await broker.executeJavaScript('window.applyClicks'),1);
 assert.equal(await broker.executeJavaScript(`document.getElementById('applied').textContent`),'RSI 25');
 assert.equal((await call('command',['طبق المؤشر',true])).state,'control_not_found');
 await broker.executeJavaScript(`{
  const row=document.createElement('div');row.id='edit-row';row.innerHTML='<span>RSI</span><button style="width:40px;height:40px"><svg class="icon-pencil" width="24" height="24"><defs><symbol id="icon-pencil"><rect width="24" height="24"/></symbol></defs><use href="#icon-pencil"/></svg></button>';document.getElementById('graph').append(row);row.querySelector('button').onclick=()=>document.getElementById('settings').showModal();
 } true;`);
 assert((await call('observe')).applied_indicator_labels.includes('RSI'));
 assert.equal((await call('command',['إعدادات RSI',true])).state,'indicator_control_clicked');
 assert.equal((await call('command',['طبق المؤشر',true])).state,'indicator_apply_clicked');
 await broker.executeJavaScript(`document.getElementById('graph').append(document.getElementById('edit-row').cloneNode(true))`);
 assert.equal((await call('command',['إعدادات RSI',true])).state,'ambiguous_control');
 await broker.executeJavaScript(`document.getElementById('graph').lastElementChild.remove()`);
 await broker.executeJavaScript(`document.getElementById('clipped').remove();{const r=document.getElementById('menu').getBoundingClientRect(),overlay=document.createElement('div');overlay.id='cover';overlay.style='position:fixed;z-index:9999;background:red;left:'+r.left+'px;top:'+r.top+'px;width:'+r.width+'px;height:'+r.height+'px';document.body.append(overlay);}`);
 assert.equal((await call('command',['فتح المؤشرات',true])).state,'control_not_found');
 await broker.executeJavaScript(`document.getElementById('cover').remove();document.querySelector('canvas').remove();document.body.insertAdjacentHTML('beforeend','<svg width="20" height="20"><rect width="20" height="20" fill="red"/></svg>')`);
 assert.equal((await call('observe')).chart_surface_visible,false);
 assert.equal((await call('command',['buy',true])).state,'unsupported_command');
 assert.equal(await broker.executeJavaScript('window.tradeClicks'),0);
 assert.equal(await broker.executeJavaScript('typeof window.workspace'),'undefined');
 // Exercise the real two-step mobile toolbar path using the observed symbols.
 await broker.executeJavaScript(`{
  document.getElementById('menu').style.display='none';document.getElementById('choices').hidden=true;
  window.toolClicks=0;window.menuClicks=0;
  window.testIcon=symbol=>'<svg class="'+symbol+'" width="24" height="24"><use href="#'+symbol+'"></use></svg>';
  const defs=document.createElementNS('http://www.w3.org/2000/svg','svg');defs.setAttribute('style','position:absolute;width:0;height:0');defs.innerHTML='<defs><symbol id="icon-ellipsis"><rect width="24" height="24"/></symbol><symbol id="icon-chart-ruler"><rect width="24" height="24"/></symbol><symbol id="icon-arrow-up-circle"><rect width="24" height="24"/></symbol></defs>';document.body.append(defs);
  const tools=document.createElement('div');tools.id='fixture-tools';tools.style='display:flex;height:40px';tools.innerHTML='<div style="width:40px;height:40px">'+window.testIcon('icon-ellipsis')+'</div>';document.querySelector('main').append(tools);
  tools.firstElementChild.onclick=()=>{window.toolClicks++;tools.innerHTML='<div style="width:40px;height:40px">'+window.testIcon('icon-chart-ruler')+'</div>';tools.firstElementChild.onclick=()=>{window.menuClicks++;document.getElementById('choices').hidden=false}};
 } true;`);
 result=await call('command',['فتح المؤشرات',true]);assert.equal(result.state,'indicator_control_clicked');assert.equal(result.steps.length,2);
 assert.equal(await broker.executeJavaScript('window.toolClicks'),1);assert.equal(await broker.executeJavaScript('window.menuClicks'),1);
 await broker.executeJavaScript(`{const tools=document.getElementById('fixture-tools');tools.innerHTML='<div style="width:40px;height:40px">'+window.testIcon('icon-arrow-up-circle')+'</div>';tools.firstElementChild.onclick=()=>window.tradeClicks++;} true;`);
 assert.equal((await call('command',['فتح المؤشرات',true])).state,'control_not_found');
 await broker.executeJavaScript(`{const tools=document.getElementById('fixture-tools');tools.innerHTML='<div style="width:40px;height:40px">'+window.testIcon('icon-ellipsis')+'</div>';tools.firstElementChild.onclick=()=>window.toolClicks++;} true;`);
 assert.equal((await call('command',['فتح المؤشرات',true])).state,'control_not_found');assert.equal(await broker.executeJavaScript('window.toolClicks'),2);
 await broker.executeJavaScript(`{const tools=document.getElementById('fixture-tools');tools.innerHTML='<div style="width:40px;height:40px">'+window.testIcon('icon-ellipsis')+'</div><div style="width:40px;height:40px">'+window.testIcon('icon-ellipsis')+'</div>';for(const child of tools.children)child.onclick=()=>window.tradeClicks++;} true;`);
 assert.equal((await call('command',['فتح المؤشرات',true])).state,'ambiguous_control');assert.equal(await broker.executeJavaScript('window.tradeClicks'),0);
 result=await call('capture');const captureState=result.state;assert(['captured_locally','capture_unavailable'].includes(captureState));
 if(captureState==='captured_locally'){assert.equal(result.automatic_vision_analysis,false);const capture=Buffer.from(result.image.split(',')[1],'base64');assert(capture.length>24);fs.writeFileSync(path.join(out,'native-broker-fixture.png'),capture);}
 // Whole-window capture does not reliably include native child views on Windows.
 // The product's actual broker-panel capture above is the functional check.
 await broker.executeJavaScript(`document.getElementById('settings').close();document.body.insertAdjacentHTML('beforeend','<input type="password" value="NEVER_READ">')`);
 assert.equal((await call('observe')).state,'login_required');assert.equal((await call('capture')).state,'login_required');
 const chartURL=broker.getURL();await call('openDemo');
 assert.equal(broker.getURL(),chartURL);assert.equal((await call('observe')).state,'login_required');
 win.setContentSize(1050,760);await new Promise(resolve=>setTimeout(resolve,100));
 assert.equal(await win.webContents.executeJavaScript(`document.documentElement.scrollWidth<=innerWidth+1&&[...document.querySelectorAll('header button')].every(b=>{const r=b.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.bottom<=70})`),true);
 const preferences=webContents.getAllWebContents().map(c=>c.getLastWebPreferences());assert(preferences.every(p=>p.nodeIntegration===false&&p.contextIsolation===true&&p.sandbox===true));
 const report={source:'LOCAL FIXTURE ONLY; all broker HTTPS intercepted inside the test session; NOT a real Quotex result',nativeViews:preferences.length,actualPreloadAndIPC:true,visiblePairCatalogNamesOnly:true,catalogLoginBlocked:true,collapsibleIndicatorFooter:true,chartIdentityAndTimeframe:true,openShadowAccountMode:true,closedShadowAccountMode:true,hiddenAccountLabelsAbstain:true,accountAmountNotExported:true,manualDemoConfirmation:true,observe:true,indicatorMenu:true,selectRSI:true,periodFieldVerified:true,scopedIndicatorApply:true,editExistingIndicator:true,duplicateIndicatorEditAbstains:true,visibleIndicatorLabels:true,twoStepMobileIndicatorMenu:true,missingMenuDoesNotRetoggle:true,ambiguousIconsAbstain:true,unrelatedTradeIconIgnored:true,accountNeutralChartRoute:true,minimumWidthHeaderFits:true,offscrollControlsExcluded:true,coveredControlsExcluded:true,nonChartSVGNotCountedAsChart:true,noTradeClicks:true,loginCaptureBlocked:true,isolatedRenderers:true,blockedNavigationDoesNotMaskObservation:true,subframeDoesNotChangeMainLoadingState:true,navigationDiagnosticsRedacted:true,localCapture:captureState,emptyCaptureNotReportedAsSuccess:captureState==='capture_unavailable'};
 fs.writeFileSync(path.join(out,'native-integration-verification.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));clearTimeout(timer);app.exit(0);
 }catch(error){fs.writeFileSync(path.join(out,'native-test-error.txt'),error.stack);console.error(error);clearTimeout(timer);app.exit(1)}
});
