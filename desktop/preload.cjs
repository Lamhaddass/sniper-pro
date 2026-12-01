'use strict';
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('workspace',Object.freeze({
 status:()=>ipcRenderer.invoke('workspace:status'),
 toolsOpen:value=>ipcRenderer.invoke('workspace:tools-open',value),
 open:()=>ipcRenderer.invoke('workspace:open'),
 openDemo:()=>ipcRenderer.invoke('workspace:open-demo'),
 openRadar:()=>ipcRenderer.invoke('workspace:open-radar'),
 openPocket:()=>ipcRenderer.invoke('workspace:open-pocket'),
 visualOpen:()=>ipcRenderer.invoke('workspace:visual-open'),visualBack:()=>ipcRenderer.invoke('workspace:visual-back'),visualInspect:()=>ipcRenderer.invoke('workspace:visual-inspect'),visualRun:()=>ipcRenderer.invoke('workspace:visual-run'),visualStop:()=>ipcRenderer.invoke('workspace:visual-stop'),
 observe:()=>ipcRenderer.invoke('workspace:observe'),
 capture:()=>ipcRenderer.invoke('workspace:capture'),
 command:(text,confirmedDemo)=>ipcRenderer.invoke('workspace:command',{text,confirmedDemo}),
 onState:callback=>{const listener=(_event,value)=>callback(value);ipcRenderer.on('workspace:state',listener);return()=>ipcRenderer.removeListener('workspace:state',listener)}
}));
