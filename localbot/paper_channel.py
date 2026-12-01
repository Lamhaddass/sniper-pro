"""Separate private Telegram channel for PAPER events. Never claims broker fills."""
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
from threading import RLock,Thread,Event
import json,time
from .telegram_alerts import TelegramAlerts,TelegramError
from .telegram_vault import TelegramVault

def event_text(event):
    from .signal_presentation import display_zone
    t=event['trade'];stage='DIRECT' if t['stage']==0 else 'GALE '+str(t['stage'])
    clock=lambda value:datetime.fromisoformat(value).astimezone(display_zone('Africa/Casablanca')).strftime('%H:%M')
    lines=['🧪 SNIPER PRO · AUTO PAPER','محاكاة فقط · ليست صفقة منفذة لدى الوسيط',t['asset']+' · '+('CALL 🟩' if t['vote']=='UP' else 'PUT 🟥'),'المرحلة '+stage+' · '+t['stake']+' USD افتراضي','الدخول '+clock(t['entry_at'])+' → الانتهاء '+clock(t['expiry_at'])+' · Africa/Casablanca','سعر الدخول المرصود '+t.get('entry_price','—'),'عائد مقروء '+str(t.get('payout_bps',0)/100)+'%']
    if event.get('basis')=='LOCAL_SYNTHETIC_PAPER':lines.insert(2,'مصدر مصطنع محلي · لا يمثل أسعار Quotex')
    if event['kind']=='RESULT':lines+=['النتيجة '+t['state']+' '+{'WIN':'✅','LOSS':'❌','DRAW':'➖','UNKNOWN':'❔'}.get(t['state'],''),'سعر الخروج المرصود '+t.get('exit_price','—'),'الصافي '+t.get('net','غير محسوم')+' · الرصيد الافتراضي '+event['capital']]
    else:lines+=['OPEN · تم تسجيل دخول افتراضي على سعر مرصود']
    lines+=['المعرف '+t['id'][:12]];return '\n'.join(lines)

class PaperChannel:
    def __init__(self,root,peer,clock=time.time,background=True):
        self.root=Path(root);self.clock=clock;self.path=self.root/'outbox.json';self.rows=[];self.messages={};self.error=None;self.lock=RLock();self.stop_event=Event();self.wake=Event();self.thread=None
        self.telegram=TelegramAlerts(lambda:{},self.root/'connection',clock=clock,background=False,vault=TelegramVault(self.root/'private'),identity_guard=lambda bot_id:peer().bot_id!=bot_id)
        try:
            if self.path.exists():
                v=json.loads(self.path.read_text(encoding='utf-8'));self.rows=v['rows'];self.messages=v['messages'];assert isinstance(self.rows,list) and len(self.rows)<=1000 and isinstance(self.messages,dict)
        except (OSError,ValueError,KeyError,TypeError,AssertionError):self.error='auto_outbox_invalid'
        if background:self.thread=Thread(target=self._loop,daemon=True,name='auto-paper-telegram');self.thread.start()
    def save(self):
        if self.error:return
        self.root.mkdir(parents=True,exist_ok=True);temp=self.path.with_suffix('.tmp');temp.write_text(json.dumps({'rows':self.rows[-1000:],'messages':self.messages},ensure_ascii=False,allow_nan=False),encoding='utf-8');temp.replace(self.path)
    def emit(self,event):
        with self.lock:
            t=self.telegram;ready=t.api is not None and t.chat_id is not None
            self.rows.append({'event':deepcopy(event),'state':'queued' if ready else 'not_configured','profile_id':t.profile_id,'bot_id':t.bot_id,'queued_at':self.clock()});self.rows=self.rows[-1000:];self.save();self.wake.set()
    def step(self):
        with self.lock:
            if self.error:return
            t=self.telegram
            if not t.api or not t.chat_id or self.clock()<t.backoff_until:return
            row=next((r for r in self.rows if r['state']=='queued'),None)
            if not row:return
            if row['profile_id']!=t.profile_id or row['bot_id']!=t.bot_id:row['state']='original_profile_required';self.save();return
            if self.clock()-row['queued_at']>300:row['state']='expired_no_backlog';self.save();return
            row['state']='attempted';self.save()  # No automatic retry of ambiguous sends.
            event=row['event'];text=event_text(event);key=str(t.bot_id)+':'+str(t.profile_id)+':'+event['trade']['id'];message=self.messages.get(key)
        try:
            with t.lock:
                if row['profile_id']!=t.profile_id or row['bot_id']!=t.bot_id or not t.api or not t.chat_id:raise TelegramError('original_profile_required')
                else:
                    if event['kind']=='RESULT' and message:
                        result=t.api.call('editMessageText',{'chat_id':t.chat_id,'message_id':message,'text':text})
                        if not isinstance(result,dict) or result.get('message_id')!=message:raise TelegramError('telegram_invalid_response')
                    else:
                        result=t._send(text)
            with self.lock:
                if event['kind']=='OPENED':self.messages[key]=result['message_id']
                row.update(state='api_accepted',accepted_at=self.clock())
        except TelegramError as exc:
            with self.lock:
                row['state']=exc.code
                if exc.code=='telegram_rate_limited':t.backoff_until=self.clock()+max(1,exc.retry_after)
        with self.lock:
            if len(self.messages)>2000:self.messages.pop(next(iter(self.messages)))
            self.save()
    def status(self):
        s=self.telegram.status();s['paper_notifications']=[{'kind':r['event']['kind'],'trade_id':r['event']['trade']['id'],'state':r['state']} for r in self.rows[-30:]];s['notification_error']=self.error;s['execution_enabled']=False;s['channel']='AUTO_PAPER_ONLY';return s
    def _loop(self):
        while not self.stop_event.is_set():
            self.wake.wait(.5);self.wake.clear()
            if self.stop_event.is_set():break
            try:self.step()
            except Exception:self.error='auto_notification_error'
    def close(self):
        self.stop_event.set();self.wake.set()
        if self.thread:self.thread.join(timeout=10)
        self.telegram.close()
